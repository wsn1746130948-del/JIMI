// 维护说明（职责与约束）
// 搜索页已下载功能的图标网格，负责长按整理、拖动让位、删除入口和顺序回传。
// 功能 ID 是排序身份，不能用当前索引代替；拖动中的临时位置与最终保存顺序分开维护。

package com.jimi.liquidglass

import androidx.compose.animation.core.animateIntOffsetAsState
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.Animatable
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.detectDragGesturesAfterLongPress
import androidx.compose.foundation.gestures.scrollBy
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.LayoutCoordinates
import androidx.compose.ui.layout.positionInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.platform.LocalViewConfiguration
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.zIndex
import coil3.compose.AsyncImage
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.floor
import kotlin.math.roundToInt

// 功能入口图标框的唯一定义：Flutter 网格（functions_grid.dart）和旧版 Python 网格使用同一组 50/15。
private val FunctionIconSize = 50.dp
private val FunctionIconShape = RoundedCornerShape(15.dp)

// 以稳定 ID 移动一个条目，非法目标和缺失条目保持原列表引用，调用方决定何时持久化。
internal fun reorderedFunctions(ids: List<String>, dragged: String, target: Int): List<String> {
    val from = ids.indexOf(dragged)
    if (from < 0 || target !in ids.indices || from == target) return ids
    return ids.toMutableList().apply { add(target, removeAt(from)) }
}

/** The pointer, insertion gap and neighbor springs stay within this Compose scene. */
@Composable
internal fun FunctionsGrid(rows: List<JSONObject>, listState: LazyListState, active: Boolean,
                           editingChanged: (Boolean) -> Unit,
                           dispatch: (String, JSONObject?) -> Unit) {
    val viewConfiguration = LocalViewConfiguration.current
    val pressConfiguration = remember(viewConfiguration) {
        object : androidx.compose.ui.platform.ViewConfiguration by viewConfiguration {
            override val longPressTimeoutMillis = 350L
        }
    }
    CompositionLocalProvider(LocalViewConfiguration provides pressConfiguration) {
        FunctionsGridContent(rows, listState, active, editingChanged, dispatch)
    }
}

