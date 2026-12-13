"""macOS media source: what is playing, via AppleScript (osascript).

Part B of docs/CROSS_PLATFORM.md. Polls once a second with a single osascript
call that, *without launching anything* (it only queries apps that are already
running), reports Spotify and Apple Music when they are running. First use
note: the first time the helper tries to control Spotify/Music, macOS shows an
Automation consent prompt ("lovelylyrics would like to control Spotify/Music").
If the user declines (or automation is off), Apple events fail with error
-1743; that is logged once per app with instructions and the app then reports
nothing, instead of spamming the log every second.

Wire format: one osascript per poll. Fields are joined with the ASCII unit
separator (0x1F, ``character id 31`` in AppleScript) and records with the record
separator (0x1E, ``character id 30``), so titles containing commas or newlines
parse safely. Per record: app, state, title, artist, album, duration, position,
artwork-url. Units: Spotify duration is milliseconds, Music duration is
seconds; positions are seconds (float) for both.

Messages emitted are exactly the C bridge's (see bridge/lyric-bridge.c):

  {"type": "tick", "id": "mac-<16 hex>", "player": "mac:spotify"|"mac:music",
   "info": {"status": "Playing"|"Paused"|"Stopped", "position": <ns>, "length": <ns>,
            "title": ..., "artist": ..., "artists": [...], "album": ...,
            "cover": "https://... or file:///...jpg or ''", "url": ""}}
  {"type": "tick", "id": ""}                                  when nothing plays
  {"type": "cmd_result", "ok": bool, "action": <cmd>, "seq": <seq>, "error": <str>}

Choice rule (per the Part B brief): the playing app wins; failing that, the app
that was last seen playing (e.g. now paused) is kept; failing that, nothing is
reported. AppleScript strings live in module constants; song data never goes
into a script (only the fixed bundle ids and a formatted number for seek).
"""
import asyncio
import hashlib
import logging
import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

log = logging.getLogger("lovelylyrics.media_macos")

US = "\x1f"  # unit separator between fields
RS = "\x1e"  # record separator between app records

SPOTIFY_BUNDLE = "com.spotify.client"
MUSIC_BUNDLE = "com.apple.Music"
_BUNDLE_BY_APP = {"spotify": SPOTIFY_BUNDLE, "music": MUSIC_BUNDLE}
_PLAYER_BY_APP = {"spotify": "mac:spotify", "music": "mac:music"}
_APP_BY_PLAYER = {v: k for k, v in _PLAYER_BY_APP.items()}
_DISPLAY_NAME = {"spotify": "Spotify", "music": "Apple Music"}
_COVERS_KEEP = 8

# One poll: for each already-running app, report state/title/artist/album/
# duration/position/artwork-url. `application id "..." is running` does not
# launch the app. Per-field try blocks so a missing track degrades to "".
# A per-app catch of error -1743 (not authorized) yields an "unauthorized"
# record so the Python side can explain once, per app.
QUERY_SCRIPT = """set _US to character id 31
set _RS to character id 30
set _out to ""
try
\tif application id "com.spotify.client" is running then
\t\tset _state to ""
\t\tset _title to ""
\t\tset _artist to ""
\t\tset _album to ""
\t\tset _dur to ""
\t\tset _pos to ""
\t\tset _art to ""
\t\ttell application id "com.spotify.client"
\t\t\ttry
\t\t\t\tset _state to player state as text
\t\t\tend try
\t\t\ttry
\t\t\t\tset _title to name of current track as text
\t\t\tend try
\t\t\ttry
\t\t\t\tset _artist to artist of current track as text
\t\t\tend try
\t\t\ttry
\t\t\t\tset _album to album of current track as text
\t\t\tend try
\t\t\ttry
\t\t\t\tset _dur to duration of current track as text
\t\t\tend try
\t\t\ttry
\t\t\t\tset _pos to player position as text
\t\t\tend try
\t\t\ttry
\t\t\t\tset _art to artwork url of current track as text
\t\t\tend try
\t\tend tell
\t\tset _rec to "spotify" & _US & _state & _US & _title & _US & _artist & _US & _album & _US & _dur & _US & _pos & _US & _art
\t\tif _out is not "" then set _out to _out & _RS
\t\tset _out to _out & _rec
\tend if
on error _msg number _num
\tif _num is -1743 then
\t\tif _out is not "" then set _out to _out & _RS
\t\tset _out to _out & "spotify" & _US & "unauthorized" & _US & _US & _US & _US & _US & _US
\tend if
end try
try
\tif application id "com.apple.Music" is running then
\t\tset _state to ""
\t\tset _title to ""
\t\tset _artist to ""
\t\tset _album to ""
\t\tset _dur to ""
\t\tset _pos to ""
\t\ttell application id "com.apple.Music"
\t\t\ttry
\t\t\t\tset _state to player state as text
\t\t\tend try
\t\t\ttry
\t\t\t\tset _title to name of current track as text
\t\t\tend try
\t\t\ttry
\t\t\t\tset _artist to artist of current track as text
\t\t\tend try
\t\t\ttry
\t\t\t\tset _album to album of current track as text
\t\t\tend try
\t\t\ttry
\t\t\t\tset _dur to duration of current track as text
\t\t\tend try
\t\t\ttry
\t\t\t\tset _pos to player position as text
\t\t\tend try
\t\tend tell
\t\tset _rec to "music" & _US & _state & _US & _title & _US & _artist & _US & _album & _US & _dur & _US & _pos & _US & ""
\t\tif _out is not "" then set _out to _out & _RS
\t\tset _out to _out & _rec
\tend if
on error _msg number _num
\tif _num is -1743 then
\t\tif _out is not "" then set _out to _out & _RS
\t\tset _out to _out & "music" & _US & "unauthorized" & _US & _US & _US & _US & _US & _US
\tend if
end try
return _out"""

