package io.github.wizhill05.lovelylyrics

import android.content.ComponentName
import android.content.Context
import android.graphics.Bitmap
import android.media.MediaMetadata
import android.media.session.MediaController
import android.media.session.MediaSession
import android.media.session.MediaSessionManager
import android.media.session.PlaybackState
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import com.chaquo.python.Python
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.security.MessageDigest
import java.util.concurrent.Executors

/**
 * Android media sessions -> tick JSON -> Python (lovelylyrics.media_android.push),
 * and Python commands -> player transport controls (see docs/ANDROID.md).
 *
 * All session/callback state is touched on the main thread; JSON is built and
 * pushed to Python on a single background executor thread.
 */
object MediaBridge {

    private const val TAG = "lovelylyrics.MediaBridge"

    private val executor = Executors.newSingleThreadExecutor { runnable ->
        Thread(runnable, "lovelylyrics-media")
    }
    private val mainHandler = Handler(Looper.getMainLooper())

    @Volatile
    private var appContext: Context? = null

    @Volatile
    private var started = false

    @Volatile
    private var controllers: List<MediaController> = emptyList()

    // Main-thread only (syncControllers posts there).
    private val registeredCallbacks =
        mutableMapOf<MediaSession.Token, Pair<MediaController, MediaController.Callback>>()
    private var sessionsListener: MediaSessionManager.OnActiveSessionsChangedListener? = null

    // Executor-thread only (buildTickJson).
    private var lastCoverId: String? = null
    private var lastCoverUri: String = ""

    private val ticker = object : Runnable {
        override fun run() {
            scheduleTickPush()
        }
    }

    /** Called when the notification listener connects. Safe to call repeatedly. */
    fun start(context: Context) {
        appContext = context.applicationContext
        started = true
        mainHandler.post { refreshSessions() }
    }

    // ------------------------------------------------------------------
    // Sessions

    private fun refreshSessions() {
        val ctx = appContext ?: return
        val manager = ctx.getSystemService(MediaSessionManager::class.java) ?: return
        val component = ComponentName(ctx, MediaListener::class.java)

        if (sessionsListener == null) {
            val listener = MediaSessionManager.OnActiveSessionsChangedListener { sessions ->
                syncControllers(sessions ?: emptyList())
            }
            sessionsListener = listener
            try {
                manager.addOnActiveSessionsChangedListener(listener, component, mainHandler)
            } catch (e: Exception) {
                Log.w(TAG, "addOnActiveSessionsChangedListener failed", e)
            }
        }

        val sessions = try {
            manager.getActiveSessions(component)
        } catch (e: Exception) {
            Log.w(TAG, "getActiveSessions failed", e)
            null
        }
        syncControllers(sessions ?: emptyList())
    }

    private fun syncControllers(list: List<MediaController>) {
        val tokens = list.map { it.sessionToken }.toSet()

        val iterator = registeredCallbacks.entries.iterator()
        while (iterator.hasNext()) {
            val entry = iterator.next()
            if (entry.key !in tokens) {
                try {
                    entry.value.first.unregisterCallback(entry.value.second)
                } catch (e: Exception) {
                    Log.w(TAG, "unregisterCallback failed", e)
                }
                iterator.remove()
            }
        }

        controllers = list

        for (controller in list) {
            val token = controller.sessionToken
            if (token in registeredCallbacks) continue
            val callback = object : MediaController.Callback() {
                override fun onMetadataChanged(metadata: MediaMetadata?) {
                    onSessionChanged()
                }

                override fun onPlaybackStateChanged(state: PlaybackState?) {
                    onSessionChanged()
                }

                override fun onSessionDestroyed() {
                    onSessionChanged()
                }
            }
            try {
                controller.registerCallback(callback, mainHandler)
                registeredCallbacks[token] = controller to callback
            } catch (e: Exception) {
                Log.w(TAG, "registerCallback failed", e)
            }
        }

        onSessionChanged()
    }

    private fun onSessionChanged() {
        scheduleTickPush()
    }

