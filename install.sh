#!/usr/bin/env bash
# Installs (or upgrades) lovelylyrics for the current user on Linux and macOS
# and starts it in the background. Nothing is installed system-wide and no
# root/admin password is needed.
#
#   curl -fsSL https://raw.githubusercontent.com/Wizhill05/lovelylyrics/main/install.sh | bash
#   ./install.sh              install / upgrade and start it
#   ./install.sh --no-start   install the files only (start it later with: lyly start)
#   ./install.sh --uninstall  remove it (same as: lyly uninstall)
#   ./install.sh --branch darker-tunnel
#                             install a branch of the repository instead of a release
#                             (new looks before they are released; same as: lyly update --branch NAME)
#
# A branch from the web, with that branch's own installer:
#   curl -fsSL https://raw.githubusercontent.com/Wizhill05/lovelylyrics/darker-tunnel/install.sh | bash -s -- --branch darker-tunnel
#
# Environment knobs:
#   LYL_DOWNLOAD=<url>   download the release archive from this exact URL
#   LYL_SOURCE=<dir>     install from a local checkout/archive folder instead
#   LYL_VERSION=<tag>    download that GitHub release instead of the newest
#   LYL_BRANCH=<name>    download that branch instead of a release (as --branch)
#   LYL_NO_SERVICE=1     install files and the lyly command, skip the service
#   LYL_REINSTALL=0      already installed: just open it, don't reinstall
#   LYL_REINSTALL=1      already installed: reinstall without asking
set -euo pipefail

REPO_URL="https://github.com/Wizhill05/lovelylyrics"
UV_VERSION="0.8.22"
SERVICE_LABEL="io.github.wizhill05.lovelylyrics"

NO_START=0
UNINSTALL=0
BRANCH="${LYL_BRANCH:-}"

usage() {
    echo "Usage: install.sh [--no-start] [--branch NAME] | --uninstall [uninstall options]"
}

while [ $# -gt 0 ]; do
    case "$1" in
        --uninstall)
            UNINSTALL=1
            shift
            break
            ;;
        --no-start)
            NO_START=1
            ;;
        --branch)
            [ $# -ge 2 ] || { echo "Sorry - --branch needs a branch name, like: --branch darker-tunnel" >&2; exit 2; }
            BRANCH="$2"
            shift
            ;;
        --branch=*)
            BRANCH="${1#--branch=}"
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Sorry - I don't know that option: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
    shift
done

die() {
    echo "Sorry - $*" >&2
    exit 1
}

# Branch names as GitHub allows them, nothing that could leave the archive URL.
if [ -n "$BRANCH" ]; then
    case "$BRANCH" in
        -*|*..*|*//*|/*|*/|*[!A-Za-z0-9._/-]*)
            die "\"$BRANCH\" is not a branch name I can download. Please check the name and try again." ;;
    esac
fi

case "${LYL_NO_SERVICE:-}" in
    1|yes|true) NO_START=1 ;;
esac

OS_RAW="$(uname -s)"
case "$OS_RAW" in
    Linux) OS_NAME="linux" ;;
    Darwin) OS_NAME="macos" ;;
    *) die "this installer is for Linux and macOS. On Windows, use install.ps1 instead." ;;
esac

APP_DIR=""
DATA_DIR=""
CACHE_DIR=""
CONFIG_DIR=""
BIN_DIR=""
LOG_FILE=""

set_paths() {
    if [ "$OS_NAME" = "macos" ]; then
        APP_DIR="${LYL_APP_DIR:-$HOME/Library/Application Support/lovelylyrics/app}"
        DATA_DIR="${LYL_DATA_DIR:-$HOME/Library/Application Support/lovelylyrics}"
        CACHE_DIR="${LYL_CACHE_DIR:-$HOME/Library/Caches/lovelylyrics}"
        CONFIG_DIR="${LYL_CONFIG_DIR:-$DATA_DIR}"
        LOG_FILE="$HOME/Library/Logs/lovelylyrics/helper.log"
        BIN_DIR="$HOME/.local/bin"
    else
        APP_DIR="${LYL_APP_DIR:-$HOME/.local/lib/lovelylyrics}"
        DATA_DIR="${LYL_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/lovelylyrics}"
        CACHE_DIR="${LYL_CACHE_DIR:-${XDG_CACHE_HOME:-$HOME/.cache}/lovelylyrics}"
        CONFIG_DIR="${LYL_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/lovelylyrics}"
        LOG_FILE="$CACHE_DIR/helper.log"
        BIN_DIR="$HOME/.local/bin"
    fi
}
set_paths

have_systemd() {
    command -v systemctl >/dev/null 2>&1 || return 1
    systemctl --user show-environment >/dev/null 2>&1
}

# --------------------------------------------------------------------------
# Already installed? Offer to just open it instead of reinstalling.
# --------------------------------------------------------------------------
ALREADY_INSTALLED=0
INSTALLED_VERSION=""
OPEN_AFTER_INSTALL=0

