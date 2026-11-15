// 维护说明（职责与约束）
// 独立原生浏览器页面，管理 JIMI 搜索输入栏、WebView、返回导航和视频沉浸状态。
// 会话参数取自 NativeBrowserSessions；Activity 恢复时不能绕过上层的账号和封禁检查。
// 结束时需要通知会话注册表并销毁浏览资源；暂停与永久关闭是不同的生命周期动作。

package com.jimi.liquidglass

import android.animation.Animator
import android.animation.AnimatorListenerAdapter
import android.animation.ObjectAnimator
import android.animation.ValueAnimator
import android.app.Activity
import android.content.res.Configuration
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.Typeface
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.text.InputFilter
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.view.WindowInsets
import android.view.WindowInsetsController
import android.view.WindowManager
import android.view.animation.LinearInterpolator
import android.view.animation.PathInterpolator
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import android.window.OnBackInvokedCallback
import android.window.OnBackInvokedDispatcher
import org.json.JSONObject

/** The launch URL selects an engine once. Following links must not change it. */
internal fun nativeBrowserUsesBing(initialUrl: String): Boolean =
    Uri.parse(initialUrl).host.let { host ->
        host.equals("bing.com", ignoreCase = true) ||
            host.equals("www.bing.com", ignoreCase = true) ||
            host.equals("cn.bing.com", ignoreCase = true)
    }

/** Browser chrome and the document share one native tree. There are no Flutter
 * platform-view frames, Python progress updates, or implicit retry timers here. */
class NativeBrowserActivity : Activity() {
    private var sessionId = ""
    private var useBing = false
    private var browser: BrowserSession? = null
    private lateinit var root: FrameLayout
    private lateinit var stage: FrameLayout
    private lateinit var toolbar: FrameLayout
    private lateinit var input: EditText
    private lateinit var refreshButton: BrowserIcon
    private lateinit var progress: ProgressBar
    private lateinit var errorPane: LinearLayout
    private lateinit var errorText: TextView
    private var toolbarHidden = false
    private var requestedToolbarHidden = false
    private var videoPlaying = false
    private var videoDocument = false
    private var lastInsets: WindowInsets? = null
    private var chromeTransitioning = false
    private var videoOverlay: FrameLayout? = null
    private var keptScreenOnBeforeVideo = false
    private var warningSequence = 0
    private var chromeAnimation = 0L
    private var destroyed = false
    private var foreground = false
    private var backgroundColor = Color.WHITE
    private var ink = Color.rgb(32, 33, 36)
    private var accent = Color.rgb(0, 136, 255)
    private var dark = false
    private val chromeHeight get() = dp(64)
    private val backCallback = if (Build.VERSION.SDK_INT >= 33) OnBackInvokedCallback { navigateBack() } else null

    override fun onCreate(savedInstanceState: Bundle?) {
        // Intent 只有会话 ID，敏感启动参数来自进程内已授权注册表；孤立恢复窗口直接结束。
        super.onCreate(savedInstanceState)
        sessionId = intent.getStringExtra(NativeBrowserSessions.EXTRA_SESSION).orEmpty()
        val args = NativeBrowserSessions.attach(sessionId, this) ?: run { finish(); return }
        useBing = nativeBrowserUsesBing(args["url"] as String)
        dark = args["dark"] == true
        backgroundColor = color(args["bgcolor"], if (dark) 0xFF14161A.toInt() else Color.WHITE)
        ink = color(args["text_color"], if (dark) Color.WHITE else 0xFF202124.toInt())
        accent = color(args["accent"], 0xFF0088FF.toInt())
        createChrome(savedInstanceState?.getString("browser_query") ?: (args["query"] as? String).orEmpty())
        // The restored document/history wins over the original search URL.
        // configure() only navigates when the requested entry really changes.
        browser = BrowserSession(this, this, keepVisibleOnFailure = true,
            simplifySearchChrome = true,
            initialBackground = args["bgcolor"] as? String, observeMedia = true,
            onShowFullscreen = { view, _ -> showVideoFullscreen(view) },
            onHideFullscreen = ::hideVideoFullscreen,
            listener = ::onBrowserState)
        stage.addView(browser!!.view, 0, FrameLayout.LayoutParams(-1, -1).apply { topMargin = chromeHeight })
        operation {
            if (savedInstanceState != null) browser!!.restoreState(savedInstanceState)
            browser!!.configure(args["url"] as String, dark,
                args["bgcolor"] as? String ?: "#FFFFFF")
        }
        requestedToolbarHidden = savedInstanceState?.getBoolean("browser_chrome_hidden") == true
        setToolbarHidden(requestedToolbarHidden, animate = false)
        if (Build.VERSION.SDK_INT >= 33 && backCallback != null)
            onBackInvokedDispatcher.registerOnBackInvokedCallback(
                OnBackInvokedDispatcher.PRIORITY_DEFAULT, backCallback)
    }