    /**
     * Push the current tick now, and keep pushing once a second while something
     * is playing (the Python side de-duplicates with tick_due).
     */
    private fun scheduleTickPush() {
        executor.execute {
            try {
                pushToPython(buildTickJson())
            } catch (e: Exception) {
                Log.w(TAG, "building tick failed", e)
            }
        }
        mainHandler.removeCallbacks(ticker)
        val current = pickController(controllers)
        if (current?.playbackState?.state == PlaybackState.STATE_PLAYING) {
            mainHandler.postDelayed(ticker, 1000L)
        }
    }

    // ------------------------------------------------------------------
    // Tick building

    private fun pickController(list: List<MediaController>): MediaController? {
        val playing = list.firstOrNull {
            it.playbackState?.state == PlaybackState.STATE_PLAYING
        }
        if (playing != null) return playing
        return list.firstOrNull { controller ->
            controller.playbackState?.state == PlaybackState.STATE_PAUSED &&
                !controller.metadata
                    ?.getString(MediaMetadata.METADATA_KEY_TITLE)
                    .isNullOrBlank()
        }
    }

    private fun buildTickJson(): String {
        val controller = pickController(controllers) ?: return emptyTickJson()
        val metadata = controller.metadata ?: return emptyTickJson()

        val title = metadata.getString(MediaMetadata.METADATA_KEY_TITLE)?.trim().orEmpty()
        if (title.isEmpty()) return emptyTickJson()

        val state = controller.playbackState?.state ?: PlaybackState.STATE_NONE
        val status = when (state) {
            PlaybackState.STATE_PLAYING -> "Playing"
            PlaybackState.STATE_PAUSED,
            PlaybackState.STATE_BUFFERING,
            PlaybackState.STATE_CONNECTING -> "Paused"
            else -> "Stopped"
        }
        if (status == "Stopped") return emptyTickJson()

        val artist = (
            metadata.getString(MediaMetadata.METADATA_KEY_ARTIST)
                ?: metadata.getString(MediaMetadata.METADATA_KEY_ALBUM_ARTIST)
            )?.trim().orEmpty()
        val album = metadata.getString(MediaMetadata.METADATA_KEY_ALBUM)?.trim().orEmpty()
        val player = "android:" + controller.packageName
        val id = trackId(title, artist, album, player)

        val lengthMs = metadata.getLong(MediaMetadata.METADATA_KEY_DURATION)
        val lengthNs = if (lengthMs > 0) lengthMs * 1_000_000L else 0L

        var positionMs = controller.playbackState?.position ?: 0L
        if (status == "Playing") {
            val playbackState = controller.playbackState
            if (playbackState != null) {
                val elapsed = SystemClock.elapsedRealtime() - playbackState.lastPositionUpdateTime
                val speed = playbackState.playbackSpeed.toDouble()
                if (speed > 0) {
                    positionMs += (elapsed * speed).toLong()
                }
            }
        }
        if (positionMs < 0) positionMs = 0
        if (lengthMs > 0 && positionMs > lengthMs) positionMs = lengthMs
        val positionNs = positionMs * 1_000_000L

        val info = JSONObject()
            .put("status", status)
            .put("position", positionNs)
            .put("length", lengthNs)
            .put("title", title)
            .put("artist", artist)
            .put("artists", JSONArray(splitArtists(artist)))
            .put("album", album)
            .put("cover", coverUriFor(id, metadata))
            .put("url", "")

        return JSONObject()
            .put("type", "tick")
            .put("id", id)
            .put("player", player)
            .put("info", info)
            .toString()
    }

    private fun emptyTickJson(): String =
        JSONObject().put("type", "tick").put("id", "").toString()

    private fun trackId(title: String, artist: String, album: String, player: String): String {
        val raw = "$title|$artist|$album|$player".toByteArray(Charsets.UTF_8)
        val digest = MessageDigest.getInstance("SHA-1").digest(raw)
        val hex = digest.joinToString("") { "%02x".format(it) }
        return "and-" + hex.substring(0, 16)
    }

