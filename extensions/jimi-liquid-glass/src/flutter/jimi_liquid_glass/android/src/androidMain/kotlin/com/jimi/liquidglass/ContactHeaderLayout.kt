package com.jimi.liquidglass

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.SubcomposeLayout
import androidx.compose.ui.unit.Dp
import com.kyant.backdrop.Backdrop
import com.kyant.backdrop.backdrops.layerBackdrop
import com.kyant.backdrop.backdrops.rememberCombinedBackdrop
import com.kyant.backdrop.backdrops.rememberLayerBackdrop

/** Keep the header transparent over the same full-window wallpaper/list.
 * Only its individual buttons and selector paint their own glass material.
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
        val pages = subcompose("pages") {
            Box(Modifier.fillMaxSize().layerBackdrop(list)) { content(headingHeight.toDp()) }
        }.map { it.measure(constraints) }
        layout(constraints.maxWidth, constraints.maxHeight) {
            pages.forEach { it.placeRelative(0, 0) }
            headings.forEach { it.placeRelative(0, 0) }
        }
    }
}