# Apple Music artwork: write the raw artwork data of the current track to a
# file in our cache. The path is ours (never song data); it is escaped below.
ARTWORK_SCRIPT_TEMPLATE = """tell application id "com.apple.Music"
\ttry
\t\tset _art to raw data of artwork 1 of current track
\t\tset _f to open for access POSIX file "{path}" with permissions
\t\twrite _art to _f
\t\tclose access _f
\ton error
\t\ttry
\t\t\tclose access _f
\t\tend try
\tend try
end tell"""

_COMMAND_VERBS = {
    "play": "play",
    "pause": "pause",
    "next": "next track",
    "previous": "previous track",
}


def command_script(bundle: str, cmd: str) -> str:
    """Fixed script for play/pause/next/previous. `bundle` comes only from the
    fixed mapping above and `cmd` only from _COMMAND_VERBS -- no song data."""
    return f'tell application id "{bundle}" to {_COMMAND_VERBS[cmd]}'


def seek_script(bundle: str, seconds: float) -> str:
    """Seek script; only the fixed bundle id and a formatted number go in."""
    if not math.isfinite(seconds) or seconds < 0:
        seconds = 0.0
    return f'tell application id "{bundle}" to set player position to {seconds:.3f}'


def artwork_script(path: Any) -> str:
    escaped = str(path).replace("\\", "\\\\").replace('"', '\\"')
    return ARTWORK_SCRIPT_TEMPLATE.format(path=escaped)


# ---- pure helpers (unit-tested on Linux) ---------------------------------------------------

def split_artists(artist: Any) -> List[str]:
    """Split "A, B" / "A & B" into ["A", "B"]. Only ", " and " & " split (kept
    simple on purpose: "A feat. B" stays one artist)."""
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
    return "mac-" + hashlib.sha1(raw).hexdigest()[:16]


def parse_preferences(players: Any) -> List[str]:
    prefs = []
    for part in str(players or "").split(","):
        part = part.strip().lower()
        if part:
            prefs.append(part)
    return prefs


def preference_index(text: str, prefs: List[str]) -> int:
    haystack = (text or "").lower()
    for i, pref in enumerate(prefs):
        if pref and pref in haystack:
            return i
    return len(prefs)


def parse_float(text: Any) -> float:
    """Parse an AppleScript number-as-text. Tolerates a decimal comma and
    thousands separators (locales differ)."""
    s = str(text or "").strip().replace("\u00a0", "").replace(" ", "")
    if not s:
        return 0.0
    if "," in s and "." not in s:
        s = s.replace(",", ".")
    elif "," in s:
        s = s.replace(",", "")
    try:
        value = float(s)
    except ValueError:
        return 0.0
    return value if math.isfinite(value) else 0.0


def map_status(state: Any) -> str:
    s = str(state or "").strip().lower()
    if s == "unauthorized":
        return "Unauthorized"
    if s in ("playing", "fast forwarding", "rewinding"):
        return "Playing"
    if s == "paused":
        return "Paused"
    return "Stopped"


