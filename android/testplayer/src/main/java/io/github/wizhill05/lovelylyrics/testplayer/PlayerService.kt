package io.github.wizhill05.lovelylyrics.testplayer

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.Shader
import android.media.MediaMetadata
import android.media.session.MediaSession
import android.media.session.PlaybackState
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.SystemClock
import android.util.Log

/**
 * Foreground service (type mediaPlayback) that owns a fake, always-reported
 * [MediaSession]: "Never Gonna Give You Up" by Rick Astley, PLAYING with a
 * real-time advancing position, but no audio. It exists so androidTest /
 * emulator runs can exercise lovelylyrics' song detection without a real
 * music app:
 *
 *   adb shell am start -n io.github.wizhill05.lovelylyrics.testplayer/.PlayerActivity
 *   adb shell am start -n io.github.wizhill05.lovelylyrics.testplayer/.PlayerActivity --es action pause
 *
 * The session lives here (not in the activity), so it stays active and
 * PLAYING while the activity is in the background. Transport commands from
 * other apps (play/pause/seek/skip) are logged with tag "testplayer" and
 * update the playback state, so CI can assert a command arrived.
 * Main thread only: the session callback is delivered on [handler].
 */
class PlayerService : Service() {

    private val handler = Handler(Looper.getMainLooper())
    private lateinit var session: MediaSession

    private var isPlaying = true
    private var basePositionMs = 0L
    private var anchorElapsedMs = SystemClock.elapsedRealtime()

    private val ticker = object : Runnable {
        override fun run() {
            if (isPlaying) {
                publishState()
                handler.postDelayed(this, TICK_MS)
            }
        }
    }

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()

        session = MediaSession(applicationContext, TAG)
        session.setCallback(callback, handler)
        session.setFlags(
            MediaSession.FLAG_HANDLES_MEDIA_BUTTONS or
                MediaSession.FLAG_HANDLES_TRANSPORT_CONTROLS
        )
        session.setMetadata(buildMetadata())
        session.setActive(true)
        isPlaying = true
        basePositionMs = 0L
        anchorElapsedMs = SystemClock.elapsedRealtime()
        publishState()
        Log.i(TAG, "fake MediaSession created and active: playing $TITLE by $ARTIST")
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // Must be called promptly after startForegroundService(), before
        // doing anything else that could take time.
        startForegroundWithNotification()