    @Suppress("DEPRECATION")
    private fun createChrome(query: String) {
        if (Build.VERSION.SDK_INT >= 30) window.setDecorFitsSystemWindows(false)
        if (Build.VERSION.SDK_INT >= 28) window.attributes = window.attributes.apply {
            layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
        }
        if (Build.VERSION.SDK_INT >= 29) window.isStatusBarContrastEnforced = false
        window.setBackgroundDrawable(ColorDrawable(backgroundColor))
        window.statusBarColor = backgroundColor
        window.navigationBarColor = backgroundColor
        window.decorView.systemUiVisibility = View.SYSTEM_UI_FLAG_LAYOUT_STABLE or
            View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN or View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION or
            (if (!dark) View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR else 0) or
            (if (!dark && Build.VERSION.SDK_INT >= 26) View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR else 0)
        root = FrameLayout(this).apply {
            setBackgroundColor(backgroundColor)
            // During the transform-only transition the page can already paint
            // into the camera area; reserve safe space only for visible chrome.
            clipToPadding = false
            setOnApplyWindowInsetsListener { _, insets ->
                lastInsets = insets
                applyBrowserInsets()
                insets
            }
        }
        stage = FrameLayout(this).apply { clipChildren = true; setBackgroundColor(backgroundColor) }
        root.addView(stage, FrameLayout.LayoutParams(-1, -1))
        toolbar = FrameLayout(this).apply { tag = "browser_toolbar"; setBackgroundColor(backgroundColor); elevation = dp(2).toFloat() }
        val back = BrowserIcon(false).apply {
            tag = "browser_back"; contentDescription = "返回"; setOnClickListener { navigateBack() }
        }
        toolbar.addView(back, FrameLayout.LayoutParams(dp(44), dp(48), Gravity.START or Gravity.TOP).apply {
            leftMargin = dp(4); topMargin = dp(6)
        })
        val field = FrameLayout(this).apply {
            background = GradientDrawable().apply {
                setColor(if (dark) 0xFF292D34.toInt() else 0xFFF0F3F7.toInt()); cornerRadius = dp(17).toFloat()
            }
        }
        toolbar.addView(field, FrameLayout.LayoutParams(-1, dp(48), Gravity.TOP).apply {
            leftMargin = dp(52); rightMargin = dp(12); topMargin = dp(6)
        })
        input = EditText(this).apply {
            tag = "browser_query"; setText(query); hint = "搜索网页"; textSize = 16f
            setTextColor(ink); setHintTextColor(if (dark) 0xFF9CA5B3.toInt() else 0xFF737C89.toInt())
            typeface = Typeface.create("sans-serif", Typeface.NORMAL)
            background = null; isSingleLine = true; maxLines = 1
            filters = arrayOf(InputFilter.LengthFilter(4096))
            setPadding(dp(14), 0, dp(45), 0); gravity = Gravity.CENTER_VERTICAL
            imeOptions = EditorInfo.IME_ACTION_SEARCH or EditorInfo.IME_FLAG_NO_EXTRACT_UI
            setOnEditorActionListener { _, action, _ ->
                if (action == EditorInfo.IME_ACTION_SEARCH) { submitQuery(); true } else false
            }
            setOnFocusChangeListener { _, focused -> if (focused) { browser?.showToolbar(); setToolbarHidden(false) } }
        }
        field.addView(input, FrameLayout.LayoutParams(-1, -1))
        refreshButton = BrowserIcon(true).apply {
            tag = "browser_refresh"; contentDescription = "刷新"; setOnClickListener {
                leaveInput(); operation { browser?.reloadPage() }
            }
        }
        field.addView(refreshButton, FrameLayout.LayoutParams(dp(44), -1, Gravity.END))
        progress = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply {
            tag = "browser_progress"; max = 100; progressTintList = android.content.res.ColorStateList.valueOf(accent)
            progressBackgroundTintList = android.content.res.ColorStateList.valueOf(Color.TRANSPARENT)
        }
        toolbar.addView(progress, FrameLayout.LayoutParams(-1, dp(2), Gravity.BOTTOM))
        stage.addView(toolbar, FrameLayout.LayoutParams(-1, chromeHeight, Gravity.TOP))
        errorText = TextView(this).apply { setTextColor(ink); textSize = 15f; gravity = Gravity.CENTER }
        errorPane = LinearLayout(this).apply {
            tag = "browser_error"; orientation = LinearLayout.VERTICAL; gravity = Gravity.CENTER
            setPadding(dp(24), dp(24), dp(24), dp(24)); setBackgroundColor(backgroundColor)
            visibility = View.GONE
            addView(errorText, LinearLayout.LayoutParams(-1, -2))
            addView(Button(this@NativeBrowserActivity).apply {
                text = "重新加载"; isAllCaps = false; setTextColor(accent)
                setOnClickListener { operation { browser?.reloadPage() } }
            }, LinearLayout.LayoutParams(-2, -2).apply { topMargin = dp(16) })
        }
        // Errors sit below the toolbar. A later navigation error never covers
        // an already committed page: BrowserSession emits a small warning.
        stage.addView(errorPane, FrameLayout.LayoutParams(-1, -1).apply { topMargin = chromeHeight })
        toolbar.bringToFront()
        root.isFocusableInTouchMode = true
        setContentView(root)
        root.requestFocus()
        root.requestApplyInsets()
    }

