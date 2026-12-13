# Cross-platform design: one-command install, background service, `lyly`

Priority: Windows first (the owner tests it on a real Windows PC), then macOS; Linux keeps working.

Working spec for bringing lovelylyrics to Linux, macOS and Windows. Three pieces of work share it;
each owns its files (listed per part) and must not edit the others'.

## Decisions

- **No hosted copy.** The page is only ever served by the helper. Allowed origins are exactly
  `http://127.0.0.1:PORT` and `http://localhost:PORT`; the `allowed_origins` setting,
  `--allow-origin`, the page's "Connect" card and the `helperPort` page setting are removed.
- **No Spotify Direct** (never existed here; do not add it).
- Port stays `47523` (setting `port` / `--port` remains for development).
- Python 3.8+ standard library for the helper everywhere. Extra packages only on Windows
  (`winrt-*`, see Part B), installed into the app's own virtual environment.
- What is playing comes from one **media source** per OS:
  - Linux: the existing C bridge (`bridge/lyric-bridge.c`, child process over `/bridge/KEY`). Unchanged.
  - Windows: `helper/lovelylyrics/media_windows.py`, in the helper process (GSMTC via `winrt`).
  - macOS: `helper/lovelylyrics/media_macos.py`, in the helper process (AppleScript via `osascript`:
    Spotify and Apple Music).

## Install layout (per user, never needs admin/root)

| | Linux | macOS | Windows |
| --- | --- | --- | --- |
| app (code, venv, bridge) | `~/.local/lib/lovelylyrics` | `~/Library/Application Support/lovelylyrics/app` | `%LOCALAPPDATA%\lovelylyrics\app` |
| data (lyrics, offsets) | `$XDG_DATA_HOME/lovelylyrics` (`~/.local/share/...`) | `~/Library/Application Support/lovelylyrics` | `%APPDATA%\lovelylyrics` |
| cache | `$XDG_CACHE_HOME/lovelylyrics` | `~/Library/Caches/lovelylyrics` | `%LOCALAPPDATA%\lovelylyrics\cache` |
| config.json | `$XDG_CONFIG_HOME/lovelylyrics` | data dir | data dir |
| log file | journald (systemd) or cache/`helper.log` | `~/Library/Logs/lovelylyrics/helper.log` | cache\`helper.log` |
| `lyly` command | `~/.local/bin/lyly` (+ `LYLY` symlink) | `~/.local/bin/lyly` | `%LOCALAPPDATA%\lovelylyrics\bin\lyly.cmd` (on user PATH) |
| service | systemd user unit `lovelylyrics.service`; fallback: XDG autostart `~/.config/autostart/lovelylyrics.desktop` + detached start | LaunchAgent `~/Library/LaunchAgents/io.github.wizhill05.lovelylyrics.plist` (RunAtLoad, KeepAlive) | Scheduled Task `lovelylyrics` (at logon, current user, `pythonw.exe`, restart on failure); fallback: shortcut in the Startup folder |

The app folder contains: `helper/` (the `lovelylyrics` package and launcher), `web/`, `VERSION`,
`python` (Linux/macOS: a symlink or a one-line file naming the interpreter; Windows: the venv),
`bin/lyricBridge` (Linux only).

Paths are computed in one place: `helper/lovelylyrics/paths.py` (Part A) with functions
`app_dir()`, `data_dir()`, `cache_dir()`, `config_dir()`, `log_file()`, `bin_dir()`; every other
module uses them. Env overrides for tests: `LYL_APP_DIR`, `LYL_DATA_DIR`, `LYL_CACHE_DIR`,
`LYL_CONFIG_DIR`.

## Entry points

- `python -m lovelylyrics` runs the helper in the foreground (as today; `-v` verbose).
- `python -m lovelylyrics.cli [command]` is the CLI; `lyly` is a tiny wrapper that runs exactly
  this with the app's interpreter (`exec "$APP/python" -m lovelylyrics.cli "$@"` with
  `PYTHONPATH=$APP/helper`; on Windows `lyly.cmd` does the same with `venv\Scripts\python.exe`).
