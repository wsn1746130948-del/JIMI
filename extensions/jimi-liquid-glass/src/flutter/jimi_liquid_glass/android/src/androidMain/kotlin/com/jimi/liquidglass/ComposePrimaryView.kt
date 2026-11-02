package com.jimi.liquidglass

import android.app.Activity
import android.app.Application
import android.content.Context
import android.content.ComponentCallbacks2
import android.content.res.Configuration
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.view.View
import android.widget.FrameLayout
import androidx.compose.runtime.Recomposer
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.platform.createLifecycleAwareWindowRecomposer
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
    Application.ActivityLifecycleCallbacks, ComponentCallbacks2 {
    private val registry = LifecycleRegistry(this)
    override val lifecycle: Lifecycle get() = registry
    override val viewModelStore = ViewModelStore()
    private val saved = SavedStateRegistryController.create(this)
    override val savedStateRegistry: SavedStateRegistry get() = saved.savedStateRegistry
    private val channel = MethodChannel(messenger, "jimi/compose_primary/$viewId")
    private var disposed = false
    private val applicationContext = context.applicationContext
    private val powerManager = context.getSystemService(PowerManager::class.java)
    private val preparationBudget = PrimaryPreparationBudget()
    private var preparationActive by mutableStateOf(false)
    private var model by mutableStateOf(parse(args?.get("model") as? String))
    private val modelGate = PrimaryModelGate(model)
    private val view = ComposeView(context)
    private val avatarHandoff = ChatAvatarHandoff(view, activity, channel)
    private var recomposer: Recomposer? = null
    private var activityState = (activity as? LifecycleOwner)?.lifecycle?.currentState
        ?.coerceAtLeast(Lifecycle.State.CREATED) ?: Lifecycle.State.RESUMED
    private val host = object : FrameLayout(context) {
        override fun onAttachedToWindow() {
            // Before ComposeView's own attach callback can create its composition.
            ensureCompositionContext()
            super.onAttachedToWindow()
            syncLifecycle(attached = true)
        }

        override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
            // Flutter may measure a platform view before it is attached.
            ensureCompositionContext()
            super.onMeasure(widthMeasureSpec, heightMeasureSpec)
        }

        override fun onDetachedFromWindow() {
            syncLifecycle(attached = false)
            releaseComposition()
            super.onDetachedFromWindow()
        }
    }

    init {
        saved.performAttach()
        saved.performRestore(null)
        registry.handleLifecycleEvent(Lifecycle.Event.ON_CREATE)
        view.setViewTreeLifecycleOwner(this)
        view.setViewTreeSavedStateRegistryOwner(this)
        view.setViewTreeViewModelStoreOwner(this)
        host.addView(view, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))
        ensureCompositionContext()
        view.setContent {
            val generation = model.optString("generation")
            JimiComposePrimary(model, avatarHandoff = avatarHandoff, preparationActive = preparationActive,
                canPrepare = ::canPrepare, onPrimaryMotionChanged = { moving ->
                if (!disposed) modelGate.motionChanged(moving, generation)?.let { model = it }
            }) { action ->
                if (!disposed) avatarHandoff.action(action)
            }
        }
        activity?.application?.registerActivityLifecycleCallbacks(this)
        applicationContext.registerComponentCallbacks(this)
        channel.setMethodCallHandler { call, result ->
            if (disposed) result.error("disposed", "Compose view disposed", null)
            else if (call.method == "avatarMask" && call.arguments is String) {
                avatarHandoff.mask(call.arguments as String, result)
            } else if (call.method == "model" || call.method == "shell") {
                try {
                    val next = JSONObject(call.arguments as String)
                    (if (call.method == "shell") modelGate.acceptShell(next)
                        else modelGate.accept(next))?.let { model = it }
                    result.success(null)
                } catch (error: Exception) {
                    result.error("invalid_model", "Invalid Compose presentation model", null)
                }
            } else result.notImplemented()
        }
    }

    private fun ensureCompositionContext() {
        if (disposed || recomposer != null) return
        // The FlutterView window root has no ViewTreeLifecycleOwner. Owners on
        // ComposeView alone do not fix WindowRecomposer's *root* lookup. Use a
        // private, lifecycle-aware parent context instead of modifying Flutter's
        // shared window tree or globally replacing WindowRecomposerPolicy.
        val next = view.createLifecycleAwareWindowRecomposer(lifecycle = registry)
        recomposer = next
        view.setParentCompositionContext(next)
    }

    private fun releaseComposition() {
        view.disposeComposition()
        recomposer?.cancel()
        recomposer = null
        // Do not let a reattached view reuse a cancelled recomposer.
        // ensureCompositionContext replaces it before the next attach/measure.
    }

    private fun syncLifecycle(attached: Boolean = host.isAttachedToWindow) {
        if (!disposed) {
            registry.currentState = if (attached) activityState else Lifecycle.State.CREATED
            preparationBudget.setForeground(registry.currentState == Lifecycle.State.RESUMED)
            preparationActive = preparationBudget.allowed()
        }
    }

    private fun canPrepare(): Boolean = !disposed && preparationActive && try {
        preparationBudget.allowed(powerManager?.isPowerSaveMode == true,
            powerManager?.currentThermalStatus ?: PowerManager.THERMAL_STATUS_NONE)
    } catch (_: RuntimeException) { false }

    override fun onTrimMemory(level: Int) {
        if (level >= ComponentCallbacks2.TRIM_MEMORY_RUNNING_LOW) {
            preparationBudget.memoryPressure()
            preparationActive = false
        }
    }
    override fun onLowMemory() {
        preparationBudget.memoryPressure()
        preparationActive = false
    }
    override fun onConfigurationChanged(configuration: Configuration) { }

    override fun getView(): View = host
    override fun dispose() {
        if (disposed) return
        modelGate.motionChanged(false)?.let { model = it }
        disposed = true
        avatarHandoff.dispose()
        preparationActive = false
        preparationBudget.setForeground(false)
        channel.setMethodCallHandler(null)
        activity?.application?.unregisterActivityLifecycleCallbacks(this)
        applicationContext.unregisterComponentCallbacks(this)
        registry.currentState = Lifecycle.State.DESTROYED
        releaseComposition()
        host.removeAllViews() // Flutter can still measure the host while removing it.
        viewModelStore.clear()
    }
    override fun onActivityResumed(a: Activity) {
        if (a === activity && !disposed) {
            activityState = Lifecycle.State.RESUMED
            syncLifecycle()
        }
    }
    override fun onActivityPaused(a: Activity) {
        if (a === activity && !disposed) {
            activityState = Lifecycle.State.STARTED
            syncLifecycle()
        }
    }
    override fun onActivityStopped(a: Activity) {
        if (a === activity && !disposed) {
            activityState = Lifecycle.State.CREATED
            syncLifecycle()
        }
    }
    override fun onActivityDestroyed(a: Activity) { if (a === activity) dispose() }
    override fun onActivityStarted(a: Activity) {
        if (a === activity && !disposed) {
            activityState = Lifecycle.State.STARTED
            syncLifecycle()
        }
    }
    override fun onActivityCreated(a: Activity, state: Bundle?) {}
    override fun onActivitySaveInstanceState(a: Activity, state: Bundle) {}

    private fun parse(value: String?): JSONObject = try { JSONObject(value ?: "{}") }
        catch (_: Exception) { JSONObject() }
}

/** Warmup may use spare foreground time, never compete with system pressure. */
internal class PrimaryPreparationBudget {
    private var foreground = false
    private var memoryLimited = false

    fun setForeground(value: Boolean) {
        if (value && !foreground) memoryLimited = false
        foreground = value
    }

    fun memoryPressure() { memoryLimited = true }

    fun allowed(powerSaving: Boolean = false, thermalStatus: Int = PowerManager.THERMAL_STATUS_NONE) =
        foreground && !memoryLimited && !powerSaving && thermalStatus < PowerManager.THERMAL_STATUS_MODERATE
}
