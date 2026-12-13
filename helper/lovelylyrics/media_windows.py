"""Windows media source: what is playing, via GSMTC (GlobalSystemMediaTransportControls).

Part B of docs/CROSS_PLATFORM.md. Runs inside the helper process on Windows; the
``winrt`` imports happen in :meth:`WindowsMediaSource.run` so this module imports
fine on Linux/macOS (where the tests run).

Messages emitted are exactly the C bridge's (see bridge/lyric-bridge.c):

  {"type": "tick", "id": "win-<16 hex>", "player": "win:<app id>",
   "info": {"status": "Playing"|"Paused"|"Stopped", "position": <ns>, "length": <ns>,
            "title": ..., "artist": ..., "artists": [...], "album": ...,
            "cover": "file:///...jpg or ''", "url": ""}}
  {"type": "tick", "id": ""}                                  when nothing plays
  {"type": "cmd_result", "ok": bool, "action": <cmd>, "seq": <seq>, "error": <str>}

Status mapping (documented choice): PLAYING -> Playing, PAUSED -> Paused,
CHANGING/OPENED -> Paused (the session is mid-transition; keeping the track
visible beats flickering to nothing), STOPPED/CLOSED -> Stopped. Sessions whose
mapped status is Stopped/CLOSED, or with no title, are not shown at all -- the
same rule as the bridge's is_music() on Linux.

Positions: timeline position plus (now - last_updated_time) while playing,
clamped to [0, length]. A last_updated_time in the future or more than a day old
is ignored (some apps report stale/epoch timestamps). The helper extrapolates
further from tick_at, so the position sent is the one at refresh time.

pywinrt API details this code relies on (several are handled defensively because
the ``winrt-*`` and ``winsdk`` package generations differ slightly):

  * GlobalSystemMediaTransportControlsSessionManager.request_async() (awaitable),
    get_sessions(), get_current_session(), add_current_session_changed(),
    add_sessions_changed().
  * session.source_app_user_model_id, get_playback_info().playback_status
    (IntEnum PLAYING=4, PAUSED=5, STOPPED=3, CHANGING=2, OPENED=1, CLOSED=0),
    get_timeline_properties() (start_time/end_time/position as timedelta,
    last_updated_time as datetime; older TimeSpan/DateTime wrapper objects with
    .duration/.universal_time in 100-ns ticks are also accepted),
    try_get_media_properties_async(), try_play_async(), try_pause_async(),
    try_skip_next_async(), try_skip_previous_async(),
    try_change_playback_position_async(<Int64>) -- 100-ns ticks *absolute from
    start_time* (a timedelta is tried as a fallback if int is refused).
  * props.thumbnail.open_read_async() -> stream with .size; bytes are read with
    DataReader(stream).load_async(size) + read_buffer(size), falling back to
    stream.read_async(Buffer, ...) if DataReader is unavailable.
"""
import asyncio
import hashlib
import inspect
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

log = logging.getLogger("lovelylyrics.media_windows")

_PLAYER_RE = re.compile(r"[^A-Za-z0-9_.!\-]")
_WIN_FILETIME_EPOCH = datetime(1601, 1, 1, tzinfo=timezone.utc)
_MAX_COVER_BYTES = 15 * 1024 * 1024
_COVERS_KEEP = 8

# Raw GSMTC playback status (enum name or int value) -> tick status.
_RAW_STATUS_BY_INT = {0: "CLOSED", 1: "OPENED", 2: "CHANGING", 3: "STOPPED", 4: "PLAYING", 5: "PAUSED"}
_TICK_STATUS = {
    "PLAYING": "Playing",
    "PAUSED": "Paused",
    "CHANGING": "Paused",
    "OPENED": "Paused",
    "STOPPED": "Stopped",
    "CLOSED": "Stopped",
}


# ---- pure helpers (unit-tested on Linux) ---------------------------------------------------

def sanitize_player_name(app_id: Any) -> str:
    """`win:` + source_app_user_model_id with any other character replaced by `_`."""
    raw = str(app_id or "")
    cleaned = _PLAYER_RE.sub("_", raw)[:200]
    return "win:" + (cleaned or "unknown")


