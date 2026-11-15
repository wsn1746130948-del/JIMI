// 维护说明（职责与约束）
// 集中计算好友／群聊标题区域的布局尺寸，避免图标、标题和状态文字各自推算安全区。
// 这里使用的尺寸单位需与调用者一致；修改后检查窄屏、较大字体和系统顶部插孔区域。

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
    // 标题玻璃采样壁纸与列表的组合层，标题内容本身不写回采样层。
    val input = rememberCombinedBackdrop(backdrop, list)
    SubcomposeLayout(modifier.fillMaxSize()) { constraints ->
        val headerConstraints = constraints.copy(minHeight = 0)
        val headings = subcompose("heading") { header(input) }
            .map { it.measure(headerConstraints) }
        // 标题高度由实际测量决定，传给列表作为内容偏移，不根据固定字体/设备尺寸猜测。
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
