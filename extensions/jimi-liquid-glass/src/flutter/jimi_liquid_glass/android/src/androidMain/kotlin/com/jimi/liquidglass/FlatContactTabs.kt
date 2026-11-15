// 维护说明（职责与约束）
// 好友／群聊顶部选择器的 Compose 实现；静止外观与按住拖动时的材质变化在此组合。
// 触摸位置驱动选中反馈，正式切换事件应与手势完成时机一致，避免每帧回传引起整页刷新。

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
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.LayoutDirection
import androidx.compose.ui.unit.DpOffset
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
import com.kyant.backdrop.shadow.InnerShadow
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlin.math.abs
import kotlin.math.roundToInt

/** Keep the 0.5.8 spring's horizontal overshoot inside this selector's rail. */
// 将逻辑页进度换成物理方向位移，并预留放大后的镜片边缘，避免弹簧把外框推到轨道外。
internal fun contactSelectorOffset(slot: Float, progress: Float, expansion: Float, ltr: Boolean): Float {
    val scale = (1f + .04f * expansion).coerceIn(.96f, 1.09f)
    val edge = slot * (scale - 1f).coerceAtLeast(0f) / 2f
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
    var dragging by remember { mutableStateOf(false) }
    var dragPosition by remember { mutableFloatStateOf(0f) }
    var selection by remember { mutableStateOf<Job?>(null) }
    val ltr = LocalLayoutDirection.current == LayoutDirection.Ltr
    // 镜片跟随真实 Pager 的连续进度，而非等待 Python 选中事件返回。
    val progress = { (pager.currentPage + pager.currentPageOffsetFraction).coerceIn(0f, 1f) }
    val pageMoving by remember(pager) { derivedStateOf {
        pager.isScrollInProgress || abs(pager.currentPageOffsetFraction) > .001f
    } }
    val amount = animateFloatAsState(
        // A requested pager position can be fractional without reporting a
        // scroll mutation. Keep the optics active through those handoff frames.
        if (pressed || dragging || pageMoving) 1f else 0f,
        spring(dampingRatio = 1f, stiffness = 700f), label = "contactGlass")
    val expansion = animateFloatAsState(
        if (pressed || dragging) 1f else 0f,
        spring(dampingRatio = .6f, stiffness = 250f), label = "contactHorizontalExpansion")
    val verticalExpansion = animateFloatAsState(
        if (pressed || dragging) 1f else 0f,
        spring(dampingRatio = .7f, stiffness = 250f), label = "contactVerticalExpansion")
    val foreground = MaterialTheme.colorScheme.onSurfaceVariant
    val accent = MaterialTheme.colorScheme.primary
    val dark = androidx.compose.foundation.isSystemInDarkTheme()
    val base = if (dark) Color(0xff212730).copy(alpha = .4f)
        else Color(0xfff4f8fd).copy(alpha = .4f)
    // Restore the old optical order: frost and glyphs are recorded BEFORE
    // the selector. The lens refracts that live capture while the glyphs'
    // layout/font sizes themselves stay fixed. Never sample the lens itself.
    // 先记录底轨与文字，再让镜片采样；镜片本身不得进入自己的采样输入。
    val frostedRail = rememberLayerBackdrop()
    val selectorBackdrop = rememberCombinedBackdrop(backdrop, frostedRail)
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
            // 新拖动先取消点按动画和旧滚动，再从当前分数进度接手，不能跳回整页索引。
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
                effects = { vibrancy(); blur(16.dp.toPx()) },
                highlight = { Highlight.Default.copy(width = 1.dp, blurRadius = .7.dp, alpha = .18f) },
                shadow = null,
                onDrawSurface = { drawRect(base) },
            )) {
                FlatContactLabels(pager, press, foreground, accent, choose, icon)
            }
            Box(Modifier.padding(start = 3.dp, top = 3.dp)
                .width(tabWidth).height(40.dp)
                .drawBackdrop(backdrop = selectorBackdrop, shape = { RoundedCornerShape(13.dp) },
                    // Let Backdrop compensate the moving/scaling sampling
                    // coordinates itself, as in the upstream native tabs.
                    layerBlock = {
                        val stretch = expansion.value
                        translationX = contactSelectorOffset(slot, progress(), stretch, ltr)
                        scaleX = (1f + .04f * stretch).coerceIn(.96f, 1.09f)
                        scaleY = (1f + .075f * verticalExpansion.value).coerceIn(.96f, 1.12f)
                    },
                    // 0.5.8 kept an 8/12dp lens at rest and raised it to
                    // 10/14dp while interacting. Its shader used the SDF
                    // normal alone (depth=0), not the additional radial term.
                    // Never turn this into a plain frosted block between drags.
                    effects = { val active = amount.value.coerceIn(0f, 1f)
                        lens((8.dp + 2.dp * active).toPx(), (12.dp + 2.dp * active).toPx(),
                            depthEffect = false, chromaticAberration = true) },
                    highlight = { Highlight.Default.copy(width = 1.dp, blurRadius = .7.dp,
                        alpha = .45f) },
                    shadow = null,
                    innerShadow = { val active = amount.value.coerceIn(0f, 1f)
                        InnerShadow(radius = 8.dp * active, offset = DpOffset(0.dp, 1.dp),
                            color = Color.Black.copy(alpha = (if (dark) .12f else .06f) * active)) },
                    onDrawSurface = {
                        drawRect(Color.White.copy(alpha = if (dark) .06f else .12f))
                    }))
        }
    }
}

@Composable
// 每帧前景插值限制在标签子树，避免为颜色变化重组整棵材质/手势树。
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
