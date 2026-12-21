package local.mathbank.link

import android.annotation.TargetApi
import android.app.Activity
import android.window.OnBackInvokedCallback
import android.window.OnBackInvokedDispatcher

// Loaded only on Android 13+. A cancelled edge gesture never reaches the
// committed callback. Default priority lets system surfaces such as IME go first.
@TargetApi(33)
internal object SystemBack {
    fun attach(activity: Activity, onCommit: () -> Unit): () -> Unit {
        val dispatcher=activity.onBackInvokedDispatcher
        val listener=OnBackInvokedCallback { onCommit() }
        dispatcher.registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT,listener)
        return { dispatcher.unregisterOnBackInvokedCallback(listener) }
    }
}
