"""The `lyly` command: open, status, start/stop/restart, logs, update, uninstall.

Usage: python -m lovelylyrics.cli [command]   (the installed `lyly` wrapper runs exactly this)

Friendly and short on purpose: these commands are for people who just want
their lyrics, not for debugging sessions. Errors say what to try next and
never print a traceback.
"""
import argparse
import http.client
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from types import SimpleNamespace

from . import paths
from .media import media_source_name

DEFAULT_PORT = 47523
LINUX_SERVICE = "lovelylyrics.service"
MACOS_LABEL = "io.github.wizhill05.lovelylyrics"
WINDOWS_TASK = "lovelylyrics"
RAW_URL = "https://raw.githubusercontent.com/Wizhill05/lovelylyrics"
INSTALL_SH_URL = RAW_URL + "/main/install.sh"
INSTALL_PS1_URL = RAW_URL + "/main/install.ps1"
# Branch names as GitHub allows them, nothing that could leave a URL or a shell word.
BRANCH_RE = re.compile(r"^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$")


def _platform():
    p = sys.platform
    if p.startswith("win"):
        return "win32"
    if p == "darwin":
        return "darwin"
    return "linux"


def _run_cmd(args, timeout=30):
    """Run a command quietly; failures come back as a result, never as exceptions."""
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return SimpleNamespace(returncode=127, stdout="", stderr=str(exc))


# ---- Is the helper answering? ---------------------------------------------------------------

def configured_port():
    """The port from config.json when there is one and it is sane, else 47523."""
    try:
        cfg = json.loads((paths.config_dir() / "config.json").read_text(encoding="utf-8"))
        port = int(cfg.get("port", DEFAULT_PORT))
        if 1 <= port <= 65535:
            return port
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return DEFAULT_PORT


def helper_url(port=None):
    return f"http://127.0.0.1:{DEFAULT_PORT if port is None else port}/"


def probe_helper(port=None, timeout=2.0):
    """Version string when the helper answers GET / with X-Lovelylyrics, else None."""
    use_port = DEFAULT_PORT if port is None else port
    conn = http.client.HTTPConnection("127.0.0.1", use_port, timeout=timeout)
    try:
        conn.request("GET", "/", headers={"Host": f"127.0.0.1:{use_port}"})
        resp = conn.getresponse()
        resp.read()
        if resp.status != 200:
            return None
        return resp.getheader("X-Lovelylyrics") or None
    except (OSError, http.client.HTTPException):
        return None
    finally:
        conn.close()


def wait_for_helper(port=None, timeout=10.0, interval=0.25):
    deadline = time.monotonic() + timeout
    while True:
        version = probe_helper(port)
        if version is not None:
            return version
        if time.monotonic() >= deadline:
            return None
        time.sleep(interval)


