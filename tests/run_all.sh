#!/usr/bin/env bash
# All the tests: ilovelyrics' own (vendored code), the helper's, and the headless browser checks.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
python3 -m unittest discover -s tests/ref -p 'test_*.py'
python3 -m unittest tests/test_helper.py tests/test_lan.py tests/test_offset_race.py tests/test_paths.py tests/test_cli.py tests/test_media.py \
    tests/test_media_windows.py tests/test_media_macos.py tests/test_windows_integration.py tests/test_installer.py
for f in tests/js/*.test.mjs; do [ -e "$f" ] && node "$f"; done
if [ -d tests/browser/node_modules ]; then
    [ $# -gt 0 ] || set -- brat sheet chalk classic word tunnel
    tests/browser/run.sh "$@"
else
    echo "browser checks skipped: run 'npm install' in tests/browser first"
fi
