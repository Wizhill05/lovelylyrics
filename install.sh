#!/usr/bin/env bash
# Installs (or upgrades) the lovelylyrics helper for the current user and starts it as a
# systemd user service. Nothing is installed system-wide and no root is needed.
#
#   ./install.sh            install / upgrade and start
#   ./install.sh --no-start install files only (run ~/.local/lib/lovelylyrics/lovelylyrics-helper yourself)
#   ./install.sh --uninstall
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${LOVELYLYRICS_PREFIX:-$HOME/.local/lib/lovelylyrics}"
PREFIX="$(realpath -m "$PREFIX")"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNIT="$UNIT_DIR/lovelylyrics.service"

die() { echo "Error: $*" >&2; exit 1; }
have_systemd() { command -v systemctl >/dev/null && systemctl --user show-environment >/dev/null 2>&1; }

if [ "${1:-}" = "--uninstall" ]; then
    if have_systemd; then
        systemctl --user disable --now lovelylyrics.service 2>/dev/null || true
    fi
    rm -f "$UNIT"
    have_systemd && systemctl --user daemon-reload || true
    rm -rf "$PREFIX"
    echo "Removed the helper. Your saved lyrics and timing fixes stay in ${XDG_DATA_HOME:-$HOME/.local/share}/lovelylyrics"
    echo "and the settings in ${XDG_CONFIG_HOME:-$HOME/.config}/lovelylyrics (delete them by hand if you like)."
    exit 0
fi

command -v python3 >/dev/null || die "python3 not found (the helper is written in Python 3.8+)."
python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))' || die "Python 3.8 or newer is needed."
command -v gcc >/dev/null || die "gcc not found (it builds the small program that talks to the music players)."
command -v pkg-config >/dev/null || die "pkg-config not found (pkgconf / pkg-config package)."

# sd-bus comes with systemd, elogind or basu
BUS_FLAGS=""
for candidate in "libsystemd:" "libelogind:-DUSE_ELOGIND" "basu:-DUSE_BASU"; do
    lib="${candidate%%:*}"
    if pkg-config --exists "$lib"; then
        BUS_FLAGS="${candidate#*:} $(pkg-config --cflags --libs "$lib")"
        break
    fi
done
[ -n "$BUS_FLAGS" ] || die "the sd-bus headers are missing (Debian/Ubuntu: libsystemd-dev, Fedora: systemd-devel, Arch: systemd-libs; or elogind / basu)."

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
# shellcheck disable=SC2086 # BUS_FLAGS is a list
gcc -O2 -Wall -Wextra -s "$SCRIPT_DIR/bridge/lyric-bridge.c" -o "$TMP/lyricBridge" $BUS_FLAGS

mkdir -p "$PREFIX"
rm -rf "$PREFIX/lovelylyrics" "$PREFIX/web"
cp -r "$SCRIPT_DIR/helper/lovelylyrics" "$PREFIX/lovelylyrics"
cp "$SCRIPT_DIR/helper/lovelylyrics-helper" "$PREFIX/"
cp -r "$SCRIPT_DIR/web" "$PREFIX/web"
install -m 755 "$TMP/lyricBridge" "$PREFIX/lyricBridge"
find "$PREFIX" -name __pycache__ -prune -exec rm -rf {} +
chmod 755 "$PREFIX/lovelylyrics-helper"
cp "$SCRIPT_DIR/LICENSE" "$SCRIPT_DIR/CREDITS.md" "$PREFIX/"

PORT=47523
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}/lovelylyrics/config.json"
if [ -f "$CONFIG" ]; then
    PORT="$(python3 -c 'import json,sys; print(int(json.load(open(sys.argv[1])).get("port", 47523)))' "$CONFIG" 2>/dev/null || echo 47523)"
fi

if [ "${1:-}" = "--no-start" ] || ! have_systemd; then
    echo "Installed to $PREFIX."
    have_systemd || echo "No systemd user session found: start the helper yourself with"
    echo "    $PREFIX/lovelylyrics-helper"
else
    mkdir -p "$UNIT_DIR"
    # The unit's ReadWritePaths must exist (0700) or the sandboxed service will not start;
    # these are the folders the helper itself creates for saved lyrics, timings and cache.
    install -d -m 0700 "$HOME/.local/share/lovelylyrics" "$HOME/.cache/lovelylyrics"
    # The unit quotes the helper path (spaces), and systemd expands % specifiers in it:
    # escape a literal % as %% for systemd, and \, & and the # delimiter for sed itself.
    PREFIX_UNIT="${PREFIX//\\/\\\\}"
    PREFIX_UNIT="${PREFIX_UNIT//&/\\&}"
    PREFIX_UNIT="${PREFIX_UNIT//#/\\#}"
    PREFIX_UNIT="${PREFIX_UNIT//%/%%}"
    sed "s#@PREFIX@#$PREFIX_UNIT#g" "$SCRIPT_DIR/packaging/lovelylyrics.service" > "$UNIT"
    systemctl --user daemon-reload
    systemctl --user enable lovelylyrics.service >/dev/null
    systemctl --user restart lovelylyrics.service
    sleep 1
    if systemctl --user is-active --quiet lovelylyrics.service; then
        echo "The helper is running (systemd user service 'lovelylyrics', starts with your session)."
    else
        echo "The service did not start; see: journalctl --user -u lovelylyrics -n 50" >&2
        exit 1
    fi
fi
echo "Open http://127.0.0.1:$PORT/ in your browser and play some music."