def _open_browser(url):
    if _platform() == "linux":
        xdg_open = shutil.which("xdg-open")
        if xdg_open:
            try:
                subprocess.Popen([xdg_open, url], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
                return True
            except OSError:
                pass  # fall through to webbrowser
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


# ---- Starting/stopping without a service manager (fallbacks) --------------------------------

def _app_python():
    app = paths.app_dir()
    if _platform() == "win32":
        for cand in (app / "venv" / "Scripts" / "pythonw.exe", app / "venv" / "Scripts" / "python.exe"):
            if cand.is_file():
                return str(cand)
        return sys.executable
    cand = app / "python"
    try:
        if cand.is_symlink() or (cand.is_file() and os.access(str(cand), os.X_OK)):
            return str(cand)
        if cand.is_file():  # a one-line file naming the interpreter
            name = cand.read_text(encoding="utf-8").strip().splitlines()
            if name and name[0].strip():
                return name[0].strip()
    except OSError:
        pass
    return sys.executable


def _pidfile():
    return paths.cache_dir() / "helper.pid"


def _start_detached():
    """Fallback when there is no usable service manager: run the helper in the
    background, detached, logging to the log file."""
    try:
        paths.cache_dir().mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    env = dict(os.environ)
    helper_dir = str(Path(__file__).resolve().parent.parent)
    old = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = helper_dir + (os.pathsep + old if old else "")
    try:
        log = open(str(paths.log_file()), "ab")
    except OSError:
        log = subprocess.DEVNULL
    cmd = [_app_python(), "-m", "lovelylyrics"]
    kw = {"start_new_session": True}
    if _platform() == "win32":
        # The installer's launcher sets up the log itself; without it, plain -m lovelylyrics.
        wrapper = paths.app_dir() / "run-helper.pyw"
        if wrapper.is_file():
            cmd = [_app_python(), str(wrapper)]
            if log is not subprocess.DEVNULL:
                log.close()
                log = subprocess.DEVNULL
        # start_new_session means nothing on Windows: detach from this console instead, so
        # the helper keeps running when the terminal window is closed.
        kw = {"creationflags": getattr(subprocess, "DETACHED_PROCESS", 0x8)
              | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
              | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000),
              "close_fds": True}
    try:
        proc = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, **kw)
    except OSError:
        return False
    finally:
        if log is not subprocess.DEVNULL:
            try:
                log.close()
            except Exception:
                pass
    try:
        _pidfile().write_text(f"{proc.pid}\n", encoding="utf-8")
    except OSError:
        pass
    return True


