package com.jimi.liquidglass

import android.app.Activity
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.text.BasicText
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.unit.dp
import com.kyant.backdrop.backdrops.rememberLayerBackdrop
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.withFrameNanos
import androidx.compose.runtime.snapshots.Snapshot
import androidx.compose.ui.platform.ComposeView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.findViewTreeLifecycleOwner
import androidx.lifecycle.setViewTreeLifecycleOwner
import androidx.savedstate.SavedStateRegistryOwner
import androidx.savedstate.setViewTreeSavedStateRegistryOwner
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.platform.PlatformView
import java.nio.ByteBuffer
import java.time.Duration
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config
import org.robolectric.annotation.LooperMode

/** Exercises Android attachment and Compose frames without Flutter, accounts, or GPU shaders. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33], manifest = Config.NONE)
@LooperMode(LooperMode.Mode.PAUSED)
class ComposePrimaryLifecycleTest {
    private lateinit var controller: ActivityController<Activity>
    private lateinit var root: FrameLayout
    private lateinit var platform: PlatformView
    private lateinit var host: View
    private lateinit var compose: ComposeView
    private lateinit var messenger: RecordingMessenger
    private val text = mutableStateOf("ready")
    private var rendered: String? = null
    private var disposals = 0
    private var animationFrames = 0

    @Before
    fun setUp() {
        // Plain Activity intentionally provides no root ViewTreeLifecycleOwner,
        // matching the FlutterView hierarchy that caused the startup crash.
        controller = Robolectric.buildActivity(Activity::class.java).setup().visible()
        val activity = controller.get()
        root = FrameLayout(activity)
        activity.setContentView(root)
        assertNull(root.findViewTreeLifecycleOwner())
        messenger = RecordingMessenger()
        platform = ComposePrimaryFactory(messenger) { activity }.create(activity, 7, null)
        host = requireNotNull(platform.view)
        compose = if (host is ComposeView) host as ComposeView
            else (host as ViewGroup).getChildAt(0) as ComposeView
        // Keep the real host, owners, and recomposer; replace only the GPU-heavy UI.
        compose.setContent {
            val current = text.value
            BasicText(current)
            SideEffect { rendered = current }
            DisposableEffect(Unit) { onDispose { disposals++ } }
            LaunchedEffect(current) { withFrameNanos { animationFrames++ } }
        }
    }

    @After
    fun tearDown() {
        if (::platform.isInitialized) platform.dispose()
        if (::root.isInitialized) root.removeAllViews()
        if (::controller.isInitialized) controller.pause().stop().destroy()
        advanceFrames()
    }

    @Test
    fun childOwnersAloneReproduceTheOriginalFlutterRootCrash() {
        val oldView = ComposeView(controller.get()).apply {
            setViewTreeLifecycleOwner(platform as LifecycleOwner)
            setViewTreeSavedStateRegistryOwner(platform as SavedStateRegistryOwner)
            setContent { BasicText("old startup") }
        }
        try {
            val error = assertThrows(IllegalStateException::class.java) {
                root.addView(oldView)
                root.measure(
                    View.MeasureSpec.makeMeasureSpec(480, View.MeasureSpec.EXACTLY),
                    View.MeasureSpec.makeMeasureSpec(800, View.MeasureSpec.EXACTLY))
            }
            assertTrue(error.message.orEmpty().contains("ViewTreeLifecycleOwner not found"))
        } finally {
            oldView.disposeComposition()
            root.removeView(oldView)
        }
    }

    @Test
    fun realPrimaryLayoutMeasuresWithInsetsAndTheFlatContactSelector() {
        val activity = controller.get()
        val actual = ComposePrimaryFactory(messenger) { activity }.create(activity, 8,
            mapOf("model" to """{"generation":"layout","safe_insets":{"top":24,"bottom":34},"friends":[],"groups":[]}"""))
        val actualHost = requireNotNull(actual.view)
        try {
            root.addView(actualHost, FrameLayout.LayoutParams(480, 800))
            actualHost.measure(
                View.MeasureSpec.makeMeasureSpec(480, View.MeasureSpec.EXACTLY),
                View.MeasureSpec.makeMeasureSpec(800, View.MeasureSpec.EXACTLY))
            actualHost.layout(0, 0, 480, 800)
            advanceFrames()
            assertEquals(480, actualHost.measuredWidth)
            assertEquals(800, actualHost.measuredHeight)
            assertTrue(((actualHost as ViewGroup).getChildAt(0) as ComposeView).hasComposition)
        } finally {
            actual.dispose()
            root.removeView(actualHost)
        }
    }

    @Test
    fun frostedHeaderMeasuresBeforeListAndKeepsTheFullScrollViewport() {
        val showNotice = mutableStateOf(false)
        var viewport = Rect.Zero
        var firstCard = Rect.Zero
        var heading = Rect.Zero
        compose.setContent {
            ContactHeaderLayout(rememberLayerBackdrop(), header = {
                Box(Modifier.fillMaxWidth().height(if (showNotice.value) 156.dp else 128.dp)
                    .onGloballyPositioned { heading = it.boundsInRoot() })
            }) { headerHeight ->
                LazyColumn(contentPadding = PaddingValues(top = headerHeight),
                    modifier = Modifier.fillMaxSize().onGloballyPositioned { viewport = it.boundsInRoot() }) {
                    item {
                        Box(Modifier.fillMaxWidth().height(72.dp)
                            .onGloballyPositioned { firstCard = it.boundsInRoot() })
                    }
                }
            }
        }
        attachAndMeasure()
        // Robolectric's Activity can remeasure the manually sized host to its
        // window size while frames advance. Compare to the actual viewport.
        assertEquals(compose.height.toFloat(), viewport.height)
        assertEquals(0f, viewport.top)
        assertEquals(heading.bottom, firstCard.top)

        // Reconnect notices can appear/disappear without shortening the list
        // or briefly laying its first row underneath the buttons.
        for (notice in listOf(true, false, true, false)) {
            showNotice.value = notice
            advanceFrames()
            measureHost()
            host.layout(0, 0, host.measuredWidth, host.measuredHeight)
            advanceFrames()
            assertEquals(compose.height.toFloat(), viewport.height)
            assertEquals(heading.bottom, firstCard.top)
        }
    }

    @Test
    fun firstAttachAndMeasureWorkWithoutAnOwnerOnTheWindowRoot() {
        attachAndMeasure()

        assertTrue(compose.hasComposition)
        assertEquals("ready", rendered)
        assertNull(root.findViewTreeLifecycleOwner())
        assertEquals(Lifecycle.State.RESUMED, lifecycle.currentState)
    }

    @Test
    fun measurementBeforeAttachmentDoesNotRequireAWindowRecomposer() {
        measureHost()
        assertFalse(host.isAttachedToWindow)
        assertTrue(compose.hasComposition)
        assertEquals(Lifecycle.State.CREATED, lifecycle.currentState)

        attachAndMeasure()
        text.value = "after premeasurement"
        advanceFrames()
        assertEquals("after premeasurement", rendered)
    }

    @Test
    fun reattachmentCreatesAWorkingRecomposerAfterThePreviousOneWasCancelled() {
        attachAndMeasure()
        root.removeView(host)
        advanceFrames()
        assertEquals(Lifecycle.State.CREATED, lifecycle.currentState)
        assertFalse(compose.hasComposition)
        assertEquals(1, disposals)

        text.value = "while detached"
        attachAndMeasure()
        assertEquals("while detached", rendered)

        // Initial composition can succeed even with a dead parent recomposer.
        // A subsequent state update proves that frame-driven recomposition runs.
        text.value = "after reattachment"
        advanceFrames()
        assertEquals("after reattachment", rendered)
        assertEquals(Lifecycle.State.RESUMED, lifecycle.currentState)
        assertNull(root.findViewTreeLifecycleOwner())
    }

    @Test
    fun stoppedActivityPausesFramesAndResumingAppliesPendingState() {
        attachAndMeasure()
        controller.pause().stop()
        assertEquals(Lifecycle.State.CREATED, lifecycle.currentState)
        advanceFrames() // Drain any frame already scheduled before ON_STOP.
        val stoppedFrames = animationFrames

        text.value = "while stopped"
        advanceFrames()
        // Compose may apply model changes offscreen, but animation frames stop.
        assertEquals(stoppedFrames, animationFrames)

        controller.restart().start().resume()
        advanceFrames()
        assertEquals(Lifecycle.State.RESUMED, lifecycle.currentState)
        assertEquals("while stopped", rendered)
        assertTrue(animationFrames > stoppedFrames)
        text.value = "after resume"
        advanceFrames()
        assertEquals("after resume", rendered)
    }

    @Test
    fun disposeIsIdempotentAndStopsCompositionAndChannelCallbacks() {
        attachAndMeasure()
        assertTrue(messenger.handlers.containsKey("jimi/compose_primary/7"))

        platform.dispose()
        platform.dispose()
        assertFalse(compose.hasComposition)
        assertEquals(Lifecycle.State.DESTROYED, lifecycle.currentState)
        assertTrue(messenger.handlers.isEmpty())
        assertEquals(1, disposals)

        text.value = "after disposal"
        measureHost()
        advanceFrames()
        assertFalse(compose.hasComposition)
        assertEquals("ready", rendered)
        controller.pause().stop().restart().start().resume()
        assertEquals(Lifecycle.State.DESTROYED, lifecycle.currentState)
    }

    private val lifecycle: Lifecycle
        get() = (platform as LifecycleOwner).lifecycle

    private fun attachAndMeasure() {
        root.addView(host, FrameLayout.LayoutParams(
            FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))
        measureHost()
        advanceFrames()
        assertTrue(host.isAttachedToWindow)
    }

    private fun measureHost() {
        host.measure(
            View.MeasureSpec.makeMeasureSpec(480, View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec(800, View.MeasureSpec.EXACTLY))
        host.layout(0, 0, 480, 800)
    }

    private fun advanceFrames() {
        Snapshot.sendApplyNotifications()
        shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(100))
    }

    private class RecordingMessenger : BinaryMessenger {
        val handlers = mutableMapOf<String, BinaryMessenger.BinaryMessageHandler>()

        override fun send(channel: String, message: ByteBuffer?) = Unit

        override fun send(
            channel: String,
            message: ByteBuffer?,
            callback: BinaryMessenger.BinaryReply?,
        ) {
            callback?.reply(null)
        }

        override fun setMessageHandler(
            channel: String,
            handler: BinaryMessenger.BinaryMessageHandler?,
        ) {
            if (handler == null) handlers.remove(channel) else handlers[channel] = handler
        }
    }
}
