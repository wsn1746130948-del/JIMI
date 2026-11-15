// 测试阅读说明：本文件覆盖“Live Glass Backdrop”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

package com.jimi.liquidglass

import android.app.Activity
import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.Looper
import android.view.View
import android.view.ViewGroup
import android.widget.FrameLayout
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.snapshots.Snapshot
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.GraphicsLayerScope
import androidx.compose.ui.graphics.RectangleShape
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.LayoutCoordinates
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import com.kyant.backdrop.Backdrop
import com.kyant.backdrop.backdrops.rememberLayerBackdrop
import com.kyant.backdrop.drawBackdrop
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.platform.PlatformView
import java.nio.ByteBuffer
import java.time.Duration
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.Shadows.shadowOf
import org.robolectric.android.controller.ActivityController
import org.robolectric.annotation.Config
import org.robolectric.annotation.LooperMode

/** The live source graph and sampling positions, without a website or GPU readback. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33], manifest = Config.NONE)
@LooperMode(LooperMode.Mode.PAUSED)
class LiveGlassBackdropTest {
    private lateinit var activity: ActivityController<Activity>
    private lateinit var platform: PlatformView
    private lateinit var root: FrameLayout
    private lateinit var compose: ComposeView
    private lateinit var bitmap: Bitmap
    private lateinit var canvas: Canvas
    private var pass: LiveGlassBackdropPass? = null
    private var sourceDraws = 0
    private var sourceValue = -1
    private val wallpaper = mutableIntStateOf(1)
    private val shift = mutableStateOf(0f)
    private val sampledX = mutableMapOf<Int, Float>()

    @Before fun setUp() {
        activity = Robolectric.buildActivity(Activity::class.java).setup().visible()
        root = FrameLayout(activity.get())
        activity.get().setContentView(root)
        bitmap = Bitmap.createBitmap(480, 800, Bitmap.Config.ARGB_8888)
        canvas = Canvas(bitmap)
        platform = ComposePrimaryFactory(NoopMessenger()) { activity.get() }.create(activity.get(), 86, null)
        compose = (platform.view as ViewGroup).getChildAt(0) as ComposeView
        compose.setContent {
            val source = remember {
                object : Backdrop {
                    override val isCoordinatesDependent = false
                    override fun DrawScope.drawBackdrop(density: Density,
                        coordinates: LayoutCoordinates?, layerBlock: (GraphicsLayerScope.() -> Unit)?) {
                        sourceDraws++
                        sourceValue = wallpaper.intValue
                        drawRect(if (sourceValue == 1) Color.Blue else Color.Green)
                    }
                }
            }
            val shared = rememberLiveGlassBackdrop(source)
            SideEffect { pass = shared }
            Box(Modifier.fillMaxSize()) {
                LiveGlassBackdropPreparation(shared, Modifier.fillMaxSize())
                repeat(3) { index ->
                    val sampling = remember(shared, index) {
                        object : Backdrop {
                            override val isCoordinatesDependent = true
                            override fun DrawScope.drawBackdrop(density: Density,
                                coordinates: LayoutCoordinates?, layerBlock: (GraphicsLayerScope.() -> Unit)?) {
                                if (coordinates != null) sampledX[index] = coordinates.localToRoot(Offset.Zero).x
                                with(shared.prepared) {
                                    drawBackdrop(density, coordinates, layerBlock)
                                }
                            }
                        }
                    }
                    Box(Modifier.offset(y = (index * 80).dp).size(72.dp)
                        .graphicsLayer { translationX = shift.value }
                        .drawBackdrop(sampling, shape = { RectangleShape }, effects = {},
                            highlight = null, shadow = null))
                }
            }
        }
        root.addView(platform.view, FrameLayout.LayoutParams(480, 800))
        frames(5)
    }

    @After fun tearDown() {
        platform.dispose()
        root.removeAllViews()
        activity.pause().stop().destroy()
        bitmap.recycle()
    }

    @Test fun onePreprocessingLayerIsSharedAndNeverSamplesItsOwnForeground() {
        val actual = requireNotNull(pass)
        assertNotSame(actual.source, actual.prepared)
        assertTrue(actual.prepared.isCoordinatesDependent)
        assertNotNull(actual.prepared.layerCoordinates)
        assertNotNull(actual.prepared.graphicsLayer.renderEffect)
        assertTrue(sourceDraws > 0)
        assertEquals(setOf(0, 1, 2), sampledX.keys)
        assertThrows(IllegalArgumentException::class.java) {
            LiveGlassBackdropPass(actual.prepared, actual.prepared)
        }
    }

    @Test fun changedWallpaperUpdatesTheLivePassWithoutCreatingASnapshotOrReplacingTheLayer() {
        val actual = requireNotNull(pass)
        val layer = actual.prepared.graphicsLayer
        val filter = layer.renderEffect
        val before = sourceDraws
        wallpaper.intValue = 2
        frames(4)
        assertTrue(sourceDraws > before)
        assertEquals(2, sourceValue)
        assertSame(actual, pass)
        assertSame(layer, requireNotNull(pass).prepared.graphicsLayer)
        assertSame(filter, layer.renderEffect)
    }

    @Test fun movingCardsContinueSamplingTheirActualGlobalPositions() {
        val original = sampledX.toMap()
        assertEquals(3, original.size)
        for (position in listOf(24f, 67f, 13f, 0f)) {
            shift.value = position
            frames(3)
            sampledX.forEach { (index, x) -> assertEquals(original.getValue(index) + position, x, .1f) }
        }
    }

    @Test fun detachingTheProducerInvalidatesItsCoordinatesRatherThanLeavingAStaleScene() {
        val actual = requireNotNull(pass)
        // Exercise the actual Flutter platform-view detach/lifecycle path,
        // rather than treating a pending setContent recomposition as detach.
        root.removeView(platform.view)
        frames(3)
        assertNull(actual.prepared.layerCoordinates)
    }

    private fun frames(count: Int) {
        repeat(count) {
            Snapshot.sendApplyNotifications()
            shadowOf(Looper.getMainLooper()).idleFor(Duration.ofMillis(20))
            root.measure(View.MeasureSpec.makeMeasureSpec(480, View.MeasureSpec.EXACTLY),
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