    private fun submitQuery() {
        val query = input.text.toString().trim().take(4096)
        if (query.isEmpty()) return
        input.setText(query)
        leaveInput()
        val target = if (useBing) Uri.Builder().scheme("https").authority("cn.bing.com").path("/search")
            .appendQueryParameter("q", query).build().toString()
        else Uri.Builder().scheme("https").authority("www.baidu.com").path("/s")
            .appendQueryParameter("wd", query).build().toString()
        operation { browser?.navigate(target) }
    }

    private fun leaveInput() {
        input.clearFocus(); root.requestFocus()
        (getSystemService(INPUT_METHOD_SERVICE) as? InputMethodManager)?.hideSoftInputFromWindow(input.windowToken, 0)
    }

    private fun onBrowserState(state: JSONObject) {
        // 进度仅更新变化的控件属性，网页地址不覆盖用户查询输入，也不通过状态事件重新导航。
        if (destroyed || isFinishing) return
        val value = (state.optDouble("progress", 0.0) * 100).toInt().coerceIn(0, 100)
        val error = state.optString("error")
        if (progress.progress != value) progress.progress = value
        val progressVisibility = if (value in 0..99 && error.isEmpty()) View.VISIBLE else View.INVISIBLE
        if (progress.visibility != progressVisibility) progress.visibility = progressVisibility
        refreshButton.setLoading(progressVisibility == View.VISIBLE)
        // Loading callbacks are independent of chrome motion. Reassigning a
        // TextView's unchanged text still schedules measure/layout and can
        // interrupt the toolbar animation with a whole native-tree traversal.
        if (errorText.text.toString() != error) errorText.text = error
        val errorVisibility = if (error.isNotEmpty() && !state.optBoolean("has_document")) View.VISIBLE else View.GONE
        if (errorPane.visibility != errorVisibility) errorPane.visibility = errorVisibility
        val warning = state.optString("warning")
        val sequence = state.optInt("warning_sequence")
        if (warning.isNotEmpty() && sequence > warningSequence) {
            warningSequence = sequence
            Toast.makeText(this, warning, Toast.LENGTH_SHORT).show()
        }
        requestedToolbarHidden = state.optBoolean("toolbar_hidden")
        videoPlaying = state.optBoolean("video_playing")
        val enteredVideoDocument = !videoDocument && state.optBoolean("video_page")
        videoDocument = state.optBoolean("video_page")
        if (enteredVideoDocument) leaveInput()
        setToolbarHidden(videoOverlay != null ||
            ((requestedToolbarHidden || videoPlaying || videoDocument) && error.isEmpty() && !input.hasFocus()))
        // Deliberately do not put a site's URL/title into the query field, do
        // not navigate on state updates, and never rebuild the document View.
    }

