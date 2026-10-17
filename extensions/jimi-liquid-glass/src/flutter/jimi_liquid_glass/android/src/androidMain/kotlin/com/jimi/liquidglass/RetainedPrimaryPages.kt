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
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.semantics.clearAndSetSemantics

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
    content: @Composable (Int) -> Unit,
) {
    val transition = updateTransition(selected, label = "primary pages")
    val notify by rememberUpdatedState(onMotionChanged)
    val moving = transition.isRunning || transition.currentState != selected ||
        transition.targetState != selected
    // These state reads change at route commits/start/settle, not for each
    // graphicsLayer animation sample. Report idle even for a same-frame
    // 0 -> 2 -> 0 retarget, whose net selected value has not changed.
    LaunchedEffect(moving, requestSerial) { notify(moving) }
    DisposableEffect(Unit) { onDispose { notify(false) } }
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
    Layout(modifier = modifier.clipToBounds(), content = {
        repeat(3) { page ->
            key(page) {
                val offset = transition.animateFloat(
                    transitionSpec = { spring(dampingRatio = 1f, stiffness = 500f) },
                    label = "primary page $page",
                ) { target -> if (target == page) 0f else if (target > page) -1f else 1f }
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
                Box(Modifier.fillMaxSize().graphicsLayer {
                    translationX = offset.value * size.width
                }.then(inactive)) {
                    content(page)
                }
            }
        }
    }) { measurables, constraints ->
        val placeables = measurables.mapIndexed { page, measurable ->
            if (warmup || page in shown) measurable.measure(constraints) else null
        }
        layout(constraints.maxWidth, constraints.maxHeight) {
            // A direct chat -> mine switch never draws search sliding through
            // the middle. It is retained, but only transition participants draw.
            placeables.forEachIndexed { page, placeable ->
                if (page in shown) placeable?.place(0, 0)
            }
        }
    }
}
