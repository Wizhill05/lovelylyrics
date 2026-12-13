"""Entry point for the Android app (LovelyApp.kt), see docs/ANDROID.md.

Runs the helper like `lovelylyrics.server.main` does, but:

* logs to logcat (stdout) *and* to <LYL_CACHE_DIR>/helper.log, so the app can show the last lines
  on its error screen when something goes wrong;
* records how far start-up got in a small state the app polls (`state()`), instead of the app
  having to guess from a silent port;
* turns every way the helper can stop (an exception, argparse's SystemExit, a non-zero return)
  into a readable message.
"""
import logging
import os
import sys
import threading
import traceback
from pathlib import Path

_lock = threading.Lock()
_state = {"phase": "idle", "detail": ""}
LOG_NAME = "helper.log"


def _set(phase, detail=""):
    with _lock:
        _state["phase"] = phase
        _state["detail"] = detail


def state():
    """(phase, detail): phase is idle, starting, running, failed or stopped."""
    with _lock:
        return [_state["phase"], _state["detail"]]


def log_path():
    return Path(os.environ.get("LYL_CACHE_DIR") or ".") / LOG_NAME


def log_tail(lines=60):
    try:
        text = log_path().read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(text.splitlines()[-lines:])


_logging_ready = False


def _setup_logging():
    """Once per process: "Try again" re-runs the helper without doubling every log line."""
    global _logging_ready
    if _logging_ready:
        return
    _logging_ready = True
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%H:%M:%S")
    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(fmt)
    root.addHandler(stream)
    try:
        path = log_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file() and path.stat().st_size > 512 * 1024:
            path.unlink()
        handler = logging.FileHandler(path, encoding="utf-8")
        handler.setFormatter(fmt)
        root.addHandler(handler)
    except OSError:
        pass


class _Running(logging.Handler):
    """Marks the helper as running when it logs that it listens."""

    def emit(self, record):
        if record.getMessage().startswith("lovelylyrics v") and " on http://" in record.getMessage():
            _set("running")


def run(web_dir):
    """Blocks while the helper runs. Never raises."""
    _set("starting")
    _setup_logging()
    log = logging.getLogger("lovelylyrics.android")
    root = logging.getLogger()
    if not any(isinstance(h, _Running) for h in root.handlers):
        root.addHandler(_Running())
    log.info("starting on Android API %s, Python %s",
             getattr(sys, "getandroidapilevel", lambda: "?")(), sys.version.split()[0])
    try:
        from . import server
        code = server.main(["--web-dir", str(web_dir)])
        if code:
            _set("failed", f"The helper stopped (exit code {code}).\n\n{log_tail()}")
        else:
            _set("stopped", "The helper stopped.")
    except SystemExit as exc:
        _set("failed", f"The helper refused to start (exit {exc.code}).\n\n{log_tail()}")
    except BaseException:
        tb = traceback.format_exc()
        log.error("helper crashed:\n%s", tb)
        _set("failed", tb)
