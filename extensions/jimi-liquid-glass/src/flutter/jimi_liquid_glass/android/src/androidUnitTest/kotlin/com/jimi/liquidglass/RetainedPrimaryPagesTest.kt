// 测试阅读说明：本文件覆盖“Retained Primary Pages”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.liquidglass

import android.app.Activity
import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.Looper
import android.os.SystemClock
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.text.BasicText
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.BroadcastFrameClock
import androidx.compose.runtime.Recomposer
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.snapshots.Snapshot
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.unit.dp
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.platform.PlatformView
import java.nio.ByteBuffer
import java.time.Duration
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import org.junit.After
import org.junit.Assert.assertEquals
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

@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33], manifest = Config.NONE)
@LooperMode(LooperMode.Mode.PAUSED)
class RetainedPrimaryPagesTest {
    private lateinit var controller: ActivityController<Activity>
    private lateinit var platform: PlatformView
    private lateinit var root: FrameLayout
    private lateinit var compose: ComposeView
    private lateinit var bitmap: Bitmap
    private lateinit var canvas: Canvas
    private lateinit var frameClock: BroadcastFrameClock
    private lateinit var testRecomposer: Recomposer
    private lateinit var recomposition: Job
    private var frameNanos = 0L
    private val selected = mutableIntStateOf(0)
    private val requestSerial = mutableLongStateOf(0L)
    private val motionSignals = mutableListOf<Boolean>()
    private val height = mutableStateOf(400.dp)
    private val starts = IntArray(3)
    private val disposals = IntArray(3)
    private val measures = IntArray(3)
    private val draws = IntArray(3)
    private val taps = IntArray(3)

    @Before
    fun setUp() {
        controller = Robolectric.buildActivity(Activity::class.java).setup().visible()
        val activity = controller.get()
        root = FrameLayout(activity)
        bitmap = Bitmap.createBitmap(480, 800, Bitmap.Config.ARGB_8888)
        canvas = Canvas(bitmap)
        activity.setContentView(root)
        platform = ComposePrimaryFactory(NoopMessenger()) { activity }.create(activity, 70, null)
        val host = requireNotNull(platform.view)
        compose = (host as ViewGroup).getChildAt(0) as ComposeView
        // This suite tests real page springs/layout, not Android's display
        // scheduler (covered in ComposePrimaryLifecycleTest). Robolectric can
        // reset Choreographer while AndroidUiDispatcher's cached frame clock
        // survives another case, leaving its Recomposer forever PendingWork.
        // Drive an independent monotonic clock with exact 20ms frame times.
        compose.disposeComposition()
        frameClock = BroadcastFrameClock()
        testRecomposer = Recomposer(Dispatchers.Unconfined + frameClock)
        recomposition = CoroutineScope(Dispatchers.Unconfined + frameClock).launch {
            testRecomposer.runRecomposeAndApplyChanges()
        }
        compose.setParentCompositionContext(testRecomposer)
        compose.setContent {
            // The outer box absorbs ComposeView's tight full-window minimums;
            // the inner box can actually shrink like Flutter's IME viewport.
            Box(Modifier.fillMaxSize()) {
                Box(Modifier.fillMaxWidth().height(height.value)) {
                    RetainedPrimaryPages(selected.intValue, Modifier.fillMaxSize(),
                        onMotionChanged = { motionSignals.add(it) },
                        requestSerial = requestSerial.longValue) { page ->
                        DisposableEffect(page) {
                            starts[page]++
                            onDispose { disposals[page]++ }
                        }
                        Layout(content = { BasicText("page $page") }, modifier = Modifier
                            .fillMaxSize().drawBehind { draws[page]++ }
                            .clickable { taps[page]++ }) { children, constraints ->
                            measures[page]++
                            val child = children.single().measure(constraints)
                            layout(constraints.maxWidth, constraints.maxHeight) { child.place(0, 0) }
                        }
                    }
                }
            }
        }
        root.addView(host, FrameLayout.LayoutParams(480, 800))
        host.measure(
            View.MeasureSpec.makeMeasureSpec(480, View.MeasureSpec.EXACTLY),
            View.MeasureSpec.makeMeasureSpec(800, View.MeasureSpec.EXACTLY))
        host.layout(0, 0, 480, 800)
        frames(30)
    }

    @After
    fun tearDown() {
        platform.dispose()
        testRecomposer.cancel()
        recomposition.cancel()
        root.removeAllViews()
        controller.pause().stop().destroy()
        frames(2)
        bitmap.recycle()
    }

    @Test
    fun tabSwitchesRetainPageCompositionsInsteadOfRecreatingThem() {
        assertEquals(listOf(1, 1, 1), starts.toList())
        assertTrue(measures.all { it > 0 })
        for (tab in listOf(2, 0, 1, 2, 1, 0)) {
            selected.intValue = tab
            frames(35)
            assertEquals(listOf(1, 1, 1), starts.toList())
            assertEquals(listOf(0, 0, 0), disposals.toList())
            assertTrue(compose.hasComposition)
        }
    }

