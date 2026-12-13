package io.github.wizhill05.lovelylyrics

import android.content.ComponentName
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import android.util.Log

/**
 * Exists only so the app may call MediaSessionManager.getActiveSessions()
 * (Android requires the caller to be an enabled notification listener).
 * Nothing is read from notifications themselves.
 *
 * Detection is not only started from onListenerConnected: when the app
 * process starts (reboot, process death) the system does not always rebind
 * an already-enabled listener, so onCreate also starts MediaBridge and a
 * disconnect asks the system to rebind.
 */
class MediaListener : NotificationListenerService() {

    override fun onCreate() {
        super.onCreate()
        Log.i(TAG, "notification listener created")
        MediaBridge.ensureStarted(applicationContext)
    }

    override fun onListenerConnected() {
        super.onListenerConnected()
        Log.i(TAG, "notification listener connected")
        MediaBridge.ensureStarted(applicationContext)
    }

    override fun onListenerDisconnected() {
        Log.i(TAG, "notification listener disconnected; requesting rebind")
        super.onListenerDisconnected()
        requestRebind()
        MediaBridge.ensureStarted(applicationContext)
    }

    override fun onDestroy() {
        Log.i(TAG, "notification listener destroyed")
        super.onDestroy()
    }

    private fun requestRebind() {
        try {
            NotificationListenerService.requestRebind(
                ComponentName(this, MediaListener::class.java)
            )
        } catch (e: Exception) {
            Log.w(TAG, "requestRebind failed", e)
        }
    }

    override fun onNotificationPosted(sbn: StatusBarNotification?) {
        // Intentionally empty: media sessions are read via MediaSessionManager.
    }

    override fun onNotificationRemoved(sbn: StatusBarNotification?) {
        // Intentionally empty.
    }

    companion object {
        private const val TAG = "lovelylyrics.media"
    }
}
