// 维护说明（职责与约束）
// 液态玻璃主页面的 Compose 视图树：组装聊天、搜索、我的及底部导航与材质。
// 列表内容来自宿主模型，手势和动画在原生帧时钟下运行；业务动作通过明确的回调交给宿主。
// 背景采样层与卡片前景必须分离，否则折射可能采到自身而产生灰边、反馈或重复模糊。

package com.jimi.liquidglass

import android.content.res.Configuration
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.spring
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.LocalOverscrollFactory
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.focus.focusProperties
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.LayoutCoordinates
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.drawscope.drawIntoCanvas
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.draw.blur
import androidx.compose.ui.draw.BlurredEdgeTreatment
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.RectangleShape
import androidx.compose.ui.layout.SubcomposeLayout
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.sp
import coil3.compose.AsyncImage
import coil3.request.ImageRequest
import coil3.request.CachePolicy
import com.kyant.backdrop.Backdrop
import com.kyant.backdrop.backdrops.layerBackdrop
import com.kyant.backdrop.backdrops.rememberLayerBackdrop
import com.kyant.backdrop.catalog.components.LiquidBottomTab
import com.kyant.backdrop.catalog.components.LiquidBottomTabs
import com.kyant.backdrop.drawBackdrop
import com.kyant.backdrop.effects.blur
import com.kyant.backdrop.effects.lens
import com.kyant.backdrop.effects.vibrancy
import com.kyant.backdrop.shadow.Shadow
import kotlinx.coroutines.isActive
import org.json.JSONArray
import org.json.JSONObject

@Composable
// 以数组对象为缓存键，把外部 JSON 投影成当前展示列表，避免无内容变化时重复拆装。
private fun JSONObject.rememberRows(name: String): List<JSONObject> {
    val array = optJSONArray(name)
    return remember(array) {
        if (array == null) emptyList() else (0 until array.length()).mapNotNull { array.optJSONObject(it) }
    }
}
private fun color(value: String, fallback: Color): Color =
    try { Color(android.graphics.Color.parseColor(value)) } catch (_: Exception) { fallback }

// Cards do not need the upstream navigation's broad 24dp shadow. Keep depth
// while bounding offscreen blur area on high-DPR, 120Hz phone viewports.
internal val PrimaryCardShadow = Shadow(radius = 8.dp,
    offset = androidx.compose.ui.unit.DpOffset(0.dp, 2.dp),
    color = Color.Black.copy(alpha = .08f))

/** LayoutCoordinates tracks scroll and layer translations; resolve its root bounds only on demand. */
// 只保存 LayoutCoordinates，点击时才解析当前位置，以包含滚动和图层位移。
private class ActionAnchor : () -> Rect? {
    private var coordinates: LayoutCoordinates? = null
    fun placed(value: LayoutCoordinates) { coordinates = value }
    override fun invoke(): Rect? = coordinates?.takeIf { it.isAttached }?.boundsInRoot()
}

private fun JSONObject.withBounds(anchor: ActionAnchor, density: Float): JSONObject {
    val rect = anchor() ?: return this
    return put("bounds", JSONArray(listOf(rect.left / density, rect.top / density,
        rect.width / density, rect.height / density)))
}