run_installed_lyly() {
    if [ -x "$BIN_DIR/lyly" ]; then
        "$BIN_DIR/lyly" "$@"
    elif [ -x "$APP_DIR/python" ]; then
        PYTHONPATH="$APP_DIR/helper${PYTHONPATH:+:$PYTHONPATH}" \
            "$APP_DIR/python" -m lovelylyrics.cli "$@"
    elif command -v lyly >/dev/null 2>&1; then
        lyly "$@"
    else
        return 127
    fi
}

open_existing_install() {
    if [ -n "$INSTALLED_VERSION" ]; then
        echo "Opening lovelylyrics $INSTALLED_VERSION..."
    else
        echo "Opening lovelylyrics..."
    fi
    _status_rc=0
    _status_out=$(run_installed_lyly status 2>&1 </dev/null) || _status_rc=$?
    _needs_start=0
    case "$_status_out" in
        *"not running"*) _needs_start=1 ;;
    esac
    if [ "$_status_rc" != "0" ]; then
        _needs_start=1
    fi
    if [ "$_needs_start" = "1" ]; then
        run_installed_lyly start </dev/null || true
    fi
    run_installed_lyly open </dev/null || true
}

maybe_open_after_install() {
    [ "$OPEN_AFTER_INSTALL" = "1" ] || return 0
    # LYL_NO_SERVICE (and --no-start) means: install only, don't open.
    [ "$NO_START" = "1" ] && return 0
    if [ "$OS_NAME" = "linux" ]; then
        [ -n "${DISPLAY:-}" ] || [ -n "${WAYLAND_DISPLAY:-}" ] || return 0
    fi
    run_installed_lyly open </dev/null || true
    return 0
}

check_already_installed() {
    [ -f "$APP_DIR/VERSION" ] && [ -x "$BIN_DIR/lyly" ] || return 0
    ALREADY_INSTALLED=1
    INSTALLED_VERSION=$(head -n 1 "$APP_DIR/VERSION" 2>/dev/null | tr -d '\r' || echo "")
    if [ -z "$INSTALLED_VERSION" ]; then
        INSTALLED_VERSION="dev"
    fi
    case "${LYL_REINSTALL:-}" in
        0)
            open_existing_install
            exit 0
            ;;
        1)
            OPEN_AFTER_INSTALL=1
            return 0
            ;;
    esac
    # Asking for a branch already means: install it.
    if [ -n "$BRANCH" ]; then
        OPEN_AFTER_INSTALL=1
        return 0
    fi
    # Never ask in CI, for local-source installs, or without a terminal.
    if [ -n "${CI:-}" ] || [ -n "${LYL_SOURCE:-}" ]; then
        return 0
    fi
    [ -t 1 ] || return 0
    ( : < /dev/tty ) 2>/dev/null || return 0
    echo "lovelylyrics $INSTALLED_VERSION is already installed."
    echo "1) Open it   2) Reinstall, then open it"
    printf 'Choose [1/2] (default 1): '
    _ans=""
    read -r _ans < /dev/tty || _ans=""
    case "$_ans" in
        2)
            OPEN_AFTER_INSTALL=1
            ;;
        *)
            open_existing_install
            exit 0
            ;;
    esac
}

# --------------------------------------------------------------------------
# Uninstall: let the lyly command do it when it is present.
# --------------------------------------------------------------------------
if [ "$UNINSTALL" = "1" ]; then
    if [ -x "$BIN_DIR/lyly" ]; then
        exec "$BIN_DIR/lyly" uninstall "$@"
    fi
    # Fallback when lyly is already gone: remove the service and the app,
    # keep the data folder unless --purge was given.
    PURGE=0
    for arg in "$@"; do
        [ "$arg" = "--purge" ] && PURGE=1
    done
    if [ "$OS_NAME" = "linux" ]; then
        if have_systemd; then
            systemctl --user disable --now lovelylyrics.service >/dev/null 2>&1 || true
        fi
        rm -f "${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/lovelylyrics.service"
        rm -f "${XDG_CONFIG_HOME:-$HOME/.config}/autostart/lovelylyrics.desktop"
        if have_systemd; then
            systemctl --user daemon-reload >/dev/null 2>&1 || true
        fi
    else
        launchctl bootout "gui/$(id -u)/$SERVICE_LABEL" >/dev/null 2>&1 || true
        rm -f "$HOME/Library/LaunchAgents/$SERVICE_LABEL.plist"
    fi
    rm -f "$BIN_DIR/lyly" "$BIN_DIR/LYLY"
    rm -rf "$APP_DIR"
    if [ "$PURGE" = "1" ]; then
        rm -rf "$DATA_DIR" "$CONFIG_DIR" "$CACHE_DIR"
        echo "Removed lovelylyrics and its saved data."
    else
        echo "Removed lovelylyrics. Your saved lyrics and timing fixes stay in $DATA_DIR"
        echo "(run 'lyly uninstall --purge' before removing lyly to delete those too)."
    fi
    exit 0
