#!/usr/bin/env bash
# Runs on a GitHub Actions emulator: installs the app (and the fake test player when built),
# walks through first run, and saves screenshots, logcat and the helper's state to android/ci/out.
set -x
OUT=android/ci/out
mkdir -p "$OUT"
PKG=io.github.wizhill05.lovelylyrics
APP=android/app/build/outputs/apk/debug/app-debug.apk
PLAYER=android/testplayer/build/outputs/apk/debug/testplayer-debug.apk
shot() { adb exec-out screencap -p > "$OUT/$1.png"; }
ui() { adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1 && adb shell cat /sdcard/ui.xml > "$OUT/$1.xml"; }

adb shell getprop ro.build.version.release
adb install -r -g "$APP" || exit 1
[ -f "$PLAYER" ] && adb install -r -g "$PLAYER"
adb logcat -c

# 1) first run, no notification access yet
adb shell am start -W -n "$PKG/.MainActivity"
sleep 10; shot 1-first-run; ui 1-first-run

# 2) grant notification access the way Settings would, then reopen
adb shell cmd notification allow_listener "$PKG/$PKG.MediaListener"
adb shell settings get secure enabled_notification_listeners
adb shell am force-stop "$PKG"
adb shell am start -W -n "$PKG/.MainActivity"
for t in 5 15 30 60; do sleep $([ $t = 5 ] && echo 5 || echo $(( t / 2 ))); shot "2-granted-${t}s"; done
ui 2-granted

# 3) start the fake player, then come back to the app
if [ -f "$PLAYER" ]; then
  adb shell pm grant io.github.wizhill05.lovelylyrics.testplayer android.permission.POST_NOTIFICATIONS || true
  adb shell am start -W -n io.github.wizhill05.lovelylyrics.testplayer/.PlayerActivity
  sleep 5
  adb shell am start -W -n "$PKG/.MainActivity"
  sleep 25; shot 3-playing; ui 3-playing
  adb shell dumpsys media_session | head -80 > "$OUT/media_session.txt"
fi

# 4) sharing on the local network: switch it on the way the settings panel saves it, restart,
#    then open the link from the runner (through adb forward) as another device would
KEY=ci2test3ab
printf '{"on": true, "key": "%s"}' "$KEY" | adb shell "run-as $PKG sh -c 'mkdir -p files/data && cat > files/data/lan.json && cat files/data/lan.json'"
adb shell am force-stop "$PKG"
adb shell am start -W -n "$PKG/.MainActivity"
sleep 20
adb forward tcp:47524 tcp:47524
{
  echo "--- without the key"; curl --noproxy '*' -si http://127.0.0.1:47524/ | head -3
  echo "--- /join/<key>"; curl --noproxy '*' -si "http://127.0.0.1:47524/join/$KEY" | head -8
  echo "--- with the cookie"; curl --noproxy '*' -si -b "lyl_lan=$KEY" http://127.0.0.1:47524/ | head -12
  echo "--- listening sockets"; adb shell "cat /proc/net/tcp | grep -i ':B9A4 '"
} > "$OUT/lan.txt" 2>&1
shot 4-lan-on

adb shell run-as "$PKG" sh -c 'ls -laR files | head -100' > "$OUT/files.txt" 2>&1
adb shell "run-as $PKG sh -c 'echo GET / | toybox nc 127.0.0.1 47523 | head -5'" > "$OUT/helper-http.txt" 2>&1
adb logcat -d > "$OUT/logcat.txt"
grep -E "lovelylyrics|python|chaquopy|AndroidRuntime|testplayer|chromium|WebView" "$OUT/logcat.txt" > "$OUT/logcat-app.txt"
exit 0
