package com.jimi.liquidglass

import androidx.compose.foundation.layout.Box
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.neverEqualPolicy
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.RectangleShape
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.drawscope.ContentDrawScope
import androidx.compose.ui.layout.LayoutCoordinates
import androidx.compose.ui.node.DrawModifierNode
import androidx.compose.ui.node.GlobalPositionAwareModifierNode
import androidx.compose.ui.node.ModifierNodeElement
import androidx.compose.ui.node.invalidateDraw
import androidx.compose.ui.platform.InspectorInfo
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.toIntSize
import com.kyant.backdrop.Backdrop
import com.kyant.backdrop.BackdropEffectScopeImpl
import com.kyant.backdrop.backdrops.LayerBackdrop
import com.kyant.backdrop.backdrops.rememberLayerBackdrop
import com.kyant.backdrop.effects.blur
import com.kyant.backdrop.effects.vibrancy

/** One live wallpaper preprocessing layer, never a bitmap/page snapshot.
 * The source is wallpaper-only. Cards and labels cannot feed back into it.
 * Consumers keep the upstream coordinate-aware backdrop and their own lens.
 */
internal class LiveGlassBackdropPass(val source: Backdrop, val prepared: LayerBackdrop) {
    init { require(source !== prepared) { "A glass pass must not sample itself" } }
}

@Composable
internal fun rememberLiveGlassBackdrop(source: Backdrop): LiveGlassBackdropPass {
    val prepared = rememberLayerBackdrop()
    return remember(source, prepared) { LiveGlassBackdropPass(source, prepared) }
}

/** An invisible producer: records only the source, without painting over it.
 * Unlike alpha=0, this draw node cannot be elided as an invisible subtree.
 * The GraphicsLayer stays live; wallpaper changes redraw it, while card motion
 * samples that same layer at each card's real current screen coordinates.
 */
@Composable
internal fun LiveGlassBackdropPreparation(pass: LiveGlassBackdropPass, modifier: Modifier = Modifier) {
    Box(modifier.then(LiveGlassPreparationElement(pass)))
}

private data class LiveGlassPreparationElement(val pass: LiveGlassBackdropPass) :
    ModifierNodeElement<LiveGlassPreparationNode>() {
    override fun create() = LiveGlassPreparationNode(pass)
    override fun update(node: LiveGlassPreparationNode) {
        if (node.pass !== pass) {
            node.pass.prepared.layerCoordinates = null
            node.pass = pass
        }
        node.invalidateDraw()
    }
    override fun InspectorInfo.inspectableProperties() { name = "liveGlassPreparation" }
}

private class LiveGlassPreparationNode(var pass: LiveGlassBackdropPass) :
    Modifier.Node(), DrawModifierNode, GlobalPositionAwareModifierNode {
    private var coordinates: LayoutCoordinates? by mutableStateOf(null, neverEqualPolicy())
    // Use the very same vendored effect implementation as the original cards.
    // Its shader/effect objects are reused until size or density changes.
    private val effects = object : BackdropEffectScopeImpl() {
        override val shape: Shape get() = RectangleShape
    }

    override fun ContentDrawScope.draw() {
        if (effects.update(this)) {
            effects.apply { vibrancy(); blur(8.dp.toPx()) }
            pass.prepared.graphicsLayer.renderEffect = effects.renderEffect
        }
        pass.prepared.graphicsLayer.record(size.toIntSize()) {
            with(pass.source) { drawBackdrop(density = effects, coordinates = coordinates) }
        }
        // In particular, do not draw the prepared layer here. The visible
        // wallpaper must remain sharp outside the individual glass cards.
        drawContent()
    }

    override fun onGloballyPositioned(coordinates: LayoutCoordinates) {
        if (coordinates.isAttached) {
            this.coordinates = coordinates
            pass.prepared.layerCoordinates = coordinates
        }
    }

    override fun onDetach() {
        pass.prepared.layerCoordinates = null
        coordinates = null
        effects.reset()
    }
}