fi

check_already_installed

# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------
xml_escape() {
    printf '%s' "$1" | sed 's/&/\&amp;/g; s/</\&lt;/g; s/>/\&gt;/g'
}

# Escape a value for a quoted systemd or desktop-entry string.
quoted_escape() {
    _v=${1//%/%%}
    _v=${_v//\\/\\\\}
    _v=${_v//\"/\\\"}
    printf '%s' "$_v"
}

# render_template TEMPLATE OUT MODE
# MODE is raw, systemd, xml or desktop. The Python interpreter used is
# $APP_DIR/python (already set up by the time templates are rendered).
render_template() {
    _tmpl="$1"; _out="$2"; _mode="$3"
    _app="$APP_DIR"; _py="$APP_DIR/python"; _helper="$APP_DIR/helper"
    _data="$DATA_DIR"; _cache="$CACHE_DIR"; _log="$LOG_FILE"; _bin="$BIN_DIR"
    case "$_mode" in
        systemd|desktop)
            _app=$(quoted_escape "$_app"); _py=$(quoted_escape "$_py")
            _helper=$(quoted_escape "$_helper"); _data=$(quoted_escape "$_data")
            _cache=$(quoted_escape "$_cache"); _log=$(quoted_escape "$_log")
            _bin=$(quoted_escape "$_bin")
            ;;
        xml)
            _app=$(xml_escape "$_app"); _py=$(xml_escape "$_py")
            _helper=$(xml_escape "$_helper"); _data=$(xml_escape "$_data")
            _cache=$(xml_escape "$_cache"); _log=$(xml_escape "$_log")
            _bin=$(xml_escape "$_bin")
            ;;
    esac
    "$APP_DIR/python" -c '
import sys
tmpl, out = sys.argv[1], sys.argv[2]
vals = {
    "@APP_DIR@": sys.argv[3], "@PREFIX@": sys.argv[3],
    "@PYTHON@": sys.argv[4],
    "@APP_HELPER@": sys.argv[5], "@HELPER_DIR@": sys.argv[5],
    "@DATA_DIR@": sys.argv[6], "@CACHE_DIR@": sys.argv[7],
    "@LOG_FILE@": sys.argv[8], "@BIN_DIR@": sys.argv[9],
}
with open(tmpl, encoding="utf-8") as f:
    text = f.read()
for k in sorted(vals, key=len, reverse=True):
    text = text.replace(k, vals[k])
with open(out, "w", encoding="utf-8") as f:
    f.write(text)
' "$_tmpl" "$_out" "$_app" "$_py" "$_helper" "$_data" "$_cache" "$_log" "$_bin"
}

truncate_log_if_big() {
    [ -f "$LOG_FILE" ] || return 0
    _size=$(wc -c < "$LOG_FILE" | tr -d '[:space:]')
    case "$_size" in
        ''|*[!0-9]*) return 0 ;;
    esac
    if [ "$_size" -gt 5242880 ]; then
        : > "$LOG_FILE"
    fi
}

download_file() {
    if command -v curl >/dev/null 2>&1; then
        if [ "${3:-}" = "progress" ] && [ -t 2 ]; then
            curl -fL --progress-bar --retry 2 -o "$2" "$1"
        else
            curl -fsSL --retry 2 -o "$2" "$1"
        fi
    elif command -v wget >/dev/null 2>&1; then
        wget -q -O "$2" "$1"
    else
        return 127
    fi
}

sha256_file() {
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$1" | awk '{print $1}'
    elif command -v shasum >/dev/null 2>&1; then
        shasum -a 256 "$1" | awk '{print $1}'
    else
        return 127
    fi
}

uv_expected_sha256() {
    case "$1" in
        uv-x86_64-unknown-linux-gnu.tar.gz)
            echo "741ff1f5742c5a4a25d2f829e8395355e43f7a5ae2ebc6368e9ae2df0efb69cf" ;;
        uv-aarch64-unknown-linux-gnu.tar.gz)
            echo "726b72a137fda33565143325f7d31c42cd30ff9ccdf067e00d124d37b4081cb2" ;;
        uv-x86_64-apple-darwin.tar.gz)
            echo "76638fdcfa91357858771551a1c88de1f7c3b270b33ab1866f8a0618d9e442d8" ;;
        uv-aarch64-apple-darwin.tar.gz)
            echo "3f61099e261e449527141dbf125629fab33ad696468c8c90cebbac40185a306c" ;;
        *) echo "" ;;
    esac
}

detect_arch() {
    case "$(uname -m)" in
        x86_64|amd64) echo "x86_64" ;;
        aarch64|arm64) echo "aarch64" ;;
        *) echo "" ;;
    esac
}