@dataclass
class MacRecord:
    app: str                 # "spotify" | "music"
    player: str              # "mac:spotify" | "mac:music"
    status: str              # Playing/Paused/Stopped/Unauthorized
    title: str
    artist: str
    artists: List[str]
    album: str
    length_ns: int
    position_ns: int
    cover_url: str = ""      # Spotify artwork url; "" for Music


def parse_records(text: Any) -> List[MacRecord]:
    """Parse one osascript poll result. Records with an unknown app, or extra
    unit separators inside a title, are handled defensively: the fixed fields
    are taken from both ends and any surplus joins back into the title."""
    out: List[MacRecord] = []
    body = str(text or "").strip("\r\n")
    if not body:
        return out
    for raw_record in body.split(RS):
        record = raw_record.strip("\r\n")
        if not record.strip():
            continue
        fields = record.split(US)
        if len(fields) < 2:
            continue
        app = fields[0].strip().lower()
        if app not in _BUNDLE_BY_APP:
            continue
        if len(fields) < 8:
            fields = fields + [""] * (8 - len(fields))
        state = fields[1]
        # fields[-1]=artwork, [-2]=position, [-3]=duration, [-4]=album;
        # everything between state and album belongs to title+artist. The
        # canonical layout has exactly one title and one artist field.
        tail_album, tail_dur, tail_pos, tail_art = fields[-4], fields[-3], fields[-2], fields[-1]
        middle = fields[2:-4]
        if len(middle) == 2:
            title, artist = middle
        elif len(middle) > 2:
            # Surplus separators: they came from the title (the first field
            # that may legitimately contain one). Rejoin all but the last.
            title = US.join(middle[:-1])
            artist = middle[-1]
        elif len(middle) == 1:
            title, artist = middle[0], ""
        else:
            title, artist = "", ""
        title = title.strip()
        artist = artist.strip()
        album = tail_album.strip()
        artwork = tail_art.strip()
        status = map_status(state)
        if app == "spotify":
            length_ns = int(round(parse_float(tail_dur) * 1_000_000))  # ms -> ns
        else:
            length_ns = int(round(parse_float(tail_dur) * 1_000_000_000))  # s -> ns
        position_ns = int(round(parse_float(tail_pos) * 1_000_000_000))  # s -> ns
        if position_ns < 0:
            position_ns = 0
        if length_ns > 0 and position_ns > length_ns:
            position_ns = length_ns
        if app == "spotify" and not artwork.startswith(("https://", "http://")):
            artwork = ""
        out.append(MacRecord(
            app=app, player=_PLAYER_BY_APP[app], status=status, title=title,
            artist=artist, artists=split_artists(artist), album=album,
            length_ns=max(0, length_ns), position_ns=position_ns,
            cover_url=artwork if app == "spotify" else ""))
    return out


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
    """The bridge's rule: a tick is due on any change of player/status/track/
    length/cover, and when the position differs from the extrapolated one by
    more than 1.5 s (a seek)."""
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
        import os
        env = os.environ.get("LYL_CACHE_DIR")
        if env:
            return Path(env)
        return Path.home() / "Library" / "Caches" / "lovelylyrics"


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


