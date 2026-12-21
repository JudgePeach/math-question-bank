package local.mathbank.link

import android.app.Activity
import android.content.Context
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.os.Build
import android.view.Surface

/**
 * Optional book-style hinge hint. Window size, not this sensor, determines
 * whether two panes fit. Never retain samples outside the foreground activity.
 */
internal class FoldPosture(private val activity: Activity, private val publish: (Boolean) -> Unit)
    : SensorEventListener {
    private val manager = activity.getSystemService(Context.SENSOR_SERVICE) as SensorManager
    private val hinge = if (Build.VERSION.SDK_INT >= 30) {
        runCatching { manager.getDefaultSensor(Sensor.TYPE_HINGE_ANGLE) }.getOrNull()
    } else null
    private var listening = false
    private var bent = false
    private var last: Boolean? = null
    private val update = Runnable { send() }

    fun start() {
        if (listening || hinge == null) return
        listening = runCatching {
            manager.registerListener(this, hinge, SensorManager.SENSOR_DELAY_UI)
        }.getOrDefault(false)
    }

    fun stop() {
        activity.window.decorView.removeCallbacks(update)
        if (listening) manager.unregisterListener(this)
        listening = false
    }

    @Suppress("DEPRECATION")
    fun send(force: Boolean = false) {
        if (!listening) return
        val rotation = activity.windowManager.defaultDisplay.rotation
        val tabletop = bent && (rotation == Surface.ROTATION_90 || rotation == Surface.ROTATION_270)
        if (last != tabletop || force) {
            last = tabletop
            publish(tabletop)
        }
    }

    fun changed() {
        if (!listening) return
        activity.window.decorView.removeCallbacks(update)
        activity.window.decorView.postDelayed(update, 220)
    }

    override fun onSensorChanged(event: SensorEvent) {
        val degrees = event.values.firstOrNull() ?: return
        if (!listening || !degrees.isFinite()) return
        // Allow some motion on either side of the threshold and skip a quick
        // pass through the half-open posture while unfolding to a flat screen.
        val next = if (bent) degrees in 30f..155f else degrees in 45f..140f
        if (bent == next && last != null) return
        bent = next
        changed()
    }

    override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) = Unit
}
