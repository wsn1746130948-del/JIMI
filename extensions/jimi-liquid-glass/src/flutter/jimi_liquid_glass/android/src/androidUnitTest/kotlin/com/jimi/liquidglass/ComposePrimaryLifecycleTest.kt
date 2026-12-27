// 测试阅读说明：本文件覆盖“Compose Primary Lifecycle”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.liquidglass

import android.app.Activity
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Region
import android.os.Looper
import android.os.SystemClock
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.LocalOverscrollFactory
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.pager.PagerState
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.text.BasicText
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.State
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.GraphicsLayerScope
import androidx.compose.ui.graphics.asAndroidPath
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.layout.LayoutCoordinates
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import com.kyant.backdrop.Backdrop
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
import org.robolectric.annotation.GraphicsMode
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
    fun primaryHeaderLeavesCameraInsetForControlsWithoutShrinkingTheOpticalViewport() {
        var viewport = Rect.Zero
        var heading = Rect.Zero
        var toolbar = Rect.Zero
        var firstCard = Rect.Zero
        val cameraInset = 24.dp
        compose.setContent {
            PrimaryHeaderViewport(rememberLayerBackdrop(), safeTop = cameraInset,
                header = {
                    Box(Modifier.fillMaxWidth().height(64.dp)
                        .onGloballyPositioned { heading = it.boundsInRoot() })
                }, toolbar = {
                    Box(Modifier.fillMaxWidth().height(48.dp)
                        .onGloballyPositioned { toolbar = it.boundsInRoot() })
                }) { headerHeight ->
                LazyColumn(contentPadding = PaddingValues(top = headerHeight),
                    modifier = Modifier.fillMaxSize()
                        .onGloballyPositioned { viewport = it.boundsInRoot() }) {
                    item {
                        Box(Modifier.fillMaxWidth().height(72.dp)
                            .onGloballyPositioned { firstCard = it.boundsInRoot() })
                    }
                }
            }
        }
        attachAndMeasure()
        val density = compose.resources.displayMetrics.density
        assertEquals(0f, viewport.top)
        assertEquals(compose.height.toFloat(), viewport.height)
        assertEquals(24f * density, heading.top, .5f)
        assertEquals(heading.bottom, toolbar.top, .5f)
        assertEquals(toolbar.bottom, firstCard.top, .5f)
    }

    @Test
    fun contactTitleAndActionsMoveUpTogetherWithoutChangingTheirSizes() {
        val topPadding = mutableStateOf(16.dp)
        var heading = Rect.Zero
        var action = Rect.Zero
        compose.setContent {
            // A ComposeView's root has tight height constraints. Production
            // measures this header loosely inside the viewport, not as root.
            Box(Modifier.fillMaxSize()) {
                Header("聊天", topPadding = topPadding.value,
                    modifier = Modifier.onGloballyPositioned { heading = it.boundsInRoot() }) {
                    Box(Modifier.size(46.dp).onGloballyPositioned { action = it.boundsInRoot() })
                }
            }
        }
        attachAndMeasure()
        val oldHeading = heading
        val oldAction = action
        topPadding.value = 10.dp
        advanceFrames()
        measureHost()
        advanceFrames()
        val offset = 6f * compose.resources.displayMetrics.density
        assertEquals(oldHeading.height - offset, heading.height, .5f)
        assertEquals(oldAction.top - offset, action.top, .5f)
        assertEquals(oldAction.size, action.size)
    }

    @Test
    fun floatingHeaderMeasuresBeforeListAndKeepsTheFullScrollViewport() {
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
    @GraphicsMode(GraphicsMode.Mode.NATIVE)
    fun floatingContactHeaderDoesNotPaintATintedRectangleOrAFadedWhiteEdgeOverWallpaper() {
        val wallpaper = mutableStateOf(Color(0xFF2458A4))
        var heading = Rect.Zero
        var viewport = Rect.Zero
        compose.setContent {
            // A real colored drawing surface and an independent source avoid
            // production wallpaper loading and self-sampling GPU glass. An
            // empty header deliberately exposes the gaps between the actual
            // title, action buttons, and selector, not their local materials.
            val source = remember {
                object : Backdrop {
                    override val isCoordinatesDependent = false
                    override fun DrawScope.drawBackdrop(density: Density,
                        coordinates: LayoutCoordinates?,
                        layerBlock: (GraphicsLayerScope.() -> Unit)?) {
                        drawRect(wallpaper.value)
                    }
                }
            }
            Box(Modifier.fillMaxSize().background(wallpaper.value)) {
                ContactHeaderLayout(source, header = {
                    Box(Modifier.fillMaxWidth().height(128.dp)
                        .onGloballyPositioned { heading = it.boundsInRoot() })
                }) {
                    Box(Modifier.fillMaxSize()
                        .onGloballyPositioned { viewport = it.boundsInRoot() })
                }
            }
        }
        attachAndMeasure()
        for (color in listOf(Color(0xFF2458A4), Color(0xFF447A31))) {
            wallpaper.value = color
            advanceFrames()
            measureHost()
            advanceFrames()
            assertEquals(0f, viewport.top)
            assertEquals(compose.height.toFloat(), viewport.height)
            val bitmap = Bitmap.createBitmap(compose.width, compose.height,
                Bitmap.Config.ARGB_8888)
            try {
                val canvas = Canvas(bitmap)
                repeat(3) {
                    bitmap.eraseColor(android.graphics.Color.TRANSPARENT)
                    compose.draw(canvas)
                    advanceFrames()
                }
                val edge = heading.bottom.toInt()
                // The former blanket tint covered the top and then faded for
                // another 28dp. Check both sides of that exact boundary and
                // a body reference point so a blank capture cannot pass.
                for (x in listOf(compose.width / 4, compose.width * 3 / 4)) {
                    for (y in listOf(8, edge / 2, edge - 2, edge + 2,
                        edge + 16, compose.height - 8)) {
                        assertEquals("Wallpaper must remain unchanged at $x,$y",
                            color.toArgb(), bitmap.getPixel(x, y))
                    }
                }
            } finally { bitmap.recycle() }
        }
    }

    @Test
    fun mineCardsHaveAFullHeightViewportInsteadOfAHeaderEdgeShadowClip() {
        val largeHeading = mutableStateOf(false)
        var viewport = Rect.Zero
        var firstCard = Rect.Zero
        var heading = Rect.Zero
        compose.setContent {
            MinePageLayout(rememberLayerBackdrop(), header = {
                Box(Modifier.fillMaxWidth().height(if (largeHeading.value) 92.dp else 64.dp)
                    .onGloballyPositioned { heading = it.boundsInRoot() })
            }) { headerHeight ->
                LazyColumn(contentPadding = PaddingValues(top = headerHeight + 4.dp),
                    modifier = Modifier.fillMaxSize().onGloballyPositioned { viewport = it.boundsInRoot() }) {
                    item {
                        Box(Modifier.fillMaxWidth().height(80.dp)
                            .onGloballyPositioned { firstCard = it.boundsInRoot() })
                    }
                }
            }
        }
        attachAndMeasure()
        for (large in listOf(false, true, false)) {
            largeHeading.value = large
            advanceFrames()
            measureHost()
            advanceFrames()
            // The first card stays below the fixed title, while the drawing
            // viewport extends above it. A 24dp shadow is no longer cut off
            // by a LazyColumn whose top starts at the title's bottom.
            assertEquals(0f, viewport.top)
            assertEquals(compose.height.toFloat(), viewport.height)
            assertTrue(firstCard.top > heading.bottom)
            assertTrue(firstCard.top - viewport.top > heading.height)
        }
    }

    @Test
    fun mineCurtainBlocksCoveredCardsButNotTheVisibleListBelowIt() {
        var taps = 0
        var state: LazyListState? = null
        compose.setContent {
            val list = rememberLazyListState()
            SideEffect { state = list }
            MinePageLayout(rememberLayerBackdrop(), header = {
                Box(Modifier.fillMaxWidth().height(64.dp))
            }) {
                // Model cards that have already scrolled behind the heading.
                // The first row deliberately starts at y=0 under the curtain.
                LazyColumn(state = list, modifier = Modifier.fillMaxSize()) {
                    items(20) {
                        Box(Modifier.fillMaxWidth().height(80.dp).clickable { taps++ })
                    }
                }
            }
        }
        attachAndMeasure()
        val density = controller.get().resources.displayMetrics.density
        fun gesture(points: List<Pair<Int, Float>>) {
            val down = SystemClock.uptimeMillis()
            points.forEachIndexed { index, (action, y) ->
                val event = MotionEvent.obtain(down, down + index * 20L, action,
                    30f * density, y * density, 0)
                try { root.dispatchTouchEvent(event) } finally { event.recycle() }
                advanceFrames()
            }
        }
        gesture(listOf(MotionEvent.ACTION_DOWN to 24f, MotionEvent.ACTION_UP to 24f))
        assertEquals(0, taps)
        gesture(listOf(MotionEvent.ACTION_DOWN to 100f, MotionEvent.ACTION_UP to 100f))
        assertEquals(1, taps)
        gesture(listOf(MotionEvent.ACTION_DOWN to 220f, MotionEvent.ACTION_MOVE to 180f,
            MotionEvent.ACTION_MOVE to 140f, MotionEvent.ACTION_MOVE to 90f,
            MotionEvent.ACTION_UP to 90f))
        val actual = requireNotNull(state)
        assertTrue(actual.firstVisibleItemIndex > 0 || actual.firstVisibleItemScrollOffset > 0)
        assertEquals(1, taps)
    }

    @Test
    fun opticalRubberBandMovesShortListsAndReturnsWithoutMovingWallpaper() {
        var displacement: State<Float>? = null
        var wallpaper = Rect.Zero
        var content = Rect.Zero
        compose.setContent {
            CompositionLocalProvider(LocalOverscrollFactory provides null) {
                Box(Modifier.fillMaxSize().onGloballyPositioned { wallpaper = it.boundsInRoot() }) {
                    OpticalScrollContent { elastic ->
                        val offset = LocalOpticalDisplacement.current
                        SideEffect { displacement = offset }
                        LazyColumn(Modifier.fillMaxSize().then(elastic)
                            .onGloballyPositioned { content = it.boundsInRoot() }) {
                            item { Box(Modifier.fillMaxWidth().height(80.dp)) }
                        }
                    }
                }
            }
        }
        attachAndMeasure()
        val density = controller.get().resources.displayMetrics.density
        val originalWallpaper = wallpaper
        fun event(action: Int, y: Float, down: Long) {
            val input = MotionEvent.obtain(down, SystemClock.uptimeMillis(), action,
                60f * density, y * density, 0)
            try { root.dispatchTouchEvent(input) } finally { input.recycle() }
            advanceFrames()
        }
        for (direction in listOf(1f, -1f)) {
            val down = SystemClock.uptimeMillis()
            event(MotionEvent.ACTION_DOWN, 180f, down)
            event(MotionEvent.ACTION_MOVE, 180f + 40f * direction, down)
            event(MotionEvent.ACTION_MOVE, 180f + 80f * direction, down)
            assertTrue("The short list must rubber-band in both directions", requireNotNull(displacement).value * direction > 1f)
            assertTrue("Placement follows the current optical displacement", content.top * direction > 1f)
            assertEquals(originalWallpaper, wallpaper)
            event(MotionEvent.ACTION_UP, 180f + 80f * direction, down)
            repeat(20) { advanceFrames() }
            assertEquals(0f, requireNotNull(displacement).value, .1f)
            assertEquals(originalWallpaper, wallpaper)
        }
    }

    @Test
    @GraphicsMode(GraphicsMode.Mode.NATIVE)
    fun appearancePaletteHasARealThumbNotchInsteadOfADottedCircle() {
        // Region.setPath is a raster operation. Legacy Robolectric graphics
        // do not populate it from Compose's AndroidPath; use real Skia here
        // so both the interior and the concave thumb opening are exercised.
        val silhouette = Region().apply {
            setPath(appearancePaletteOutline(100f, 100f).asAndroidPath(), Region(0, 0, 100, 100))
        }
        assertTrue(silhouette.contains(25, 50))
        assertTrue(silhouette.contains(50, 25))
        assertTrue(silhouette.contains(45, 80))
        // This point lies inside the previous circular glyph, but must be
        // cut out by a palette's concave lower-right thumb opening.
        assertFalse(silhouette.contains(75, 68))
        assertFalse(silhouette.contains(5, 50))
    }

    @Test
    fun contactConnectionNoticeSharesTheActionRowWithoutPushingDownTheSelector() {
        val status = mutableStateOf("")
        var header = Rect.Zero
        var selector = Rect.Zero
        val actions = mutableMapOf<Int, Rect>()
        compose.setContent {
          Box(Modifier.fillMaxSize()) {
            Column(Modifier.width(320.dp)) {
                Header("聊天", status = status.value,
                    modifier = Modifier.onGloballyPositioned { header = it.boundsInRoot() }) {
                    repeat(2) { index ->
                        Box(Modifier.size(46.dp).onGloballyPositioned {
                            actions[index] = it.boundsInRoot()
                        })
                    }
                }
                Box(Modifier.fillMaxWidth().height(46.dp)
                    .onGloballyPositioned { selector = it.boundsInRoot() })
            }
          }
        }
        attachAndMeasure()
        val initialHeader = header
        val initialSelector = selector
        val initialActions = actions.toMap()
        for (notice in listOf("列表暂未同步，正在重试…", "网络暂时不可用，正在重新连接服务器，请稍候。", "")) {
            status.value = notice
            advanceFrames()
            measureHost()
            advanceFrames()
            assertEquals(initialHeader, header)
            assertEquals(initialSelector, selector)
            assertEquals(initialActions, actions)
            assertEquals(2, actions.size)
            assertTrue(actions.values.all { it.width == it.height && it.center.y == header.center.y })
        }
    }

    @Test
    fun contactSelectorKeepsGlyphLayoutBoundsWhileAllowingOldOpticalRefraction() {
        var pager: PagerState? = null
        val icons = mutableMapOf<Int, Rect>()
        compose.setContent {
            val state = rememberPagerState { 2 }
            SideEffect { pager = state }
            FlatContactTabs(state, rememberLayerBackdrop(), Modifier.fillMaxWidth()) { index, _ ->
                Box(Modifier.size(24.dp).onGloballyPositioned { icons[index] = it.boundsInRoot() })
            }
        }
        attachAndMeasure()
        val initial = icons.toMap()
        assertEquals(2, initial.size)
        for (offset in listOf(.25f, .5f, .75f, 1f, .5f, 0f)) {
            val page = if (offset > .5f) 1 else 0
            val actual = requireNotNull(pager)
            actual.requestScrollToPage(page, offset - page)
            advanceFrames()
            assertEquals(offset, actual.currentPage + actual.currentPageOffsetFraction, .001f)
            // This is the direct-finger handoff that a scroll-in-progress-only
            // optical gate misses: a real intermediate pager state, no scroll job.
            assertFalse(actual.isScrollInProgress)
            assertEquals(initial, icons)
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