ensure_uv() {
    _arch=$(detect_arch)
    [ -n "$_arch" ] || die "I don't have a Python setup tool for this kind of computer ($(uname -m)). Please file a bug report with your computer type."
    if [ "$OS_NAME" = "macos" ]; then
        _asset="uv-${_arch}-apple-darwin.tar.gz"
    else
        _asset="uv-${_arch}-unknown-linux-gnu.tar.gz"
    fi
    _base="https://github.com/astral-sh/uv/releases/download/$UV_VERSION"
    mkdir -p "$TMP/uvdl" "$APP_DIR/bin"
    download_file "$_base/$_asset" "$TMP/uvdl/$_asset" \
        || die "I couldn't download the Python setup tool. Check your internet connection, then run the install command again."
    download_file "$_base/$_asset.sha256" "$TMP/uvdl/$_asset.sha256" \
        || die "I couldn't download the Python setup tool's safety check file. Check your internet connection, then run the install command again."
    _published=$(awk '{print $1}' "$TMP/uvdl/$_asset.sha256" | tr -d '\r')
    _actual=$(sha256_file "$TMP/uvdl/$_asset") \
        || die "this computer has no tool to check downloads (sha256sum/shasum). Please install one, then try again."
    _expected=$(uv_expected_sha256 "$_asset")
    if [ -z "$_published" ] || [ "$_actual" != "$_published" ] \
        || { [ -n "$_expected" ] && [ "$_actual" != "$_expected" ]; }; then
        die "the Python setup tool download didn't pass its safety check, so I stopped. Please run the install command again."
    fi
    mkdir -p "$TMP/uvx"
    tar -xzf "$TMP/uvdl/$_asset" -C "$TMP/uvx" \
        || die "the Python setup tool download looked broken. Please run the install command again."
    _uv_found=""
    for _candidate in "$TMP"/uvx/uv-*/uv; do
        if [ -x "$_candidate" ]; then
            _uv_found="$_candidate"
            break
        fi
    done
    [ -n "$_uv_found" ] || die "the Python setup tool download looked broken (no uv program in it). Please run the install command again."
    install -m 755 "$_uv_found" "$APP_DIR/bin/uv" \
        || die "I couldn't put the Python setup tool where it belongs ($APP_DIR/bin). Please check that folder and try again."
    if [ "$OS_NAME" = "macos" ]; then
        xattr -d com.apple.quarantine "$APP_DIR/bin/uv" >/dev/null 2>&1 || true
    fi
    "$APP_DIR/bin/uv" --version >/dev/null 2>&1 \
        || die "the Python setup tool didn't run on this computer. Please file a bug report."
}

setup_python() {
    INTERPRETER=""
    if [ "$OS_NAME" = "linux" ] && command -v python3 >/dev/null 2>&1 \
        && python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' 2>/dev/null; then
        INTERPRETER=$(command -v python3)
        echo "Using your Python ($(python3 --version 2>/dev/null))."
        case "$INTERPRETER" in
            "$APP_DIR/venv/"*) : ;;
            *) rm -rf "$APP_DIR/venv" ;;
        esac
    else
        echo "Setting up Python (one time, ~30 MB)..."
        ensure_uv
        rm -rf "$APP_DIR/venv"
        # Python lives inside the app folder (lyly uninstall removes it); uv's cache is temporary.
        UV_PYTHON_INSTALL_DIR="$APP_DIR/python-runtime" UV_CACHE_DIR="$TMP/uv-cache" \
        "$APP_DIR/bin/uv" venv --python 3.12 "$APP_DIR/venv" \
            || die "I couldn't set up Python. Reading the message above may help; then run the install command again."
        INTERPRETER="$APP_DIR/venv/bin/python"
    fi
    [ -n "$INTERPRETER" ] && [ -x "$INTERPRETER" ] \
        || die "the Python setup didn't produce a working Python. Please run the install command again."
    rm -f "$APP_DIR/python"
    ln -s "$INTERPRETER" "$APP_DIR/python" \
        || die "I couldn't link the Python program at $APP_DIR/python. Please try again."
}

bridge_runs() {
    [ -x "$1" ] || return 1
    _out=$("$1" 2>&1 || true)
    case "$_out" in
        *Usage:*)
            case "$_out" in
                *GLIBC*|*"cannot open shared"*|*"not found"*) return 1 ;;
                *) return 0 ;;
            esac
            ;;
        *) return 1 ;;
    esac
}

bridge_packages_die() {
    echo "Sorry - $1" >&2
    echo "Please install the missing pieces below, then run the install command again:" >&2
    echo "  Debian or Ubuntu:  sudo apt install gcc pkg-config libsystemd-dev" >&2
    echo "  Fedora:            sudo dnf install gcc pkgconf systemd-devel" >&2
    echo "  Arch or Manjaro:   sudo pacman -S --needed gcc pkgconf systemd-libs" >&2
    echo "  openSUSE:          sudo zypper install gcc pkgconf systemd-devel" >&2
    exit 1
}