    private fun setToolbarHidden(hidden: Boolean, animate: Boolean = true) {
        // 过渡期只改平移/透明度，动画代次拦截旧结束回调；停止后才提交 WebView 的真实顶部边距。
        if (destroyed || !::toolbar.isInitialized) return
        if (hidden == toolbarHidden && animate) return
        toolbarHidden = hidden
        chromeTransitioning = animate
        window.statusBarColor = if (hidden) Color.TRANSPARENT else backgroundColor
        refreshButton.setMotionActive(foreground && !hidden)
        val animation = ++chromeAnimation
        val chromeY = if (hidden) -chromeHeight.toFloat() else 0f
        val currentMargin = (browser?.view?.layoutParams as? FrameLayout.LayoutParams)?.topMargin ?: chromeHeight
        val documentY = (if (hidden) 0 else chromeHeight).toFloat() - currentMargin
        toolbar.animate().withEndAction(null).cancel(); browser?.view?.animate()?.cancel()
        stage.animate().cancel()
        val destinationTop = if (hidden || videoOverlay != null) 0 else safeTopInset()
        val stageY = (destinationTop - root.paddingTop).toFloat()
        if (animate) {
            val easing = PathInterpolator(0.25f, 1f, 0.5f, 1f)
            // Only cache the small chrome while it moves. Keep the WebView
            // live; a full document hardware layer would consume substantial
            // memory and fight the provider's own compositor.
            toolbar.animate().translationY(chromeY).alpha(if (hidden) 0f else 1f).setDuration(320).setInterpolator(easing).withLayer()
                .withEndAction { if (!destroyed && chromeAnimation == animation) commitViewport(hidden) }.start()
            browser?.view?.animate()?.translationY(documentY)?.setDuration(320)?.setInterpolator(easing)?.start()
            stage.animate().translationY(stageY).setDuration(320).setInterpolator(easing).start()
        } else {
            toolbar.translationY = chromeY; toolbar.alpha = if (hidden) 0f else 1f
            commitViewport(hidden)
        }
    }

    private fun commitViewport(hidden: Boolean) {
        chromeTransitioning = false
        stage.animate().cancel()
        applyBrowserInsets()
        stage.translationY = 0f
        val view = browser?.view ?: return
        view.animate().cancel()
        val params = view.layoutParams as? FrameLayout.LayoutParams ?: return
        val margin = if (hidden) 0 else chromeHeight
        // Only ONE layout commit at the settled endpoint, never at a progress
        // event or animation frame. A visible toolbar therefore cannot hide a
        // short document's final buttons below a permanently clipped viewport.
        if (params.topMargin != margin) { params.topMargin = margin; view.layoutParams = params }
        view.translationY = 0f
    }

