package local.mathbank.link

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build

/**
 * Retain the Activity's existing process and Go transport while the user switches
 * apps. No second node, timer, web content or library access lives in the service.
 * Swiping the task away stops it. The system must never relaunch it on its own.
 */
class ConnectionService : Service() {
    companion object {
        private const val CHANNEL = "link-session"
        private const val NOTIFICATION = 57
        private const val DISABLE = "local.mathbank.link.DISABLE_RETENTION"
        private const val PREF = "retain-pairing"
        private fun prefs(context: Context) =
            context.getSharedPreferences("last-connection", Context.MODE_PRIVATE)

        fun enabled(context: Context, pairing: String) =
            pairing.isNotEmpty() && prefs(context).getString(PREF, "") == pairing

        fun clear(context: Context) {
            prefs(context).edit().remove(PREF).apply()
            context.stopService(Intent(context, ConnectionService::class.java))
        }

        fun hold(context: Context, pairing: String): Boolean {
            if (pairing.isEmpty()) return false
            val manager = context.getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(NotificationChannel(
                CHANNEL, "后台保持连接", NotificationManager.IMPORTANCE_LOW
            ))
            if (!manager.areNotificationsEnabled() ||
                manager.getNotificationChannel(CHANNEL)?.importance == NotificationManager.IMPORTANCE_NONE) {
                clear(context)
                return false
            }
            prefs(context).edit().putString(PREF, pairing).apply()
            return try {
                context.startForegroundService(Intent(context, ConnectionService::class.java))
                true
            } catch (_: RuntimeException) {
                clear(context)
                false
            }
        }
    }

    override fun onBind(intent: Intent?) = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == DISABLE || prefs(this).getString(PREF, "").isNullOrEmpty()) {
            clear(this)
            return START_NOT_STICKY
        }
        val options = PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        val open = PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP), options)
        val disable = PendingIntent.getService(this, 1, Intent(this, ConnectionService::class.java)
            .setAction(DISABLE), options)
        val note = Notification.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.stat_notify_sync_noanim)
            .setContentTitle("MathBank Link 正在后台保持连接")
            .setContentText("轻点返回应用，切回前台时会重新核对权限。")
            .setOngoing(true).setOnlyAlertOnce(true).setShowWhen(false)
            .setVisibility(Notification.VISIBILITY_PRIVATE)
            .setContentIntent(open)
            .addAction(Notification.Action.Builder(null, "关闭后台保持", disable).build())
            .apply {
                if (Build.VERSION.SDK_INT >= 31) setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE)
            }.build()
        try {
            if (Build.VERSION.SDK_INT >= 29) {
                startForeground(NOTIFICATION, note, ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE)
            } else startForeground(NOTIFICATION, note)
        } catch (_: RuntimeException) {
            clear(this)
        }
        return START_NOT_STICKY
    }
}