    private fun splitArtists(artist: String): List<String> {
        if (artist.isBlank()) return emptyList()
        val out = mutableListOf<String>()
        for (chunk in artist.split(", ")) {
            for (piece in chunk.split(" & ")) {
                for (part in piece.split(" feat. ")) {
                    val name = part.trim()
                    if (name.isNotEmpty() && name !in out) out.add(name)
                }
            }
        }
        return out
    }

    private fun coverUriFor(id: String, metadata: MediaMetadata): String {
        val bitmap = metadata.getBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART)
            ?: metadata.getBitmap(MediaMetadata.METADATA_KEY_ART)
            ?: return ""
        if (id == lastCoverId && lastCoverUri.isNotEmpty()) return lastCoverUri

        val ctx = appContext ?: return ""
        return try {
            val dir = File(ctx.cacheDir, "covers")
            dir.mkdirs()
            val file = File(dir, "$id.jpg")
            if (!file.isFile || file.length() == 0L) {
                FileOutputStream(file).use { out ->
                    bitmap.compress(Bitmap.CompressFormat.JPEG, 85, out)
                }
            }
            val uri = "file://" + file.absolutePath
            lastCoverId = id
            lastCoverUri = uri
            uri
        } catch (e: Exception) {
            Log.w(TAG, "saving cover failed", e)
            ""
        }
    }

    // ------------------------------------------------------------------
    // Python <-> Kotlin

    private fun pushToPython(json: String) {
        try {
            if (!Python.isStarted()) return
            Python.getInstance()
                .getModule("lovelylyrics.media_android")!!
                .callAttr("push", json)
        } catch (e: Exception) {
            // The module may not exist yet / the helper may not be up: drop it.
            Log.w(TAG, "push to Python failed: ${e.message}")
        }
    }

    /**
     * Called from Python (jclass) on an arbitrary thread; runs on the main
     * thread and answers with a cmd_result push (none for "sync").
     */
    @JvmStatic
    fun command(json: String) {
        mainHandler.post {
            try {
                handleCommand(json)
            } catch (e: Exception) {
                Log.e(TAG, "command handling failed", e)
            }
        }
    }

    private fun handleCommand(json: String) {
        val obj = try {
            JSONObject(json)
        } catch (e: Exception) {
            Log.w(TAG, "bad command json", e)
            return
        }
        val cmd = obj.optString("cmd", "")
        val seqValue = obj.opt("seq")
        val seq = if (seqValue == null || seqValue == JSONObject.NULL) "" else seqValue.toString()

        if (cmd == "sync") {
            scheduleTickPush()
            return
        }

        val player = obj.optString("player", "")
        val posMs = obj.optLong("posMs", 0L)
        val target = controllers.firstOrNull { "android:" + it.packageName == player }
            ?: pickController(controllers)

        var ok = false
        var error = ""
        when {
            target == null -> error = "the player is gone"
            cmd !in COMMANDS -> error = "not supported by the player"
            else -> try {
                val controls = target.transportControls
                when (cmd) {
                    "play" -> controls.play()
                    "pause" -> controls.pause()
                    "next" -> controls.skipToNext()
                    "previous" -> controls.skipToPrevious()
                    "seek" -> controls.seekTo(posMs)
                }
                ok = true
            } catch (e: Exception) {
                Log.w(TAG, "command $cmd failed", e)
                error = e.message ?: "the player did not respond"
            }
        }

        pushResult(cmd, seq, ok, error)
        if (ok) scheduleTickPush()
    }

    private fun pushResult(action: String, seq: String, ok: Boolean, error: String) {
        val json = JSONObject()
            .put("type", "cmd_result")
            .put("ok", ok)
            .put("action", action)
            .put("seq", seq)
            .put("error", error)
            .toString()
        executor.execute {
            try {
                pushToPython(json)
            } catch (e: Exception) {
                Log.w(TAG, "pushing cmd_result failed", e)
            }
        }
    }

    private val COMMANDS = setOf("play", "pause", "next", "previous", "seek")
}