/** Navigation, real wallpaper and all three primary pages share THIS Compose backdrop. */
@Composable
internal fun JimiComposePrimary(model: JSONObject,
                               avatarHandoff: ChatAvatarHandoff? = null,
                               onPrimaryMotionChanged: (Boolean) -> Unit = {},
                               preparationActive: Boolean = true,
                               canPrepare: () -> Boolean = { true },
                               send: (JSONObject) -> Unit) {
    val generation = model.optString("generation")
    val dark = model.optBoolean("dark")
    val accent = color(model.optString("accent"), Color(0xff0088ff))
    val colors = remember(dark, accent) {
        if (dark) darkColorScheme(primary = accent) else lightColorScheme(primary = accent)
    }
    val safe = model.optJSONObject("safe_insets")
    fun inset(edge: String) = (safe?.optDouble(edge, 0.0) ?: 0.0)
        .takeIf { it.isFinite() && it >= 0.0 }?.toFloat()?.dp ?: 0.dp
    val safeTop = inset("top")
    val safeBottom = inset("bottom")
    val safeLeft = inset("left")
    val safeRight = inset("right")
    val scrollTail = 84.dp + safeBottom
    val originalConfiguration = LocalConfiguration.current
    val configuration = remember(originalConfiguration, dark) {
        Configuration(originalConfiguration).apply {
            uiMode = (uiMode and Configuration.UI_MODE_NIGHT_MASK.inv()) or
                (if (dark) Configuration.UI_MODE_NIGHT_YES else Configuration.UI_MODE_NIGHT_NO)
        }
    }
    // Android's stretch edge effect deforms a separate RenderNode after
    // Backdrop captured its coordinates. OpticalScrollContent replaces it
    // with placement-only rubber banding, keeping live wallpaper/lenses in
    // the same space while a finger keeps pulling at a list edge.
    CompositionLocalProvider(LocalConfiguration provides configuration,
        LocalOverscrollFactory provides null) {
    MaterialTheme(colorScheme = colors) {
        key(generation) {
            // Navigation acknowledgements must not rebuild every list/card mid-spring.
            // 内容版本与导航确认分开缓存，更新 tab 壳层不能让全部联系人/搜索结果重新构建。
            val contentModel = remember(model.optLong("content_revision")) { model }
            var selected by rememberSaveable { mutableIntStateOf(model.optInt("tab")) }
            var functionsEditing by remember { mutableStateOf(false) }
            LaunchedEffect(contentModel.featureEnabled("functions"), contentModel.featureEnabled("search")) {
                if (!contentModel.featureEnabled("functions") || !contentModel.featureEnabled("search"))
                    functionsEditing = false
            }
            val functionPageScale = animateFloatAsState(if (functionsEditing) .97f else 1f,
                spring(dampingRatio = .9f, stiffness = 500f), label = "functions page depth")
            var serial by remember { mutableLongStateOf(0L) }
            var pageTab by remember { mutableIntStateOf(selected) }
            var pageSerial by remember { mutableLongStateOf(serial) }
            var switching by remember { mutableStateOf(false) }
            val focus = LocalFocusManager.current
            val currentSend by rememberUpdatedState(send)
            // 每个动作携带当前 generation，Python 端可据此拒绝旧原生视图的迟到事件。
            val dispatch: (String, JSONObject?) -> Unit = remember(generation) {
                { name, payload ->
                    currentSend(JSONObject().put("generation", generation).put("name", name)
                        .put("payload", payload ?: JSONObject()))
                }
            }
            // 只有不早于本地导航序号的宿主确认才可改选中页，避免慢回包把新手势拉回旧 tab。
            LaunchedEffect(model.optLong("nav_ack"), model.optInt("tab")) {
                val target = model.optInt("tab").coerceIn(0, 2)
                if (model.optLong("nav_ack") >= serial && target != selected) {
                    switching = true
                    selected = target
                }
            }
            LaunchedEffect(selected, serial) {
                if (pageTab != selected || pageSerial != serial) {
                    // Let the lens start on this frame, independently of composing the destination.
                    withFrameNanos { }
                    pageTab = selected
                    pageSerial = serial
                } else {
                    switching = false
                }
            }
            LaunchedEffect(model.optLong("dismiss_focus")) { focus.clearFocus() }
            val source = rememberLayerBackdrop()
            val wallpaper = rememberLayerBackdrop()
            // 壁纸、包含页面的导航采样层与卡片预处理输入分别保存，阻断材质自采样反馈。
            val cardMaterial = rememberLiveGlassBackdrop(wallpaper)
            val choose: (Int) -> Unit = { index ->
                if (index != selected && !switching) {
                    switching = true
                    onPrimaryMotionChanged(true)
                    focus.clearFocus()
                    selected = index
                    serial++
                    dispatch("tab", JSONObject().put("index", index).put("serial", serial))
                }
            }
            Box(Modifier.fillMaxSize().graphicsLayer {
                scaleX = functionPageScale.value; scaleY = functionPageScale.value
                translationY = (1f - functionPageScale.value) * 140.dp.toPx()
            }.background(colors.background)) {
                Box(Modifier.fillMaxSize().layerBackdrop(source)) {
                    Box(Modifier.fillMaxSize().layerBackdrop(wallpaper)) { Wallpaper(contentModel, dark) }
                    LiveGlassBackdropPreparation(cardMaterial, Modifier.fillMaxSize())
                    RetainedPrimaryPages(pageTab, modifier = Modifier.fillMaxSize().padding(
                        start = safeLeft, end = safeRight),
                        onMotionChanged = { active ->
                            if (pageTab == selected && pageSerial == serial) {
                                switching = active
                                onPrimaryMotionChanged(active)
                                dispatch("navigation_motion", JSONObject()
                                    .put("active", active).put("serial", pageSerial))
                            }
                        }, requestSerial = pageSerial,
                        performanceMode = model.optBoolean("advanced"),
                        preparationKey = "$dark|$accent|${model.optString("wallpaper")}|" +
                            "${originalConfiguration.screenWidthDp}x${originalConfiguration.screenHeightDp}",
                        preparationActive = preparationActive, canPrepare = canPrepare) { tab ->
                        if (contentModel.featureEnabled(listOf("chat", "search", "mine")[tab])) when (tab) {
                            0 -> Contacts(contentModel, wallpaper, cardMaterial.prepared, scrollTail, safeTop, avatarHandoff, dispatch)
                            1 -> Search(contentModel, wallpaper, cardMaterial.prepared, scrollTail, safeTop, selected == 1,
                                { functionsEditing = it }, dispatch)
                            else -> Mine(contentModel, wallpaper, cardMaterial.prepared, scrollTail, safeTop, dispatch)
                        }
                    }
                }
                // Original upstream component, not a Flutter rewrite or a screenshot overlay.
                LiquidBottomTabs(selectedTabIndex = { selected }, onTabSelected = choose,
                    backdrop = source, tabsCount = 3,
                    modifier = Modifier.align(Alignment.BottomCenter).padding(
                        start = 14.dp + safeLeft, end = 14.dp + safeRight,
                        top = 10.dp, bottom = 10.dp + safeBottom)
                        .pointerInput(selected, switching, contentModel.optBoolean("searched")) {
                            if (selected != 1 || switching || !contentModel.optBoolean("searched")) return@pointerInput
                            // The draggable lens sits above the selected button. Observe a single
                            // short tap without consuming its drag, press, or refraction gestures.
                            awaitEachGesture {
                                val down = awaitFirstDown(requireUnconsumed = false, pass = PointerEventPass.Initial)
                                val padding = 4.dp.toPx()
                                val tabWidth = (size.width - padding * 2) / 3f
                                if (down.position.x !in (padding + tabWidth)..(padding + tabWidth * 2)) return@awaitEachGesture
                                do {
                                    val event = awaitPointerEvent(PointerEventPass.Initial)
                                    val change = event.changes.singleOrNull() ?: break
                                    if (change.id != down.id ||
                                        (change.position - down.position).getDistance() > viewConfiguration.touchSlop ||
                                        change.uptimeMillis - down.uptimeMillis >= viewConfiguration.longPressTimeoutMillis) break
                                    if (!change.pressed) {
                                        dispatch("search_home", JSONObject())
                                        break
                                    }
                                } while (true)
                            }
                        }) {
                    listOf("聊天", "搜索", "我的").forEachIndexed { index, title ->
                        LiquidBottomTab(onClick = {
                            if (index == 1 && selected == 1 && !switching) {
                                if (contentModel.optBoolean("searched")) dispatch("search_home", JSONObject())
                            } else choose(index)
                        }) {
                            Glyph(index, Modifier.size(24.dp), MaterialTheme.colorScheme.onBackground)
                            Text(title, fontSize = 12.sp, color = MaterialTheme.colorScheme.onBackground)
                        }
                    }
                }
                if (switching) {
                    Box(Modifier.matchParentSize().pointerInput(Unit) {
                        awaitPointerEventScope {
                            while (true) awaitPointerEvent(PointerEventPass.Initial)
                                .changes.forEach { it.consume() }
                        }
                    })
                }
            }
        }
    }
    }
}