install_linux_bridge() {
    _arch=$(detect_arch)
    mkdir -p "$APP_DIR/bin"
    _prebuilt=""
    if [ -n "$_arch" ] && [ -f "$SRC_DIR/bin/lyricBridge-linux-$_arch" ]; then
        _prebuilt="$SRC_DIR/bin/lyricBridge-linux-$_arch"
    fi
    if [ -n "$_prebuilt" ] && bridge_runs "$_prebuilt"; then
        echo "Using the ready-made program that talks to your music players."
        install -m 755 "$_prebuilt" "$APP_DIR/bin/lyricBridge" \
            || die "I couldn't put the music-player program where it belongs ($APP_DIR/bin). Please try again."
        return 0
    fi
    # Fall back to building it from the included C source.
    _cc=""
    if command -v cc >/dev/null 2>&1; then _cc=cc;
    elif command -v gcc >/dev/null 2>&1; then _cc=gcc; fi
    _pkg=""
    if command -v pkg-config >/dev/null 2>&1; then _pkg=pkg-config;
    elif command -v pkgconf >/dev/null 2>&1; then _pkg=pkgconf; fi
    if [ -z "$_cc" ] || [ -z "$_pkg" ] || [ ! -f "$SRC_DIR/bridge/lyric-bridge.c" ]; then
        bridge_packages_die "no ready-made music-player program worked on this computer, and I can't build one here."
    fi
    _bus_flags=""
    for _candidate in "libsystemd:" "libelogind:-DUSE_ELOGIND" "basu:-DUSE_BASU"; do
        _lib="${_candidate%%:*}"
        if "$_pkg" --exists "$_lib" 2>/dev/null; then
            _bus_flags="${_candidate#*:} $("$_pkg" --cflags --libs "$_lib")"
            break
        fi
    done
    [ -n "$_bus_flags" ] \
        || bridge_packages_die "no ready-made music-player program worked on this computer, and the pieces needed to build one are missing."
    echo "Building the small program that talks to your music players..."
    # shellcheck disable=SC2086 # _bus_flags is a word list
    if ! "$_cc" -O2 -Wall -Wextra -s "$SRC_DIR/bridge/lyric-bridge.c" -o "$TMP/lyricBridge" $_bus_flags; then
        bridge_packages_die "building the music-player program failed (see the compiler messages above)."
    fi
    bridge_runs "$TMP/lyricBridge" || die "the built music-player program didn't run. Please file a bug report."
    install -m 755 "$TMP/lyricBridge" "$APP_DIR/bin/lyricBridge" \
        || die "I couldn't put the music-player program where it belongs ($APP_DIR/bin). Please try again."
}

get_port() {
    PORT=47523
    _config="$CONFIG_DIR/config.json"
    [ -f "$_config" ] || return 0
    _val=$("$APP_DIR/python" -c '
import json, sys
try:
    with open(sys.argv[1], encoding="utf-8") as f:
        print(int(json.load(f).get("port", 47523)))
except Exception:
    print(47523)
' "$_config" 2>/dev/null || echo 47523)
    case "$_val" in
        ''|*[!0-9]*) _val=47523 ;;
    esac
    PORT="$_val"
}

check_helper_once() {
    "$APP_DIR/python" -c '
import sys, urllib.request
port = sys.argv[1]
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
req = urllib.request.Request(
    "http://127.0.0.1:%s/" % port,
    headers={"Host": "127.0.0.1:%s" % port})
try:
    with opener.open(req, timeout=2) as resp:
        sys.exit(0 if resp.getcode() == 200 else 1)
except Exception:
    sys.exit(1)
' "$PORT"
}

wait_for_helper() {
    _i=1
    while [ "$_i" -le 15 ]; do
        if check_helper_once; then
            return 0
        fi
        sleep 1
        _i=$((_i + 1))
    done
    return 1
}

stop_existing_service() {
    if [ "$OS_NAME" = "linux" ]; then
        _unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
        if have_systemd && [ -f "$_unit_dir/lovelylyrics.service" ]; then
            systemctl --user stop lovelylyrics.service >/dev/null 2>&1 || true
        fi
        # A previous install that used the autostart fallback may still be
        # running from the old app folder; stop it so the new one can start.
        if command -v pgrep >/dev/null 2>&1; then
            for _pid in $(pgrep -f "$APP_DIR/python -m lovelylyrics" 2>/dev/null || true); do
                [ "$_pid" != "$$" ] && kill "$_pid" 2>/dev/null || true
            done
            for _pid in $(pgrep -f "$APP_DIR/venv/bin/python -m lovelylyrics" 2>/dev/null || true); do
                [ "$_pid" != "$$" ] && kill "$_pid" 2>/dev/null || true
            done
        fi
    else
        if [ -f "$HOME/Library/LaunchAgents/$SERVICE_LABEL.plist" ]; then
            launchctl bootout "gui/$(id -u)/$SERVICE_LABEL" >/dev/null 2>&1 || true
        fi
    fi
}