    @Suppress("DEPRECATION")
    private fun safeTopInset(): Int {
        val insets = lastInsets ?: return 0
        return if (Build.VERSION.SDK_INT >= 30)
            insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout()).top
        else maxOf(insets.systemWindowInsetTop,
            if (Build.VERSION.SDK_INT >= 28) insets.displayCutout?.safeInsetTop ?: 0 else 0)
    }

    @Suppress("DEPRECATION")
    private fun applyBrowserInsets() {
        val insets = lastInsets ?: return
        val safe = if (Build.VERSION.SDK_INT >= 30)
            insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout() or WindowInsets.Type.ime())
        else null
        val fullscreen = videoOverlay != null
        val left = if (fullscreen) 0 else safe?.left ?: insets.systemWindowInsetLeft
        val right = if (fullscreen) 0 else safe?.right ?: insets.systemWindowInsetRight
        val bottom = if (fullscreen) 0 else safe?.bottom ?: insets.systemWindowInsetBottom
        val top = if (fullscreen) 0 else if (chromeTransitioning) root.paddingTop
            else if (toolbarHidden) 0 else safeTopInset()
        if (root.paddingLeft != left || root.paddingTop != top ||
            root.paddingRight != right || root.paddingBottom != bottom)
            root.setPadding(left, top, right, bottom)
    }

    private fun showVideoFullscreen(view: View) {
        // 视频覆盖层借用提供方 View；BrowserSession 独占 CustomViewCallback 的释放责任。
        if (destroyed || isFinishing || videoOverlay != null || view.parent != null) {
            // BrowserSession owns provider callbacks, including rejection.
            throw IllegalStateException("Video surface cannot be attached")
        }
        leaveInput()
        keptScreenOnBeforeVideo = window.attributes.flags and WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON != 0
        videoOverlay = FrameLayout(this).apply {
            tag = "browser_video_fullscreen"
            setBackgroundColor(Color.BLACK)
            addView(view, FrameLayout.LayoutParams(-1, -1, Gravity.CENTER))
        }
        root.addView(videoOverlay, FrameLayout.LayoutParams(-1, -1))
        toolbar.visibility = View.INVISIBLE
        setToolbarHidden(true, animate = false)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        updateVideoSystemBars(true)
        root.requestApplyInsets()
    }

    private fun hideVideoFullscreen() {
        val overlay = videoOverlay ?: return
        videoOverlay = null
        overlay.removeAllViews()
        root.removeView(overlay)
        if (!keptScreenOnBeforeVideo) window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        updateVideoSystemBars(false)
        toolbar.visibility = View.VISIBLE
        setToolbarHidden(requestedToolbarHidden || videoPlaying || videoDocument, animate = false)
        root.requestApplyInsets()
    }

    @Suppress("DEPRECATION")
    private fun updateVideoSystemBars(fullscreen: Boolean) {
        val normal = View.SYSTEM_UI_FLAG_LAYOUT_STABLE or View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN or
            View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION or
            (if (!dark) View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR else 0) or
            (if (!dark && Build.VERSION.SDK_INT >= 26) View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR else 0)
        window.decorView.systemUiVisibility = normal or if (fullscreen)
            View.SYSTEM_UI_FLAG_FULLSCREEN or View.SYSTEM_UI_FLAG_HIDE_NAVIGATION or View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY else 0
        window.statusBarColor = if (fullscreen || toolbarHidden) Color.TRANSPARENT else backgroundColor
        window.navigationBarColor = if (fullscreen) Color.TRANSPARENT else backgroundColor
        if (Build.VERSION.SDK_INT >= 30) window.insetsController?.apply {
            if (fullscreen) {
                systemBarsBehavior = WindowInsetsController.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
                hide(WindowInsets.Type.systemBars())
            } else {
                systemBarsBehavior = WindowInsetsController.BEHAVIOR_DEFAULT
                show(WindowInsets.Type.systemBars())
            }
        }
    }

    private fun navigateBack() {
        // 返回顺序是退出全屏视频、结束输入、网页历史、关闭会话，不能直接销毁仍有可返回历史的页。
        if (browser?.exitFullscreen() == true) return
        if (input.hasFocus()) { leaveInput(); return }
        operation { if (browser?.goBackPage() != true) finish() }
    }

    @Deprecated("System compatibility below API 33")
    override fun onBackPressed() = navigateBack()

    private inline fun operation(block: () -> Unit) {
        try { block() }
        catch (_: RuntimeException) { Toast.makeText(this, "网页暂时无法操作，请重试", Toast.LENGTH_SHORT).show() }
        catch (_: LinkageError) { Toast.makeText(this, "系统网页组件不可用，请更新系统 WebView", Toast.LENGTH_SHORT).show() }
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        requestSmoothRefresh()
        setToolbarHidden(toolbarHidden, animate = false)
        root.requestApplyInsets() // Rotation changes safe bounds, not the document/session.
    }
    override fun onSaveInstanceState(outState: Bundle) {
        browser?.saveState(outState)
        if (::input.isInitialized) outState.putString("browser_query", input.text.toString())
        outState.putBoolean("browser_chrome_hidden", requestedToolbarHidden)
        super.onSaveInstanceState(outState)
    }
    override fun onResume() {
        super.onResume(); foreground = true
        if (::refreshButton.isInitialized) refreshButton.setMotionActive(!toolbarHidden)
        requestSmoothRefresh(); browser?.setPageActive(true)
        if (videoOverlay != null) updateVideoSystemBars(true)
    }
    override fun onPause() {
        foreground = false
        if (::refreshButton.isInitialized) refreshButton.setMotionActive(false)
        browser?.setPageActive(false); super.onPause()
    }
    override fun onDestroy() {
        // 配置重建只脱离当前 Activity；永久关闭才撤销注册项，旧窗口销毁不能结束新窗口的同会话。
        destroyed = true
        if (::refreshButton.isInitialized) refreshButton.setMotionActive(false)
        if (::toolbar.isInitialized) toolbar.animate().cancel()
        if (::stage.isInitialized) stage.animate().cancel()
        if (Build.VERSION.SDK_INT >= 33 && backCallback != null)
            onBackInvokedDispatcher.unregisterOnBackInvokedCallback(backCallback)
        browser?.view?.animate()?.cancel()
        browser?.dispose(); browser = null
        hideVideoFullscreen()
        NativeBrowserSessions.detached(sessionId, this, closing = !isChangingConfigurations)
        super.onDestroy()
    }

    private fun dp(value: Int) = (value * resources.displayMetrics.density + 0.5f).toInt()
    private fun color(value: Any?, fallback: Int): Int = try { Color.parseColor(value as? String ?: "") }
        catch (_: IllegalArgumentException) { fallback }

    @Suppress("DEPRECATION")
    private fun requestSmoothRefresh() {
        // A separate Activity has its own window: the Flutter host's refresh
        // hint is not inherited. Ask for an actually supported rate at the
        // current resolution, leaving thermal/battery decisions to Android.
        try {
            val screen = windowManager.defaultDisplay
            val current = screen.mode
            val modes = screen.supportedModes
            val rate = RefreshPreference.highestAtResolution(
                current.physicalWidth, current.physicalHeight, current.refreshRate,
                modes.map { it.physicalWidth }.toIntArray(),
                modes.map { it.physicalHeight }.toIntArray(),
                modes.map { it.refreshRate }.toFloatArray())
            val params = window.attributes
            if (params.preferredDisplayModeId != 0 || params.preferredRefreshRate != rate) {
                params.preferredDisplayModeId = 0
                params.preferredRefreshRate = rate
                window.attributes = params
            }
        } catch (_: RuntimeException) { /* A vendor display policy is optional. */ }
        catch (_: LinkageError) { /* Keep browser usable on older vendor builds. */ }
    }

    /** Stroke-matched native icons; no icon font/Flutter texture to warm up. */
    private inner class BrowserIcon(private val refresh: Boolean) : View(this) {
        private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = ink; strokeWidth = dp(2).toFloat(); style = Paint.Style.STROKE
            strokeCap = Paint.Cap.ROUND; strokeJoin = Paint.Join.ROUND
        }
        private val refreshGlyph = if (refresh)
            getDrawable(R.drawable.jimi_browser_refresh)?.mutate()?.apply { setTint(ink) } else null
        private var loading = false
        private var motionActive = false
        private var rotationAnimator: ObjectAnimator? = null

        fun setLoading(value: Boolean) {
            if (!refresh || loading == value) return
            loading = value
            updateMotion()
        }

        fun setMotionActive(value: Boolean) {
            if (motionActive == value) return
            motionActive = value
            updateMotion()
        }

        private fun cancelRotation() {
            rotationAnimator?.removeAllListeners()
            rotationAnimator?.cancel()
            rotationAnimator = null
        }

        private fun updateMotion() {
            // 只有前台且附着的刷新小图标转动；退出/完成时收尾并取消 Animator，不给整页增加帧循环。
            if (!refresh) return
            if (!motionActive || !isAttachedToWindow) {
                cancelRotation(); rotation = 0f
                return
            }
            val angle = ((rotation % 360f) + 360f) % 360f
            val wasAnimating = rotationAnimator != null
            cancelRotation()
            if (!loading && !wasAnimating) return
            // Only this 24dp glyph rotates. Progress events don't restart it,
            // and finishing the current turn makes even a cached reload visible
            // without snapping the arrow back to its resting orientation.
            val next = ObjectAnimator.ofFloat(this, View.ROTATION,
                angle, if (loading) angle + 360f else 360f).apply {
                duration = if (loading) 800L else ((360f - angle) / 360f * 800f).toLong().coerceAtLeast(80L)
                interpolator = LinearInterpolator()
                repeatCount = if (loading) ValueAnimator.INFINITE else 0
                addListener(object : AnimatorListenerAdapter() {
                    override fun onAnimationEnd(animation: Animator) {
                        if (rotationAnimator === animation) { rotationAnimator = null; rotation = 0f }
                    }
                })
            }
            rotationAnimator = next
            next.start()
        }

        override fun onAttachedToWindow() { super.onAttachedToWindow(); updateMotion() }
        override fun onDetachedFromWindow() {
            cancelRotation(); rotation = 0f
            super.onDetachedFromWindow()
        }

        override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
            super.onSizeChanged(w, h, oldw, oldh)
            if (!refresh) return
            val size = dp(24)
            val left = (w - size) / 2; val top = (h - size) / 2
            refreshGlyph?.setBounds(left, top, left + size, top + size)
        }
        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            val s = resources.displayMetrics.density
            val cx = width / 2f; val cy = height / 2f
            if (refresh) {
                refreshGlyph?.draw(canvas)
            } else canvas.drawPath(Path().apply {
                moveTo(cx + 3 * s, cy - 9 * s); lineTo(cx - 6 * s, cy); lineTo(cx + 3 * s, cy + 9 * s)
            }, paint)
        }
    }
}