    @Test
    fun directChatToMineDoesNotDrawTheIntermediateSearchPage() {
        assertEquals(0, draws[1])
        selected.intValue = 2
        frames(35)
        assertEquals(0, draws[1])
        assertTrue(draws[2] > 0)
    }

    @Test
    fun keyboardSizedViewportChangesDoNotRemeasureHiddenPages() {
        selected.intValue = 1
        frames(35)
        val previous = measures.copyOf()
        for (size in listOf(360.dp, 300.dp, 250.dp, 320.dp, 400.dp)) {
            height.value = size
            frames(4)
        }
        assertEquals(previous[0], measures[0])
        assertEquals(previous[2], measures[2])
        assertTrue(measures[1] > previous[1])
    }

    @Test
    fun rapidRetargetsDoNotDisposeAStillAnimatingPage() {
        for (tab in listOf(2, 1, 0, 2, 0, 1)) {
            selected.intValue = tab
            frames(2)
        }
        frames(40)
        assertEquals(listOf(1, 1, 1), starts.toList())
        assertEquals(listOf(0, 0, 0), disposals.toList())
    }

    @Test
    fun departingPageCannotActivateAnOldActionButSelectedPageStillAcceptsTaps() {
        tap(10f, 100f)
        assertEquals(1, taps[0])
        selected.intValue = 2
        frames(2)
        // The old action must not fire during the transition. A fast native
        // frame may already put the selected destination under this tap.
        tap(10f, 100f)
        assertEquals(1, taps[0])
        frames(35)
        val selectedTaps = taps[2]
        tap(100f, 100f)
        assertEquals(selectedTaps + 1, taps[2])
        assertEquals(0, taps[1])
    }

    @Test
    fun motionSignalsFollowTheSpringRatherThanEveryDisplayFrame() {
        motionSignals.clear()
        selected.intValue = 2
        requestSerial.longValue++
        frames(3)
        assertEquals(true, motionSignals.last())
        frames(40)
        assertEquals(false, motionSignals.last())
        assertTrue(motionSignals.count { it } <= 2)
        assertTrue(motionSignals.count { !it } <= 2)
    }

    @Test
    fun fastReversalDoesNotReleaseTheModelGateUntilTheActualSpringSettles() {
        motionSignals.clear()
        for (tab in listOf(2, 1, 0, 2, 1)) {
            selected.intValue = tab
            requestSerial.longValue++
            frames(2)
            assertEquals(true, motionSignals.last())
        }
        assertTrue(motionSignals.none { !it })
        frames(40)
        assertEquals(false, motionSignals.last())
    }

    @Test
    fun sameFrameOutAndBackStillReleasesAnEagerNavigationGate() {
        motionSignals.clear()
        // Native choose() gates immediately. Both selections may coalesce
        // before Compose sees a different selected value; serial still moves.
        selected.intValue = 2
        requestSerial.longValue++
        selected.intValue = 0
        requestSerial.longValue++
        frames(3)
        assertEquals(false, motionSignals.last())
    }

    @Test
    fun disposingAMovingPrimaryReleasesItsModelGate() {
        selected.intValue = 2
        requestSerial.longValue++
        frames(2)
        assertEquals(true, motionSignals.last())
        compose.setContent { Box(Modifier.fillMaxSize()) }
        frames(2)
        assertEquals(false, motionSignals.last())
    }

    private fun tap(x: Float, y: Float) {
        val now = SystemClock.uptimeMillis()
        for ((action, time) in listOf(MotionEvent.ACTION_DOWN to now, MotionEvent.ACTION_UP to now + 16)) {
            val event = MotionEvent.obtain(now, time, action, x, y, 0)
            try { root.dispatchTouchEvent(event) } finally { event.recycle() }
        }
        frames(1)
    }

    private fun frames(count: Int) {
        repeat(count) {
            Snapshot.sendApplyNotifications()
            shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(20))
            frameNanos += 20_000_000L
            frameClock.sendFrame(frameNanos)
            // Robolectric advances Compose's frame clock but does not run a
            // complete ViewRoot traversal. Drive the real layout/draw stages,
            // otherwise a zero draw count would vacuously pass the test.
            root.measure(
                View.MeasureSpec.makeMeasureSpec(480, View.MeasureSpec.EXACTLY),
                View.MeasureSpec.makeMeasureSpec(800, View.MeasureSpec.EXACTLY))
            root.layout(0, 0, 480, 800)
            root.draw(canvas)
        }
    }

    private class NoopMessenger : BinaryMessenger {
        override fun send(channel: String, message: ByteBuffer?) {}
        override fun send(channel: String, message: ByteBuffer?, callback: BinaryMessenger.BinaryReply?) {
            callback?.reply(null)
        }
        override fun setMessageHandler(channel: String, handler: BinaryMessenger.BinaryMessageHandler?) {}
    }
}