install_lyl() {
    mkdir -p "$BIN_DIR"
    if [ -f "$SRC_DIR/packaging/lyly" ]; then
        render_template "$SRC_DIR/packaging/lyly" "$BIN_DIR/lyly" raw \
            || die "I couldn't install the lyly command. Please try again."
    else
        {
            printf '%s\n' '#!/bin/sh'
            printf 'APP_DIR="${LYL_APP_DIR:-%s}"\n' "$APP_DIR"
            printf '%s\n' 'PYTHONPATH="$APP_DIR/helper${PYTHONPATH:+:$PYTHONPATH}"'
            printf '%s\n' 'export PYTHONPATH'
            printf '%s\n' 'exec "$APP_DIR/python" -m lovelylyrics.cli "$@"'
        } > "$BIN_DIR/lyly" || die "I couldn't install the lyly command. Please try again."
    fi
    chmod 755 "$BIN_DIR/lyly" || die "I couldn't install the lyly command. Please try again."
    # Upper-case alias for case-sensitive file systems only: on macOS (case-insensitive)
    # LYLY already is lyly, and linking it would replace the command with a link to itself.
    [ -e "$BIN_DIR/LYLY" ] || ln -s "lyly" "$BIN_DIR/LYLY" 2>/dev/null || true
    # The command used to be called lyl: remove our old wrappers (only ours).
    for _old in "$BIN_DIR/lyl" "$BIN_DIR/LYL"; do
        if [ -L "$_old" ] || { [ -f "$_old" ] && grep -q "lovelylyrics" "$_old" 2>/dev/null; }; then
            case "$(cd "$BIN_DIR" && ls -i lyly 2>/dev/null | awk '{print $1}')" in
                "$(ls -i "$_old" 2>/dev/null | awk '{print $1}')") ;;  # same file (case-insensitive fs)
                *) rm -f "$_old" ;;
            esac
        fi
    done
    case ":$PATH:" in
        *":$BIN_DIR:"*) return 0 ;;
    esac
    for _rc in "$HOME/.profile" "$HOME/.bashrc" "$HOME/.zshrc"; do
        [ -f "$_rc" ] || continue
        if grep -Fq '$HOME/.local/bin' "$_rc" || grep -Fq "$BIN_DIR" "$_rc"; then
            continue
        fi
        printf '\n# lovelylyrics\nexport PATH="$HOME/.local/bin:$PATH"\n' >> "$_rc" || true
    done
    echo "I put $BIN_DIR on your PATH. Open a new terminal, then type: lyly"
}

install_service_linux() {
    if have_systemd; then
        _unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
        mkdir -p "$_unit_dir"
        install -d -m 0700 "$DATA_DIR" "$CACHE_DIR" 2>/dev/null || mkdir -p "$DATA_DIR" "$CACHE_DIR"
        [ -f "$SRC_DIR/packaging/lovelylyrics.service" ] \
            || { echo "Sorry - the download was incomplete (the service file was missing). Please run the install command again." >&2; return 1; }
        render_template "$SRC_DIR/packaging/lovelylyrics.service" \
            "$_unit_dir/lovelylyrics.service" systemd \
            || { echo "Sorry - I couldn't write the service file. Please try again." >&2; return 1; }
        systemctl --user daemon-reload >/dev/null 2>&1 \
            || { echo "Sorry - systemd would not reload. See: journalctl --user -u lovelylyrics -n 50" >&2; return 1; }
        systemctl --user enable lovelylyrics.service >/dev/null 2>&1 || true
        systemctl --user restart lovelylyrics.service >/dev/null 2>&1 || true
        if systemctl --user is-active --quiet lovelylyrics.service; then
            return 0
        fi
        echo "Sorry - the service didn't start. See: journalctl --user -u lovelylyrics -n 50" >&2
        return 1
    fi
    # No systemd user session: autostart at login + a detached start now.
    _auto_dir="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
    mkdir -p "$_auto_dir" "$CACHE_DIR"
    truncate_log_if_big
    if [ -f "$SRC_DIR/packaging/lovelylyrics.desktop" ]; then
        render_template "$SRC_DIR/packaging/lovelylyrics.desktop" \
            "$_auto_dir/lovelylyrics.desktop" desktop \
            || { echo "Sorry - I couldn't write the autostart file. Please try again." >&2; return 1; }
    fi
    if check_helper_once; then
        return 0
    fi
    if command -v setsid >/dev/null 2>&1; then
        PYTHONPATH="$APP_DIR/helper" setsid "$APP_DIR/python" -m lovelylyrics \
            >>"$LOG_FILE" 2>&1 </dev/null &
    elif command -v nohup >/dev/null 2>&1; then
        PYTHONPATH="$APP_DIR/helper" nohup "$APP_DIR/python" -m lovelylyrics \
            >>"$LOG_FILE" 2>&1 </dev/null &
    else
        PYTHONPATH="$APP_DIR/helper" "$APP_DIR/python" -m lovelylyrics \
            >>"$LOG_FILE" 2>&1 </dev/null &
    fi
    return 0
}