private fun JSONObject.featureEnabled(name: String): Boolean =
    optJSONObject("features")?.optBoolean(name, true) ?: true

@Composable
private fun Wallpaper(model: JSONObject, dark: Boolean) {
    val path = model.optString("wallpaper")
    val colors = if (dark) listOf(Color(0xff121212), Color(0xff17283a), Color(0xff211c31), Color(0xff121212))
        else listOf(Color(0xfffafafa), Color(0xffdceeff), Color(0xffe9e4fa), Color(0xfff3fbfc))
    // Same stops and photograph veil as the Flutter full-window wallpaper,
    // including the status/camera region and native -> secondary handoff.
    Box(Modifier.fillMaxSize().background(Brush.linearGradient(
        0f to colors[0], .34f to colors[1], .70f to colors[2], 1f to colors[3])))
    if (path.isNotBlank()) {
        AsyncImage(model = imageRequest(path), contentDescription = null, contentScale = ContentScale.Crop,
            modifier = Modifier.fillMaxSize())
        Box(Modifier.fillMaxSize().background((if (dark) Color(0xff121212) else Color(0xfffafafa)).copy(alpha = .30f)))
    }
}

@Composable
private fun Glass(backdrop: Backdrop, modifier: Modifier = Modifier,
                  onClick: (() -> Unit)? = null, content: @Composable ColumnScope.() -> Unit) {
    val opticalDisplacement = LocalOpticalDisplacement.current
    val surface = MaterialTheme.colorScheme.surface.copy(alpha = .4f)
    val shape = RoundedCornerShape(22.dp)
    val interaction = if (onClick == null) Modifier else Modifier.clip(shape).clickable(onClick = onClick)
    // Draw the optical shell/shadow first; only the content/ripple is clipped.
    // An outer clickable would paint a rectangular pressed indication.
    Column(modifier.drawBackdrop(backdrop = backdrop, shape = { shape },
        // Every card samples one live, shared vibrancy/blur pass. Only the
        // position-dependent optical lens belongs to each moving card.
        effects = {
            // Observe placement-only bounce in the draw/effect phase: a
            // retained card must resample wallpaper at its new coordinates.
            opticalDisplacement.value
            lens(24.dp.toPx(), 24.dp.toPx())
        },
        shadow = { PrimaryCardShadow },
        onDrawSurface = { drawRect(surface) }).then(interaction).padding(16.dp), content = content)
}

