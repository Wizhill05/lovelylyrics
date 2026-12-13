package io.github.wizhill05.lovelylyrics

import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import android.util.Log

/**
 * Exists only so the app may call MediaSessionManager.getActiveSessions()
 * (Android requires the caller to be an enabled notification listener).
 * Nothing is read from notifications themselves.
 */
class MediaListener : NotificationListenerService() {

    override fun onListenerConnected() {
        super.onListenerConnected()
        Log.i(TAG, "notification listener connected")
        MediaBridge.start(applicationContext)
    }

    override fun onListenerDisconnected() {
        Log.i(TAG, "notification listener disconnected")
        super.onListenerDisconnected()
    }

    override fun onNotificationPosted(sbn: StatusBarNotification?) {
        // Intentionally empty: media sessions are read via MediaSessionManager.
    }

    override fun onNotificationRemoved(sbn: StatusBarNotification?) {
        // Intentionally empty.
    }

    companion object {
        private const val TAG = "lovelylyrics.MediaListener"
    }
}