- CLI commands (Part A):
  - `lyly` / `lyly open`: if the helper does not answer on `http://127.0.0.1:47523/`, start the
    service and wait up to 10 s; then open that URL in the default browser. Prints the URL.
  - `lyly status`: running or not, version, port, which media source, service state. Exit 0 if
    running, 3 if not.
  - `lyly start` / `stop` / `restart`: through the OS service manager (systemctl --user;
    launchctl bootstrap/bootout/kickstart; schtasks /Run, /End) with the fallback for each.
  - `lyly logs`: last 100 lines (journalctl --user -u lovelylyrics, or the log file); `-f` follows.
  - `lyly update`: re-runs the online installer (same command as the one-liner) for this OS.
  - `lyly uninstall`: stops and removes the service, the `lyly` command and the app folder; keeps
    the data folder (saved lyrics, timings) unless `--purge`.
  - `lyly version`.
  - Is the helper answering? `GET /` on 127.0.0.1:PORT with `Host: 127.0.0.1:PORT` returns 200
    and the header `X-Lovelylyrics: <version>` (Part A adds this header to every helper response).

## Media source interface (Part A defines it in server.py, Part B implements it)

```python
class MediaSource:                     # helper/lovelylyrics/media.py (Part A)
    name = "windows"                    # shown by `lyly status`
    def __init__(self, emit, players: str): ...
        # emit(msg: dict): called on the helper's event loop with exactly the messages the C
        # bridge sends: {"type": "tick", ...} and {"type": "cmd_result", ...} (formats below).
    async def run(self) -> None: ...    # runs until cancelled; must not raise for player errors
    def command(self, msg: dict) -> None: ...
        # msg = {"cmd": "play"|"pause"|"next"|"previous"|"seek"|"sync", "player": str,
        #        "posMs": int, "seq": str}; answer with emit({"type": "cmd_result", ...}).
```

Tick (only when something changed, like the bridge; the helper extrapolates the position):

```json
{"type": "tick", "id": "win-<16 hex>", "player": "<player name>",
 "info": {"status": "Playing"|"Paused"|"Stopped", "position": <ns>, "length": <ns>,
          "title": "...", "artist": "A, B", "artists": ["A", "B"], "album": "...",
          "cover": "https://... or file:///abs/path.jpg or ''", "url": ""}}
```

or `{"type": "tick", "id": ""}` when nothing plays. `id` is a stable hash of title, artist, album
and player (`win-`/`mac-` prefix + 16 hex digits). A tick is due on any change of player, status,
track or length, and when the position differs from the extrapolated one by more than 1.5 s (a seek).

`cmd_result`: `{"type": "cmd_result", "ok": true|false, "action": "<cmd>", "seq": "<seq>", "error": ""}`.
For play/pause, check the new status within ~3 s like the bridge does; others answer at once.
`sync` means "send a fresh tick now".

Player names must match the helper's player-name rule, which Part A widens to
`^(org\.mpris\.MediaPlayer2\.[A-Za-z0-9_.\-]{1,200}|win:[A-Za-z0-9_.!\-]{1,200}|mac:(spotify|music))$`.
Windows: `win:` + the session's `source_app_user_model_id` with any other character replaced by `_`.
macOS: `mac:spotify` or `mac:music`.

## Same-user check per OS (Part A)

`/ws` (and `/bridge` on Linux) are refused unless the client socket belongs to the helper's user.
- Linux: `/proc/net/tcp` and `tcp6` (as now).
- macOS: `lsof -nP -a -iTCP@<peer ip>:<peer port> -sTCP:ESTABLISHED -F u` and compare the uid;
  without root lsof only sees our own processes, so "not found" means refuse. Cache nothing.
- Windows: `GetExtendedTcpTable` / `GetExtendedTcp6Table` (iphlpapi, `TCP_TABLE_OWNER_PID_CONNECTIONS`)
  to find the PID owning the client end, then compare that process's token user SID with ours
  (`OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)`, `OpenProcessToken`, `GetTokenInformation(TokenUser)`,
  `EqualSid`), all with `ctypes`. Any failure means refuse.

## Installer (Part C)

One-liners (repository URL in one variable at the top of each script):