def split_artists(artist: Any) -> List[str]:
    """Split "A, B" / "A & B" into ["A", "B"]. Only ", " and " & " split (kept simple
    on purpose: "A feat. B" stays one artist)."""
    text = str(artist or "").strip()
    if not text:
        return []
    out: List[str] = []
    for chunk in text.split(", "):
        for piece in chunk.split(" & "):
            piece = piece.strip()
            if piece and piece not in out:
                out.append(piece)
    return out


def make_track_id(player: str, title: str, artist: str, album: str) -> str:
    raw = f"{title}|{artist}|{album}|{player}".encode("utf-8", "replace")
    return "win-" + hashlib.sha1(raw).hexdigest()[:16]


def parse_preferences(players: Any) -> List[str]:
    """Comma-separated preferred substrings, lower-cased, empties dropped."""
    prefs = []
    for part in str(players or "").split(","):
        part = part.strip().lower()
        if part:
            prefs.append(part)
    return prefs


def preference_index(text: str, prefs: List[str]) -> int:
    """Index of the first preferred substring found in text (case-insensitive)."""
    haystack = (text or "").lower()
    for i, pref in enumerate(prefs):
        if pref and pref in haystack:
            return i
    return len(prefs)


def raw_status_name(value: Any) -> str:
    if value is None:
        return ""
    name = getattr(value, "name", None)
    if isinstance(name, str) and name:
        return name.upper()
    if isinstance(value, bool):
        return ""
    if isinstance(value, int):
        return _RAW_STATUS_BY_INT.get(value, "")
    text = str(value).upper()
    for candidate in ("PLAYING", "PAUSED", "CHANGING", "OPENED", "STOPPED", "CLOSED"):
        if candidate in text:
            return candidate
    return ""


def mapped_status(value: Any) -> str:
    return _TICK_STATUS.get(raw_status_name(value), "Stopped")


def timedelta_to_ns(value: Any) -> int:
    """WinRT TimeSpan -> ns. Accepts timedelta, int/float, and wrapper objects with
    a .duration attribute (100-ns ticks, old winrt) or .total_seconds()."""
    if value is None:
        return 0
    if isinstance(value, bool):
        return 0
    if isinstance(value, timedelta):
        return (value.days * 86400 + value.seconds) * 1_000_000_000 + value.microseconds * 1000
    if isinstance(value, int):
        return value * 100  # 100-ns ticks
    if isinstance(value, float):
        return int(value * 1_000_000_000)
    duration = getattr(value, "duration", None)
    if isinstance(duration, int) and not isinstance(duration, bool):
        return duration * 100
    total = getattr(value, "total_seconds", None)
    if callable(total):
        try:
            return int(total() * 1_000_000_000)
        except Exception:
            return 0
    return 0


