# lovelylyrics for Android

The desktop app packed into an APK: the shared `web/` page in a full-screen
WebView, and the shared Python helper (`helper/lovelylyrics`) running inside
the app via Chaquopy. See `docs/ANDROID.md` for the design and the
Kotlin↔Python contract.

Build (needs JDK 17 and the Android SDK; set `sdk.dir` in
`android/local.properties` or `ANDROID_HOME`):

    cd android && ./gradlew assembleDebug

The debug APK lands at `android/app/build/outputs/apk/debug/app-debug.apk`.

Permission note: on first launch the app asks for Android "notification
access" (`MediaListener`). Nothing is read from your notifications — it is
only how Android lets the app see which song is playing.