@Composable
internal fun Header(title: String, busy: Boolean = false, status: String = "",
                   modifier: Modifier = Modifier, topPadding: Dp = 16.dp,
                   actions: @Composable RowScope.() -> Unit = {}) {
    Row(modifier.fillMaxWidth().padding(start = 20.dp, end = 20.dp, top = topPadding, bottom = 16.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Text(title, fontSize = 27.sp, fontWeight = FontWeight.Bold, maxLines = 1,
            modifier = if (status.isBlank()) Modifier.weight(1f) else Modifier)
        if (status.isNotBlank()) {
            // The notice shares the action row instead of inserting another
            // line above the selector. Keep actions/title at their full size;
            // only the central notice wraps, within the same 46dp row.
            Box(Modifier.weight(1f).height(46.dp), contentAlignment = Alignment.Center) {
                Text(status, fontSize = 12.sp, lineHeight = 17.sp,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    textAlign = TextAlign.Center, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
        }
        if (busy) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 1.5.dp,
            color = MaterialTheme.colorScheme.onSurfaceVariant)
        actions()
    }
}

@Composable
// 好友/群聊 Pager 保留两页内容，只在 settledPage 确认后向宿主回传最终分段。
private fun Contacts(model: JSONObject, backdrop: Backdrop, cardBackdrop: Backdrop,
                     scrollTail: Dp, safeTop: Dp, avatarHandoff: ChatAvatarHandoff?, dispatch: (String, JSONObject?) -> Unit) {
    val pager = rememberPagerState(initialPage = model.optInt("contact_tab")) { 2 }
    LaunchedEffect(pager) {
        snapshotFlow { pager.settledPage }.collect { dispatch("contact_tab", JSONObject().put("index", it)) }
    }
    PrimaryHeaderViewport(backdrop = backdrop, safeTop = safeTop, blurBottomInset = 23.dp, header = { headerBackdrop ->
        Header("聊天", busy = model.optBoolean("contacts_loading"),
            status = if (model.optBoolean("contacts_loading")) "" else model.optString("contacts_error"),
            topPadding = 10.dp) {
            if (model.featureEnabled("add_friend")) BadgedBox(badge = { val count = model.optInt("requests"); if (count > 0) Badge { Text(if (count > 99) "99+" else "$count") } }) {
                ContactActionButton(headerBackdrop, group = false,
                    onClick = { dispatch("add_friend", null) })
            }
            if (model.featureEnabled("create_group")) ContactActionButton(headerBackdrop, group = true,
                onClick = { dispatch("create_group", null) })
        }
    }, toolbar = { headerBackdrop ->
      Column(Modifier.fillMaxWidth()) {
        FlatContactTabs(pager = pager, backdrop = headerBackdrop,
            modifier = Modifier.fillMaxWidth().padding(horizontal = 18.dp),
            icon = { index, tint -> Glyph(if (index == 0) 2 else 4, Modifier.size(18.dp), tint) })
        Spacer(Modifier.height(10.dp))
      }
    }) { headerHeight ->
        HorizontalPager(state = pager, modifier = Modifier.fillMaxSize(), beyondViewportPageCount = 1) { page ->
            if (!model.featureEnabled(if (page == 0) "friends" else "groups")) return@HorizontalPager
            val rows = model.rememberRows(if (page == 0) "friends" else "groups")
            OpticalScrollContent { elastic ->
            LazyColumn(contentPadding = PaddingValues(18.dp, headerHeight + 12.dp, 18.dp, scrollTail + 12.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
                modifier = Modifier.fillMaxSize().then(elastic)) {
                if (rows.isEmpty()) item { Text(if (page == 0) "还没有好友" else "还没有群聊", modifier = Modifier.padding(24.dp)) }
                itemsIndexed(rows, key = { index, row -> "${row.optString("id")}:$index" }) { _, row ->
                    val anchor = remember { ActionAnchor() }
                    val portrait = remember { ActionAnchor() }
                    val flightId = row.optString("flight_id")
                    val density = LocalDensity.current.density
                    val payload = { JSONObject().put("id", row.optString("id")).put("group", page == 1)
                        .put("flight_id", flightId)
                        .withBounds(anchor, density) }
                    // 头像锚点注册与 composition 生命周期成对；列表条目离开时释放相应位置回调。
                    DisposableEffect(avatarHandoff, flightId) {
                        avatarHandoff?.attach(flightId, portrait)
                        onDispose { avatarHandoff?.detach(flightId, portrait) }
                    }
                    Glass(cardBackdrop, Modifier.fillMaxWidth().onGloballyPositioned(anchor::placed)
                        .pointerInput(row.optString("id"), flightId) { detectTapGestures(onTap = { dispatch("chat", payload()) }) }) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                            Box(Modifier.onGloballyPositioned {
                                portrait.placed(it)
                                avatarHandoff?.positionChanged(flightId)
                            }
                                .drawWithContent { if (flightId.isEmpty() || avatarHandoff?.hidden != flightId) drawContent() }) {
                                Avatar(row.optString("name"), row.optString("avatar"))
                            }
                            Column(Modifier.weight(1f)) {
                                Text(row.optString("name"), fontWeight = FontWeight.SemiBold, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                val subtitle = row.optString("subtitle")
                                if (subtitle.isNotBlank()) Text(subtitle, fontSize = 12.sp, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                            val badge = row.optString("badge")
                            if (badge.isNotBlank()) Badge { Text(badge) }
                            Text("›", fontSize = 24.sp)
                        }
                    }
                }
                if (page == 1 && model.optBoolean("secure_group_entry")) item(key = "secure-group-entry") {
                    Glass(cardBackdrop, Modifier.fillMaxWidth().clickable { dispatch("secure_groups", null) }) {
                        Text("加密群", fontWeight = FontWeight.SemiBold)
                    }
                }
            }
            }
        }
    }
}

@Composable
private fun ContactActionButton(backdrop: Backdrop, group: Boolean, onClick: () -> Unit) {
    val tint = MaterialTheme.colorScheme.surface.copy(alpha = .46f)
    Box(Modifier.size(46.dp).drawBackdrop(backdrop = backdrop, shape = { CircleShape },
        effects = { vibrancy(); blur(10.dp.toPx()) },
        highlight = { com.kyant.backdrop.highlight.Highlight.Default.copy(alpha = .24f) },
        shadow = null, onDrawSurface = { drawRect(tint) })
        .clip(CircleShape).clickable(onClickLabel = if (group) "创建群聊" else "添加好友 / 申请入群", onClick = onClick),
        contentAlignment = Alignment.Center) {
        ContactActionGlyph(group, Modifier.size(23.dp), MaterialTheme.colorScheme.onBackground)
    }
}

@Composable
private fun ContactActionGlyph(group: Boolean, modifier: Modifier, tint: Color) {
    Canvas(modifier) {
        val w = size.width; val h = size.height
        val frontX = if (group) .31f else .36f
        if (group) {
            // A second, smaller silhouette sits behind the foreground person,
            // leaving the add sign separate and legible at the actual icon size.
            drawCircle(tint, w * .13f, Offset(w * .62f, h * .29f))
            drawPath(Path().apply {
                moveTo(w * .58f, h * .54f)
                cubicTo(w * .70f, h * .51f, w * .79f, h * .62f, w * .79f, h * .75f)
                lineTo(w * .79f, h * .87f); lineTo(w * .67f, h * .87f)
                lineTo(w * .67f, h * .78f)
                cubicTo(w * .67f, h * .68f, w * .64f, h * .60f, w * .58f, h * .54f)
                close()
            }, tint)
        }
        drawCircle(tint, w * .16f, Offset(w * frontX, h * .27f))
        drawPath(Path().apply {
            moveTo(w * (frontX - .30f), h * .79f)
            cubicTo(w * (frontX - .30f), h * .61f,
                w * (frontX - .16f), h * .53f, w * frontX, h * .53f)
            cubicTo(w * (frontX + .16f), h * .53f,
                w * (frontX + .30f), h * .61f, w * (frontX + .30f), h * .79f)
            quadraticTo(w * (frontX + .30f), h * .87f, w * (frontX + .24f), h * .87f)
            lineTo(w * (frontX - .24f), h * .87f)
            quadraticTo(w * (frontX - .30f), h * .87f, w * (frontX - .30f), h * .79f)
            close()
        }, tint)
        val x = .84f
        drawLine(tint, Offset(w * x, h * .27f), Offset(w * x, h * .50f), w * .075f, StrokeCap.Square)
        drawLine(tint, Offset(w * (x - .115f), h * .385f), Offset(w * (x + .115f), h * .385f), w * .075f, StrokeCap.Square)
    }
}

@Composable
private fun Avatar(name: String, url: String, diameter: Dp = 48.dp) {
    Box(Modifier.size(diameter).clip(CircleShape).background(MaterialTheme.colorScheme.primary.copy(alpha = .12f)), contentAlignment = Alignment.Center) {
        Text(name.take(1), color = MaterialTheme.colorScheme.primary, fontWeight = FontWeight.Bold)
        if (url.isNotBlank()) AsyncImage(model = imageRequest(url), contentDescription = null, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
    }
}

@Composable
// 原生图片请求禁用第二份磁盘缓存，持久媒体归属继续由 Python 账号缓存管理。
private fun imageRequest(path: String): ImageRequest {
    val context = LocalContext.current
    // The existing account-scoped Python cache remains the single disk owner.
    return remember(context, path) { ImageRequest.Builder(context).data(path)
        .diskCachePolicy(CachePolicy.DISABLED).build() }
}

@Composable
private fun Search(model: JSONObject, wallpaper: Backdrop, backdrop: Backdrop, scrollTail: Dp, safeTop: Dp, active: Boolean,
                   editingChanged: (Boolean) -> Unit, dispatch: (String, JSONObject?) -> Unit) {
    val searchList = androidx.compose.foundation.lazy.rememberLazyListState()
    var query by rememberSaveable { mutableStateOf(model.optString("query")) }
    var focused by remember { mutableStateOf(false) }
    val focusAmount = animateFloatAsState(if (focused && active) 1f else 0f, spring(dampingRatio = 1f, stiffness = 400f), label = "focus")
    var phase by rememberSaveable { mutableFloatStateOf(0f) }
    val ring = remember { SearchRingRenderer() }
    // 只有搜索页可见且输入获得焦点才推进光环帧时钟，失焦或离页取消协程。
    LaunchedEffect(focused, active) {
        if (focused && active) {
            var previous = withFrameNanos { it }
            while (isActive) withFrameNanos { now ->
                phase = (phase + (now - previous) / 1_000_000_000f * 48f) % 360f
                previous = now
            }
        }
    }
    val focus = LocalFocusManager.current
    LaunchedEffect(active) { if (!active) focused = false }
    LaunchedEffect(model.optString("query")) {
        // A retained search page must still accept history/restored-query updates.
        if (!focused) query = model.optString("query")
    }
    // 提交读取当前输入并再次按功能键检查；事件传递查询，不在 Compose 层调用 AI 或服务端。
    val submit: (String) -> Unit = { name ->
        focus.clearFocus()
        if (model.featureEnabled(if (name == "ai") "ai_search" else "local_search"))
            dispatch(name, JSONObject().put("query", query))
    }
    // The scene/dock remain full-height behind the IME. Only search content
    // avoids it, preserving a usable result viewport without recropping glass.
    PrimaryHeaderViewport(wallpaper, Modifier.fillMaxSize().imePadding().pointerInput(Unit) {
        detectTapGestures { focus.clearFocus() }
    }, safeTop = safeTop, header = { Header("搜索") }, toolbar = { Column {
        if (model.featureEnabled("local_search") || model.featureEnabled("ai_search")) Glass(backdrop, Modifier.fillMaxWidth().padding(horizontal = 18.dp)) {
            Box(Modifier.fillMaxWidth().graphicsLayer { translationY = -3.dp.toPx() * focusAmount.value }) {
            if (!model.optBoolean("advanced")) Canvas(Modifier.matchParentSize()
                .blur(10.dp, BlurredEdgeTreatment.Unbounded).graphicsLayer { alpha = focusAmount.value }) {
                ring.draw(this, phase, 7.dp.toPx())
            }
            OutlinedTextField(value = query, onValueChange = { query = it; dispatch("query", JSONObject().put("query", it)) },
                modifier = Modifier.fillMaxWidth().focusProperties { canFocus = active }.drawBehind {
                    if (!model.optBoolean("advanced") && focusAmount.value > .001f) {
                        ring.draw(this, phase, 1.5.dp.toPx(), focusAmount.value)
                    }
                }.onFocusChanged { focused = it.isFocused; dispatch("focus", JSONObject().put("active", it.isFocused)) },
                placeholder = { Text("搜索内容，或让小基米联网思考", fontSize = 14.sp) }, singleLine = true,
                readOnly = !active,
                shape = RoundedCornerShape(18.dp), keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                keyboardActions = KeyboardActions(onSearch = { submit(if (model.featureEnabled("local_search")) "search" else "ai") }))
            }
            Spacer(Modifier.height(10.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                if (model.featureEnabled("local_search")) Button(onClick = { submit("search") }, modifier = Modifier.weight(1f)) { Text("搜索") }
                if (model.featureEnabled("ai_search")) Button(onClick = { submit("ai") }, modifier = Modifier.weight(1f)) { Text("基米思考") }
            }
        }
        if (model.featureEnabled("local_search") && model.optBoolean("search_loading")) LinearProgressIndicator(Modifier.fillMaxWidth().padding(18.dp))
    } }) { headerHeight ->
      val results = if (model.featureEnabled("local_search")) model.rememberRows("results") else emptyList()
      OpticalScrollContent { elastic ->
        LazyColumn(Modifier.fillMaxSize().then(elastic), state = searchList, contentPadding = PaddingValues(18.dp, headerHeight + 16.dp, 18.dp, scrollTail + 16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)) {
            val searched = model.featureEnabled("local_search") && model.optBoolean("searched")
            val error = model.optString("search_error")
            if (!searched && model.featureEnabled("announcement")) item { Glass(backdrop, Modifier.fillMaxWidth()) { Text("公告", fontWeight = FontWeight.Bold); Spacer(Modifier.height(10.dp)); Text(model.optString("announcement")) } }
            if (searched && error.isNotBlank()) item { Text(error, color = MaterialTheme.colorScheme.error) }
            else if (searched && results.isEmpty() && !model.optBoolean("search_loading")) item {
                Text("暂未找到相关内容，可以试试联网搜索。", modifier = Modifier.padding(20.dp))
            }
            if (!searched && model.featureEnabled("functions")) item(key = "functions") {
                val functions = model.rememberRows("functions")
                Glass(backdrop, Modifier.fillMaxWidth()
                    .padding(top = if (model.featureEnabled("announcement")) 4.dp else 0.dp)) {
                    key(model.optLong("functions_revision")) {
                        FunctionsGrid(functions, searchList, active, editingChanged, dispatch)
                    }
                }
            }
            itemsIndexed(results) { index, row ->
                // 结果动作附带结果代次，宿主不能仅凭旧索引操作后来刷新出的另一条记录。
                val data = JSONObject().put("index", index).put("result_generation", model.optLong("result_generation"))
                Glass(backdrop, Modifier.fillMaxWidth()) {
                    Text(row.optString("title"), fontWeight = FontWeight.SemiBold)
                    Text(row.optString("domain"), fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
                        TextButton(onClick = { dispatch("result_open", data) }) { Text("打开") }
                        if (model.featureEnabled("chat")) TextButton(onClick = { dispatch("result_share", data) }) { Text("分享") }
                        if (model.featureEnabled("favorites")) TextButton(onClick = { dispatch("result_favorite", data) }) { Text(if (row.optBoolean("favorite")) "★" else "☆", fontSize = 24.sp) }
                    }
                }
            }
            // Use the completed search, never the text the user may be editing now.
            val resultQuery = model.optString("result_query")
            if (model.featureEnabled("web_search") && searched && !model.optBoolean("search_loading") && resultQuery.isNotBlank()) item {
                val anchor = remember { ActionAnchor() }
                val density = LocalDensity.current.density
                Button(onClick = {
                    focus.clearFocus()
                    // Older native builds are explained by the shared action handler.
                    dispatch("web_search", JSONObject().put("query", resultQuery)
                        .put("result_generation", model.optLong("result_generation"))
                        .withBounds(anchor, density))
                }, modifier = Modifier.fillMaxWidth().heightIn(min = 50.dp)
                        .onGloballyPositioned(anchor::placed)) {
                    Glyph(1, Modifier.size(20.dp), MaterialTheme.colorScheme.onPrimary)
                    Spacer(Modifier.width(10.dp))
                    Text("联网搜索", fontSize = 16.sp, fontWeight = FontWeight.SemiBold)
                }
            }
        }
      }
    }
}

/** The halo is draw-phase-only: no gradient/paint/matrix allocation at 120 Hz. */
// 复用 Paint/Matrix/渐变，只有尺寸变化重建 shader；逐帧只改旋转和透明度。
private class SearchRingRenderer {
    private val colors = intArrayOf(0xffff63a7.toInt(), 0xffbe83ff.toInt(), 0xff66b5ff.toInt(),
        0xff67dfce.toInt(), 0xffffd38c.toInt(), 0xffff63a7.toInt())
    private val paint = android.graphics.Paint(android.graphics.Paint.ANTI_ALIAS_FLAG).apply {
        style = android.graphics.Paint.Style.STROKE
    }
    private val matrix = android.graphics.Matrix()
    private var shader: android.graphics.SweepGradient? = null
    private var lastSize = androidx.compose.ui.geometry.Size.Unspecified

    fun draw(scope: androidx.compose.ui.graphics.drawscope.DrawScope,
             phase: Float, width: Float, alpha: Float = 1f) = with(scope) {
        if (lastSize != size) {
            lastSize = size
            shader = android.graphics.SweepGradient(size.width / 2, size.height / 2, colors, null)
            paint.shader = shader
        }
        matrix.setRotate(phase, size.width / 2, size.height / 2)
        shader?.setLocalMatrix(matrix)
        paint.strokeWidth = width
        paint.alpha = (alpha.coerceIn(0f, 1f) * 255).toInt()
        drawIntoCanvas { it.nativeCanvas.drawRoundRect(width/2, width/2, size.width-width/2,
            size.height-width/2, 18.dp.toPx(), 18.dp.toPx(), paint) }
    }
}

@Composable
// 账号资料、菜单与权益都是宿主展示快照；原生只发送动作，不拥有登录或订阅状态。
private fun Mine(model: JSONObject, backdrop: Backdrop, cardBackdrop: Backdrop,
                 scrollTail: Dp, safeTop: Dp, dispatch: (String, JSONObject?) -> Unit) {
    MinePageLayout(backdrop, safeTop = safeTop, header = { Header("我的") }) { headerHeight ->
      OpticalScrollContent { elastic ->
        LazyColumn(modifier = Modifier.fillMaxSize().then(elastic),
            contentPadding = PaddingValues(18.dp, headerHeight + 4.dp, 18.dp, scrollTail + 16.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp)) {
            if (model.featureEnabled("account")) item {
                val anchor = remember { ActionAnchor() }
                val density = LocalDensity.current.density
                Glass(cardBackdrop, Modifier.fillMaxWidth().onGloballyPositioned(anchor::placed), onClick = {
                    dispatch("account", JSONObject().withBounds(anchor, density))
                }) {
                    Row(Modifier.fillMaxWidth().padding(vertical = 8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(16.dp)) {
                        Avatar(model.optString("nickname"), model.optString("avatar"), diameter = 64.dp)
                        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                Text(model.optString("nickname"), modifier = Modifier.weight(1f, fill = false),
                                    fontWeight = FontWeight.Bold, fontSize = 20.sp,
                                    maxLines = 1, overflow = TextOverflow.Ellipsis)
                                if (model.optBoolean("plus_active")) PlusBadge()
                            }
                            val phone = model.optString("phone")
                            if (phone.isNotBlank()) Text("账号 $phone", fontSize = 13.sp, lineHeight = 18.sp,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                                maxLines = 1, overflow = TextOverflow.Ellipsis)
                        }
                    }
                }
            }
            itemsIndexed(listOf("账号" to "account", "外观" to "appearance", "搜索偏好" to "search_preferences", "功能管理" to "functions", "搜索记录" to "history", "收藏" to "favorites", "存储清理" to "cleanup", "软件更新" to "update").filter { (_, action) ->
                model.featureEnabled(when (action) { "cleanup" -> "storage_cleanup"; "update" -> "updates"; else -> action })
            }) { _, (label, action) ->
                val anchor = remember { ActionAnchor() }
                val density = LocalDensity.current.density
                Glass(cardBackdrop, Modifier.fillMaxWidth().onGloballyPositioned(anchor::placed), onClick = {
                    dispatch(action, JSONObject().withBounds(anchor, density))
                }) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(14.dp)) {
                        val glyph = when (action) {
                            "account" -> 2
                            "appearance" -> 5
                            "search_preferences" -> 1
                            "functions" -> 10
                            "history" -> 6
                            "favorites" -> 7
                            "cleanup" -> 8
                            else -> 9
                        }
                        Glyph(glyph, Modifier.size(24.dp), MaterialTheme.colorScheme.primary)
                        Text(label, modifier = Modifier.weight(1f), fontWeight = FontWeight.Medium)
                        Text("›", fontSize = 24.sp)
                    }
                }
            }
            if (model.optBoolean("edition_switch")) item {
                Glass(cardBackdrop, Modifier.fillMaxWidth(), onClick = { dispatch("oxygen", null) }) {
                    Text("切换至 JIMI Oxygen", fontWeight = FontWeight.Medium)
                }
            }
            if (model.featureEnabled("plus")) item {
                val anchor = remember { ActionAnchor() }
                val density = LocalDensity.current.density
                Glass(cardBackdrop, Modifier.fillMaxWidth().onGloballyPositioned(anchor::placed), onClick = {
                    dispatch("plus", JSONObject().withBounds(anchor, density))
                }) {
                    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.CenterHorizontally)) {
                        Text("JIMI", fontWeight = FontWeight.Bold, fontSize = 20.sp)
                        PlusBadge()
                    }
                }
            }
            item {
                Column(Modifier.fillMaxWidth().padding(10.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                    Text("JIMI", fontSize = 12.sp)
                    Text(model.optString("version"), fontSize = 11.sp)
                    if (model.featureEnabled("policies")) TextButton(onClick = { dispatch("policies", null) }) { Text("用户协议与隐私政策", fontSize = 11.sp, color = Color(0xff2878cd)) }
                    if (model.featureEnabled("feedback")) TextButton(onClick = { dispatch("feedback", null) }) { Text("意见与反馈", fontSize = 11.sp, color = Color(0xff2878cd)) }
                }
            }
        }
      }
    }
}

@Composable
internal fun PlusBadge(modifier: Modifier = Modifier) {
    Text("Plus", modifier = modifier.background(Color(0xffd9dadf), RoundedCornerShape(8.dp))
        .padding(horizontal = 7.dp, vertical = 3.dp),
        color = Color(0xff202124), fontWeight = FontWeight.SemiBold,
        fontSize = 13.sp, lineHeight = 16.sp, maxLines = 1)
}

/** Keep the list full-height while the shared viewport progressively softens
 * scrolling cards beneath the fixed heading, preserving the live wallpaper.
 */
@Composable
internal fun MinePageLayout(
    backdrop: Backdrop,
    modifier: Modifier = Modifier,
    safeTop: Dp = 0.dp,
    header: @Composable () -> Unit,
    content: @Composable (Dp) -> Unit,
) = PrimaryHeaderViewport(backdrop, modifier, safeTop = safeTop, header = { header() }, content = content)

/** Recognisable paint palette silhouette, rather than a dotted circular disc. */
internal fun appearancePaletteOutline(w: Float, h: Float): Path = Path().apply {
    moveTo(w * .53f, h * .12f)
    cubicTo(w * .29f, h * .07f, w * .11f, h * .25f, w * .11f, h * .48f)
    cubicTo(w * .11f, h * .73f, w * .30f, h * .90f, w * .54f, h * .88f)
    cubicTo(w * .65f, h * .87f, w * .70f, h * .78f, w * .63f, h * .71f)
    cubicTo(w * .58f, h * .65f, w * .63f, h * .56f, w * .71f, h * .56f)
    lineTo(w * .77f, h * .56f)
    cubicTo(w * .91f, h * .56f, w * .94f, h * .40f, w * .86f, h * .28f)
    cubicTo(w * .80f, h * .18f, w * .67f, h * .12f, w * .53f, h * .12f)
    close()
}

@Composable
private fun Glyph(kind: Int, modifier: Modifier = Modifier, tint: Color = MaterialTheme.colorScheme.onBackground) {
    Canvas(modifier) {
        val w = size.width; val h = size.height; val stroke = Stroke(width = 2.dp.toPx(), cap = StrokeCap.Round)
        when (kind) {
            0 -> {
                val bubble = Path().apply {
                    moveTo(w*.18f,h*.14f); lineTo(w*.82f,h*.14f)
                    quadraticTo(w*.88f,h*.14f,w*.88f,h*.20f); lineTo(w*.88f,h*.66f)
                    quadraticTo(w*.88f,h*.72f,w*.82f,h*.72f); lineTo(w*.31f,h*.72f)
                    lineTo(w*.12f,h*.88f); lineTo(w*.12f,h*.20f)
                    quadraticTo(w*.12f,h*.14f,w*.18f,h*.14f); close()
                }
                drawPath(bubble,tint,style=stroke)
            }
            1 -> { drawCircle(tint,w*.28f,Offset(w*.42f,h*.40f),style=stroke); drawLine(tint,Offset(w*.63f,h*.61f),Offset(w*.88f,h*.87f),stroke.width,StrokeCap.Round) }
            2 -> {
                drawCircle(tint,w*.15f,Offset(w*.5f,h*.26f),style=stroke)
                drawPath(Path().apply {
                    moveTo(w*.15f,h*.89f); lineTo(w*.15f,h*.77f)
                    cubicTo(w*.15f,h*.64f,w*.34f,h*.57f,w*.5f,h*.57f)
                    cubicTo(w*.66f,h*.57f,w*.85f,h*.64f,w*.85f,h*.77f)
                    lineTo(w*.85f,h*.89f); close()
                },tint,style=stroke)
            }
            3 -> { drawCircle(tint,w*.16f,Offset(w*.35f,h*.3f),style=stroke); drawArc(tint,180f,180f,false,Offset(w*.07f,h*.58f),androidx.compose.ui.geometry.Size(w*.55f,h*.5f),style=stroke); drawLine(tint,Offset(w*.72f,h*.45f),Offset(w*.72f,h*.8f),stroke.width); drawLine(tint,Offset(w*.55f,h*.62f),Offset(w*.9f,h*.62f),stroke.width) }
            4 -> {
                val groupStroke = Stroke(width = 1.7.dp.toPx(), cap = StrokeCap.Round)
                // Match the existing Material groups_outlined icon used by
                // Flutter: the centre person is outlined, the side people solid.
                drawCircle(tint, w * .12f, Offset(w * .50f, h * .27f), style = groupStroke)
                drawCircle(tint, w * .105f, Offset(w * .15f, h * .42f))
                drawCircle(tint, w * .105f, Offset(w * .85f, h * .42f))
                drawPath(Path().apply {
                    moveTo(w * .025f, h * .89f); lineTo(w * .025f, h * .75f)
                    cubicTo(w * .025f, h * .65f, w * .14f, h * .60f, w * .23f, h * .63f)
                    cubicTo(w * .18f, h * .70f, w * .17f, h * .76f, w * .17f, h * .83f)
                    lineTo(w * .17f, h * .89f); close()
                    moveTo(w * .975f, h * .89f); lineTo(w * .975f, h * .75f)
                    cubicTo(w * .975f, h * .65f, w * .86f, h * .60f, w * .77f, h * .63f)
                    cubicTo(w * .82f, h * .70f, w * .83f, h * .76f, w * .83f, h * .83f)
                    lineTo(w * .83f, h * .89f); close()
                }, tint)
                drawPath(Path().apply {
                    moveTo(w * .26f, h * .89f); lineTo(w * .26f, h * .76f)
                    cubicTo(w * .26f, h * .64f, w * .38f, h * .57f, w * .50f, h * .57f)
                    cubicTo(w * .62f, h * .57f, w * .74f, h * .64f, w * .74f, h * .76f)
                    lineTo(w * .74f, h * .89f); close()
                }, tint, style = groupStroke)
            }
            5 -> {
                drawPath(appearancePaletteOutline(w, h), tint, style = stroke)
                listOf(Offset(.30f, .39f), Offset(.45f, .27f), Offset(.63f, .28f),
                    Offset(.77f, .40f)).forEach {
                    drawCircle(tint, w * .048f, Offset(it.x * w, it.y * h))
                }
            }
            6 -> { drawCircle(tint,w*.36f,center,style=stroke); drawLine(tint,center,Offset(w*.5f,h*.26f),stroke.width,StrokeCap.Round); drawLine(tint,center,Offset(w*.68f,h*.58f),stroke.width,StrokeCap.Round) }
            7 -> { val star = Path(); repeat(10) { index -> val angle = -Math.PI/2 + index*Math.PI/5; val r = if (index%2==0) w*.4f else w*.19f; val x=w*.5f+r*kotlin.math.cos(angle).toFloat(); val y=h*.5f+r*kotlin.math.sin(angle).toFloat(); if (index==0) star.moveTo(x,y) else star.lineTo(x,y) }; star.close(); drawPath(star,tint,style=stroke) }
            8 -> { drawLine(tint,Offset(w*.2f,h*.28f),Offset(w*.8f,h*.28f),stroke.width); drawLine(tint,Offset(w*.38f,h*.13f),Offset(w*.62f,h*.13f),stroke.width); val body=Path().apply { moveTo(w*.28f,h*.38f); lineTo(w*.32f,h*.85f); lineTo(w*.68f,h*.85f); lineTo(w*.72f,h*.38f) }; drawPath(body,tint,style=stroke) }
            10 -> repeat(4) { cell ->
                drawRoundRect(tint, topLeft = Offset(w * (.14f + .42f * (cell % 2)), h * (.14f + .42f * (cell / 2))),
                    size = androidx.compose.ui.geometry.Size(w * .30f, h * .30f),
                    cornerRadius = androidx.compose.ui.geometry.CornerRadius(w * .055f), style = stroke)
            }
            9 -> { drawLine(tint,Offset(w*.5f,h*.15f),Offset(w*.5f,h*.67f),stroke.width,StrokeCap.Round); val arrow=Path().apply { moveTo(w*.3f,h*.48f); lineTo(w*.5f,h*.68f); lineTo(w*.7f,h*.48f) }; drawPath(arrow,tint,style=stroke); drawLine(tint,Offset(w*.24f,h*.85f),Offset(w*.76f,h*.85f),stroke.width,StrokeCap.Round) }
            else -> { drawRoundRect(tint,Offset(w*.15f,h*.15f),androidx.compose.ui.geometry.Size(w*.7f,h*.7f),androidx.compose.ui.geometry.CornerRadius(w*.15f),style=stroke); drawLine(tint,Offset(w*.32f,h*.5f),Offset(w*.68f,h*.5f),stroke.width,StrokeCap.Round) }
        }
    }
}
