# lovelylyrics on Android

The Android app is the desktop app, packed into an APK:

* **The lyrics page is the same `web/` folder** the desktop helper serves, shown in a full-screen
  WebView. Same themes, same chips, same timing panel: nothing is re-drawn natively.
* **The helper is the same Python package (`helper/lovelylyrics`)**, run inside the app with
  [Chaquopy](https://chaquo.com/chaquopy/) (MIT, Python 3.13). Lyrics lookup, the lyrics store,
  timing offsets, settings and the WebSocket protocol are shared code.
* **Only "what is playing" is Android-specific.** Like `media_windows.py` (GSMTC) and
  `media_macos.py`, `media_android.py` is an in-process media source. Its data comes from a small
  Kotlin class that reads Android's media sessions (`MediaSessionManager.getActiveSessions`), which
  needs the user to grant *notification access* once.

The helper listens on 127.0.0.1:47523 inside the phone, as on desktop. Android does not let apps
read `/proc/net/tcp`, so the desktop "same user" check cannot work there; instead the app makes a
random token per launch, gives it to the helper (`LYL_ANDROID_TOKEN`) and to its own WebView as a
cookie, and the helper only accepts page WebSockets that carry that cookie. Other apps on the phone
cannot read the WebView's cookies.

## Showing the lyrics on another screen

Settings (gear chip) → *Show on another screen* → *Share on this Wi-Fi* makes the helper also listen
on `0.0.0.0:47524`, so a browser on another device on the same Wi-Fi can open the link shown there
(`http://<phone's Wi-Fi address>:47524/join/<key>`) and follow the phone in sync. It is the same
shared helper code as on desktop; see "Sharing on the local network" in SECURITY.md. Nothing
Android-specific is needed: `INTERNET` covers listening, and the network security config only
governs the app's own outgoing requests. The phone keeps serving while the app runs; Android may
pause or kill a backgrounded app, so keep lovelylyrics open (it keeps the screen on) for long
sessions.

## Layout

```
android/                  Gradle project (Kotlin app module: android/app)
  app/src/main/java/io/github/wizhill05/lovelylyrics/
    LovelyApp.kt          Application: starts Python + the helper thread once per process
    MainActivity.kt       full-screen WebView; asks for notification access when missing
    MediaListener.kt      NotificationListenerService (needed to read media sessions)
    MediaBridge.kt        media sessions -> tick JSON -> Python; commands from Python -> player
helper/lovelylyrics/media_android.py   the in-process media source (Python side)
web/                      packed into the APK as assets/web (copied to filesDir/web at start)
```

Chaquopy packs `helper/` (the `lovelylyrics` package) as the app's Python source.

## Contract between Kotlin and Python

All messages are JSON strings in the formats documented at the top of `media_windows.py`.

**Kotlin -> Python:** `Python.getInstance().getModule("lovelylyrics.media_android").callAttr("push", json)`

* a tick: `{"type": "tick", "id": "and-<16 hex>", "player": "android:<package name>",
  "info": {"status": "Playing"|"Paused"|"Stopped", "position": <ns>, "length": <ns>, "title": ...,
  "artist": ..., "artists": [...], "album": ..., "cover": "file:///...jpg" or "", "url": ""}}`
* nothing playing: `{"type": "tick", "id": ""}`
* a command answer: `{"type": "cmd_result", "ok": bool, "action": <cmd>, "seq": <seq>, "error": <str>}`

`push` may be called from any thread, before the helper is up (then it is dropped; the helper asks
for a `sync` when its source starts). Kotlin pushes on every session/metadata/state change and once a
second while something plays; the Python side de-duplicates with `media_windows.tick_due`.

**Python -> Kotlin:** `jclass("io.github.wizhill05.lovelylyrics.MediaBridge").command(json)`
(a `@JvmStatic` method), `json` = `{"cmd": "play"|"pause"|"next"|"previous"|"seek"|"sync",
"player": ..., "posMs": ..., "seq": ...}`. Kotlin runs it on the main thread and answers with a
`cmd_result` push (none for `sync`; `sync` re-pushes the current tick).

`media_android.py` must import on desktop too (the `java` module only exists under Chaquopy), so
`from java import jclass` happens inside the call, and the tests use a fake.

**Starting the helper** (LovelyApp, on a background thread, once per process):

```
os.environ: LYL_DATA_DIR=<filesDir>/data  LYL_CACHE_DIR=<cacheDir>/lovelylyrics
            LYL_CONFIG_DIR=<filesDir>/config  LYL_APP_DIR=<filesDir>/app
            LYL_ANDROID_TOKEN=<32 random url-safe chars>
lovelylyrics.server.main(["--web-dir", "<filesDir>/web"])
```

`media.pick_source` picks `media_android.AndroidMediaSource` when `sys.getandroidapilevel` exists
(or `sys.platform == "android"`, Python 3.13+).

## Building

```
cd android && ./gradlew assembleDebug     # -> android/app/build/outputs/apk/debug/app-debug.apk
```

Needs JDK 17 and the Android SDK (`ANDROID_HOME` or `android/local.properties` `sdk.dir=`).
