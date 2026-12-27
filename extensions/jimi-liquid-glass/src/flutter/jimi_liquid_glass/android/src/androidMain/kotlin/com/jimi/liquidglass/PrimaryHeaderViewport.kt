// 维护说明（职责与约束）
// 主页面顶部渐进虚化区域，协调大标题、安全区和滚动内容经过标题下沿时的模糊。
// 模糊边界来自布局测量，不用固定遮罩截断列表；避免在状态栏与内容区之间出现色带。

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

/** Full-height content with a fixed blur from the title bottom to the window top.
 * Controls are composed after the optical pass; text/buttons remain sharp.
 */
@Composable
internal fun PrimaryHeaderViewport(
    backdrop: Backdrop,
    modifier: Modifier = Modifier,
    safeTop: Dp = 0.dp,
    blurBottomInset: Dp = 16.dp,
    header: @Composable (Backdrop) -> Unit,
    toolbar: (@Composable (Backdrop) -> Unit)? = null,
    content: @Composable (Dp) -> Unit,
) {
    val list = rememberLayerBackdrop()
    val input = rememberCombinedBackdrop(backdrop, list)
    // 先测量标题和受限工具栏，再把合计高度传给内容留白；列表仍覆盖全窗口背景。
    SubcomposeLayout(modifier.fillMaxSize()) { constraints ->
        val topInset = safeTop.roundToPx().coerceIn(0, constraints.maxHeight)
        val loose = constraints.copy(minHeight = 0, maxHeight = constraints.maxHeight - topInset)
        val titles = subcompose("title") {
            Box(Modifier.fillMaxWidth().pointerInput(Unit) { detectTapGestures { } }) {
                header(input)
            }
        }.map { it.measure(loose) }
        val titleHeight = titles.maxOfOrNull { it.height } ?: 0
        // 工具栏只占剩余高度的有限部分，内部允许滚动，避免键盘/大字体把结果区域完全挤掉。
        val maxToolbar = ((constraints.maxHeight - topInset - titleHeight).coerceAtLeast(0) * .45f).toInt()
        val tools = subcompose("toolbar") {
            if (toolbar != null) Box(Modifier.fillMaxWidth().heightIn(max = maxToolbar.toDp())
                .verticalScroll(rememberScrollState())) { toolbar(input) }
        }.map { it.measure(loose.copy(maxHeight = maxToolbar)) }
        val toolbarHeight = tools.maxOfOrNull { it.height } ?: 0
        val pages = subcompose("pages") {
            Box(Modifier.fillMaxSize().layerBackdrop(list)) {
                content((topInset + titleHeight + toolbarHeight).toDp())
            }
        }.map { it.measure(constraints) }
        // Inset only the controls; the optical pass starts at screen y=0 so
        // the camera/status region shares the same continuous blur gradient.
        val boundary = (topInset + titleHeight - blurBottomInset.roundToPx())
            .coerceIn(0, constraints.maxHeight)
        val filter = subcompose("progressive-blur") {
            Box(Modifier.fillMaxWidth().height(boundary.toDp())
                .drawBackdrop(backdrop = input, shape = { RectangleShape },
                    effects = {
                        blur(12.dp.toPx())
                        runtimeShaderEffect("jimi-progressive-header-v2", HEADER_BLUR, "content") {
                            setFloatUniform("boundary", boundary.toFloat())
                            setFloatUniform("softnessSpan", 28.dp.toPx())
                        }
                    }, highlight = null, shadow = null))
        }.map { it.measure(constraints.copy(minHeight = 0)) }
        // 绘制顺序固定为内容、渐变模糊、清晰标题与工具栏，模糊不能再次覆盖前景文字。
        layout(constraints.maxWidth, constraints.maxHeight) {
            pages.forEach { it.placeRelative(0, 0) }
            filter.forEach { it.placeRelative(0, 0) }
            titles.forEach { it.placeRelative(0, topInset) }
            tools.forEach { it.placeRelative(0, topInset + titleHeight) }
        }
    }
}

private const val HEADER_BLUR = """
uniform shader content;
uniform float boundary;
uniform float softnessSpan;
half4 main(float2 p) {
    float distance = clamp((boundary - p.y) / max(boundary, 1.0), 0.0, 1.0);
    float strength = pow(smoothstep(0.0, 1.0, distance),
        1.0 + 0.25 * clamp(softnessSpan / max(boundary, 1.0), 0.0, 1.0));
    return content.eval(p) * strength;
}
"""
