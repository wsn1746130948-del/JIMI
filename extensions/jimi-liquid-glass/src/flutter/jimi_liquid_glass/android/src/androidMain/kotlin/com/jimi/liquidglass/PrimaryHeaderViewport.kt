package com.jimi.liquidglass

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.RectangleShape
import androidx.compose.ui.layout.SubcomposeLayout
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.kyant.backdrop.Backdrop
import com.kyant.backdrop.backdrops.layerBackdrop
import com.kyant.backdrop.backdrops.rememberCombinedBackdrop
import com.kyant.backdrop.backdrops.rememberLayerBackdrop
import com.kyant.backdrop.drawBackdrop
import com.kyant.backdrop.effects.runtimeShaderEffect
import com.kyant.backdrop.effects.blur

/** Full-height content with a fixed, continuously varying blur below the title.
 * Controls are composed after the optical pass; text/buttons remain sharp.
 */
@Composable
internal fun PrimaryHeaderViewport(
    backdrop: Backdrop,
    modifier: Modifier = Modifier,
    header: @Composable (Backdrop) -> Unit,
    toolbar: (@Composable (Backdrop) -> Unit)? = null,
    content: @Composable (Dp) -> Unit,
) {
    val list = rememberLayerBackdrop()
    val input = rememberCombinedBackdrop(backdrop, list)
    SubcomposeLayout(modifier.fillMaxSize()) { constraints ->
        val loose = constraints.copy(minHeight = 0)
        val titles = subcompose("title") {
            Box(Modifier.fillMaxWidth().pointerInput(Unit) { detectTapGestures { } }) {
                header(input)
            }
        }.map { it.measure(loose) }
        val titleHeight = titles.maxOfOrNull { it.height } ?: 0
        val maxToolbar = ((constraints.maxHeight - titleHeight).coerceAtLeast(0) * .45f).toInt()
        val tools = subcompose("toolbar") {
            if (toolbar != null) Box(Modifier.fillMaxWidth().heightIn(max = maxToolbar.toDp())
                .verticalScroll(rememberScrollState())) { toolbar(input) }
        }.map { it.measure(loose.copy(maxHeight = maxToolbar)) }
        val toolbarHeight = tools.maxOfOrNull { it.height } ?: 0
        val pages = subcompose("pages") {
            Box(Modifier.fillMaxSize().layerBackdrop(list)) {
                content((titleHeight + toolbarHeight).toDp())
            }
        }.map { it.measure(constraints) }
        val filter = subcompose("progressive-blur") {
            Box(Modifier.fillMaxWidth().height(titleHeight.toDp() + 28.dp)
                .drawBackdrop(backdrop = input, shape = { RectangleShape },
                    effects = {
                        blur(12.dp.toPx())
                        runtimeShaderEffect("jimi-progressive-header-v1", HEADER_BLUR, "content") {
                            setFloatUniform("boundary", titleHeight.toFloat())
                            setFloatUniform("fade", 28.dp.toPx())
                        }
                    }, highlight = null, shadow = null))
        }.map { it.measure(loose) }
        layout(constraints.maxWidth, constraints.maxHeight) {
            pages.forEach { it.placeRelative(0, 0) }
            filter.forEach { it.placeRelative(0, 0) }
            titles.forEach { it.placeRelative(0, 0) }
            tools.forEach { it.placeRelative(0, titleHeight) }
        }
    }
}

private const val HEADER_BLUR = """
uniform shader content;
uniform float boundary;
uniform float fade;
half4 main(float2 p) {
    float strength = 1.0 - smoothstep(max(0.0, boundary - fade), boundary + fade, p.y);
    return content.eval(p) * strength;
}
"""
