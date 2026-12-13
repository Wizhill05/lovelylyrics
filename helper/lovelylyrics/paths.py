"""Where lovelylyrics keeps its files, on Linux, macOS and Windows.

One place computes every path (see docs/CROSS_PLATFORM.md):

    ============  ============================  ====================================  ==========================
                  Linux                         macOS                                 Windows
    -----------  ----------------------------  ------------------------------------  --------------------------
    app           ~/.local/lib/lovelylyrics     ~/Library/Application Support/        %LOCALAPPDATA%\\lovelylyrics\\app
                                                lovelylyrics/app
    data          $XDG_DATA_HOME/lovelylyrics   (the Application Support folder)      %APPDATA%\\lovelylyrics
    cache         $XDG_CACHE_HOME/lovelylyrics  ~/Library/Caches/lovelylyrics         %LOCALAPPDATA%\\lovelylyrics\\cache
    config        $XDG_CONFIG_HOME/lovelylyrics the data folder                       the data folder
    log file      cache/helper.log              ~/Library/Logs/lovelylyrics/          cache\\helper.log
                                                helper.log
    lyly command   ~/.local/bin                  ~/.local/bin                          %LOCALAPPDATA%\\lovelylyrics\\bin
    ============  ============================  ====================================  ==========================

~/Library/Application Support/lovelylyrics is the macOS *data* folder; the app
folder lives inside it as its "app" subfolder.

Tests (and developers) can point each folder somewhere else with the
LYL_APP_DIR, LYL_DATA_DIR, LYL_CACHE_DIR and LYL_CONFIG_DIR environment
variables. An override names the lovelylyrics folder itself, e.g.
LYL_DATA_DIR=/tmp/test-data/lovelylyrics makes data_dir() return that path.

Everything is a pure function of sys.platform and the environment, read at
call time, so tests can monkeypatch sys.platform and the environment.
"""
import os
import sys
from pathlib import Path

_FALLBACK_VERSION = "0.1.0"


def _platform() -> str:
    p = sys.platform
    if p.startswith("win"):
        return "win32"
    if p == "darwin":
        return "darwin"
    return "linux"


def _override(name):
    v = os.environ.get(name)
    return Path(v) if v else None


def _home() -> Path:
    return Path.home()


def app_dir() -> Path:
    """The installed code: helper/, web/, VERSION, the interpreter, bin/lyricBridge."""
    over = _override("LYL_APP_DIR")
    if over is not None:
        return over
    plat = _platform()
    if plat == "win32":
        base = os.environ.get("LOCALAPPDATA")
        return Path(base) / "lovelylyrics" / "app" if base else _home() / "AppData" / "Local" / "lovelylyrics" / "app"
    if plat == "darwin":
        return _home() / "Library" / "Application Support" / "lovelylyrics" / "app"
    return _home() / ".local" / "lib" / "lovelylyrics"


def data_dir() -> Path:
    """Saved lyrics and per-song timing fixes."""
    over = _override("LYL_DATA_DIR")
    if over is not None:
        return over
    plat = _platform()
    if plat == "win32":
        base = os.environ.get("APPDATA")
        return Path(base) / "lovelylyrics" if base else _home() / "AppData" / "Roaming" / "lovelylyrics"
    if plat == "darwin":
        return _home() / "Library" / "Application Support" / "lovelylyrics"
    base = os.environ.get("XDG_DATA_HOME")
    return Path(base) / "lovelylyrics" if base else _home() / ".local" / "share" / "lovelylyrics"


def cache_dir() -> Path:
    over = _override("LYL_CACHE_DIR")
    if over is not None:
        return over
    plat = _platform()
    if plat == "win32":
        base = os.environ.get("LOCALAPPDATA")
        return Path(base) / "lovelylyrics" / "cache" if base else _home() / "AppData" / "Local" / "lovelylyrics" / "cache"
    if plat == "darwin":
        return _home() / "Library" / "Caches" / "lovelylyrics"
    base = os.environ.get("XDG_CACHE_HOME")
    return Path(base) / "lovelylyrics" if base else _home() / ".cache" / "lovelylyrics"


def config_dir() -> Path:
    """The folder holding config.json."""
    over = _override("LYL_CONFIG_DIR")
    if over is not None:
        return over
    if _platform() == "linux":
        base = os.environ.get("XDG_CONFIG_HOME")
        return Path(base) / "lovelylyrics" if base else _home() / ".config" / "lovelylyrics"
    return data_dir()


def log_file() -> Path:
    plat = _platform()
    if plat == "darwin":
        return _home() / "Library" / "Logs" / "lovelylyrics" / "helper.log"
    return cache_dir() / "helper.log"


def bin_dir() -> Path:
    """Where the `lyly` command is installed."""
    plat = _platform()
    if plat == "win32":
        base = os.environ.get("LOCALAPPDATA")
        return Path(base) / "lovelylyrics" / "bin" if base else _home() / "AppData" / "Local" / "lovelylyrics" / "bin"
    return _home() / ".local" / "bin"


def app_version(default=_FALLBACK_VERSION) -> str:
    """The version from <app>/VERSION when there is one, else `default`.

    Looks at LYL_APP_DIR first, then the app folder this package was loaded
    from (in a checkout that is the repository root; installed, it is the
    app folder), then the per-OS app_dir().
    """
    here = Path(__file__).resolve()
    candidates = []
    over = _override("LYL_APP_DIR")
    if over is not None:
        candidates.append(over)
    if len(here.parents) > 2:
        candidates.append(here.parents[2])
    candidates.append(app_dir())
    seen = set()
    for cand in candidates:
        try:
            key = str(cand)
        except Exception:
            continue
        if key in seen:
            continue
        seen.add(key)
        try:
            text = (cand / "VERSION").read_text(encoding="utf-8").strip()
        except (OSError, ValueError):
            continue
        if text:
            return text.splitlines()[0].strip()
    return default
