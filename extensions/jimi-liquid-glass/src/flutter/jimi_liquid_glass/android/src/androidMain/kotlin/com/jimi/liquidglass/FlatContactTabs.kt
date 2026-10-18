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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.lerp
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalLayoutDirection
import androidx.compose.ui.platform.LocalViewConfiguration
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.DpOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.kyant.backdrop.Backdrop
import com.kyant.backdrop.backdrops.layerBackdrop
import com.kyant.backdrop.backdrops.rememberLayerBackdrop
import com.kyant.backdrop.drawBackdrop
import com.kyant.backdrop.effects.blur
import com.kyant.backdrop.effects.lens
import com.kyant.backdrop.effects.vibrancy
import com.kyant.backdrop.highlight.Highlight
import com.kyant.backdrop.shadow.InnerShadow
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlin.math.abs
import kotlin.math.roundToInt

/** Keep the growing lens inside the rail, with no vertical geometry changes. */
internal fun contactSelectorOffset(slot: Float, progress: Float, expansion: Float, ltr: Boolean): Float {
    val edge = slot * .045f * expansion.coerceIn(0f, 1f) / 2f
    return ((if (ltr) progress else 1f - progress).coerceIn(0f, 1f) * slot)
        .coerceIn(edge, slot - edge)
}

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
    var held by remember { mutableStateOf(false) }
    var dragging by remember { mutableStateOf(false) }
    var dragPosition by remember { mutableFloatStateOf(0f) }
    var selection by remember { mutableStateOf<Job?>(null) }
    val ltr = LocalLayoutDirection.current == LayoutDirection.Ltr
    val holdDelay = LocalViewConfiguration.current.longPressTimeoutMillis
    LaunchedEffect(pressed, holdDelay) {
        // A release/cancel also cancels the pending hold, so a quick tap cannot
        // grow the shell after the finger has already left the selector.
        held = false
        if (pressed) {
            delay(holdDelay)
            held = true
        }
    }
    val progress = { (pager.currentPage + pager.currentPageOffsetFraction).coerceIn(0f, 1f) }
    val amount = animateFloatAsState(
        if (pressed || dragging || pager.isScrollInProgress) 1f else 0f,
        spring(dampingRatio = 1f, stiffness = 700f), label = "contactGlass")
    val expansion = animateFloatAsState(
        if (held || dragging) 1f else if (pressed) .18f else 0f,
        spring(dampingRatio = .8f, stiffness = 500f), label = "contactHoldExpansion")
    val foreground = MaterialTheme.colorScheme.onSurfaceVariant
    val accent = MaterialTheme.colorScheme.primary
    val dark = androidx.compose.foundation.isSystemInDarkTheme()
    val base = if (dark) Color(0xff212730).copy(alpha = .30f)
        else Color(0xfff4f8fd).copy(alpha = .28f)
    // Refraction must sample the finished frosted rail, not the raw list below
    // it. Sampling the list again would punch a clear window through the blur.
    // Capture the finished rail INCLUDING its soft edge reflection. The
    // drawBackdrop export omits HighlightElement, leaving only an almost
    // uniform blur for the lens to bend, especially on the default wallpaper.
    // This sibling contains no labels, so refraction cannot magnify them.
    val frostedRail = rememberLayerBackdrop()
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
            Box(Modifier.fillMaxSize().layerBackdrop(frostedRail).drawBackdrop(
                backdrop = backdrop, shape = { RoundedCornerShape(16.dp) },
                effects = { vibrancy(); blur(8.dp.toPx()) },
                highlight = { Highlight.Default.copy(width = 1.dp, blurRadius = .7.dp, alpha = .65f) },
                shadow = null,
                onDrawSurface = { drawRect(base) },
            ))
            Box(Modifier.padding(start = 3.dp, top = 3.dp)
                .width(tabWidth).height(40.dp)
                .drawBackdrop(backdrop = frostedRail, shape = { RoundedCornerShape(13.dp) },
                    // Let Backdrop compensate the moving/scaling sampling
                    // coordinates itself, as in the upstream native tabs.
                    layerBlock = {
                        val stretch = expansion.value.coerceIn(0f, 1f)
                        translationX = contactSelectorOffset(slot, progress(), stretch, ltr)
                        scaleX = 1f + .045f * stretch
                        scaleY = 1f
                    },
                    // Same native lens/dispersion recipe as LiquidBottomTabs,
                    // but sample the finished frost and never the foreground.
                    effects = { val active = amount.value.coerceIn(0f, 1f)
                        lens(10.dp.toPx() * active, 14.dp.toPx() * active,
                            chromaticAberration = true) },
                    highlight = { Highlight.Default.copy(width = 1.dp, blurRadius = .7.dp,
                        alpha = .72f * amount.value.coerceIn(0f, 1f)) },
                    shadow = null,
                    innerShadow = { val active = amount.value.coerceIn(0f, 1f)
                        InnerShadow(radius = 8.dp * active, offset = DpOffset(0.dp, 1.dp),
                            color = Color.Black.copy(alpha = (if (dark) .12f else .06f) * active)) },
                    onDrawSurface = {
                        val active = amount.value.coerceIn(0f, 1f)
                        drawRect((if (dark) Color.White else Color.Black).copy(alpha = .1f * (1f - active)))
                        drawRect(Color.Black.copy(alpha = .03f * active))
                    }))
            // Foreground is drawn once, above the optical shell. A moving or
            // growing lens must never magnify, warp, or duplicate these labels.
            FlatContactLabels(pager, press, foreground, accent, choose, icon)
        }
    }
}

@Composable
private fun FlatContactLabels(
    pager: PagerState,
    press: MutableInteractionSource,
    foreground: Color,
    accent: Color,
    choose: (Int) -> Unit,
    icon: @Composable (Int, Color) -> Unit,
) {
    // Keep per-frame foreground color reads here; they must not recompose the
    // backdrop and gesture tree for every sample of a list swipe.
    val progress = (pager.currentPage + pager.currentPageOffsetFraction).coerceIn(0f, 1f)
    Row(Modifier.fillMaxSize().padding(3.dp), verticalAlignment = Alignment.CenterVertically) {
        repeat(2) { index ->
            val selectedAmount = (1f - abs(progress - index)).coerceIn(0f, 1f)
            val labelColor = lerp(foreground, accent, selectedAmount)
            Row(Modifier.weight(1f).fillMaxHeight().selectable(
                selected = pager.currentPage == index,
                interactionSource = press, indication = null, role = Role.Tab,
                onClick = { choose(index) }),
                horizontalArrangement = Arrangement.Center,
                verticalAlignment = Alignment.CenterVertically) {
                icon(index, labelColor)
                Spacer(Modifier.width(6.dp))
                Text(if (index == 0) "好友" else "群聊", color = labelColor,
                    fontSize = 13.5.sp, fontWeight = FontWeight.SemiBold)
            }
        }
    }
}
