"""What is playing, from the operating system (the "media source").

Linux keeps using the C bridge as a child process. On Windows, macOS and
Android the source runs inside the helper process instead (Part B:
media_windows.py, media_macos.py, media_android.py). All three speak the
same messages: the helper hands the source an `emit` callback and routes
what it emits -- {"type": "tick", ...}
and {"type": "cmd_result", ...} -- to exactly the handlers the bridge
messages go to, and sends commands back through command().

emit may be called from the helper's event loop or from another thread;
the helper's emit is thread-safe.
"""
import importlib
import logging
import sys

log = logging.getLogger("lovelylyrics")


class MediaSource:
    """Base class for the in-process media sources (Windows, macOS, Android)."""

    name = "windows"  # shown by `lyly status`

    def __init__(self, emit, players: str = ""):
        self.emit = emit
        self.players = players or ""

    async def run(self) -> None:
        """Run until cancelled. Must not raise for ordinary player errors."""
        raise NotImplementedError

    def command(self, msg: dict) -> None:
        """msg = {"cmd": ..., "player": ..., "posMs": ..., "seq": ...}.
        Answer with emit({"type": "cmd_result", ...})."""
        raise NotImplementedError


class MissingMediaSource(MediaSource):
    """Stand-in used when the OS source cannot be imported or built.

    The helper shows status "missing" and never calls command() on it
    (send_bridge refuses while a source like this is in place).
    """

    missing = True

    def __init__(self, name, emit=None, players=""):
        super().__init__(emit or (lambda msg: None), players)
        self.name = name

    async def run(self) -> None:
        raise NotImplementedError("media source is missing")

    def command(self, msg: dict) -> None:
        raise NotImplementedError("media source is missing")


# sys.platform -> (module, class name, display name)
_SOURCES = {
    "win32": ("media_windows", "WindowsMediaSource", "windows"),
    "darwin": ("media_macos", "MacMediaSource", "macos"),
    "android": ("media_android", "AndroidMediaSource", "android"),
}


def _platform_key(platform=None):
    if platform is None:
        # Under Chaquopy (and Python 3.13+'s android build) the interpreter
        # announces itself with sys.getandroidapilevel / sys.platform ==
        # "android"; an explicit platform argument always wins over this.
        if hasattr(sys, "getandroidapilevel") or sys.platform == "android":
            return "android"
        p = sys.platform
    else:
        p = platform
    if p == "android":
        return "android"
    if p.startswith("win"):
        return "win32"
    return p


def media_source_name(platform=None) -> str:
    """Which media source this OS uses, for `lyly status`."""
    key = _platform_key(platform)
    if key in _SOURCES:
        return _SOURCES[key][2]
    return "linux bridge"


def pick_source(settings, emit=None):
    """The in-process source for this OS, or None on Linux (the C bridge).

    On Windows/macOS the OS module is imported lazily, here, so a missing
    file or a missing package (winrt on Windows) becomes a clear log line
    and a MissingMediaSource (status "missing") instead of a crash.
    `settings` is the helper Settings (its .players is used); a plain
    string is taken as the players preference.
    """
    players = settings if isinstance(settings, str) else (getattr(settings, "players", "") or "")
    if emit is None:
        emit = getattr(settings, "emit", None) or (lambda msg: None)
    key = _platform_key()
    if key not in _SOURCES:
        return None
    module_name, class_name, display = _SOURCES[key]
    full_name = f"{__package__}.{module_name}"
    try:
        module = importlib.import_module(full_name)
        cls = getattr(module, class_name)
        return cls(emit, players)
    except Exception as exc:
        log.error(
            "the %s media source (%s) could not be loaded: %s: %s. "
            "Reinstall lovelylyrics (lyly update) or see `lyly logs`.",
            display, full_name, type(exc).__name__, exc)
        return MissingMediaSource(display, emit, players)
