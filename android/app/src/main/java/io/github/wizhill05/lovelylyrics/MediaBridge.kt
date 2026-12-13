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
import android.service.notification.NotificationListenerService
import android.util.Log
import com.chaquo.python.Python
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.security.MessageDigest
import java.util.concurrent.Executors
import kotlin.math.max

/**
 * Android media sessions -> tick JSON -> Python (lovelylyrics.media_android.push),
 * and Python commands -> player transport controls (see docs/ANDROID.md).
 *
 * Threading: the controller list, the callback registry and the tick scheduling
 * are main-thread only. JSON is built and pushed to Python on a single
 * background executor thread, from a controller snapshot captured on the main
 * thread (MediaController's own metadata/state are safe to read from there).
 *
 * Starting: detection must work even when this process starts after the
 * notification listener was already bound elsewhere (reboot, process death):
 * the listener service may never reconnect on its own in that case, so
 * [ensureStarted] (called from the listener's onCreate/onListenerConnected and
 * available to MainActivity.onResume) refreshes immediately and, when
 * getActiveSessions() fails with a SecurityException because the listener is
 * not bound yet, asks the system to rebind it and retries with backoff.
 */
object MediaBridge {

    private const val TAG = "lovelylyrics.media"
    private const val MAX_COVER_DIMENSION_PX = 512
    private const val MAX_COVER_FILES = 20
    private const val RESYNC_MS = 30_000L
    private const val MAX_RETRY_MS = 30_000L
    private const val TICK_INTERVAL_MS = 1_000L

    private val executor = Executors.newSingleThreadExecutor { runnable ->
        Thread(runnable, "lovelylyrics-media")
    }
    private val mainHandler = Handler(Looper.getMainLooper())

    @Volatile
    private var appContext: Context? = null

    @Volatile
    private var started = false

    // Main-thread only below (refresh/sync/callbacks all run on mainHandler).
    private var controllers: List<MediaController> = emptyList()
    private val registeredCallbacks =
        mutableMapOf<MediaSession.Token, Pair<MediaController, MediaController.Callback>>()
    private var sessionsListener: MediaSessionManager.OnActiveSessionsChangedListener? = null
    private var retryAttempt = 0
    private val lastObservedState = mutableMapOf<MediaSession.Token, Int>()
    private val lastStateChangeAt = mutableMapOf<MediaSession.Token, Long>()

    // Executor-thread only (coverUriFor / pushToPython).
    private var lastCoverId: String? = null
    private var lastCoverUri: String = ""
    private var lastLoggedTickKey: String? = null

    private val refreshRunnable = Runnable { refreshSessions() }

    private val ticker = object : Runnable {
        override fun run() {
            scheduleTickPush()
        }
    }

    /** Called when the notification listener connects. Safe to call repeatedly. */
    @JvmStatic
    fun start(context: Context) {
        appContext = context.applicationContext
        started = true
        // Coalesce repeated calls (onCreate + onListenerConnected + onResume):
        // exactly one refresh is ever pending.
        mainHandler.removeCallbacks(refreshRunnable)
        mainHandler.post(refreshRunnable)
    }

    /**
     * Make sure session detection is running. MainActivity can call this from
     * onResume: if the listener is enabled but not currently bound (the
     * process started after a reboot / process death), this rebinds it and
     * retries instead of silently never seeing any player.
     */
    @JvmStatic
    fun ensureStarted(context: Context) {
        start(context)
    }

    // ------------------------------------------------------------------
    // Sessions

    private fun refreshSessions() {
        try {
            refreshSessionsInternal()
        } catch (e: SecurityException) {
            Log.w(TAG, "refreshSessions SecurityException (listener not bound yet?): ${e.message}", e)
            val ctx = appContext
            if (ctx != null) requestRebind(ComponentName(ctx, MediaListener::class.java))
            scheduleRetry()
        } catch (e: Exception) {
            Log.w(TAG, "refreshSessions failed; will retry", e)
            scheduleRetry()
        }
    }