install_service_macos() {
    _plist_dir="$HOME/Library/LaunchAgents"
    _log_dir="$HOME/Library/Logs/lovelylyrics"
    mkdir -p "$_plist_dir" "$_log_dir"
    truncate_log_if_big
    _plist="$_plist_dir/$SERVICE_LABEL.plist"
    [ -f "$SRC_DIR/packaging/io.github.wizhill05.lovelylyrics.plist" ] \
        || { echo "Sorry - the download was incomplete (the service file was missing). Please run the install command again." >&2; return 1; }
    render_template "$SRC_DIR/packaging/io.github.wizhill05.lovelylyrics.plist" \
        "$_plist" xml \
        || { echo "Sorry - I couldn't write the service file. Please try again." >&2; return 1; }
    launchctl bootout "gui/$(id -u)/$SERVICE_LABEL" >/dev/null 2>&1 || true
    if launchctl bootstrap "gui/$(id -u)" "$_plist" >/dev/null 2>&1; then
        launchctl kickstart -k "gui/$(id -u)/$SERVICE_LABEL" >/dev/null 2>&1 || true
        return 0
    fi
    if launchctl load "$_plist" >/dev/null 2>&1; then
        return 0
    fi
    echo "Sorry - macOS would not register the background service. After installing, try: lyly restart" >&2
    echo "More detail should appear in $LOG_FILE" >&2
    return 1
}