class MacMediaSource:
    """AppleScript media source. Interface per docs/CROSS_PLATFORM.md."""

    name = "macos"

    # The helper may also hand a source its emit function after construction (media.py).
    @property
    def emit(self):
        return self._emit

    @emit.setter
    def emit(self, fn):
        self._emit = fn

    def __init__(self, emit: Callable[[Dict[str, Any]], None], players: str = "",
                 *, cache_dir: Any = None, poll_interval: float = 1.0,
                 os_timeout: float = 3.0, confirm_timeout: float = 2.8,
                 confirm_interval: float = 0.15):
        self._emit = emit
        self._players = players or ""
        self._prefs = parse_preferences(players)
        self._cache_dir_arg = Path(cache_dir) if cache_dir else None
        self._poll_interval = poll_interval
        self._os_timeout = os_timeout
        self._confirm_timeout = confirm_timeout
        self._confirm_interval = confirm_interval
        self._loop: Optional[asyncio.AbstractEventLoop] = None

        self._last_tick: Optional[Dict[str, Any]] = None
        self._last_sent_mono = 0.0
        self._current: Optional[MacRecord] = None
        self._last_playing_player = ""
        self._unauthorized_logged: set = set()
        self._generic_auth_logged = False
        self._cover_for_id = ""
        self._cover_uri = ""

    # -- osascript ----------------------------------------------------------------------

    async def _run_osascript(self, script: str, timeout: Optional[float] = None) -> Tuple[int, str, str]:
        """Run one osascript; returns (returncode, stdout, stderr). Never raises
        for ordinary failures (missing binary, timeout): those come back as a
        nonzero returncode with the message in stderr."""
        limit = self._os_timeout if timeout is None else timeout
        try:
            proc = await asyncio.create_subprocess_exec(
                "osascript", "-e", script,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        except OSError as exc:
            return 127, "", f"{type(exc).__name__}: {exc}"
        try:
            out, err = await asyncio.wait_for(proc.communicate(), limit)
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except Exception:
                pass
            try:
                await proc.wait()
            except Exception:
                pass
            return 124, "", "osascript timed out"
        return proc.returncode or 0, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")

    def _covers_dir(self) -> Path:
        base = self._cache_dir_arg if self._cache_dir_arg is not None else default_cache_dir()
        return base / "covers"

    def _note_unauthorized(self, app: str) -> None:
        if app in self._unauthorized_logged:
            return
        self._unauthorized_logged.add(app)
        name = _DISPLAY_NAME.get(app, app)
        log.warning(
            "macOS did not allow lovelylyrics to control %s (error -1743, not "
            "authorized). The first attempt should have shown an Automation "
            "prompt; if it was dismissed, allow it in System Settings > "
            "Privacy & Security > Automation (lovelylyrics / your terminal > "
            "%s), then restart the helper. %s will report nothing until then.",
            name, name, name)

    def _note_generic_unauthorized(self) -> None:
        if self._generic_auth_logged:
            return
        self._generic_auth_logged = True
        log.warning(
            "macOS did not allow lovelylyrics to control Spotify/Apple Music "
            "(error -1743, not authorized). The first attempt should have "
            "shown an Automation prompt; if it was dismissed, allow it in "
            "System Settings > Privacy & Security > Automation, then restart "
            "the helper. No player will be reported until then.")

    async def _query(self) -> List[MacRecord]:
        rc, out, err = await self._run_osascript(QUERY_SCRIPT)
        lowered = err.lower()
        if rc != 0 and ("-1743" in err or "not authorized" in lowered):
            self._note_generic_unauthorized()
            return []
        if rc != 0:
            log.debug("osascript poll failed (rc=%s): %s", rc, err.strip()[:200])
            return []
        self._generic_auth_logged = False
        records: List[MacRecord] = []
        for rec in parse_records(out):
            if rec.status == "Unauthorized":
                self._note_unauthorized(rec.app)
                continue
            self._unauthorized_logged.discard(rec.app)
            records.append(rec)
        return records

    # -- choice + tick ---------------------------------------------------------------------

    def _choose(self, records: List[MacRecord]) -> Optional[MacRecord]:
        candidates = [r for r in records if r.title and r.status in ("Playing", "Paused")]
        playing = [r for r in candidates if r.status == "Playing"]
        if playing:
            def key(r: MacRecord):
                return (
                    preference_index(r.player + " " + r.app, self._prefs),
                    0 if r.player == self._last_playing_player else 1,
                )
            picked = min(playing, key=key)
            self._last_playing_player = picked.player
            return picked
        if self._last_playing_player:
            for r in candidates:
                if r.player == self._last_playing_player:
                    return r
        return None

    async def _music_cover(self, rec: MacRecord, track_id: str) -> str:
        if track_id == self._cover_for_id:
            return self._cover_uri
        uri = ""
        try:
            uri = await self._fetch_music_cover(track_id)
        except Exception as exc:
            log.debug("Apple Music artwork fetch failed: %s", exc)
            uri = ""
        self._cover_for_id = track_id
        self._cover_uri = uri
        return uri

    async def _fetch_music_cover(self, track_id: str) -> str:
        covers = self._covers_dir()
        covers.mkdir(parents=True, exist_ok=True)
        digest = track_id.split("-", 1)[1] if "-" in track_id else track_id
        for ext in (".jpg", ".png"):
            existing = covers / f"cover-{digest}{ext}"
            if existing.is_file() and existing.stat().st_size > 0:
                prune_covers(covers)
                return existing.resolve().as_uri()
        path = covers / f"cover-{digest}.jpg"
        rc, _out, err = await self._run_osascript(artwork_script(path))
        if rc != 0:
            if "-1743" in err or "not authorized" in err.lower():
                self._note_unauthorized("music")
            log.debug("Apple Music artwork script failed (rc=%s): %s", rc, err.strip()[:200])
            return ""
        if not (path.is_file() and path.stat().st_size > 0):
            return ""
        try:
            header = path.read_bytes()[:8]
        except OSError:
            return ""
        ext = detect_image_ext(header)
        final = path
        if ext == ".png":
            final = covers / f"cover-{digest}.png"
            path.replace(final)
        elif ext is None:
            try:
                path.unlink()
            except OSError:
                pass
            return ""
        prune_covers(covers)
        return final.resolve().as_uri()

    async def _tick_for(self, rec: Optional[MacRecord]) -> Dict[str, Any]:
        if rec is None:
            return {"type": "tick", "id": ""}
        track_id = make_track_id(rec.player, rec.title, rec.artist, rec.album)
        if rec.app == "spotify":
            cover = rec.cover_url
        else:
            cover = await self._music_cover(rec, track_id)
        return make_tick(rec.player, rec.status, rec.position_ns, rec.length_ns,
                         rec.title, rec.artist, rec.artists, rec.album, cover)

    async def _poll_once(self, force: bool = False) -> Optional[Dict[str, Any]]:
        records = await self._query()
        chosen = self._choose(records)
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

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        while True:
            try:
                await self._poll_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("macOS media poll failed (%s: %s)", type(exc).__name__, exc)
            await asyncio.sleep(self._poll_interval)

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
            if not self._schedule(self._poll_once(force=True)):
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
        rec = self._current
        current_player = rec.player if rec is not None else ""
        if rec is None or (player and player != current_player):
            if not self._schedule(self._answer(cmd, seq, False, "the player is gone")):
                self._result(cmd, seq, False, "the player is gone")
            return
        if not self._schedule(self._do_command(cmd, seq, rec, pos_ms)):
            self._result(cmd, seq, False, "the player is gone")

    async def _answer(self, action: str, seq: str, ok: bool, error: str) -> None:
        self._result(action, seq, ok, error)

    async def _confirm_status(self, player: str, want: str) -> bool:
        deadline = time.monotonic() + self._confirm_timeout
        while True:
            try:
                records = await self._query()
            except Exception as exc:
                log.debug("status check query failed: %s", exc)
                records = []
            for rec in records:
                if rec.player == player and rec.status == want:
                    return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            await asyncio.sleep(min(self._confirm_interval, remaining))

    async def _do_command(self, cmd: str, seq: str, rec: MacRecord, pos_ms: int) -> None:
        bundle = _BUNDLE_BY_APP[rec.app]
        try:
            if cmd in ("play", "pause"):
                rc, _out, err = await self._run_osascript(command_script(bundle, cmd))
                if rc != 0:
                    log.debug("%s script failed (rc=%s): %s", cmd, rc, err.strip()[:200])
                    self._result(cmd, seq, False, "the player did not respond")
                    return
                want = "Playing" if cmd == "play" else "Paused"
                ok = await self._confirm_status(rec.player, want)
                self._result(cmd, seq, ok, "" if ok else "the player did not respond")
                if ok:
                    try:
                        await self._poll_once()
                    except Exception as exc:
                        log.debug("refresh after %s failed: %s", cmd, exc)
                return
            if cmd == "seek":
                script = seek_script(bundle, pos_ms / 1000.0)
            else:
                script = command_script(bundle, cmd)
            rc, _out, err = await self._run_osascript(script)
            if rc != 0:
                log.debug("%s script failed (rc=%s): %s", cmd, rc, err.strip()[:200])
            ok = rc == 0
            self._result(cmd, seq, ok, "" if ok else "the player did not respond")
            if ok:
                try:
                    await self._poll_once()
                except Exception as exc:
                    log.debug("refresh after %s failed: %s", cmd, exc)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("%s command failed (%s: %s)", cmd, type(exc).__name__, exc)
            self._result(cmd, seq, False, "the player did not respond")


__all__ = [
    "MacMediaSource",
    "QUERY_SCRIPT",
    "ARTWORK_SCRIPT_TEMPLATE",
    "command_script",
    "seek_script",
    "artwork_script",
    "split_artists",
    "make_track_id",
    "parse_preferences",
    "preference_index",
    "parse_float",
    "map_status",
    "MacRecord",
    "parse_records",
    "make_tick",
    "tick_due",
    "detect_image_ext",
    "default_cache_dir",
    "prune_covers",
    "US",
    "RS",
]
