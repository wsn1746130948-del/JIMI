// 维护说明（职责与约束）
// 共享实时壁纸预处理层，不保存页面截图；各玻璃卡片仍在各自坐标处独立采样折射。
// prepared 与 source 不能指向同一层；绘制时只记录预处理结果，不把它直接盖在可见壁纸上。
// 节点脱离时清除坐标和效果缓存，避免下一页面沿用失效的位置。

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
// 一份源壁纸共享一层预处理资源；卡片只做各自位置相关的折射，避免重复全屏模糊。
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

    // 仅尺寸/密度变化时重建效果；每次记录最新源层，但不把预处理层直接绘制到窗口。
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

    // 清空采样坐标与效果缓存，旧页面的定位信息不得被重新挂载的节点复用。
    override fun onDetach() {
        pass.prepared.layerCoordinates = null
        coordinates = null
        effects.reset()
    }
}