@Composable
private fun FunctionsGridContent(rows: List<JSONObject>, listState: LazyListState, active: Boolean,
                                 editingChanged: (Boolean) -> Unit,
                                 dispatch: (String, JSONObject?) -> Unit) {
    val ids = remember(rows) { rows.map { it.optString("id") }.filter { it.isNotBlank() }.distinct() }
    var order by remember { mutableStateOf(ids) }
    var editing by remember { mutableStateOf(false) }
    var dragged by remember { mutableStateOf<String?>(null) }
    var original by remember { mutableStateOf(emptyList<String>()) }
    var finger by remember { mutableStateOf(Offset.Zero) }
    var grab by remember { mutableStateOf(Offset.Zero) }
    var coordinates by remember { mutableStateOf<LayoutCoordinates?>(null) }
    var gridWidth by remember { mutableFloatStateOf(0f) }
    var gridColumns by remember { mutableIntStateOf(4) }
    val scope = rememberCoroutineScope()
    var returning by remember { mutableStateOf<String?>(null) }
    var releasePoint by remember { mutableStateOf(Offset.Zero) }
    var landing by remember { mutableStateOf(Animatable(1f)) }
    val density = LocalDensity.current
    val haptics = LocalHapticFeedback.current
    val screenHeight = with(density) { LocalConfiguration.current.screenHeightDp.dp.toPx() }
    val edge = with(density) { 110.dp.toPx() }
    val itemHeight = 94.dp
    val cellHeight = with(density) { itemHeight.toPx() }
    val rowLookup = remember(rows) { rows.associateBy { it.optString("id") } }

    // 结束拖动先解除指针状态，再让抬起项动画归位；取消恢复原顺序，成功才回传一次最终排列。
    fun finish(commit: Boolean) {
        val id = dragged
        dragged = null
        if (id != null) {
            releasePoint = finger - (coordinates?.takeIf { it.isAttached }?.positionInRoot() ?: Offset.Zero) - grab
            returning = id
            val motion = Animatable(0f)
            landing = motion
            scope.launch {
                motion.animateTo(1f, spring(dampingRatio = .82f, stiffness = 600f))
                if (landing === motion) returning = null
            }
            if (!commit) order = original.filter { it in ids } + ids.filter { it !in original }
            else if (order != original)
                dispatch("functions_reorder", JSONObject().put("order", JSONArray(order)))
        }
    }
    fun endEditing() {
        finish(false)
        editing = false
        editingChanged(false)
    }
    // 把根坐标手指转换到网格位置，仅进入单元格中心热区时让位，防止边界抖动反复排序。
    fun moveGap() {
        val id = dragged ?: return
        if (gridWidth <= 0f || order.isEmpty()) return
        val cellWidth = gridWidth / gridColumns
        val here = coordinates?.takeIf { it.isAttached }?.positionInRoot() ?: return
        val local = finger - here
        val col = floor(local.x / cellWidth).toInt().coerceIn(0, gridColumns - 1)
        val rowIndex = floor(local.y / cellHeight).toInt().coerceAtLeast(0)
        val candidate = (rowIndex * gridColumns + col).coerceIn(0, order.lastIndex)
        val center = Offset((col + .5f) * cellWidth, (rowIndex + .5f) * cellHeight)
        if (kotlin.math.abs(local.x - center.x) < cellWidth * .40f &&
            kotlin.math.abs(local.y - center.y) < cellHeight * .40f)
            order = reorderedFunctions(order, id, candidate)
    }
    // 宿主返回的新 ID 列表在此同步本地排序；集合改变时取消旧拖动，不能保存已经删除的条目。
    LaunchedEffect(ids) {
        if (ids != order) {
            if (ids.toSet() != order.toSet()) finish(false)
            order = ids
        }
    }
    LaunchedEffect(active) { if (!active) endEditing() }
    DisposableEffect(Unit) { onDispose { editingChanged(false) } }
    // 拖动期间按帧计算边缘自动滚动；松手/取消后 effect 取消，不保留常驻滚动循环。
    LaunchedEffect(dragged) {
        var previous = withFrameNanos { it }
        while (isActive && dragged != null) {
            val now = withFrameNanos { it }
            val delta = ((now - previous) / 1_000_000_000f).coerceAtMost(.04f)
            previous = now
            val speed = when {
                finger.y < edge -> -((edge - finger.y) / edge).coerceIn(0f, 1f)
                finger.y > screenHeight - edge -> ((finger.y - screenHeight + edge) / edge).coerceIn(0f, 1f)
                else -> 0f
            }
            if (speed != 0f) {
                listState.scrollBy(speed * 480f * density.density * delta)
                moveGap()
            }
        }
    }
    Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
        Text("功能", modifier = Modifier.weight(1f), fontWeight = androidx.compose.ui.text.font.FontWeight.Bold)
        if (editing) TextButton(onClick = { endEditing() }) { Text("完成") }
    }
    if (ids.isEmpty()) {
        Text("在“我的”页面的功能管理中添加功能", modifier = Modifier.fillMaxWidth().padding(vertical = 16.dp),
            color = MaterialTheme.colorScheme.onSurfaceVariant, fontSize = 13.sp)
        return
    }
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        val columns = if (maxWidth < 300.dp) 3 else 4
        val cellWidth = constraints.maxWidth.toFloat() / columns
        Box(Modifier.fillMaxWidth().height(itemHeight * ((order.size + columns - 1) / columns))
            .onGloballyPositioned { coordinates = it; gridWidth = it.size.width.toFloat(); gridColumns = columns }) {
            for ((index, id) in order.withIndex()) key(id) {
                // 这里要求 order 中的每个 ID 都存在于本轮 rows；数据删除与本地顺序同步必须维护此不变量。
                val row = rowLookup.getValue(id)
                val origin = IntOffset((index % columns * cellWidth).roundToInt(), (index / columns * cellHeight).roundToInt())
                val position by animateIntOffsetAsState(origin, spring(dampingRatio = .88f, stiffness = 600f), label = "function placement")
                val lifted = dragged == id
                val scale by animateFloatAsState(if (lifted) 1.12f else 1f, spring(dampingRatio = .85f, stiffness = 600f), label = "function lift")
                if (lifted) Box(Modifier.offset { origin }.width(with(density) { cellWidth.toDp() }).height(itemHeight)
                    .padding(5.dp).background(MaterialTheme.colorScheme.primary.copy(alpha = .08f), RoundedCornerShape(16.dp)))
                Column(Modifier.width(with(density) { cellWidth.toDp() }).height(itemHeight)
                    .offset {
                        if (lifted) {
                            val here = coordinates?.takeIf { it.isAttached }?.positionInRoot() ?: Offset.Zero
                            IntOffset((finger.x - here.x - grab.x).roundToInt(), (finger.y - here.y - grab.y).roundToInt())
                        } else if (returning == id) {
                            IntOffset(
                                (releasePoint.x + (origin.x - releasePoint.x) * landing.value).roundToInt(),
                                (releasePoint.y + (origin.y - releasePoint.y) * landing.value).roundToInt())
                        } else position
                    }.zIndex(if (lifted || returning == id) 2f else 0f).graphicsLayer {
                        scaleX = scale; scaleY = scale
                        shadowElevation = if (lifted) 8.dp.toPx() else 0f
                        shape = RoundedCornerShape(14.dp); clip = false
                    }.pointerInput(id, columns, cellWidth) {
                        detectDragGesturesAfterLongPress(
                            onDragStart = { local ->
                                haptics.performHapticFeedback(HapticFeedbackType.LongPress)
                                original = order
                                returning = null
                                dragged = id
                                grab = local
                                val here = coordinates?.takeIf { it.isAttached }?.positionInRoot() ?: Offset.Zero
                                finger = here + Offset(position.x.toFloat(), position.y.toFloat()) + local
                                editing = true
                                editingChanged(true)
                            },
                            onDrag = { change, amount ->
                                change.consume()
                                finger += amount
                                moveGap()
                            }, onDragEnd = { finish(true) }, onDragCancel = { finish(false) })
                    }.clickable(enabled = !editing) { dispatch("function_open", JSONObject().put("id", id)) },
                    horizontalAlignment = Alignment.CenterHorizontally) {
                    Box(Modifier.size(FunctionIconSize).clip(FunctionIconShape)
                        .background(MaterialTheme.colorScheme.primary.copy(alpha = .1f)), contentAlignment = Alignment.Center) {
                        if (row.optString("icon").isBlank()) Text(row.optString("name").take(1), fontSize = 24.sp)
                        else AsyncImage(model = row.optString("icon"), contentDescription = row.optString("name"),
                            // 封面必须铺满入口框并居中裁切：不同功能封面比例不同，留白会让图标看起来大小不一。
                            modifier = Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
                        if (editing && !lifted) TextButton(onClick = {
                            dispatch("function_remove", JSONObject().put("id", id))
                        }, modifier = Modifier.align(Alignment.TopEnd).size(30.dp), contentPadding = PaddingValues(0.dp)) {
                            Text("−", color = MaterialTheme.colorScheme.error, fontSize = 20.sp)
                        }
                    }
                    Spacer(Modifier.height(5.dp))
                    Text(row.optString("name"), maxLines = 1, overflow = TextOverflow.Ellipsis,
                        textAlign = TextAlign.Center, fontSize = 12.sp, modifier = Modifier.padding(horizontal = 3.dp))
                }
            }
        }
    }
}
