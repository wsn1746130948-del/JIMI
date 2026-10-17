package com.jimi.liquidglass

import android.app.Activity
import android.app.Application
import android.content.Context
import android.os.Build
import android.os.Bundle
import android.view.View
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.ComposeView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.LifecycleRegistry
import androidx.lifecycle.ViewModelStore
import androidx.lifecycle.ViewModelStoreOwner
import androidx.lifecycle.setViewTreeLifecycleOwner
import androidx.lifecycle.setViewTreeViewModelStoreOwner
import androidx.savedstate.SavedStateRegistry
import androidx.savedstate.SavedStateRegistryController
import androidx.savedstate.SavedStateRegistryOwner
import androidx.savedstate.setViewTreeSavedStateRegistryOwner
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodChannel
import io.flutter.plugin.common.StandardMessageCodec
import io.flutter.plugin.platform.PlatformView
import io.flutter.plugin.platform.PlatformViewFactory
import org.json.JSONObject

/** A single full-page Compose surface. No Flutter pixels are read back as glass input. */
class ComposePrimaryFactory(
    private val messenger: BinaryMessenger,
    private val activity: () -> Activity?,
) : PlatformViewFactory(StandardMessageCodec.INSTANCE) {
    override fun create(context: Context, viewId: Int, args: Any?): PlatformView {
        check(Build.VERSION.SDK_INT >= 33) { "Original Backdrop requires Android 13 for refraction" }
        return ComposePrimaryView(context, messenger, viewId, args as? Map<*, *>, activity())
    }
}

private class ComposePrimaryView(
    context: Context,
    messenger: BinaryMessenger,
    viewId: Int,
    args: Map<*, *>?,
    private val activity: Activity?,
) : PlatformView, SavedStateRegistryOwner, ViewModelStoreOwner,
    Application.ActivityLifecycleCallbacks {
    private val registry = LifecycleRegistry(this)
    override val lifecycle: Lifecycle get() = registry
    override val viewModelStore = ViewModelStore()
    private val saved = SavedStateRegistryController.create(this)
    override val savedStateRegistry: SavedStateRegistry get() = saved.savedStateRegistry
    private val channel = MethodChannel(messenger, "jimi/compose_primary/$viewId")
    private var disposed = false
    private var model by mutableStateOf(parse(args?.get("model") as? String))
    private val view = ComposeView(context)

    init {
        saved.performAttach()
        saved.performRestore(null)
        registry.handleLifecycleEvent(Lifecycle.Event.ON_CREATE)
        view.setViewTreeLifecycleOwner(this)
        view.setViewTreeSavedStateRegistryOwner(this)
        view.setViewTreeViewModelStoreOwner(this)
        view.setContent {
            JimiComposePrimary(model) { action ->
                if (!disposed) channel.invokeMethod("action", action.toString())
            }
        }
        view.addOnAttachStateChangeListener(object : View.OnAttachStateChangeListener {
            override fun onViewAttachedToWindow(v: View) {
                if (!disposed) registry.currentState = Lifecycle.State.RESUMED
            }
            override fun onViewDetachedFromWindow(v: View) {
                if (!disposed) registry.currentState = Lifecycle.State.CREATED
            }
        })
        activity?.application?.registerActivityLifecycleCallbacks(this)
        channel.setMethodCallHandler { call, result ->
            if (disposed) result.error("disposed", "Compose view disposed", null)
            else if (call.method == "model") {
                try {
                    val next = JSONObject(call.arguments as String)
                    // Model delivery may overtake a delayed async callback. Never roll it back.
                    if (next.optString("generation") != model.optString("generation") ||
                        next.optLong("revision") >= model.optLong("revision")) model = next
                    result.success(null)
                } catch (error: Exception) {
                    result.error("invalid_model", "Invalid Compose presentation model", null)
                }
            } else result.notImplemented()
        }
    }

    override fun getView(): View = view
    override fun dispose() {
        if (disposed) return
        disposed = true
        channel.setMethodCallHandler(null)
        activity?.application?.unregisterActivityLifecycleCallbacks(this)
        registry.currentState = Lifecycle.State.DESTROYED
        view.disposeComposition()
        viewModelStore.clear()
    }
    override fun onActivityResumed(a: Activity) {
        if (a === activity && !disposed && view.isAttachedToWindow) registry.currentState = Lifecycle.State.RESUMED
    }
    override fun onActivityPaused(a: Activity) {
        if (a === activity && !disposed) registry.currentState = Lifecycle.State.STARTED
    }
    override fun onActivityStopped(a: Activity) {
        if (a === activity && !disposed) registry.currentState = Lifecycle.State.CREATED
    }
    override fun onActivityDestroyed(a: Activity) { if (a === activity) dispose() }
    override fun onActivityStarted(a: Activity) {}
    override fun onActivityCreated(a: Activity, state: Bundle?) {}
    override fun onActivitySaveInstanceState(a: Activity, state: Bundle) {}

    private fun parse(value: String?): JSONObject = try { JSONObject(value ?: "{}") }
        catch (_: Exception) { JSONObject() }
}