resolve_source_root() {
    if [ -d "$1/helper" ]; then
        printf '%s' "$1"
    elif [ -d "$1/lovelylyrics/helper" ]; then
        printf '%s' "$1/lovelylyrics"
    else
        # A branch archive from GitHub: one folder named after the repository and the branch.
        set -- "$1"/*/helper
        [ $# -eq 1 ] && [ -d "$1" ] || return 1
        printf '%s' "${1%/helper}"
    fi
}

copy_code() {
    mkdir -p "$APP_DIR" "$DATA_DIR" "$CACHE_DIR" "$APP_DIR/bin"
    rm -rf "$APP_DIR/helper" "$APP_DIR/web" "$APP_DIR/packaging" \
        "$APP_DIR/bridge" "$APP_DIR/lovelylyrics" \
        "$APP_DIR/lovelylyrics-helper" "$APP_DIR/lyricBridge"
    for _old in "$APP_DIR"/bin/lyricBridge "$APP_DIR"/bin/lyricBridge-linux-*; do
        [ -e "$_old" ] && rm -f "$_old"
    done
    cp -R "$SRC_DIR/helper" "$APP_DIR/helper" \
        || die "copying the helper files failed. Please check the disk space and try again."
    cp -R "$SRC_DIR/web" "$APP_DIR/web" \
        || die "copying the web page files failed. Please check the disk space and try again."
    if [ -d "$SRC_DIR/packaging" ]; then
        cp -R "$SRC_DIR/packaging" "$APP_DIR/packaging" || true
    fi
    if [ -d "$SRC_DIR/bridge" ]; then
        cp -R "$SRC_DIR/bridge" "$APP_DIR/bridge" || true
    fi
    for _f in LICENSE README.md CREDITS.md SECURITY.md; do
        [ -f "$SRC_DIR/$_f" ] && cp "$SRC_DIR/$_f" "$APP_DIR/$_f" || true
    done
    find "$APP_DIR/helper" "$APP_DIR/web" -name __pycache__ -type d -prune \
        -exec rm -rf {} \; 2>/dev/null || true
    if [ -f "$SRC_DIR/VERSION" ]; then
        cp "$SRC_DIR/VERSION" "$APP_DIR/VERSION" \
            || die "I couldn't write the version file. Please try again."
    else
        _ver="dev"
        if command -v git >/dev/null 2>&1; then
            _ver=$(git -C "$SRC_DIR" describe --tags --always 2>/dev/null || echo dev)
        fi
        printf '%s\n' "$_ver" > "$APP_DIR/VERSION" \
            || die "I couldn't write the version file. Please try again."
    fi
}

# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------
TMP=""
TMP=$(mktemp -d "${TMPDIR:-/tmp}/lovelylyrics-install.XXXXXX") \
    || die "I couldn't make a temporary folder to work in. Please check your TMPDIR setting and try again."
trap 'rm -rf "$TMP"' EXIT

SCRIPT_DIR=""
_script_path="${BASH_SOURCE[0]:-}"
if [ -n "$_script_path" ] && [ -f "$_script_path" ]; then
    SCRIPT_DIR=$(cd "$(dirname "$_script_path")" 2>/dev/null && pwd || echo "")
fi

SRC_DIR=""
SOURCE_RAW=""
BRANCH_VERSION=""
if [ -n "${LYL_SOURCE:-}" ]; then
    [ -d "$LYL_SOURCE" ] \
        || die "LYL_SOURCE points at $LYL_SOURCE, which is not a folder. Please fix it and try again."
    SOURCE_RAW="$LYL_SOURCE"
elif [ -n "${LYL_DOWNLOAD:-}" ]; then
    echo "Downloading lovelylyrics..."
    mkdir -p "$TMP/dl"
    download_file "$LYL_DOWNLOAD" "$TMP/dl/lovelylyrics.tar.gz" \
        || die "I couldn't download lovelylyrics from $LYL_DOWNLOAD. Check your internet connection, then run the install command again."
    mkdir -p "$TMP/dl/extract"
    tar -xzf "$TMP/dl/lovelylyrics.tar.gz" -C "$TMP/dl/extract" \
        || die "that download didn't look like a lovelylyrics archive. Please check the URL and try again."
    SOURCE_RAW="$TMP/dl/extract"
elif [ -n "$BRANCH" ]; then
    echo "Downloading the $BRANCH branch of lovelylyrics (about 60 MB)..."
    mkdir -p "$TMP/dl"
    download_file "$REPO_URL/archive/refs/heads/$BRANCH.tar.gz" "$TMP/dl/lovelylyrics.tar.gz" progress \
        || die "I couldn't download the $BRANCH branch. Check the branch name and your internet connection, then try again."
    mkdir -p "$TMP/dl/extract"
    tar -xzf "$TMP/dl/lovelylyrics.tar.gz" -C "$TMP/dl/extract" \
        || die "the $BRANCH branch download looked broken. Please try again."
    SOURCE_RAW="$TMP/dl/extract"
    # The version says which branch, and which commit of it when git can tell.
    _commit=""
    if command -v git >/dev/null 2>&1; then
        _commit=$(gzip -dc "$TMP/dl/lovelylyrics.tar.gz" | git get-tar-commit-id 2>/dev/null | cut -c1-7 || true)
    fi
    BRANCH_VERSION="$BRANCH branch${_commit:+ ($_commit)}"
elif [ -n "$SCRIPT_DIR" ] && [ -d "$SCRIPT_DIR/helper" ] && [ -f "$SCRIPT_DIR/web/index.html" ]; then
    SOURCE_RAW="$SCRIPT_DIR"
else
    if [ -n "${LYL_VERSION:-}" ]; then
        _url="$REPO_URL/releases/download/$LYL_VERSION/lovelylyrics.tar.gz"
    else
        _url="$REPO_URL/releases/latest/download/lovelylyrics.tar.gz"
    fi
    echo "Downloading lovelylyrics (about 60 MB)..."
    mkdir -p "$TMP/dl"
    download_file "$_url" "$TMP/dl/lovelylyrics.tar.gz" progress \
        || die "I couldn't download lovelylyrics from $_url. Check your internet connection, then run the install command again."
    mkdir -p "$TMP/dl/extract"
    tar -xzf "$TMP/dl/lovelylyrics.tar.gz" -C "$TMP/dl/extract" \
        || die "that download didn't look like a lovelylyrics archive. Please run the install command again."
    SOURCE_RAW="$TMP/dl/extract"
fi

SRC_DIR=$(resolve_source_root "$SOURCE_RAW") \
    || die "the files I found don't look like a lovelylyrics install (no helper folder). Please try again."
if [ -n "${BRANCH_VERSION:-}" ]; then
    printf '%s\n' "$BRANCH_VERSION" > "$SRC_DIR/VERSION"
fi
[ -d "$SRC_DIR/helper" ] && [ -f "$SRC_DIR/web/index.html" ] \
    || die "the lovelylyrics files look incomplete. Please run the install command again."

if [ "$NO_START" != "1" ]; then
    stop_existing_service
fi

copy_code
setup_python
if [ "$OS_NAME" = "linux" ]; then
    install_linux_bridge
fi
get_port

install_lyl

VERSION_TEXT=$(head -n 1 "$APP_DIR/VERSION" 2>/dev/null | tr -d '\r' || echo "")
[ -n "$VERSION_TEXT" ] || VERSION_TEXT="dev"

if [ "$NO_START" = "1" ]; then
    echo "Done! lovelylyrics $VERSION_TEXT is installed (not started, as requested)."
    echo "Start it with: lyly start   (open a new terminal first if lyly is not found)"
    exit 0
fi

echo "Starting in the background..."
if [ "$OS_NAME" = "linux" ]; then
    install_service_linux || SERVICE_OK=0
else
    install_service_macos || SERVICE_OK=0
fi

if wait_for_helper; then
    echo ""
    echo "Done! lovelylyrics $VERSION_TEXT is installed and running."
    echo "Type lyly to open it. (Type lyly help to see the other commands.)"
    maybe_open_after_install
    exit 0
fi

echo "Sorry - lovelylyrics $VERSION_TEXT is installed, but it didn't start answering within 15 seconds." >&2
if [ "$OS_NAME" = "linux" ]; then
    echo "Try: lyly logs   (or: journalctl --user -u lovelylyrics -n 50)" >&2
else
    echo "Try: lyly logs   (the log file is $LOG_FILE)" >&2
fi
exit 1