```sh
curl -fsSL https://raw.githubusercontent.com/Wizhill05/lovelylyrics/main/install.sh | bash
```
```powershell
irm https://raw.githubusercontent.com/Wizhill05/lovelylyrics/main/install.ps1 | iex
```

- Source: the latest GitHub release asset `lovelylyrics.tar.gz` (Linux/macOS) or `lovelylyrics.zip`
  (Windows), built by CI; it contains everything plus prebuilt Linux bridges
  `bin/lyricBridge-linux-x86_64` and `bin/lyricBridge-linux-aarch64`. `LYL_SOURCE=<dir>` installs from a
  local checkout instead (used by CI and for development; run `./install.sh` inside a checkout and it
  uses that checkout automatically). `LYL_VERSION=<tag>` picks a release. `LYL_DOWNLOAD=<url>` downloads the archive from that exact URL
  instead of GitHub (used to test from a private server before the repo is public, e.g.
  `$env:LYL_DOWNLOAD='http://100.122.152.101:8099/lovelylyrics/lovelylyrics.zip'; irm http://100.122.152.101:8099/lovelylyrics/install.ps1 | iex`).
  `tools/make_archive.py` (Part C) builds `dist/lovelylyrics.tar.gz` and `dist/lovelylyrics.zip` from a
  checkout (adding any prebuilt bridges found in `build/`), for CI and for that test.
- Python:
  - Linux: system `python3` if it is 3.8+; otherwise uv (below).
  - macOS and Windows: always uv: download a pinned uv release from github.com/astral-sh/uv/releases,
    check its SHA-256 against the `.sha256` file published next to it, keep it in the app folder,
    `uv venv --python 3.12 <app>/venv` (uv fetches a standalone CPython; no admin, no Xcode tools).
  - Windows also: `uv pip install --python <venv> winrt-runtime winrt-Windows.Media.Control
    winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Storage.Streams`
    (pin versions in one place).
- Linux bridge: use the prebuilt binary for the machine's arch if it runs (`--help` style check: it
  must at least start and exit without "not found"/GLIBC errors); else compile with `cc` if
  `pkg-config --exists libsystemd` (or `libelogind`); else stop with a clear message naming the two
  packages to install for apt, dnf, pacman, zypper.
- Install the service for the OS (table above), start it, install `lyly`, make sure its folder is on
  PATH (Linux/macOS: append an `export PATH=...` line to `~/.profile`, `~/.bashrc`, `~/.zshrc` if
  present and the folder is not already on PATH, and say "open a new terminal"; Windows: user PATH via
  `[Environment]::SetEnvironmentVariable(..., "User")` and update `$env:Path` in the current session).
- Re-running the installer upgrades in place and keeps data. Finishes by waiting for the helper to
  answer and printing: installed version, `lyly` to open, `lyly help`.
- `install.sh` must run on macOS's bash 3.2 and on Linux bash; no GNU-only flags on macOS (`sed -i`,
  `readlink -f`, `mktemp --suffix`). `install.ps1` must run on Windows PowerShell 5.1 (Windows 10/11)
  and PowerShell 7.
- Uninstall: `lyly uninstall` (Part A) does the work; `install.sh --uninstall` / `install.ps1 -Uninstall`
  call it if present.

## CI (Part C): `.github/workflows/`

- `test.yml` on push/PR: Linux: the existing test suite (`tests/run_all.sh`, browser checks included).
  macOS and Windows: unit tests that run there, then the installer in local mode
  (`LYL_SOURCE=$GITHUB_WORKSPACE`), then `lyly status` must report running, `GET /` must be 200 with
  `X-Lovelylyrics`, a WebSocket to `/ws` with the allowed Origin must get `hello` (same-user check
  passes), `lyly stop` / `lyly start` / `lyly uninstall` work.
- `release.yml` on tags `v*`: build the Linux bridges in a `debian:bullseye` container (old glibc) for
  x86_64 and aarch64 (QEMU via docker/setup-qemu-action), make `lovelylyrics.tar.gz` and
  `lovelylyrics.zip` (with `VERSION` = the tag), and attach them to the GitHub release.
