// 维护说明（职责与约束）
// 管理三页保留状态和页面切换期间的可见性，避免每次导航都销毁再创建页面。
// 保留页面不等于无限缓存；宿主结束时需要释放页面、回调和绘制资源。

package com.jimi.liquidglass

import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.updateTransition
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.rememberGraphicsLayer
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.semantics.clearAndSetSemantics
import kotlinx.coroutines.channels.Channel

/**
 * Keep the three page compositions and their lazy-list/media caches alive.
 * AnimatedContent keeps saveable values, but recreates the entire destination
 * composition on every visit. Here the spring updates only layer translation;
 * it neither measures a page nor sends a Flutter/Python message on each frame.
 */
@Composable
internal fun RetainedPrimaryPages(
    selected: Int,
    modifier: Modifier = Modifier,
    onMotionChanged: (Boolean) -> Unit = {},
    requestSerial: Long = 0,
    performanceMode: Boolean = false,
    preparationKey: Any? = null,
    preparationActive: Boolean = true,
    canPrepare: () -> Boolean = { true },
    content: @Composable (Int) -> Unit,
) {
    // 保留三页 composition；动画只改变图层位移，业务内容不随每个 spring 帧重新创建。
    val transition = updateTransition(selected, label = "primary pages")
    val notify by rememberUpdatedState(onMotionChanged)
    val moving = transition.isRunning || transition.currentState != selected ||
        transition.targetState != selected
    // These state reads change at route commits/start/settle, not for each
    // graphicsLayer animation sample. Report idle even for a same-frame
    // 0 -> 2 -> 0 retarget, whose net selected value has not changed.
    LaunchedEffect(moving, requestSerial) { notify(moving) }
    DisposableEffect(Unit) { onDispose { notify(false) } }
    // 参与者包括当前与退出页；直接跨页导航不绘制夹在中间、从未选中的页面。
    var participants by remember { mutableStateOf(setOf(selected)) }
    // Measure each page once during the initial layout, before the user can
    // switch tabs. Unplaced pages subsequently have no draw/input/semantics.
    var warmup by remember { mutableStateOf(true) }
    LaunchedEffect(Unit) {
        withFrameNanos { }
        withFrameNanos { }
        warmup = false
    }
    LaunchedEffect(selected, transition.currentState, transition.isRunning) {
        participants = if (!transition.isRunning && transition.currentState == selected)
            setOf(selected) else participants + selected + transition.currentState
    }
    val shown = participants + selected
    val eligible by rememberUpdatedState(canPrepare)
    val prepared = remember(performanceMode, preparationKey) { mutableSetOf<Int>() }
    // 预热完成通知只保留最新值，随 composition 销毁关闭，避免跨生命周期等待。
    val recorded = remember { Channel<Int>(Channel.CONFLATED) }
    DisposableEffect(recorded) { onDispose { recorded.close() } }
    var preparing by remember { mutableStateOf<Int?>(null) }
    var pointerDown by remember { mutableStateOf(false) }
    val preparationAllowed = performanceMode && preparationActive && !moving && !pointerDown
    // At most the two never-drawn sibling pages. Record real text/layout/lens
    // display lists, one per idle frame, without painting hidden page pixels.
    // This is bounded preparation, not a promise to pin GPU clocks: a driver
    // may still defer native shader compilation until a layer is visible.
    val preparationLayer = if (performanceMode && preparationActive) rememberGraphicsLayer() else null
    // 准备过程由交互和模型键控制，导航或按下指针就取消本轮；每次只记录一个未显示兄弟页。
    LaunchedEffect(preparationAllowed, preparationKey, selected, requestSerial) {
        preparing = null
        if (preparationAllowed) {
            withFrameNanos { }
            withFrameNanos { }
            for (page in 0..2) {
                if (page == selected || page in prepared) continue
                if (!eligible()) break
                preparing = page
                while (recorded.receive() != page) { }
                preparing = null
                if (!eligible()) break
                prepared.add(page)
                withFrameNanos { }
            }
        }
    }
    val preparingPage = preparing.takeIf { preparationAllowed }
    Layout(modifier = modifier.clipToBounds().pointerInput(performanceMode) {
        if (performanceMode) try {
            awaitPointerEventScope {
                while (true) {
                    val event = awaitPointerEvent(PointerEventPass.Initial)
                    pointerDown = event.changes.any { it.pressed }
                }
            }
        } finally { pointerDown = false }
    }, content = {
        repeat(3) { page ->
            key(page) {
                val offset = transition.animateFloat(
                    transitionSpec = { spring(dampingRatio = 1f, stiffness = 500f) },
                    label = "primary page $page",
                ) { target -> if (target == page) 0f else if (target > page) -1f else 1f }
                // 离场页虽然短暂可见，必须取消语义与命中，不能触发旧 tab 中的业务按钮。
                val inactive = if (page == selected) Modifier else Modifier
                    .clearAndSetSemantics { }
                    .pointerInput(Unit) {
                        // A departing card can remain visible for a few frames,
                        // but must not open the old page's action under a new tab.
                        awaitPointerEventScope {
                            while (true) {
                                val event = awaitPointerEvent(PointerEventPass.Initial)
                                event.changes.forEach { it.consume() }
                            }
                        }
                    }
                val preparingThisPage = page == preparingPage && page !in shown
                Box(Modifier.fillMaxSize().graphicsLayer {
                    translationX = if (preparingThisPage) 0f else offset.value * size.width
                }.drawWithContent {
                    if (preparingThisPage && preparationLayer != null && eligible()) {
                        preparationLayer.record { this@drawWithContent.drawContent() }
                        // Deliberately don't draw this recording into the
                        // window; no ghost page, input, or intermediate tab.
                        recorded.trySend(page)
                    } else if (!preparingThisPage) {
                        drawContent()
                        prepared.add(page)
                    } else {
                        recorded.trySend(page)
                    }
                }.then(inactive)) {
                    content(page)
                }
            }
        }
    }) { measurables, constraints ->
        val placeables = measurables.mapIndexed { page, measurable ->
            if (warmup || page in shown || page == preparingPage) measurable.measure(constraints) else null
        }
        layout(constraints.maxWidth, constraints.maxHeight) {
            // A direct chat -> mine switch never draws search sliding through
            // the middle. It is retained, but only transition participants draw.
            // Hidden preparation is placed first. It cannot cover selected
            // controls or intercept their gesture while recording a layer.
            preparingPage?.takeIf { it !in shown }?.let { placeables[it]?.place(0, 0) }
            placeables.forEachIndexed { page, placeable ->
                if (page in shown) placeable?.place(0, 0)
            }
        }
    }
}