def datetime_from_winrt(value: Any) -> Optional[datetime]:
    """WinRT DateTime -> datetime. Accepts datetime, wrapper objects with
    .universal_time (FILETIME, 100-ns since 1601), and raw FILETIME ints."""
    if isinstance(value, datetime):
        return value
    ticks = None
    if isinstance(value, int) and not isinstance(value, bool):
        ticks = value
    else:
        uni = getattr(value, "universal_time", None)
        if isinstance(uni, int) and not isinstance(uni, bool):
            ticks = uni
    if ticks is None or ticks <= 0:
        return None
    try:
        return _WIN_FILETIME_EPOCH + timedelta(microseconds=ticks // 10)
    except (OverflowError, ValueError):
        return None


def extrapolated_position_ns(position: Any, last_updated: Any, status: str,
                             length_ns: int, now: Optional[datetime] = None) -> int:
    pos = timedelta_to_ns(position)
    if status == "Playing":
        lu = datetime_from_winrt(last_updated)
        if lu is not None:
            if now is None:
                now = datetime.now(lu.tzinfo) if lu.tzinfo is not None else datetime.now()
            try:
                elapsed = (now - lu).total_seconds()
            except TypeError:
                # aware vs naive mismatch: retry both naive.
                try:
                    elapsed = (now.replace(tzinfo=None) - lu.replace(tzinfo=None)).total_seconds()
                except Exception:
                    elapsed = -1
            if 0 <= elapsed <= 86400:  # future or decades-old timestamps are ignored
                pos += int(elapsed * 1_000_000_000)
    if pos < 0:
        pos = 0
    if length_ns > 0 and pos > length_ns:
        pos = length_ns
    return pos


def make_tick(player: str, status: str, position_ns: int, length_ns: int, title: str,
              artist: str, artists: List[str], album: str, cover: str) -> Dict[str, Any]:
    return {
        "type": "tick",
        "id": make_track_id(player, title, artist, album),
        "player": player,
        "info": {
            "status": status,
            "position": int(position_ns),
            "length": int(length_ns),
            "title": title,
            "artist": artist,
            "artists": list(artists),
            "album": album,
            "cover": cover,
            "url": "",
        },
    }


def tick_due(last: Optional[Dict[str, Any]], last_mono: float, new: Dict[str, Any],
             now_mono: float) -> bool:
    """The bridge's rule: a tick is due on any change of player/status/track/length/
    cover, and when the position differs from the extrapolated one by > 1.5 s."""
    if last is None:
        return True
    if last.get("id", "") != new.get("id", ""):
        return True
    if not new.get("id"):
        return False
    if last.get("player", "") != new.get("player", ""):
        return True
    li = last.get("info") if isinstance(last.get("info"), dict) else {}
    ni = new.get("info") if isinstance(new.get("info"), dict) else {}
    for key in ("status", "title", "artist", "album", "cover", "length"):
        if li.get(key) != ni.get(key):
            return True
    if list(li.get("artists") or []) != list(ni.get("artists") or []):
        return True
    last_pos = int(li.get("position") or 0)
    expected = last_pos
    if li.get("status") == "Playing":
        expected += int(max(0.0, now_mono - last_mono) * 1_000_000_000)
        length = int(ni.get("length") or 0)
        if length > 0:
            expected = min(expected, length)
    return abs(int(ni.get("position") or 0) - expected) > 1_500_000_000


def detect_image_ext(data: bytes) -> Optional[str]:
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    return None


def default_cache_dir() -> Path:
    try:
        from . import paths  # Part A; may not exist yet in this worktree
        return Path(paths.cache_dir())
    except Exception:
        env = os.environ.get("LYL_CACHE_DIR")
        if env:
            return Path(env)
        local = os.environ.get("LOCALAPPDATA")
        if local:
            return Path(local) / "lovelylyrics" / "cache"
        return Path.home() / "AppData" / "Local" / "lovelylyrics" / "cache"


def prune_covers(covers_dir: Path, keep: int = _COVERS_KEEP) -> None:
    try:
        files = [p for p in covers_dir.glob("cover-*") if p.is_file()]
    except OSError:
        return
    if len(files) <= keep:
        return
    def mtime(p: Path) -> float:
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0
    files.sort(key=mtime, reverse=True)
    for p in files[keep:]:
        try:
            p.unlink()
        except OSError:
            pass


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


@dataclass
class _Snapshot:
    session: Any
    app_id: str
    player: str
    status: str            # mapped: Playing/Paused/Stopped
    raw_status: str        # enum name, e.g. PLAYING
    title: str
    artist: str
    artists: List[str]
    album: str
    length_ns: int
    position_ns: int       # extrapolated at snapshot time
    start_time_ns: int
    thumbnail: Any = None
    is_current: bool = False
    extra: Dict[str, Any] = field(default_factory=dict)


class WindowsMediaSource:
    """GSMTC media source. Interface per docs/CROSS_PLATFORM.md (Part A base class
    in media.py carries no logic this class needs, so it inherits from object)."""

    name = "windows"

    # The helper may also hand a source its emit function after construction (media.py).
    @property
    def emit(self):
        return self._emit

    @emit.setter
    def emit(self, fn):
        self._emit = fn

    def __init__(self, emit: Callable[[Dict[str, Any]], None], players: str = "",
                 *, cache_dir: Any = None, poll_interval: float = 1.0,
                 confirm_timeout: float = 2.8, confirm_interval: float = 0.15,
                 modules: Any = None):
        self._emit = emit
        self._players = players or ""
        self._prefs = parse_preferences(players)
        self._cache_dir_arg = Path(cache_dir) if cache_dir else None
        self._poll_interval = poll_interval
        self._confirm_timeout = confirm_timeout
        self._confirm_interval = confirm_interval
        self._injected_modules = modules

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._wake: Optional[asyncio.Event] = None
        self._manager: Any = None
        self._control: Any = None
        self._streams: Any = None
        # App ids whose session events we have registered (at most once per app
        # ever: pywinrt may hand back fresh wrapper objects per poll, and the
        # 1 s poll is the guaranteed path; events are only a wake-up shortcut).
        self._registered_apps: set = set()
        self._event_tokens: List[Any] = []

        self._last_tick: Optional[Dict[str, Any]] = None
        self._last_sent_mono = 0.0
        self._current: Optional[_Snapshot] = None
        self._cover_for_id = ""
        self._cover_uri = ""

    # -- setup ---------------------------------------------------------------------------

    @staticmethod
    def _load_modules():
        """Import the winrt packages. `winrt.*` first (what the installer puts in
        the venv), then `winsdk.*` (the newer namespace) as a fallback."""
        try:
            from winrt.windows.media import control
            from winrt.windows.storage import streams
        except Exception:
            from winsdk.windows.media import control  # type: ignore
            from winsdk.windows.storage import streams  # type: ignore
        try:
            from winrt.windows import foundation  # noqa: F401  (not needed directly)
        except Exception:
            try:
                import winsdk.windows.foundation  # noqa: F401
            except Exception:
                pass
        return control, streams

    def _covers_dir(self) -> Path:
        base = self._cache_dir_arg if self._cache_dir_arg is not None else default_cache_dir()
        return base / "covers"

    def _on_winrt_event(self, *_args: Any) -> None:
        loop, wake = self._loop, self._wake
        if loop is not None and wake is not None:
            try:
                loop.call_soon_threadsafe(wake.set)
            except RuntimeError:
                pass

    def _register(self, obj: Any, add_name: str, event_name: str) -> None:
        fn = getattr(obj, add_name, None)
        if callable(fn):
            try:
                token = fn(self._on_winrt_event)
                self._event_tokens.append(token)
                return
            except Exception as exc:
                log.debug("could not register %s: %s", add_name, exc)
        # Fallback for runtimes exposing the event as an addable attribute.
        ev = getattr(obj, event_name, None)
        if ev is not None:
            try:
                setattr(obj, event_name, ev + self._on_winrt_event)  # type: ignore[operator]
            except Exception:
                pass

    def _register_session(self, session: Any, app_key: str = "") -> None:
        key = app_key or str(getattr(session, "source_app_user_model_id", "") or "")
        if key in self._registered_apps:
            return
        self._registered_apps.add(key)
        self._register(session, "add_media_properties_changed", "media_properties_changed")
        self._register(session, "add_playback_info_changed", "playback_info_changed")
        self._register(session, "add_timeline_properties_changed", "timeline_properties_changed")

    # -- snapshots -------------------------------------------------------------------------

    async def _snapshot(self, session: Any, is_current: bool = False) -> Optional[_Snapshot]:
        app_id = str(getattr(session, "source_app_user_model_id", "") or "")
        player = sanitize_player_name(app_id)

        raw_status = ""
        status = "Stopped"
        try:
            info = session.get_playback_info()
            raw_status = raw_status_name(getattr(info, "playback_status", None))
            status = _TICK_STATUS.get(raw_status, "Stopped")
        except Exception as exc:
            log.debug("get_playback_info failed for %s: %s", player, exc)

        start_ns = end_ns = position_ns = 0
        length_ns = 0
        try:
            tl = session.get_timeline_properties()
        except Exception as exc:
            log.debug("get_timeline_properties failed for %s: %s", player, exc)
            tl = None
        if tl is not None:
            start_ns = timedelta_to_ns(getattr(tl, "start_time", None))
            end_ns = timedelta_to_ns(getattr(tl, "end_time", None))
            length_ns = max(0, end_ns - start_ns)
            position_ns = extrapolated_position_ns(
                getattr(tl, "position", None), getattr(tl, "last_updated_time", None),
                status, length_ns)

        title = artist = album = ""
        thumbnail = None
        try:
            props = await _maybe_await(session.try_get_media_properties_async())
        except Exception as exc:
            log.debug("try_get_media_properties_async failed for %s: %s", player, exc)
            props = None
        if props is not None:
            title = str(getattr(props, "title", "") or "").strip()
            artist = str(getattr(props, "artist", "") or "").strip()
            album = str(getattr(props, "album_title", "") or "").strip()
            thumbnail = getattr(props, "thumbnail", None)

        return _Snapshot(
            session=session, app_id=app_id, player=player, status=status,
            raw_status=raw_status, title=title, artist=artist,
            artists=split_artists(artist), album=album, length_ns=length_ns,
            position_ns=position_ns, start_time_ns=max(0, start_ns),
            thumbnail=thumbnail, is_current=is_current)

    async def _collect(self, manager: Any) -> List[_Snapshot]:
        sessions: List[Any] = []
        try:
            got = manager.get_sessions()
            if got is not None:
                sessions = list(got)
        except Exception as exc:
            log.debug("get_sessions failed: %s", exc)
        current = None
        try:
            current = manager.get_current_session()
        except Exception as exc:
            log.debug("get_current_session failed: %s", exc)
        if not sessions and current is not None:
            sessions = [current]
        current_app = str(getattr(current, "source_app_user_model_id", "") or "") if current is not None else ""
        marked_current = False
        out: List[_Snapshot] = []
        for session in sessions:
            is_cur = session is current
            if not is_cur and current is not None and not marked_current and current_app:
                is_cur = str(getattr(session, "source_app_user_model_id", "") or "") == current_app
            if is_cur:
                marked_current = True
            try:
                snap = await self._snapshot(session, is_current=is_cur)
            except Exception as exc:  # one bad session must not stop the others
                log.debug("session snapshot failed: %s", exc)
                snap = None
            if snap is not None:
                out.append(snap)
        return out

    def _choose(self, snapshots: List[_Snapshot]) -> Optional[_Snapshot]:
        eligible = [s for s in snapshots if s.title and s.raw_status != "CLOSED"
                    and s.status in ("Playing", "Paused")]
        if not eligible:
            return None
        sticky = self._current.player if self._current is not None else ""

        def key(s: _Snapshot):
            # Playing beats Paused (the session the user is actually playing);
            # then the players preference, then stickiness, then the OS current.
            return (
                0 if s.status == "Playing" else 1,
                preference_index(s.player + " " + s.app_id, self._prefs),
                0 if sticky and s.player == sticky else 1,
                0 if s.is_current else 1,
            )

        return min(eligible, key=key)

    # -- cover art ---------------------------------------------------------------------------

    @staticmethod
    def _buffer_bytes(buf: Any) -> bytes:
        try:
            data = memoryview(buf).tobytes()
        except Exception:
            data = bytes(buf)
        length = getattr(buf, "length", None)
        if isinstance(length, int) and 0 <= length < len(data):
            data = data[:length]
        return data

    async def _read_thumbnail(self, thumbnail: Any) -> bytes:
        stream = await _maybe_await(thumbnail.open_read_async())
        if stream is None:
            return b""
        try:
            size = int(getattr(stream, "size", 0) or 0)
        except Exception:
            size = 0
        if size <= 0 or size > _MAX_COVER_BYTES:
            return b""
        streams = self._streams
        if streams is not None and hasattr(streams, "DataReader"):
            try:
                reader = streams.DataReader(stream)
                try:
                    await _maybe_await(reader.load_async(size))
                    return self._buffer_bytes(reader.read_buffer(size))
                finally:
                    close = getattr(reader, "close", None)
                    if callable(close):
                        try:
                            close()
                        except Exception:
                            pass
            except Exception as exc:
                log.debug("DataReader thumbnail read failed (%s); trying read_async", exc)
                try:
                    seek = getattr(stream, "seek", None)
                    if callable(seek):
                        seek(0)
                except Exception:
                    pass
        # Fallback: read straight into a Buffer (some runtimes only expose this).
        buffer_mod = getattr(streams, "Buffer", None) if streams is not None else None
        options_mod = getattr(streams, "InputStreamOptions", None) if streams is not None else None
        if buffer_mod is None:
            return b""
        buf = buffer_mod(size)
        options = getattr(options_mod, "READ_AHEAD", 0) if options_mod is not None else 0
        try:
            await _maybe_await(stream.read_async(buf, size, options))
        except TypeError:
            await _maybe_await(stream.read_async(buf, size))
        return self._buffer_bytes(buf)

    async def _cover_for(self, snap: _Snapshot, track_id: str) -> str:
        if track_id == self._cover_for_id:
            return self._cover_uri
        uri = ""
        try:
            uri = await self._fetch_cover(snap, track_id)
        except Exception as exc:
            log.debug("cover fetch failed for %s: %s", snap.player, exc)
            uri = ""
        self._cover_for_id = track_id
        self._cover_uri = uri
        return uri

    async def _fetch_cover(self, snap: _Snapshot, track_id: str) -> str:
        if snap.thumbnail is None:
            return ""
        data = await self._read_thumbnail(snap.thumbnail)
        if not data:
            return ""
        ext = detect_image_ext(data)
        if ext is None:
            return ""
        covers = self._covers_dir()
        covers.mkdir(parents=True, exist_ok=True)
        digest = track_id.split("-", 1)[1] if "-" in track_id else track_id
        for old_ext in (".jpg", ".png"):
            old = covers / f"cover-{digest}{old_ext}"
            if old_ext != ext and old.is_file():
                try:
                    old.unlink()
                except OSError:
                    pass
        path = covers / f"cover-{digest}{ext}"
        if not (path.is_file() and path.stat().st_size > 0):
            path.write_bytes(data)
        prune_covers(covers)
        return path.resolve().as_uri()

    # -- refresh / tick emission ------------------------------------------------------------

    async def _tick_for(self, snap: Optional[_Snapshot]) -> Dict[str, Any]:
        if snap is None:
            return {"type": "tick", "id": ""}
        track_id = make_track_id(snap.player, snap.title, snap.artist, snap.album)
        cover = await self._cover_for(snap, track_id)
        return make_tick(snap.player, snap.status, snap.position_ns, snap.length_ns,
                         snap.title, snap.artist, snap.artists, snap.album, cover)

    async def _refresh(self, manager: Any = None, force: bool = False) -> Optional[Dict[str, Any]]:
        if manager is None:
            manager = self._manager
        if manager is None:
            return None
        snapshots = await self._collect(manager)
        chosen = self._choose(snapshots)
        if chosen is not None:
            self._register_session(chosen.session, chosen.player)
        tick = await self._tick_for(chosen)
        now = time.monotonic()
        if force or tick_due(self._last_tick, self._last_sent_mono, tick, now):
            emitted = dict(tick)
            if isinstance(emitted.get("info"), dict):
                emitted["info"] = dict(emitted["info"])
                emitted["info"]["artists"] = list(emitted["info"].get("artists") or [])
            self._emit(emitted)
            self._last_tick = emitted
            self._last_sent_mono = now
        self._current = chosen
        return tick

    # -- main loop ----------------------------------------------------------------------------

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._wake = asyncio.Event()
        if self._injected_modules is not None:
            self._control, self._streams = self._injected_modules
        else:
            try:
                self._control, self._streams = self._load_modules()
            except Exception as exc:
                log.error("winrt media packages unavailable (%s: %s); the windows "
                          "media source will not report any player", type(exc).__name__, exc)
                await self._wake.wait()  # until cancelled; nothing to poll without winrt
                return
        try:
            manager_cls = self._control.GlobalSystemMediaTransportControlsSessionManager
            self._manager = await _maybe_await(manager_cls.request_async())
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("GSMTC session manager request failed (%s: %s); retrying in %ss",
                        type(exc).__name__, exc, self._poll_interval)
            # Keep trying: the manager may become available (e.g. explorer restart).
            while self._manager is None:
                await asyncio.sleep(max(1.0, self._poll_interval))
                try:
                    self._manager = await _maybe_await(manager_cls.request_async())
                except asyncio.CancelledError:
                    raise
                except Exception as exc2:
                    log.debug("GSMTC request still failing: %s", exc2)
        manager = self._manager
        self._register(manager, "add_current_session_changed", "current_session_changed")
        self._register(manager, "add_sessions_changed", "sessions_changed")
        while True:
            self._wake.clear()  # before refreshing, so an event mid-refresh re-wakes us
            try:
                await self._refresh(manager)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("windows media refresh failed (%s: %s)", type(exc).__name__, exc)
            try:
                await asyncio.wait_for(self._wake.wait(), self._poll_interval)
            except asyncio.TimeoutError:
                pass

    # -- commands ------------------------------------------------------------------------------

    def _result(self, action: str, seq: str, ok: bool, error: str) -> None:
        self._emit({"type": "cmd_result", "ok": bool(ok), "action": action,
                    "seq": seq, "error": error})

    def _schedule(self, coro) -> bool:
        loop = self._loop
        if loop is None:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
        if loop is not None and loop.is_running():
            try:
                loop.create_task(coro)
                return True
            except RuntimeError:
                pass
        try:
            coro.close()
        except Exception:
            pass
        return False

    def command(self, msg: Dict[str, Any]) -> None:
        if not isinstance(msg, dict):
            return
        cmd = str(msg.get("cmd") or "")
        seq = str(msg.get("seq") or "")
        player = str(msg.get("player") or "")
        if cmd == "sync":
            if not self._schedule(self._sync()):
                # No loop yet: re-emit what we last reported, if anything.
                if self._last_tick is not None:
                    self._emit(dict(self._last_tick))
            return
        if cmd not in ("play", "pause", "next", "previous", "seek"):
            if not self._schedule(self._answer(cmd, seq, False, "not supported by the player")):
                self._result(cmd, seq, False, "not supported by the player")
            return
        try:
            pos_ms = int(msg.get("posMs") or 0)
        except (TypeError, ValueError):
            pos_ms = 0
        if isinstance(msg.get("posMs"), bool):
            pos_ms = 0
        pos_ms = max(0, pos_ms)
        snap = self._current
        current_player = snap.player if snap is not None else ""
        if snap is None or (player and player != current_player):
            if not self._schedule(self._answer(cmd, seq, False, "the player is gone")):
                self._result(cmd, seq, False, "the player is gone")
            return
        if not self._schedule(self._do_command(cmd, seq, snap, pos_ms)):
            self._result(cmd, seq, False, "the player is gone")

    async def _answer(self, action: str, seq: str, ok: bool, error: str) -> None:
        self._result(action, seq, ok, error)

    async def _sync(self) -> None:
        try:
            await self._refresh(force=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.debug("sync refresh failed: %s", exc)

    async def _confirm_status(self, session: Any, want: str) -> bool:
        deadline = time.monotonic() + self._confirm_timeout
        while True:
            try:
                info = session.get_playback_info()
                if mapped_status(getattr(info, "playback_status", None)) == want:
                    return True
            except Exception as exc:
                log.debug("status check failed: %s", exc)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            await asyncio.sleep(min(self._confirm_interval, remaining))

    async def _do_command(self, cmd: str, seq: str, snap: _Snapshot, pos_ms: int) -> None:
        session = snap.session
        try:
            if cmd in ("play", "pause"):
                want = "Playing" if cmd == "play" else "Paused"
                method = "try_play_async" if cmd == "play" else "try_pause_async"
                result = await _maybe_await(getattr(session, method)())
                if result is False:
                    self._result(cmd, seq, False, "the player did not respond")
                    return
                ok = await self._confirm_status(session, want)
                self._result(cmd, seq, ok, "" if ok else "the player did not respond")
                if ok:
                    try:
                        await self._refresh()
                    except Exception as exc:
                        log.debug("refresh after %s failed: %s", cmd, exc)
                return
            if cmd == "seek":
                ticks = snap.start_time_ns // 100 + pos_ms * 10_000  # 100-ns ticks from start_time
                try:
                    result = await _maybe_await(
                        session.try_change_playback_position_async(int(ticks)))
                except TypeError:
                    # Runtimes that want a TimeSpan (timedelta) instead of Int64 ticks.
                    result = await _maybe_await(session.try_change_playback_position_async(
                        timedelta(microseconds=pos_ms * 1000) + timedelta(microseconds=snap.start_time_ns // 1000)))
            elif cmd == "next":
                result = await _maybe_await(session.try_skip_next_async())
            elif cmd == "previous":
                result = await _maybe_await(session.try_skip_previous_async())
            else:  # unreachable; command() validates
                self._result(cmd, seq, False, "not supported by the player")
                return
            ok = result is not False
            self._result(cmd, seq, ok, "" if ok else "the player did not respond")
            if ok:
                try:
                    await self._refresh()
                except Exception as exc:
                    log.debug("refresh after %s failed: %s", cmd, exc)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("%s command failed (%s: %s)", cmd, type(exc).__name__, exc)
            self._result(cmd, seq, False, "the player did not respond")


__all__ = [
    "WindowsMediaSource",
    "sanitize_player_name",
    "split_artists",
    "make_track_id",
    "parse_preferences",
    "preference_index",
    "raw_status_name",
    "mapped_status",
    "timedelta_to_ns",
    "datetime_from_winrt",
    "extrapolated_position_ns",
    "make_tick",
    "tick_due",
    "detect_image_ext",
    "default_cache_dir",
    "prune_covers",
]
