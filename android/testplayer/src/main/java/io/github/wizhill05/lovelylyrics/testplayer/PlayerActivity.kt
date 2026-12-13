package io.github.wizhill05.lovelylyrics.testplayer

import android.app.Activity
import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.util.Log
import android.view.Gravity
import android.widget.TextView

/**
 * Thin launcher for [PlayerService]: its only job is to start the foreground
 * service that owns the fake MediaSession, so the session stays active and
 * PLAYING after this activity goes to the background.
 *
 *   adb shell am start -n io.github.wizhill05.lovelylyrics.testplayer/.PlayerActivity
 *   adb shell am start -n io.github.wizhill05.lovelylyrics.testplayer/.PlayerActivity --es action pause
 *
 * Supported `--es action` values: play/resume, pause, skip/next,
 * previous, seek (with `--el posMs <ms>`), stop.
 */
class PlayerActivity : Activity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val label = TextView(this).apply {
            text = "lovelylyrics test player\n\n" +
                "Never Gonna Give You Up\nRick Astley\nWhenever You Need Somebody\n\n" +
                "(fake MediaSession runs in a foreground service)"
            textSize = 18f
            setTextColor(Color.WHITE)
            gravity = Gravity.CENTER
            setBackgroundColor(Color.rgb(24, 24, 24))
            setPadding(48, 48, 48, 48)
        }
        setContentView(label)
        handleIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIntent(intent)
    }

    private fun handleIntent(intent: Intent?) {
        val action = intent?.getStringExtra(PlayerService.EXTRA_ACTION)
        val posMs = intent?.getLongExtra(PlayerService.EXTRA_POS_MS, -1L) ?: -1L
        Log.i(
            PlayerService.TAG,
            "PlayerActivity started action=${action ?: "(play)"}" +
                if (posMs >= 0L) " posMs=$posMs" else ""
        )

        val serviceIntent = Intent(this, PlayerService::class.java)
        if (action != null) {
            serviceIntent.putExtra(PlayerService.EXTRA_ACTION, action)
        }
        if (posMs >= 0L) {
            serviceIntent.putExtra(PlayerService.EXTRA_POS_MS, posMs)
        }
        try {
            startForegroundService(serviceIntent)
        } catch (e: Exception) {
            Log.w(PlayerService.TAG, "startForegroundService failed, trying startService", e)
            try {
                startService(serviceIntent)
            } catch (fallbackError: Exception) {
                Log.w(PlayerService.TAG, "startService failed too", fallbackError)
            }
        }
    }
}
