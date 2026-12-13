#!/usr/bin/env bash
# Runs the headless browser checks: private D-Bus session, fake player, helper, Chrome.
#   tests/browser/run.sh [themes...]        e.g.  tests/browser/run.sh brat chalk classic word
# Needs: gcc + libsystemd headers, python3-dbus + python3-gi, node, Google Chrome or Chromium
# (CHROME=/path/to/chrome), and `npm install` once in tests/browser.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"

if [ -z "${LOVELYLYRICS_IN_BUS:-}" ]; then
    exec env LOVELYLYRICS_IN_BUS=1 dbus-run-session -- "$0" "$@" 2> >(grep --line-buffered -vE 'portal|dbus-daemon|Gtk-WARNING|fusermount|fuse init|pw.conf|SpiRegistry|^$' >&2)
fi

OUT="${OUT:-$ROOT/tests/out/browser}"
rm -rf "$OUT"; mkdir -p "$OUT/music" "$OUT/xdg-data" "$OUT/xdg-cache"
gcc -O2 -Wall -Wextra "$ROOT/bridge/lyric-bridge.c" -o "$OUT/lyricBridge" $(pkg-config --cflags --libs libsystemd)

# Made-up lyrics only (never real ones): a line every 1.5 s, words every ~0.3 s.
python3 - "$OUT/music" <<'PY'
import sys
words = "apple river candle orbit velvet lantern pebble meadow copper harbor willow ember".split()
for name, extra in (("song", ""), ("second", "zebra ")):
    rows = []
    for i in range(120):
        t = 1.0 + i * 1.5
        line = [extra + words[(i + k) % len(words)] for k in range(4)]
        line[-1] += "," if i % 3 == 0 else ""
        stamp = lambda s: f"{int(s // 60):02d}:{s % 60:05.2f}"
        rows.append(f"[{stamp(t)}]" + " ".join(f"<{stamp(t + j * 0.3)}>{w}" for j, w in enumerate(line)))
    open(f"{sys.argv[1]}/{name}.lrc", "w").write("\n".join(rows) + "\n")
    open(f"{sys.argv[1]}/{name}.mp3", "w").close()
PY

PORT=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
mkfifo "$OUT/player.in"
exec 3<>"$OUT/player.in"
python3 "$ROOT/tests/ref/fake_player.py" lovelyfake \
    "{\"title\":\"Made Up Song\",\"artist\":[\"Nobody Real\"],\"album\":\"Test\",\"url\":\"file://$OUT/music/song.mp3\",\"length_ms\":200000}" \
    <&3 > "$OUT/player.log" 2>&1 &
PLAYER=$!
XDG_DATA_HOME="$OUT/xdg-data" XDG_CACHE_HOME="$OUT/xdg-cache" python3 "$ROOT/helper/lovelylyrics-helper" \
    --port "$PORT" --config /nonexistent --bridge "$OUT/lyricBridge" --lyrics-dir "$OUT/lyrics" \
    --offsets-file "$OUT/offsets.json" > "$OUT/helper.log" 2>&1 &
HELPER=$!
trap 'kill $PLAYER $HELPER 2>/dev/null || true' EXIT
for _ in $(seq 50); do curl -s --noproxy '*' -o /dev/null "http://127.0.0.1:$PORT/" && break; sleep 0.1; done

cd "$HERE"
node check.mjs "$PORT" "$OUT/player.in" "$OUT/player.log" "$OUT" "${@:-brat}"