def _pid_on_port(port):
    """Best-effort PID listening on a loopback port (fallback stop only)."""
    plat = _platform()
    try:
        if plat == "linux" and shutil.which("ss"):
            r = _run_cmd(["ss", "-ltnp", f"sport = :{port}"], timeout=10)
            m = re.search(r"pid=(\d+)", r.stdout or "")
            return int(m.group(1)) if m else None
        if plat == "darwin" and shutil.which("lsof"):
            r = _run_cmd(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"], timeout=10)
            for line in (r.stdout or "").split():
                if line.strip().isdigit():
                    return int(line.strip())
        if plat == "win32" and shutil.which("netstat"):
            r = _run_cmd(["netstat", "-ano", "-p", "TCP"], timeout=10)
            for line in (r.stdout or "").splitlines():
                cols = line.split()
                if len(cols) >= 5 and cols[3].upper() == "LISTENING" \
                        and cols[1].rsplit(":", 1)[-1] == str(port):
                    return int(cols[4])
    except (OSError, ValueError):
        return None
    return None


def _stop_pid(pid):
    if not pid:
        return False
    if _platform() == "win32":
        r = _run_cmd(["taskkill", "/PID", str(pid), "/T", "/F"], timeout=15)
        return r.returncode == 0
    try:
        os.kill(pid, signal.SIGTERM)
        return True
    except (OSError, ProcessLookupError):
        return False


def _stop_detached():
    pidfile = _pidfile()
    pid = None
    try:
        pid = int(pidfile.read_text(encoding="utf-8").strip().splitlines()[0])
    except (OSError, ValueError, IndexError):
        pid = None
    if pid is None:
        pid = _pid_on_port(configured_port())
    if pid is None:
        return False
    ok = _stop_pid(pid)
    if ok:
        try:
            pidfile.unlink()
        except OSError:
            pass
    return ok


def _restart_detached():
    _stop_detached()
    return _start_detached()


# ---- Service files ---------------------------------------------------------------------------

def _xdg_config_home():
    base = os.environ.get("XDG_CONFIG_HOME")
    return Path(base) if base else Path.home() / ".config"


def _systemd_unit():
    return _xdg_config_home() / "systemd" / "user" / LINUX_SERVICE


def _autostart_file():
    return _xdg_config_home() / "autostart" / "lovelylyrics.desktop"


def _launchagent_plist():
    return Path.home() / "Library" / "LaunchAgents" / f"{MACOS_LABEL}.plist"


def _windows_startup_shortcut():
    base = os.environ.get("APPDATA")
    root = Path(base) if base else Path.home() / "AppData" / "Roaming"
    return root / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "lovelylyrics.lnk"


# ---- Linux: systemd --user, autostart + detached fallback ------------------------------------

def _linux_service_start():
    if _systemd_unit().is_file() and shutil.which("systemctl"):
        r = _run_cmd(["systemctl", "--user", "start", LINUX_SERVICE])
        if r.returncode == 0:
            return True
    return _start_detached()


def _linux_service_stop():
    if _systemd_unit().is_file() and shutil.which("systemctl"):
        r = _run_cmd(["systemctl", "--user", "stop", LINUX_SERVICE])
        if r.returncode == 0:
            return True
    return _stop_detached()


def _linux_service_restart():
    if _systemd_unit().is_file() and shutil.which("systemctl"):
        r = _run_cmd(["systemctl", "--user", "restart", LINUX_SERVICE])
        if r.returncode == 0:
            return True
    return _restart_detached()


def _linux_service_status():
    unit = _systemd_unit()
    if not unit.is_file() and not _autostart_file().is_file():
        return "not installed"
    if unit.is_file() and shutil.which("systemctl"):
        r = _run_cmd(["systemctl", "--user", "is-active", LINUX_SERVICE], timeout=15)
        if r.returncode == 0:
            return "running"
        if (r.stdout or "").strip() in ("inactive", "deactivating", "failed"):
            return "stopped"
    if _pid_on_port(configured_port()) is not None:
        return "running"
    return "stopped"


# ---- macOS: LaunchAgent -----------------------------------------------------------------------

def _macos_domain():
    try:
        uid = os.getuid()
    except AttributeError:
        uid = 0
    return f"gui/{uid}"


def _macos_service_start():
    plist = _launchagent_plist()
    if plist.is_file() and shutil.which("launchctl"):
        r = _run_cmd(["launchctl", "bootstrap", _macos_domain(), str(plist)])
        if r.returncode == 0:
            return True
        r = _run_cmd(["launchctl", "kickstart", "-k", f"{_macos_domain()}/{MACOS_LABEL}"])
        if r.returncode == 0:
            return True
    return _start_detached()


def _macos_service_stop():
    if _launchagent_plist().is_file() and shutil.which("launchctl"):
        r = _run_cmd(["launchctl", "bootout", f"{_macos_domain()}/{MACOS_LABEL}"])
        if r.returncode == 0:
            return True
    return _stop_detached()


def _macos_service_restart():
    if _launchagent_plist().is_file() and shutil.which("launchctl"):
        r = _run_cmd(["launchctl", "kickstart", "-k", f"{_macos_domain()}/{MACOS_LABEL}"])
        if r.returncode == 0:
            return True
        _run_cmd(["launchctl", "bootout", f"{_macos_domain()}/{MACOS_LABEL}"])
        r = _run_cmd(["launchctl", "bootstrap", _macos_domain(), str(_launchagent_plist())])
        if r.returncode == 0:
            return True
    return _restart_detached()


def _macos_service_status():
    if not _launchagent_plist().is_file():
        return "not installed"
    if shutil.which("launchctl"):
        r = _run_cmd(["launchctl", "print", f"{_macos_domain()}/{MACOS_LABEL}"], timeout=15)
        if r.returncode == 0:
            return "running" if "state = running" in (r.stdout or "") else "stopped"
    return "stopped"


# ---- Windows: Scheduled Task, Startup-folder fallback -----------------------------------------

def _windows_service_start():
    if shutil.which("schtasks"):
        q = _run_cmd(["schtasks", "/Query", "/TN", WINDOWS_TASK], timeout=15)
        if q.returncode == 0:
            r = _run_cmd(["schtasks", "/Run", "/TN", WINDOWS_TASK])
            if r.returncode == 0:
                return True
    return _start_detached()


def _wait_until_quiet(timeout=3.0, interval=0.2):
    """True once nothing answers as the helper on our port."""
    deadline = time.monotonic() + timeout
    while probe_helper() is not None:
        if time.monotonic() >= deadline:
            return False
        time.sleep(interval)
    return True


def _windows_end_task():
    """End the scheduled task, then make sure the helper really exited.

    The task runs the venv's pythonw.exe, which is a small launcher that starts the real
    interpreter as a child; schtasks /End stops only the launcher. So if a helper still
    answers on our port afterwards, stop the process listening there."""
    r = _run_cmd(["schtasks", "/End", "/TN", WINDOWS_TASK])
    if _wait_until_quiet():
        return True  # nothing answers any more, whatever /End returned
    pid = _pid_on_port(configured_port())
    if pid is not None and probe_helper() is not None:
        _stop_pid(pid)
    return _wait_until_quiet(timeout=5.0)


def _windows_service_stop():
    if shutil.which("schtasks"):
        q = _run_cmd(["schtasks", "/Query", "/TN", WINDOWS_TASK], timeout=15)
        if q.returncode == 0:
            if _windows_end_task():
                return True
    return _stop_detached()


def _windows_service_restart():
    if shutil.which("schtasks"):
        q = _run_cmd(["schtasks", "/Query", "/TN", WINDOWS_TASK], timeout=15)
        if q.returncode == 0:
            _windows_end_task()
            r = _run_cmd(["schtasks", "/Run", "/TN", WINDOWS_TASK])
            if r.returncode == 0:
                return True
    return _restart_detached()


def _windows_service_status():
    if shutil.which("schtasks"):
        r = _run_cmd(["schtasks", "/Query", "/TN", WINDOWS_TASK, "/FO", "LIST"], timeout=15)
        if r.returncode == 0:
            for line in (r.stdout or "").splitlines():
                if line.lower().startswith("status:"):
                    return "running" if "running" in line.lower() else "stopped"
            return "stopped"
    if _windows_startup_shortcut().is_file() or _pid_on_port(configured_port()) is not None:
        return "stopped" if _pid_on_port(configured_port()) is None else "running"
    return "not installed"


# ---- Service dispatch --------------------------------------------------------------------------

def service_start():
    return {"win32": _windows_service_start, "darwin": _macos_service_start}.get(
        _platform(), _linux_service_start)()


def service_stop():
    return {"win32": _windows_service_stop, "darwin": _macos_service_stop}.get(
        _platform(), _linux_service_stop)()


def service_restart():
    return {"win32": _windows_service_restart, "darwin": _macos_service_restart}.get(
        _platform(), _linux_service_restart)()


def service_status():
    try:
        return {"win32": _windows_service_status, "darwin": _macos_service_status}.get(
            _platform(), _linux_service_status)()
    except Exception:
        return "unknown"


# ---- Commands -----------------------------------------------------------------------------------

def cmd_open():
    port = configured_port()
    url = helper_url(port)
    if probe_helper(port) is None:
        print("lovelylyrics is not running. Starting it…")
        if not service_start():
            print("Could not start lovelylyrics. Try: lyly logs  (then: lyly help)")
            return 1
        if wait_for_helper(port, timeout=10.0) is None:
            print("lovelylyrics did not start. Try: lyly logs  (then: lyly help)")
            return 1
    print(url)
    if not _open_browser(url):
        print("Could not open a browser. Open this address yourself:")
        print(url)
    return 0


def cmd_status():
    port = configured_port()
    version = probe_helper(port)
    running = version is not None
    print("lovelylyrics is running." if running else "lovelylyrics is not running.")
    print(f"Version: {version or paths.app_version()}")
    print(f"Address: {helper_url(port)}")
    print(f"Port: {port}")
    print(f"Music source: {media_source_name()}")
    print(f"Service: {service_status()}")
    return 0 if running else 3


def _report_started(word):
    """After the service manager accepted the start, wait until the helper answers."""
    if wait_for_helper() is not None:
        print(f"lovelylyrics {word}.")
        return 0
    print(f"lovelylyrics was {word} but is not answering yet. Try: lyly status  (or: lyly logs)")
    return 1


def cmd_start():
    if service_start():
        return _report_started("started")
    print("Could not start lovelylyrics. Try: lyly logs  (then: lyly help)")
    return 1


def cmd_stop():
    if service_stop():
        print("lovelylyrics stopped.")
        return 0
    print("lovelylyrics is not running, or could not be stopped. Try: lyly status")
    return 1


def cmd_restart():
    if service_restart():
        return _report_started("restarted")
    print("Could not restart lovelylyrics. Try: lyly logs  (then: lyly help)")
    return 1


def _print_log_file(follow=False):
    path = paths.log_file()
    if not path.is_file():
        print(f"No log file yet ({path}).")
        print("If lovelylyrics has never run, start it with: lyly start")
        return 1
    try:
        with open(str(path), encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
            for line in lines[-100:]:
                print(line)
            if not follow:
                return 0
            pos = f.tell()
            while True:
                line = f.readline()
                if line:
                    print(line, end="")
                    pos = f.tell()
                else:
                    time.sleep(0.5)
                    f.seek(pos)
    except KeyboardInterrupt:
        return 0
    except OSError as exc:
        print(f"Could not read the log file ({path}): {exc}")
        return 1


def cmd_logs(follow=False):
    if _platform() == "linux" and _systemd_unit().is_file() and shutil.which("journalctl"):
        args = ["journalctl", "--user", "-u", "lovelylyrics", "-n", "100"]
        if follow:
            args.append("-f")
            try:
                return subprocess.run(args).returncode
            except (OSError, KeyboardInterrupt):
                return 0 if sys.exc_info()[0] is KeyboardInterrupt else 1
        r = _run_cmd(args)
        if r.returncode == 0 and (r.stdout or "").strip():
            print(r.stdout, end="" if r.stdout.endswith("\n") else "\n")
            return 0
        # No journal entries (yet): fall back to the log file if there is one.
    return _print_log_file(follow=follow)


def valid_branch(name):
    return bool(BRANCH_RE.match(name or "")) and not name.startswith("-") and ".." not in name


def _run_update_installer(branch=None):
    # LYL_REINSTALL=1: the online installer must never stop to ask
    # "open or reinstall?" - an update always means reinstall.
    # A branch is installed by that branch's own installer, which knows how to.
    env = dict(os.environ)
    env["LYL_REINSTALL"] = "1"
    env.pop("LYL_BRANCH", None)
    if branch:
        env["LYL_BRANCH"] = branch
    if _platform() == "win32":
        url = f"{RAW_URL}/{branch}/install.ps1" if branch else INSTALL_PS1_URL
        exe = shutil.which("powershell") or "powershell"
        try:
            return subprocess.run([exe, "-NoProfile", "-ExecutionPolicy", "Bypass",
                                   "-Command", f"irm {url} | iex"],
                                  env=env).returncode
        except OSError:
            return 1
    url = f"{RAW_URL}/{branch}/install.sh" if branch else INSTALL_SH_URL
    args = f" -s -- --branch {branch}" if branch else ""
    # Downloaded first: `curl | bash` alone would count a failed download (or no such
    # branch) as done, because bash is happy with no script at all.
    try:
        return subprocess.run(f'script="$(curl -fsSL {url})" && printf "%s\\n" "$script" | bash{args}',
                              shell=True, env=env).returncode
    except OSError:
        return 1


def cmd_update(branch=None):
    if branch is not None and not valid_branch(branch):
        print(f"\"{branch}\" is not a branch name. Try for example: lyly update --branch darker-tunnel")
        return 2
    if branch:
        print(f"Installing the {branch} branch of lovelylyrics…", flush=True)
    else:
        print("Updating lovelylyrics…", flush=True)
    rc = _run_update_installer(branch)
    if rc:
        if branch:
            print(f"The {branch} branch did not install. Check the name (capitals count) and your connection,"
                  f" then try again: lyly update --branch {branch}")
        else:
            print("The update did not finish. Check your connection and try again: lyly update")
        return 1
    if branch and not paths.app_version().startswith(f"{branch} branch"):
        # No such branch (its installer could not be downloaded), or one whose installer
        # does not know branches yet: either way the branch is not what is installed.
        print(f"The {branch} branch did not install (lovelylyrics {paths.app_version()} is what is installed)."
              " Check the name (capitals count); to go back to the newest release: lyly update")
        return 1
    return 0


def _remove(path):
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(str(path))
        elif path.exists() or path.is_symlink():
            path.unlink()
        return True
    except OSError:
        return False


def _remove_tree(path):
    """Remove a folder tree, refusing anything that looks like a home/root path."""
    try:
        resolved = path.resolve()
    except OSError:
        return False
    if resolved in (Path("/"), Path.home()) or len(resolved.parts) < 3:
        print(f"Refusing to remove a suspicious path: {resolved}")
        return False
    return _remove(path)


def windows_uninstall_marker():
    return paths.app_dir().parent / "uninstall-pending"


def _windows_remove_after_exit(app):
    """Windows will not delete the Python running this command (it lives in the app folder),
    nor lyly.cmd while cmd.exe reads it. Remove what we can now and leave a marker: lyly.cmd
    sees it after Python exits and deletes the app folder and itself."""
    try:
        resolved = app.resolve()
    except OSError:
        return False
    if resolved == Path.home() or len(resolved.parts) < 3:
        print(f"Refusing to remove a suspicious path: {resolved}")
        return False
    shutil.rmtree(resolved, ignore_errors=True)
    if not resolved.exists():
        return True
    try:
        windows_uninstall_marker().write_text("lyly uninstall\n", encoding="utf-8")
    except OSError:
        return False
    return True


def _remove_service():
    plat = _platform()
    if plat == "linux":
        unit = _systemd_unit()
        had_unit = unit.is_file()
        _remove(unit)
        _remove(_autostart_file())
        if had_unit and shutil.which("systemctl"):
            _run_cmd(["systemctl", "--user", "disable", LINUX_SERVICE])
            _run_cmd(["systemctl", "--user", "daemon-reload"])
    elif plat == "darwin":
        _remove(_launchagent_plist())
    else:
        _remove(_windows_startup_shortcut())
        if shutil.which("schtasks"):
            _run_cmd(["schtasks", "/Delete", "/TN", WINDOWS_TASK, "/F"])


def _user_data_folders():
    """The folders holding saved lyrics, timings and settings (data and config may be one)."""
    seen, out = set(), []
    for folder in (paths.data_dir(), paths.config_dir()):
        key = str(folder)
        if key not in seen and folder.exists():
            seen.add(key)
            out.append(folder)
    return out


def _folder_bytes(folder):
    total = 0
    for root, _dirs, files in os.walk(folder):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def _ask(question):
    try:
        return input(question).strip().lower() in ("y", "yes")
    except EOFError:
        return False


def cmd_uninstall(yes=False, purge=False):
    if not yes and not _ask("Remove lovelylyrics? [y/N] "):
        print("Nothing removed.")
        return 0
    data_folders = _user_data_folders()
    if data_folders and not purge and not yes:
        # Ask now: once lovelylyrics is gone there is no lyly left to run --purge with.
        size_mb = sum(_folder_bytes(f) for f in data_folders) / (1024 * 1024)
        where = ", ".join(str(f) for f in data_folders)
        purge = _ask(f"Also delete your saved lyrics and timings ({size_mb:.1f} MB in {where})? [y/N] ")
    try:
        service_stop()
    except Exception:
        pass
    _remove_service()
    ok = True
    bindir = paths.bin_dir()
    if _platform() == "win32":
        # This very command runs from the app folder's Python (and lyly.cmd), which Windows
        # will not delete while in use: remove them once this process has exited.
        ok = _windows_remove_after_exit(paths.app_dir()) and ok
    else:
        for name in ("lyly", "LYLY"):
            ok = _remove(bindir / name) and ok
        ok = _remove_tree(paths.app_dir()) and ok
    ok = _remove_tree(paths.cache_dir()) and ok
    if _platform() == "darwin":
        ok = _remove_tree(Path.home() / "Library" / "Logs" / "lovelylyrics") and ok
    if purge:
        for folder in data_folders:
            ok = _remove_tree(folder) and ok
    if not ok:
        print("Some files could not be removed (they may be in use).")
        print("Close lovelylyrics and try again: lyly uninstall --yes")
        return 1
    print("lovelylyrics removed.")
    if purge and data_folders:
        print("Your saved lyrics, timings and settings were removed too.")
    elif data_folders:
        print("Your saved lyrics and timings are kept in " + ", ".join(str(f) for f in data_folders))
        print("(a reinstall picks them up again; delete that folder if you do not want them)")
    return 0


def cmd_version():
    print(paths.app_version())
    return 0


# ---- Argument parsing ---------------------------------------------------------------------------

def build_parser():
    ap = argparse.ArgumentParser(
        prog="lyly",
        description="lovelylyrics: live lyrics in your browser for what is playing.",
        epilog="With no command, lyly opens lovelylyrics in your browser.")
    ap.add_argument("--version", "-V", action="store_true", help="print the version")
    sub = ap.add_subparsers(dest="command", metavar="command")
    sub.add_parser("open", help="open lovelylyrics in your browser (the default)")
    sub.add_parser("status", help="is lovelylyrics running? what version, port and music source?")
    sub.add_parser("start", help="start the lovelylyrics background service")
    sub.add_parser("stop", help="stop the lovelylyrics background service")
    sub.add_parser("restart", help="restart the lovelylyrics background service")
    logs = sub.add_parser("logs", help="show the last log lines (the helper's own words)")
    logs.add_argument("-f", "--follow", action="store_true", help="keep showing new lines")
    up = sub.add_parser("update", help="update lovelylyrics to the latest version")
    up.add_argument("--branch", metavar="NAME",
                    help="install a branch of the repository instead, to try a change before it is"
                         " released (lyly update without it goes back to the newest release)")
    un = sub.add_parser("uninstall", help="remove lovelylyrics (keeps your saved lyrics and timings)")
    un.add_argument("--yes", "-y", action="store_true", help="do not ask first")
    un.add_argument("--purge", action="store_true",
                    help="also remove saved lyrics, timings and settings")
    sub.add_parser("version", help="print the lovelylyrics version")
    sub.add_parser("help", help="show this help")
    return ap


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    if argv and argv[0] == "help":
        parser.print_help()
        return 0
    a = parser.parse_args(argv)
    if a.version:
        return cmd_version()
    cmd = a.command or "open"
    try:
        if cmd == "help":
            parser.print_help()
            return 0
        if cmd == "open":
            return cmd_open()
        if cmd == "status":
            return cmd_status()
        if cmd == "start":
            return cmd_start()
        if cmd == "stop":
            return cmd_stop()
        if cmd == "restart":
            return cmd_restart()
        if cmd == "logs":
            return cmd_logs(follow=a.follow)
        if cmd == "update":
            return cmd_update(branch=a.branch)
        if cmd == "uninstall":
            return cmd_uninstall(yes=a.yes, purge=a.purge)
        if cmd == "version":
            return cmd_version()
    except KeyboardInterrupt:
        print("\nCancelled.")
        return 130
    except BrokenPipeError:
        return 0
    except Exception as exc:  # friendly, never a traceback
        print(f"Sorry, that did not work ({exc}). Try: lyly help", file=sys.stderr)
        return 1
    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
