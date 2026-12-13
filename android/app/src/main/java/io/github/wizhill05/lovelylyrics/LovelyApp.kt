package io.github.wizhill05.lovelylyrics

import android.app.Application
import android.os.Build
import android.util.Log
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.io.File
import java.security.SecureRandom

/**
 * Starts Python (Chaquopy) once per process, then on a background thread copies assets/web to
 * filesDir/web (when the installed version changed) and runs the shared helper through
 * lovelylyrics.android_main.run(webDir). See docs/ANDROID.md.
 *
 * MainActivity asks [helperState] how far start-up got, so a failure is shown on screen instead
 * of leaving the WebView black.
 */
class LovelyApp : Application() {

    companion object {
        private const val TAG = "lovelylyrics"

        lateinit var instance: LovelyApp
            private set
    }

    /**
     * Random per-launch token (32 url-safe chars). Handed to the helper via the
     * LYL_ANDROID_TOKEN env var and to this app's WebView as the `lyl_token`
     * cookie, so only our own page can open WebSockets to the helper.
     */
    val token: String = randomToken()

    /** Set when start-up fails before Python can report it (e.g. copying the page). */
    @Volatile
    private var kotlinError: String = ""

    @Volatile
    private var helperThread: Thread? = null

    override fun onCreate() {
        super.onCreate()
        instance = this
        try {
            if (!Python.isStarted()) Python.start(AndroidPlatform(this))
        } catch (t: Throwable) {
            Log.e(TAG, "Python did not start", t)
            kotlinError = "Python did not start: ${t.message}\n\n${Log.getStackTraceString(t)}"
            return
        }
        startHelper()
    }

    /** Starts the helper thread unless it is already running. Safe to call again after a failure. */
    @Synchronized
    fun startHelper() {
        if (helperThread?.isAlive == true || !Python.isStarted()) return
        kotlinError = ""
        helperThread = Thread({
            try {
                ensureWebCopied()
                runHelper()
            } catch (t: Throwable) {
                Log.e(TAG, "failed to start helper", t)
                kotlinError = "${t.javaClass.simpleName}: ${t.message}\n\n${Log.getStackTraceString(t)}"
            }
        }, "lovelylyrics-helper").apply { start() }
    }

    /** (phase, detail): idle | starting | running | failed | stopped. */
    fun helperState(): Pair<String, String> {
        if (kotlinError.isNotEmpty()) return "failed" to kotlinError
        if (!Python.isStarted()) return "idle" to ""
        return try {
            val st = Python.getInstance().getModule("lovelylyrics.android_main").callAttr("state").asList()
            val phase = st[0].toString()
            if ((phase == "failed" || phase == "stopped") && helperThread?.isAlive == true) {
                "starting" to "" // the thread is still on its way out
            } else {
                phase to st[1].toString()
            }
        } catch (t: Throwable) {
            "idle" to ""
        }
    }

    /** The last lines of the helper's log, for the error screen. */
    fun helperLogTail(): String = try {
        Python.getInstance().getModule("lovelylyrics.android_main").callAttr("log_tail", 40).toString()
    } catch (t: Throwable) {
        ""
    }

    private fun runHelper() {
        val py = Python.getInstance()
        val environ = py.getModule("os").get("environ")!!
        fun setEnv(name: String, value: String) {
            environ.callAttr("__setitem__", name, value)
        }

        val dataDir = File(filesDir, "data")
        val cache = File(cacheDir, "lovelylyrics")
        val configDir = File(filesDir, "config")
        val appDir = File(filesDir, "app")
        listOf(dataDir, cache, configDir, appDir).forEach { it.mkdirs() }

        setEnv("LYL_DATA_DIR", dataDir.absolutePath)
        setEnv("LYL_CACHE_DIR", cache.absolutePath)
        setEnv("LYL_CONFIG_DIR", configDir.absolutePath)
        setEnv("LYL_APP_DIR", appDir.absolutePath)
        setEnv("LYL_ANDROID_TOKEN", token)

        val webDir = File(filesDir, "web")
        Log.i(TAG, "starting helper (web dir: ${webDir.absolutePath})")
        // A plain String: a Kotlin List would reach Python as a java.util.List, which argparse
        // cannot iterate (that was the black screen in the first preview).
        py.getModule("lovelylyrics.android_main").callAttr("run", webDir.absolutePath)
        Log.i(TAG, "helper exited")
    }

    /** Copy assets/web into filesDir/web when versionCode/lastUpdateTime changed. */
    private fun ensureWebCopied() {
        val info = packageManager.getPackageInfo(packageName, 0)
        @Suppress("DEPRECATION")
        val versionCode = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            info.longVersionCode
        } else {
            info.versionCode.toLong()
        }
        val stamp = "$versionCode|${info.lastUpdateTime}"
        val marker = File(filesDir, ".web-version")
        val destWeb = File(filesDir, "web")
        val stored = try {
            if (marker.isFile) marker.readText().trim() else ""
        } catch (e: Exception) {
            ""
        }
        if (stored == stamp && File(destWeb, "index.html").isFile) return

        Log.i(TAG, "copying web assets to ${destWeb.absolutePath}")
        destWeb.deleteRecursively()
        destWeb.mkdirs()
        copyAssetDir("web", destWeb)
        if (!File(destWeb, "index.html").isFile) {
            throw IllegalStateException("the lyrics page is missing from the app (assets/web/index.html)")
        }
        marker.writeText(stamp)
    }

    private fun copyAssetDir(assetPath: String, destDir: File) {
        val children = try {
            assets.list(assetPath)
        } catch (e: Exception) {
            null
        }
        if (children.isNullOrEmpty()) {
            // assets.list() returns null/empty for a file: copy it.
            destDir.parentFile?.mkdirs()
            assets.open(assetPath).use { input ->
                destDir.outputStream().use { output -> input.copyTo(output) }
            }
            return
        }
        destDir.mkdirs()
        for (name in children) {
            copyAssetDir("$assetPath/$name", File(destDir, name))
        }
    }
}

private fun randomToken(): String {
    val alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    val random = SecureRandom()
    return CharArray(32) { alphabet[random.nextInt(alphabet.length)] }.concatToString()
}
