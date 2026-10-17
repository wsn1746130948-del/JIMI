package com.jimi.liquidglass

import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.foundation.gestures.Orientation
import androidx.compose.foundation.gestures.draggable
import androidx.compose.foundation.gestures.rememberDraggableState
import androidx.compose.foundation.gestures.stopScroll
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.pager.PagerState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.kyant.backdrop.Backdrop
import com.kyant.backdrop.backdrops.layerBackdrop
import com.kyant.backdrop.backdrops.rememberCombinedBackdrop
import com.kyant.backdrop.backdrops.rememberLayerBackdrop
import com.kyant.backdrop.drawBackdrop
import com.kyant.backdrop.effects.blur
import com.kyant.backdrop.effects.lens
import com.kyant.backdrop.effects.vibrancy
import com.kyant.backdrop.highlight.Highlight
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlin.math.roundToInt

/** Same 46/40dp, 16/13dp geometry as NativeLiquidContactSegment, not a second bottom bar. */
@Composable
internal fun FlatContactTabs(
    pager: PagerState,
    backdrop: Backdrop,
    modifier: Modifier = Modifier,
    icon: @Composable (Int, Color) -> Unit,
) {
    val scope = rememberCoroutineScope()
    val press = remember { MutableInteractionSource() }
    val pressed by press.collectIsPressedAsState()
    var dragging by remember { mutableStateOf(false) }
    var dragPosition by remember { mutableFloatStateOf(0f) }
    var selection by remember { mutableStateOf<Job?>(null) }
    val ltr = LocalLayoutDirection.current == LayoutDirection.Ltr
    val progress = { (pager.currentPage + pager.currentPageOffsetFraction).coerceIn(0f, 1f) }
    val amount = animateFloatAsState(
        if (dragging || pager.isScrollInProgress) 1f else if (pressed) .6f else 0f,
        spring(dampingRatio = 1f, stiffness = 700f), label = "contactGlass")
    val foreground = MaterialTheme.colorScheme.onSurfaceVariant
    val accent = MaterialTheme.colorScheme.primary
    val dark = androidx.compose.foundation.isSystemInDarkTheme()
    val base = if (dark) Color(0xff212730).copy(alpha = .4f)
        else Color(0xfff4f8fd).copy(alpha = .4f)
    val labels = rememberLayerBackdrop()
    val input = rememberCombinedBackdrop(backdrop, labels)
    val choose: (Int) -> Unit = { index ->
        selection?.cancel()
        selection = scope.launch {
            pager.animateScrollToPage(index, animationSpec = spring(dampingRatio = 1f, stiffness = 500f))
        }
    }

    BoxWithConstraints(modifier.height(46.dp)) {
        val tabWidth = (maxWidth - 6.dp) / 2
        val slot = with(LocalDensity.current) { tabWidth.toPx().coerceAtLeast(1f) }
        val drag = rememberDraggableState { delta ->
            dragPosition = (dragPosition + delta / slot * if (ltr) 1f else -1f).coerceIn(0f, 1f)
            val page = dragPosition.roundToInt()
            // Direct finger position, no queued animation or Python message per sample.
            pager.requestScrollToPage(page, dragPosition - page)
        }
        Box(Modifier.fillMaxSize().draggable(
            state = drag, orientation = Orientation.Horizontal,
            onDragStarted = {
                selection?.cancel()
                pager.stopScroll()
                dragPosition = progress()
                dragging = true
            },
            onDragStopped = {
                dragging = false
                choose(dragPosition.roundToInt())
            },
        )) {
            Row(Modifier.fillMaxSize().drawBackdrop(
                backdrop = backdrop, shape = { RoundedCornerShape(16.dp) },
                effects = { vibrancy(); blur(16.dp.toPx()) },
                highlight = { Highlight.Default.copy(alpha = .18f) }, shadow = null,
                onDrawSurface = { drawRect(base) },
            ).padding(3.dp), verticalAlignment = Alignment.CenterVertically) {
                repeat(2) { index ->
                    Row(Modifier.weight(1f).fillMaxHeight().selectable(
                        selected = pager.currentPage == index,
                        interactionSource = press, indication = null, role = Role.Tab,
                        onClick = { choose(index) }),
                        horizontalArrangement = Arrangement.Center,
                        verticalAlignment = Alignment.CenterVertically) {
                        icon(index, foreground)
                        Spacer(Modifier.width(6.dp))
                        Text(if (index == 0) "好友" else "群聊", color = foreground,
                            fontSize = 13.5.sp, fontWeight = FontWeight.SemiBold)
                    }
                }
            }
            // A native backdrop layer carries the accent labels into the lens.
            // It does not paint another visible row or handle pointer events.
            Row(Modifier.fillMaxSize().clearAndSetSemantics {}.alpha(0f)
                .layerBackdrop(labels).padding(3.dp), verticalAlignment = Alignment.CenterVertically) {
                repeat(2) { index ->
                    Row(Modifier.weight(1f), horizontalArrangement = Arrangement.Center,
                        verticalAlignment = Alignment.CenterVertically) {
                        icon(index, accent)
                        Spacer(Modifier.width(6.dp))
                        Text(if (index == 0) "好友" else "群聊", color = accent,
                            fontSize = 13.5.sp, fontWeight = FontWeight.SemiBold)
                    }
                }
            }
            Box(Modifier.padding(start = 3.dp, top = 3.dp)
                .graphicsLayer {
                    translationX = (if (ltr) progress() else 1f - progress()) * slot
                    scaleX = 1f + .025f * amount.value
                    scaleY = 1f + .05f * amount.value
                }.width(tabWidth).height(40.dp)
                .drawBackdrop(backdrop = input, shape = { RoundedCornerShape(13.dp) },
                    effects = { lens(10.dp.toPx() * amount.value, 14.dp.toPx() * amount.value,
                        chromaticAberration = true) },
                    highlight = { Highlight.Default.copy(alpha = .18f + .27f * amount.value) },
                    shadow = null,
                    onDrawSurface = { drawRect(Color.White.copy(alpha = if (dark) .06f else .12f)) }))
        }
    }
}
