"""Android media source: what is playing, via the app's MediaBridge (Kotlin).

Part of docs/ANDROID.md. Runs inside the helper process on Android; the
``java`` module only exists under Chaquopy, so it is imported inside the call
that needs it and this module imports fine on a desktop (where the tests run).

Messages exchanged are exactly the C bridge's (see bridge/lyric-bridge.c):

  {"type": "tick", "id": "and-<16 hex>", "player": "android:<package name>",
   "info": {"status": "Playing"|"Paused"|"Stopped", "position": <ns>, "length": <ns>,
            "title": ..., "artist": ..., "artists": [...], "album": ...,
            "cover": "file:///...jpg or ''", "url": ""}}
  {"type": "tick", "id": ""}                                  when nothing plays
  {"type": "cmd_result", "ok": bool, "action": <cmd>, "seq": <seq>, "error": <str>}

Kotlin -> Python goes through :func:`push` (called from any thread, with a
JSON string); Python -> Kotlin goes through the ``MediaBridge.command``
``@JvmStatic`` method. ``push`` may arrive before the helper is up, in which
case it is dropped -- :meth:`AndroidMediaSource.run` asks Kotlin for a
``sync`` once it starts, and Kotlin answers by re-pushing the current state.
Ticks are de-duplicated with the bridge's own rule (:func:`tick_due` imported
from media_windows, which needs no Windows-only imports here), so the
once-a-second pushes while something plays do not spam the pages;
``cmd_result`` messages always pass through. Incoming tick fields are checked
lightly -- text stays text (never HTML), positions/lengths stay ints -- so a
malformed push can only ever degrade to an empty string or a zero.
"""
import asyncio
import json
import logging
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from .media import MediaSource
from .media_windows import tick_due

log = logging.getLogger("lovelylyrics.media_android")

_BRIDGE_CLASS = "io.github.wizhill05.lovelylyrics.MediaBridge"
_TICK_STATUSES = ("Playing", "Paused", "Stopped")

# The source currently running, if any. Kotlin pushes arrive on its own
# threads (through Chaquopy), so every access goes through _lock.
_lock = threading.Lock()
_current_source: Optional["AndroidMediaSource"] = None


def _java_command(msg: Dict[str, Any]) -> None:
    """Send one command to Kotlin: MediaBridge.command(json.dumps(msg)).

    A module attribute so tests can inject a fake; the real one imports
    ``java`` here, inside the call, because it only exists under Chaquopy.
    """
    from java import jclass
    jclass(_BRIDGE_CLASS).command(json.dumps(msg))


# ---- pure helpers (unit-tested off Android) -----------------------------------------------

def _text(value: Any) -> str:
    """A tick text field: the string itself, or "" for anything else. Song
    data is shown as text by the pages, never interpreted as markup."""
    return value if isinstance(value, str) else ""


def _ns(value: Any) -> int:
    """A tick position/length in ns: an int (bools excluded), clamped at 0."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, float):
        return max(0, int(value))
    return 0


def _validated_tick(msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """One incoming tick with its fields checked, or None to drop it.

    A non-string id is the only fatal shape (there is no track to name);
    every other field degrades to its empty value instead.
    """
    track_id = msg.get("id")
    if not isinstance(track_id, str):
        return None
    if not track_id:
        return {"type": "tick", "id": ""}
    info = msg.get("info")
    if not isinstance(info, dict):
        info = {}
    status = info.get("status")
    if status not in _TICK_STATUSES:
        status = "Stopped"
    artists = info.get("artists")
    artists = [a for a in artists if isinstance(a, str)] if isinstance(artists, list) else []
    return {
        "type": "tick",
        "id": track_id,
        "player": _text(msg.get("player")),
        "info": {
            "status": status,
            "position": _ns(info.get("position")),
            "length": _ns(info.get("length")),
            "title": _text(info.get("title")),
            "artist": _text(info.get("artist")),
            "artists": artists,
            "album": _text(info.get("album")),
            "cover": _text(info.get("cover")),
            "url": _text(info.get("url")),
        },
    }


def push(json_str: Any) -> None:
    """Kotlin -> Python entry point: one JSON message from MediaBridge.

    Parses ``json_str`` and hands the dict to the currently running source's
    emit path. Bad JSON, a non-object, or no running source simply drops the
    message; this never raises back into Kotlin, from whichever thread it
    was called on.
    """
    try:
        msg = json.loads(json_str)
    except Exception:
        return
    if not isinstance(msg, dict):
        return
    with _lock:
        source = _current_source
    if source is None:
        return
    try:
        source._handle(msg)
    except Exception as exc:  # a push must never take Kotlin's thread down
        log.debug("android push dropped (%s: %s)", type(exc).__name__, exc)


class AndroidMediaSource(MediaSource):
    """Media-session source fed by Kotlin's MediaBridge (see module docstring)."""

    name = "android"

    def __init__(self, emit: Callable[[Dict[str, Any]], None], players: str = ""):
        super().__init__(emit, players)
        self._lock = threading.Lock()
        self._last_tick: Optional[Dict[str, Any]] = None
        self._last_sent_mono = 0.0

    # -- incoming messages (any thread) ---------------------------------------------------

    def _handle(self, msg: Dict[str, Any]) -> None:
        """Validate and emit one pushed message. ``cmd_result`` always passes
        through; a tick goes out only when the bridge rule says one is due."""
        kind = msg.get("type")
        if kind == "cmd_result":
            self.emit(dict(msg))
            return
        if kind != "tick":
            return
        tick = _validated_tick(msg)
        if tick is None:
            return
        with self._lock:
            now = time.monotonic()
            if not tick_due(self._last_tick, self._last_sent_mono, tick, now):
                return
            self._last_tick = tick
            self._last_sent_mono = now
        self.emit(tick)

    # -- main loop --------------------------------------------------------------------------

    async def run(self) -> None:
        """Register as the push target, ask Kotlin to re-push the current
        state once, then wait forever (until cancelled)."""
        global _current_source
        with _lock:
            _current_source = self
        try:
            try:
                _java_command({"cmd": "sync"})
            except Exception as exc:
                # No bridge to talk to (desktop) or not ready yet: pushes
                # still arrive on their own, so just note it and wait.
                log.debug("android sync request failed (%s: %s)", type(exc).__name__, exc)
            await asyncio.Event().wait()
        finally:
            with _lock:
                if _current_source is self:
                    _current_source = None

    # -- commands -----------------------------------------------------------------------------

    def command(self, msg: Dict[str, Any]) -> None:
        """Forward one command to Kotlin as JSON. Kotlin runs it and answers
        with a cmd_result push (none for "sync"). If the bridge cannot be
        reached at all, answer here instead -- except for "sync", which by
        contract never gets a cmd_result."""
        if not isinstance(msg, dict):
            return
        cmd = str(msg.get("cmd") or "")
        seq = str(msg.get("seq") or "")
        try:
            _java_command(msg)
        except Exception as exc:
            if cmd == "sync":
                log.debug("android %s request failed (%s: %s)", cmd,
                          type(exc).__name__, exc)
                return
            self.emit({"type": "cmd_result", "ok": False, "action": cmd, "seq": seq,
                       "error": f"{type(exc).__name__}: {exc}"[:200]})


__all__ = [
    "AndroidMediaSource",
    "push",
    "_java_command",
    "_validated_tick",
    "tick_due",
]
