package com.jimi.liquidglass

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.RectangleShape
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.SubcomposeLayout
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.kyant.backdrop.Backdrop
import com.kyant.backdrop.backdrops.layerBackdrop
import com.kyant.backdrop.backdrops.rememberCombinedBackdrop
import com.kyant.backdrop.backdrops.rememberLayerBackdrop
import com.kyant.backdrop.drawBackdrop
import com.kyant.backdrop.effects.blur
import com.kyant.backdrop.effects.vibrancy

/** Measure the fixed header first, then let the list scroll behind its material.
 * The header never samples itself; only the wallpaper and list are its input.
 */
@Composable
internal fun ContactHeaderLayout(
    backdrop: Backdrop,
    modifier: Modifier = Modifier,
    header: @Composable (Backdrop) -> Unit,
    content: @Composable (Dp) -> Unit,
) {
    val list = rememberLayerBackdrop()
    val input = rememberCombinedBackdrop(backdrop, list)
    SubcomposeLayout(modifier.fillMaxSize()) { constraints ->
        val headerConstraints = constraints.copy(minHeight = 0)
        val headings = subcompose("heading") { header(input) }
            .map { it.measure(headerConstraints) }
        val headingHeight = headings.maxOfOrNull { it.height } ?: 0
        val fade = 28.dp.roundToPx()
        val materialHeight = (headingHeight + fade).coerceAtMost(constraints.maxHeight)
        val material = subcompose("material") {
            ContactHeaderMaterial(input, headingHeight.toDp(), materialHeight.toDp())
        }.map { it.measure(constraints.copy(minHeight = 0)) }
        val pages = subcompose("pages") {
            Box(Modifier.fillMaxSize().layerBackdrop(list)) { content(headingHeight.toDp()) }
        }.map { it.measure(constraints) }
        layout(constraints.maxWidth, constraints.maxHeight) {
            pages.forEach { it.placeRelative(0, 0) }
            material.forEach { it.placeRelative(0, 0) }
            headings.forEach { it.placeRelative(0, 0) }
        }
    }
}

@Composable
private fun ContactHeaderMaterial(backdrop: Backdrop, solidHeight: Dp, height: Dp) {
    val tint = MaterialTheme.colorScheme.surface.copy(alpha = .38f)
    Box(Modifier.fillMaxWidth().height(height)
        // Mask the material only. Text, icons and touch targets stay unblurred.
        .graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }
        .drawWithContent {
            drawContent()
            val edge = (solidHeight.toPx() / size.height.coerceAtLeast(1f)).coerceIn(0f, .999f)
            drawRect(Brush.verticalGradient(0f to Color.White, edge to Color.White,
                1f to Color.Transparent), blendMode = BlendMode.DstIn)
        }
        .drawBackdrop(backdrop = backdrop, shape = { RectangleShape },
            effects = { vibrancy(); blur(14.dp.toPx()) },
            highlight = null, shadow = null,
            onDrawSurface = { drawRect(tint) }))
}