        val action = intent?.getStringExtra(EXTRA_ACTION) ?: intent?.action
        val posMs = intent?.getLongExtra(EXTRA_POS_MS, -1L) ?: -1L
        if (action != null) {
            handleAction(action, posMs)
        }
        restartTicker()
        return START_STICKY
    }

    override fun onDestroy() {
        handler.removeCallbacks(ticker)
        try {
            session.setActive(false)
            session.release()
        } catch (e: Exception) {
            Log.w(TAG, "releasing MediaSession failed", e)
        }
        Log.i(TAG, "PlayerService destroyed, MediaSession released")
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    // ------------------------------------------------------------------
    // Foreground notification

    private fun createNotificationChannel() {
        val manager = getSystemService(NotificationManager::class.java) ?: return
        val channel = NotificationChannel(
            CHANNEL_ID,
            "Test player playback",
            NotificationManager.IMPORTANCE_LOW
        )
        manager.createNotificationChannel(channel)
    }

    private fun buildNotification(): Notification {
        val openActivity = PendingIntent.getActivity(
            this,
            0,
            Intent(this, PlayerActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        return Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_media_play)
            .setContentTitle(TITLE)
            .setContentText("$ARTIST - $ALBUM")
            .setContentIntent(openActivity)
            .setOngoing(true)
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .build()
    }

    private fun startForegroundWithNotification() {
        val notification = buildNotification()
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(
                    NOTIFICATION_ID,
                    notification,
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK
                )
            } else {
                startForeground(NOTIFICATION_ID, notification)
            }
        } catch (e: Exception) {
            // E.g. POST_NOTIFICATIONS denied on API 33+: startForeground does
            // not throw for that (the notification is just not shown), but
            // never let notification trouble kill the fake session.
            Log.w(TAG, "startForeground failed", e)
        }
    }

    // ------------------------------------------------------------------
    // Playback state

    private fun currentPositionMs(): Long {
        if (!isPlaying) return basePositionMs
        val raw = basePositionMs + (SystemClock.elapsedRealtime() - anchorElapsedMs)
        if (raw < 0L) return 0L
        // Loop the fake track so a long emulator run stays PLAYING.
        return if (raw >= DURATION_MS) raw % DURATION_MS else raw
    }

    private fun publishState() {
        val now = SystemClock.elapsedRealtime()
        val position = currentPositionMs()
        basePositionMs = position
        anchorElapsedMs = now
        val state = PlaybackState.Builder()
            .setState(
                if (isPlaying) PlaybackState.STATE_PLAYING else PlaybackState.STATE_PAUSED,
                position,
                if (isPlaying) 1.0f else 0.0f,
                now
            )
            .setActions(
                PlaybackState.ACTION_PLAY or
                    PlaybackState.ACTION_PAUSE or
                    PlaybackState.ACTION_PLAY_PAUSE or
                    PlaybackState.ACTION_SEEK_TO or
                    PlaybackState.ACTION_SKIP_TO_NEXT or
                    PlaybackState.ACTION_SKIP_TO_PREVIOUS or
                    PlaybackState.ACTION_STOP
            )
            .build()
        session.setPlaybackState(state)
    }

    private fun restartTicker() {
        handler.removeCallbacks(ticker)
        if (isPlaying) {
            handler.postDelayed(ticker, TICK_MS)
        }
    }

    private fun setPlaying(playing: Boolean) {
        // Freeze/advance the anchor first, then flip the speed.
        basePositionMs = currentPositionMs()
        anchorElapsedMs = SystemClock.elapsedRealtime()
        isPlaying = playing
        publishState()
        restartTicker()
    }

    private fun seekTo(posMs: Long) {
        basePositionMs = posMs.coerceIn(0L, DURATION_MS)
        anchorElapsedMs = SystemClock.elapsedRealtime()
        publishState()
    }

    // ------------------------------------------------------------------
    // Commands (transport callbacks and `am start --es action ...` alike)

    private fun handleAction(action: String, posMs: Long) {
        when (action.lowercase()) {
            "pause" -> performPause("intent action=pause")
            "play", "resume" -> performPlay("intent action=$action")
            "skip", "next", "skip_to_next", "skipToNext" -> performSkipToNext("intent action=$action")
            "previous", "skip_to_previous", "skipToPrevious" ->
                performSkipToPrevious("intent action=$action")
            "seek" -> performSeek(if (posMs >= 0L) posMs else currentPositionMs(), "intent action=seek")
            "stop" -> performStop("intent action=stop")
            else -> Log.i(TAG, "unknown action '$action' ignored")
        }
    }

    private fun performPlay(source: String) {
        Log.i(TAG, "onPlay command received ($source): playing")
        setPlaying(true)
    }

    private fun performPause(source: String) {
        Log.i(TAG, "onPause command received ($source): paused")
        setPlaying(false)
    }

    private fun performSeek(posMs: Long, source: String) {
        Log.i(TAG, "onSeekTo command received ($source): posMs=$posMs")
        seekTo(posMs)
    }

    private fun performSkipToNext(source: String) {
        Log.i(TAG, "onSkipToNext command received ($source): restarting track")
        seekTo(0L)
        if (!isPlaying) setPlaying(true)
    }

    private fun performSkipToPrevious(source: String) {
        Log.i(TAG, "onSkipToPrevious command received ($source): restarting track")
        seekTo(0L)
    }

    private fun performStop(source: String) {
        Log.i(TAG, "onStop command received ($source): paused and stopping service")
        setPlaying(false)
        stopSelf()
    }

    private val callback = object : MediaSession.Callback() {
        override fun onPlay() {
            performPlay("transportControls")
        }

        override fun onPause() {
            performPause("transportControls")
        }

        override fun onSeekTo(pos: Long) {
            performSeek(pos, "transportControls")
        }

        override fun onSkipToNext() {
            performSkipToNext("transportControls")
        }

        override fun onSkipToPrevious() {
            performSkipToPrevious("transportControls")
        }

        override fun onStop() {
            performStop("transportControls")
        }
    }

    // ------------------------------------------------------------------
    // Metadata / album art

    private fun buildMetadata(): MediaMetadata {
        return MediaMetadata.Builder()
            .putString(MediaMetadata.METADATA_KEY_TITLE, TITLE)
            .putString(MediaMetadata.METADATA_KEY_DISPLAY_TITLE, TITLE)
            .putString(MediaMetadata.METADATA_KEY_ARTIST, ARTIST)
            .putString(MediaMetadata.METADATA_KEY_ALBUM, ALBUM)
            .putLong(MediaMetadata.METADATA_KEY_DURATION, DURATION_MS)
            .putBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART, gradientAlbumArt())
            .build()
    }

    /** A generated 512x512 colourful gradient (diagonal rainbow + a disc). */
    private fun gradientAlbumArt(): Bitmap {
        val size = 512
        val bitmap = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(bitmap)

        val gradientPaint = Paint().apply {
            shader = LinearGradient(
                0f, 0f, size.toFloat(), size.toFloat(),
                intArrayOf(
                    Color.rgb(232, 65, 66),
                    Color.rgb(242, 151, 43),
                    Color.rgb(247, 213, 68),
                    Color.rgb(64, 180, 92),
                    Color.rgb(43, 120, 228),
                    Color.rgb(124, 77, 199)
                ),
                null,
                Shader.TileMode.CLAMP
            )
        }
        canvas.drawRect(0f, 0f, size.toFloat(), size.toFloat(), gradientPaint)

        val discPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.argb(220, 20, 20, 20)
        }
        canvas.drawCircle(size / 2f, size / 2f, size / 4f, discPaint)

        val holePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
        }
        canvas.drawCircle(size / 2f, size / 2f, size / 16f, holePaint)
        return bitmap
    }

    companion object {
        const val TAG = "testplayer"
        const val EXTRA_ACTION = "action"
        const val EXTRA_POS_MS = "posMs"

        private const val CHANNEL_ID = "testplayer_playback"
        private const val NOTIFICATION_ID = 1
        private const val TICK_MS = 1_000L

        private const val TITLE = "Never Gonna Give You Up"
        private const val ARTIST = "Rick Astley"
        private const val ALBUM = "Whenever You Need Somebody"
        private const val DURATION_MS = 213_000L
    }
}