    private fun refreshSessionsInternal() {
        val ctx = appContext ?: return
        val manager = ctx.getSystemService(MediaSessionManager::class.java)
        if (manager == null) {
            Log.w(TAG, "MediaSessionManager unavailable; will retry")
            scheduleRetry()
            return
        }
        val component = ComponentName(ctx, MediaListener::class.java)

        if (sessionsListener == null) {
            val listener = MediaSessionManager.OnActiveSessionsChangedListener { sessions ->
                syncControllers(sessions ?: emptyList())
            }
            try {
                manager.addOnActiveSessionsChangedListener(listener, component, mainHandler)
                // Only remember the listener once registration actually
                // succeeded: the old code stored it first, so a transient
                // SecurityException meant it was never retried for the
                // whole process lifetime.
                sessionsListener = listener
                Log.i(TAG, "registered OnActiveSessionsChangedListener")
            } catch (e: SecurityException) {
                Log.w(
                    TAG,
                    "addOnActiveSessionsChangedListener SecurityException " +
                        "(listener not enabled/bound yet); requesting rebind",
                    e
                )
                requestRebind(component)
                scheduleRetry()
                return
            } catch (e: Exception) {
                Log.w(TAG, "addOnActiveSessionsChangedListener failed; will retry", e)
                scheduleRetry()
                return
            }
        }

        val sessions = try {
            manager.getActiveSessions(component)
        } catch (e: SecurityException) {
            Log.w(
                TAG,
                "getActiveSessions SecurityException (listener not bound yet); requesting rebind",
                e
            )
            requestRebind(component)
            scheduleRetry()
            return
        } catch (e: Exception) {
            Log.w(TAG, "getActiveSessions failed; will retry", e)
            scheduleRetry()
            return
        }

        retryAttempt = 0
        syncControllers(sessions ?: emptyList())
        scheduleResync()
    }

    private fun requestRebind(component: ComponentName) {
        try {
            NotificationListenerService.requestRebind(component)
            Log.i(TAG, "requested notification listener rebind")
        } catch (e: Exception) {
            Log.w(TAG, "requestRebind failed", e)
        }
    }

    /** Exponential backoff 1s, 2s, 4s, ... capped at [MAX_RETRY_MS]. Main thread only. */
    private fun scheduleRetry() {
        val shift = retryAttempt.coerceAtMost(5)
        val delayMs = minOf(MAX_RETRY_MS, 1_000L shl shift)
        retryAttempt++
        Log.i(TAG, "session refresh retry in ${delayMs}ms (attempt $retryAttempt)")
        mainHandler.removeCallbacks(refreshRunnable)
        mainHandler.postDelayed(refreshRunnable, delayMs)
    }

    /**
     * Slow periodic re-read (30 s) as a safety net for OEMs whose session or
     * playback callbacks are missed: syncControllers is idempotent, so this
     * only ever re-registers what is missing and re-pushes the current tick.
     * Main thread only.
     */
    private fun scheduleResync() {
        mainHandler.removeCallbacks(refreshRunnable)
        mainHandler.postDelayed(refreshRunnable, RESYNC_MS)
    }

    private fun noteState(controller: MediaController) {
        val token = controller.sessionToken ?: return
        val state = controller.playbackState?.state ?: PlaybackState.STATE_NONE
        if (lastObservedState[token] != state) {
            lastObservedState[token] = state
            lastStateChangeAt[token] = SystemClock.elapsedRealtime()
        }
    }

    private fun syncControllers(list: List<MediaController>) {
        Log.i(
            TAG,
            "sessions found (${list.size}): " + if (list.isEmpty()) {
                "(none)"
            } else {
                list.joinToString(", ") { controller ->
                    val state = controller.playbackState?.state ?: PlaybackState.STATE_NONE
                    "${controller.packageName}=${stateName(state)}"
                }
            }
        )

        // Defensive copy: callers may hand us a list the system reuses.
        val snapshot = list.toList()
        val tokens = snapshot.map { it.sessionToken }.toSet()

        val iterator = registeredCallbacks.entries.iterator()
        while (iterator.hasNext()) {
            val entry = iterator.next()
            if (entry.key !in tokens) {
                try {
                    entry.value.first.unregisterCallback(entry.value.second)
                } catch (e: Exception) {
                    Log.w(TAG, "unregisterCallback failed", e)
                }
                lastObservedState.remove(entry.key)
                lastStateChangeAt.remove(entry.key)
                iterator.remove()
            }
        }

        controllers = snapshot

        for (controller in snapshot) {
            noteState(controller)
            val token = controller.sessionToken
            if (token in registeredCallbacks) continue
            val callback = object : MediaController.Callback() {
                override fun onMetadataChanged(metadata: MediaMetadata?) {
                    onSessionChanged()
                }

                override fun onPlaybackStateChanged(state: PlaybackState?) {
                    noteState(controller)
                    onSessionChanged()
                }

                override fun onSessionDestroyed() {
                    val destroyed = controller.sessionToken
                    lastObservedState.remove(destroyed)
                    lastStateChangeAt.remove(destroyed)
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

    private fun stateName(state: Int): String = when (state) {
        PlaybackState.STATE_PLAYING -> "PLAYING"
        PlaybackState.STATE_PAUSED -> "PAUSED"
        PlaybackState.STATE_BUFFERING -> "BUFFERING"
        PlaybackState.STATE_CONNECTING -> "CONNECTING"
        PlaybackState.STATE_FAST_FORWARDING -> "FAST_FORWARDING"
        PlaybackState.STATE_REWINDING -> "REWINDING"
        PlaybackState.STATE_SKIPPING_TO_NEXT -> "SKIPPING_TO_NEXT"
        PlaybackState.STATE_SKIPPING_TO_PREVIOUS -> "SKIPPING_TO_PREVIOUS"
        PlaybackState.STATE_SKIPPING_TO_QUEUE_ITEM -> "SKIPPING_TO_QUEUE_ITEM"
        PlaybackState.STATE_STOPPED -> "STOPPED"
        PlaybackState.STATE_ERROR -> "ERROR"
        else -> "NONE($state)"
    }

    /**
     * Push the current tick now, and keep pushing once a second while something
     * is playing (the Python side de-duplicates with tick_due). Main thread
     * only: the controller (and whether it is playing) is picked here and the
     * snapshot is handed to the executor, so the executor never races the
     * main thread over [controllers]. The ticker is a single shared Runnable
     * whose callbacks are always removed before re-posting, so recreating the
     * activity (or re-entering ensureStarted) can never stack up tick loops.
     */
    private fun scheduleTickPush() {
        val picked = pickController(controllers)
        val playing = picked?.playbackState?.state == PlaybackState.STATE_PLAYING
        executor.execute {
            try {
                pushToPython(buildTickJson(picked))
            } catch (e: Exception) {
                Log.w(TAG, "building tick failed", e)
            }
        }
        mainHandler.removeCallbacks(ticker)
        if (playing) {
            mainHandler.postDelayed(ticker, TICK_INTERVAL_MS)
        }
    }

    // ------------------------------------------------------------------
    // Tick building

    private fun titleOf(controller: MediaController): String {
        val metadata = controller.metadata ?: return ""
        return metadata.getString(MediaMetadata.METADATA_KEY_TITLE)?.trim().orEmpty()
            .ifEmpty { metadata.getString(MediaMetadata.METADATA_KEY_DISPLAY_TITLE)?.trim().orEmpty() }
    }

    /**
     * The session to report. Among sessions with a title: playing beats
     * paused beats buffering/connecting; within a tier the most recently
     * state-changed session wins (with the PlaybackState's own update time,
     * then list order, as tie-breaks). This matters on real phones where a
     * stale paused Spotify session and a newly playing YouTube Music session
     * coexist, and list order alone is not reliable.
     */
    private fun pickController(list: List<MediaController>): MediaController? {
        fun byRecency(): Comparator<MediaController> =
            compareBy<MediaController>(
                { lastStateChangeAt[it.sessionToken] ?: 0L },
                { it.playbackState?.lastPositionUpdateTime ?: 0L },
                { -list.indexOf(it) }
            )

        fun tier(state: Int): MediaController? =
            list.filter {
                it.playbackState?.state == state && titleOf(it).isNotEmpty()
            }.maxWithOrNull(byRecency())

        return tier(PlaybackState.STATE_PLAYING)
            ?: tier(PlaybackState.STATE_PAUSED)
            ?: tier(PlaybackState.STATE_BUFFERING)
            ?: tier(PlaybackState.STATE_CONNECTING)
    }

    private fun buildTickJson(controller: MediaController?): String {
        if (controller == null) return emptyTickJson()
        val metadata = controller.metadata ?: return emptyTickJson()

        val title = titleOf(controller)
        if (title.isEmpty()) return emptyTickJson()

        val playbackState = controller.playbackState
        val state = playbackState?.state ?: PlaybackState.STATE_NONE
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
                ?: metadata.getString(MediaMetadata.METADATA_KEY_DISPLAY_SUBTITLE)
            )?.trim().orEmpty()
        val album = metadata.getString(MediaMetadata.METADATA_KEY_ALBUM)?.trim().orEmpty()
        val player = "android:" + controller.packageName
        val id = trackId(title, artist, album, player)

        // Duration is -1/0/unknown on some players; length stays 0 then.
        val lengthMs = metadata.getLong(MediaMetadata.METADATA_KEY_DURATION)
        val lengthNs = if (lengthMs > 0) lengthMs * 1_000_000L else 0L

        var positionMs = playbackState?.position ?: 0L
        if (status == "Playing" && playbackState != null) {
            // Extrapolate from the state's anchor -- but only when the anchor
            // is real. Spotify (among others) sometimes reports
            // lastPositionUpdateTime == 0, and now - 0 would jump the
            // position straight to the end of the track.
            val lastUpdate = playbackState.lastPositionUpdateTime
            val speed = playbackState.playbackSpeed.toDouble()
            if (lastUpdate > 0L && speed > 0.0 && speed.isFinite()) {
                val elapsed = SystemClock.elapsedRealtime() - lastUpdate
                if (elapsed >= 0L) {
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

    private fun scaledCover(bitmap: Bitmap): Bitmap {
        val maxDim = max(bitmap.width, bitmap.height)
        if (maxDim <= MAX_COVER_DIMENSION_PX || maxDim <= 0) return bitmap
        val scale = MAX_COVER_DIMENSION_PX.toFloat() / maxDim.toFloat()
        val width = max(1, (bitmap.width * scale).toInt())
        val height = max(1, (bitmap.height * scale).toInt())
        return Bitmap.createScaledBitmap(bitmap, width, height, true)
    }

    /** Keep only the [MAX_COVER_FILES] most recently used covers. Executor thread. */
    private fun pruneCovers(dir: File, keep: File) {
        try {
            val files = dir.listFiles()?.filter {
                it.isFile && it.extension.equals("jpg", ignoreCase = true)
            } ?: return
            if (files.size <= MAX_COVER_FILES) return
            files.sortedByDescending { it.lastModified() }
                .drop(MAX_COVER_FILES)
                .forEach { stale ->
                    if (stale != keep) {
                        try {
                            stale.delete()
                        } catch (e: Exception) {
                            Log.w(TAG, "pruning cover ${stale.name} failed", e)
                        }
                    }
                }
        } catch (e: Exception) {
            Log.w(TAG, "pruning covers failed", e)
        }
    }

    private fun coverUriFor(id: String, metadata: MediaMetadata): String {
        val ctx = appContext ?: return ""
        try {
            val dir = File(ctx.cacheDir, "covers")
            dir.mkdirs()
            val file = File(dir, "$id.jpg")
            // A previously written cover for this track wins even if this
            // metadata update carries no bitmap (common mid-transition), and
            // only while the file really still exists (cache may be cleared).
            if (file.isFile && file.length() > 0L) {
                file.setLastModified(System.currentTimeMillis())
                val uri = "file://" + file.absolutePath
                lastCoverId = id
                lastCoverUri = uri
                return uri
            }

            val bitmap = metadata.getBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART)
                ?: metadata.getBitmap(MediaMetadata.METADATA_KEY_ART)
                ?: metadata.getBitmap(MediaMetadata.METADATA_KEY_DISPLAY_ICON)
                ?: return ""

            // Real players hand out multi-megapixel art; scale to at most
            // 512px on the long side before JPEG-encoding it to disk.
            val scaled = scaledCover(bitmap)
            val written = try {
                FileOutputStream(file).use { out ->
                    scaled.compress(Bitmap.CompressFormat.JPEG, 85, out)
                }
            } finally {
                if (scaled !== bitmap) scaled.recycle()
            }
            if (!written || !file.isFile || file.length() == 0L) {
                file.delete()
                if (lastCoverId == id) {
                    lastCoverId = null
                    lastCoverUri = ""
                }
                Log.w(TAG, "saving cover for $id failed (compress returned $written)")
                return ""
            }
            file.setLastModified(System.currentTimeMillis())
            pruneCovers(dir, file)
            val uri = "file://" + file.absolutePath
            lastCoverId = id
            lastCoverUri = uri
            return uri
        } catch (e: Exception) {
            Log.w(TAG, "saving cover failed", e)
            return ""
        }
    }

    // ------------------------------------------------------------------
    // Python <-> Kotlin

    /** Executor thread only. Returns false when the push was dropped/failed. */
    private fun pushToPython(json: String): Boolean {
        return try {
            if (!Python.isStarted()) {
                Log.w(TAG, "push to Python dropped: Python not started yet")
                return false
            }
            val module = Python.getInstance().getModule("lovelylyrics.media_android")
                ?: throw IllegalStateException("lovelylyrics.media_android module missing")
            module.callAttr("push", json)
            logTickPushedIfChanged(json)
            true
        } catch (e: Exception) {
            // The module may not exist yet / the helper may not be up: drop it.
            Log.w(TAG, "push to Python failed: ${e.message}", e)
            false
        }
    }

    /** Log a successful tick push at most once per track/status change. Executor thread only. */
    private fun logTickPushedIfChanged(json: String) {
        try {
            val obj = JSONObject(json)
            if (obj.optString("type") != "tick") return
            val id = obj.optString("id", "")
            val info = obj.optJSONObject("info")
            val status = info?.optString("status", "").orEmpty()
            val title = info?.optString("title", "").orEmpty()
            val key = "$id|$status"
            if (key != lastLoggedTickKey) {
                lastLoggedTickKey = key
                if (id.isEmpty()) {
                    Log.i(TAG, "tick pushed: nothing playing")
                } else {
                    Log.i(TAG, "tick pushed: title='$title' status=$status id=$id")
                }
            }
        } catch (e: Exception) {
            Log.w(TAG, "logging tick push failed", e)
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
            Log.i(TAG, "command from Python: sync")
            scheduleTickPush()
            return
        }

        val player = obj.optString("player", "")
        val posMs = obj.optLong("posMs", 0L)
        Log.i(TAG, "command from Python: cmd=$cmd player=$player posMs=$posMs seq=$seq")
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
