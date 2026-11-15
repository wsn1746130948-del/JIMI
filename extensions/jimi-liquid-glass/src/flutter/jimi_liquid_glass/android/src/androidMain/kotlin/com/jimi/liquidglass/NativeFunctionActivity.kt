// 维护说明（职责与约束）
// 离线功能包运行容器：通过受控虚拟 HTTPS 源把包内文件交给 WebView。
// 数据只能经过显式 SDK 权限接口；包外网络、文件访问、持久网页存储仍被禁止。
// 进入后台会停止并退出当前功能，销毁时解除视图树并释放 WebView；临时输入不保证跨打开保留。

package com.jimi.liquidglass

import android.app.AlertDialog
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.webkit.WebMessage
import android.webkit.WebMessagePort
import android.view.Gravity
import android.widget.FrameLayout
import org.json.JSONObject
import org.json.JSONArray
import android.webkit.CookieManager
import android.webkit.GeolocationPermissions
import android.webkit.PermissionRequest
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.ImageButton
import java.io.ByteArrayInputStream
import java.io.File
import java.util.UUID

/** Only the verified, installed HTML pack is visible to this WebView. */
internal class FunctionFiles(context: Context, rootPath: String, val origin: String, private val sdk: String? = null) {
    val root = File(rootPath).canonicalFile

    init {
        val internal = context.filesDir.canonicalFile
        require(root.isDirectory && root.path.startsWith(internal.path + File.separator))
        val relative = root.relativeTo(internal).invariantSeparatorsPath
        require(Regex("(?:.*/)?function_library/[0-9a-f]{64}/packages/[0-9a-f]{64}").matches(relative))
    }

    // 输入路径来自网页，逐段拒绝隐藏/父目录并重新 canonicalize；返回文件必须仍在已验证包目录内。
    fun resolve(path: String): File? {
        if (path.isEmpty() || path.startsWith("/") || path.contains('\\') || path.contains('\u0000') ||
            path.split('/').any { it.startsWith(".") }) return null
        return try {
            val file = File(root, path).canonicalFile
            file.takeIf { it.isFile && it.path.startsWith(root.path + File.separator) && it.length() <= 8 * 1024 * 1024 }
        } catch (_: java.io.IOException) { null }
    }

    fun allows(uri: Uri): Boolean = uri.scheme == "https" && uri.host == origin &&
        uri.port == -1 && uri.userInfo == null

    // 虚拟 HTTPS 源只映射当前功能包；所有其他请求也返回拒绝响应，不回退到真实网络加载。
    fun response(uri: Uri): WebResourceResponse {
        val headers = mapOf(
            "Cache-Control" to "no-store",
            "X-Content-Type-Options" to "nosniff",
            // Keep an opaque sandbox origin: cookies/IndexedDB cannot bypass the SDK storage permission.
            // CORS permits only responses we already mapped to this verified local package.
            "Access-Control-Allow-Origin" to "*",
            "Content-Security-Policy" to "default-src 'self'; script-src 'self' 'unsafe-inline'; " +
                "style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; " +
                "connect-src 'self'; media-src 'self' blob:; frame-src 'none'; worker-src 'none'; " +
                "form-action 'none'; base-uri 'none'; object-src 'none'; sandbox allow-scripts"
        )
        if (allows(uri) && uri.path == "/__jimi__/sdk.js" && sdk != null) {
            return WebResourceResponse("text/javascript", "UTF-8", 200, "OK", headers,
                ByteArrayInputStream(sdk.toByteArray(Charsets.UTF_8)))
        }
        val file = if (allows(uri)) resolve(uri.path.orEmpty().removePrefix("/")) else null
        val mime = when (file?.extension?.lowercase()) {
            "html", "htm" -> "text/html"
            "js", "mjs" -> "text/javascript"
            "css" -> "text/css"
            "json" -> "application/json"
            "txt" -> "text/plain"
            "png" -> "image/png"
            "jpg", "jpeg" -> "image/jpeg"
            "webp" -> "image/webp"
            "gif" -> "image/gif"
            "svg" -> "image/svg+xml"
            "ico" -> "image/x-icon"
            "woff" -> "font/woff"
            "woff2" -> "font/woff2"
            "ttf" -> "font/ttf"
            "otf" -> "font/otf"
            else -> null
        }
        return if (file != null && mime != null) {
            try { WebResourceResponse(mime, "UTF-8", 200, "OK", headers, file.inputStream()) }
            catch (_: java.io.IOException) { denied(headers) }
        } else denied(headers)
    }

    private fun denied(headers: Map<String, String>) =
        WebResourceResponse("text/plain", "UTF-8", 404, "Not Found", headers, ByteArrayInputStream(byteArrayOf()))
}

class NativeFunctionActivity : Activity() {
    private var web: WebView? = null
    private var lease: NativeFunctionSessions.Lease? = null
    private val handler = Handler(Looper.getMainLooper())
    private var port: WebMessagePort? = null
    private var epoch = 0
    private var closed = false
    private var sharing = false
    private var prompt: AlertDialog? = null
    private var permissionMenu: AlertDialog? = null
    private var promptPermission: String? = null
    private val granted = linkedSetOf<String>()
    private val denied = linkedSetOf<String>()
    private val pending = linkedMapOf<String, Pending>()
    private val events = ArrayDeque<Map<String, Any>>()
    private var rateStart = 0L
    private var rateCount = 0
    private data class Pending(val wireId: String, val method: String, val params: Map<String, Any?>,
                               val permission: String, val deadline: Long, var queued: Boolean = false)
    private val reap = object : Runnable {
        override fun run() {
            if (closed) return
            val now = SystemClock.elapsedRealtime()
            pending.filterValues { now >= it.deadline }.keys.toList().forEach { reject(it, "timeout", "调用超时，请重试") }
            if (promptPermission != null && pending.values.none { it.permission == promptPermission }) dismissPrompt()
            dispatchPending()
            handler.postDelayed(this, 1000)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // Intent contains only an unguessable lease id, never the caller's arbitrary path/permission overrides.
        val id = intent.getStringExtra("session_id") ?: return finish()
        val current = NativeFunctionSessions.attach(id, this) ?: return finish()
        lease = current
        val nonce = UUID.randomUUID().toString()
        val sdk = NativeFunctionSdk.script(nonce)
        val files = try {
            FunctionFiles(this, current.root, "f-" + UUID.randomUUID().toString() + ".jimi-function.invalid", sdk)
        } catch (_: Exception) { closeSession(); return }
        if (files.resolve(current.entry)?.extension?.lowercase() !in setOf("html", "htm")) { closeSession(); return }
        val layout = FrameLayout(this).apply { setBackgroundColor(Color.WHITE) }
        val viewer = WebView(this)
        web = viewer
        viewer.settings.apply {
            javaScriptEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            domStorageEnabled = false
            databaseEnabled = false
            javaScriptCanOpenWindowsAutomatically = false
            setSupportMultipleWindows(false)
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            cacheMode = WebSettings.LOAD_NO_CACHE
            blockNetworkLoads = true
            setGeolocationEnabled(false)
            mediaPlaybackRequiresUserGesture = true
            setSaveFormData(false)
        }
        CookieManager.getInstance().setAcceptThirdPartyCookies(viewer, false)
        viewer.setDownloadListener { _, _, _, _, _ -> }
        viewer.webChromeClient = object : WebChromeClient() {
            override fun onPermissionRequest(request: PermissionRequest) { request.deny() }
            override fun onGeolocationPermissionsShowPrompt(origin: String?, callback: GeolocationPermissions.Callback?) {
                callback?.invoke(origin, false, false)
            }
        }
        viewer.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean = !files.allows(request.url)
            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse = files.response(request.url)
            override fun onPageStarted(view: WebView, url: String?, icon: android.graphics.Bitmap?) {
                resetDocument()
                if (url == null || !files.allows(Uri.parse(url))) closeSession()
            }
            override fun onPageFinished(view: WebView, url: String?) {
                if (closed || url == null || !files.allows(Uri.parse(url)) || port != null) return
                val pageEpoch = epoch
                // Explicit SDK script loading is preferred; injection also lets older HTML use the SDK after jimiready.
                view.evaluateJavascript(sdk) {
                    if (closed || epoch != pageEpoch || port != null || view !== web ||
                        !files.allows(Uri.parse(view.url ?: ""))) return@evaluateJavascript
                    try {
                        val ports = view.createWebMessageChannel()
                        port = ports[0]
                        ports[0].setWebMessageCallback(object : WebMessagePort.WebMessageCallback() {
                            override fun onMessage(source: WebMessagePort, message: WebMessage?) {
                                if (!closed && epoch == pageEpoch && source === port) receive(message?.data)
                            }
                        }, handler)
                        // Android sends only to the main frame. The sandbox origin is opaque, so
                        // '*' is required, but this port is delivered only after URL/epoch validation;
                        // frames and all external navigations are blocked and no user data is sent.
                        view.postWebMessage(WebMessage("jimi-port:" + nonce, arrayOf(ports[1])), Uri.parse("*"))
                    } catch (_: RuntimeException) { closeSession() }
                }
            }
            override fun onRenderProcessGone(view: WebView, detail: android.webkit.RenderProcessGoneDetail): Boolean {
                // A crashed renderer must not take down JIMI or retain an authorized data lease.
                if (web === view) web = null
                closeSession()
                (view.parent as? android.view.ViewGroup)?.removeView(view)
                view.destroy()
                return true
            }
        }
        layout.addView(viewer, FrameLayout.LayoutParams(-1, -1))
        fun orb(text: String, description: String, gravity: Int, action: () -> Unit): Button {
            val size = (48 * resources.displayMetrics.density).toInt()
            return Button(this).apply {
                this.text = text
                textSize = 21f
                contentDescription = description
                setTextColor(Color.rgb(25, 32, 40))
                background = android.graphics.drawable.GradientDrawable().apply {
                    shape = android.graphics.drawable.GradientDrawable.OVAL
                    setColor(0xEAF4F6F8.toInt())
                }
                setOnClickListener { action() }
                layout.addView(this, FrameLayout.LayoutParams(size, size, gravity).apply {
                    val gap = (12 * resources.displayMetrics.density).toInt()
                    setMargins(gap, gap, gap, gap)
                })
            }
        }
        // Host controls remain above the HTML; packs cannot cover or remove the escape/permission buttons.
        val back = orb("‹", "退出功能", Gravity.TOP or Gravity.START) { closeSession() }
        val menu = orb("⋯", "功能权限", Gravity.TOP or Gravity.END) { showPermissions() }
        (menu.layoutParams as FrameLayout.LayoutParams).rightMargin = (72 * resources.displayMetrics.density).toInt()
        val share = ImageButton(this).apply {
            contentDescription = "分享功能"
            setImageResource(android.R.drawable.ic_menu_share)
            imageTintList = android.content.res.ColorStateList.valueOf(Color.rgb(25, 32, 40))
            val inset = (13 * resources.displayMetrics.density).toInt()
            setPadding(inset, inset, inset, inset)
            background = android.graphics.drawable.GradientDrawable().apply {
                shape = android.graphics.drawable.GradientDrawable.OVAL
                setColor(0xEAF4F6F8.toInt())
            }
            setOnClickListener {
                if (!closed && !sharing) {
                    sharing = true
                    // Trusted chrome event only. Python drains it before closing this Activity and
                    // opening JIMI's friend/group picker; no destination/account comes from HTML.
                    events.addFirst(mapOf("id" to "", "method" to "__share__", "params" to emptyMap<String, Any>(),
                        "granted" to emptyList<String>()))
                }
            }
        }
        val buttonSize = (48 * resources.displayMetrics.density).toInt()
        layout.addView(share, FrameLayout.LayoutParams(buttonSize, buttonSize, Gravity.TOP or Gravity.END).apply {
            val gap = (12 * resources.displayMetrics.density).toInt()
            setMargins(gap, gap, gap, gap)
        })
        if (android.os.Build.VERSION.SDK_INT >= 30) {
            window.setDecorFitsSystemWindows(false)
            layout.setOnApplyWindowInsetsListener { _, insets ->
                val bars = insets.getInsets(android.view.WindowInsets.Type.systemBars() or android.view.WindowInsets.Type.displayCutout())
                val ime = insets.getInsets(android.view.WindowInsets.Type.ime())
                viewer.setPadding(bars.left, 0, bars.right, ime.bottom)
                for (button in listOf(back, menu, share)) {
                    val lp = button.layoutParams as FrameLayout.LayoutParams
                    lp.topMargin = bars.top + (12 * resources.displayMetrics.density).toInt()
                    button.layoutParams = lp
                }
                insets
            }
        } else layout.fitsSystemWindows = true
        setContentView(layout)
        handler.post(reap)
        viewer.loadUrl("https://" + files.origin + "/" + current.entry.split('/').joinToString("/") { Uri.encode(it) })
    }

    private fun receive(raw: String?) {
        if (closed || raw == null || raw.toByteArray(Charsets.UTF_8).size > 16384) return
        // Bound nesting before JSONObject allocation/recursion, including malicious package input.
        var depth = 0; var quoted = false; var escaped = false
        for (character in raw) {
            if (quoted) {
                if (escaped) escaped = false else if (character == '\\') escaped = true else if (character == '"') quoted = false
            } else if (character == '"') quoted = true else if (character == '{' || character == '[') {
                if (++depth > 16) return
            } else if (character == '}' || character == ']') { if (--depth < 0) return }
        }
        val request = try { JSONObject(raw) } catch (_: Exception) { return }
        val wireId = request.opt("id") as? String ?: return
        if (!Regex("[0-9]{1,12}").matches(wireId)) return
        val method = request.opt("method") as? String ?: return
        val params = request.opt("params") as? JSONObject ?: return reply(wireId, error("invalid_arguments", "参数必须是对象"))
        val now = SystemClock.elapsedRealtime()
        if (now - rateStart >= 1000) { rateStart = now; rateCount = 0 }
        if (++rateCount > 16 || pending.size >= 8) return reply(wireId, error("busy", "调用过于频繁，请稍后重试"))
        if (pending.values.any { it.wireId == wireId }) return
        if (method == "runtime.close") { reply(wireId, JSONObject().put("result", true)); closeSession(); return }
        if (method == "capabilities") {
            reply(wireId, JSONObject().put("result", JSONObject().put("sdk_version", 1)
                .put("scopes", JSONObject().put("ui.motion", JSONArray(listOf("shared_press", "shared_overlay")))
                    .put("pet", "jimi_app_only"))
                .put("permissions", JSONArray(lease?.permissions?.toList() ?: emptyList<String>()))
                .put("methods", JSONArray(NativeFunctionSessions.methods.filterValues {
                    lease?.permissions?.contains(it) == true }.keys.toList() + listOf("capabilities", "runtime.close")))))
            return
        }
        val permission = NativeFunctionSessions.methods[method] ?: return reply(wireId, error("unsupported_method", "当前版本不支持这个接口"))
        if (lease?.permissions?.contains(permission) != true) return reply(wireId, error("permission_undeclared", "此功能未声明该权限"))
        if (permission in denied) return reply(wireId, error("permission_denied", "你已拒绝该权限，可在右上角重新设置"))
        val id = UUID.randomUUID().toString().replace("-", "")
        pending[id] = Pending(wireId, method, objectMap(params), permission, now + 90_000)
        dispatchPending()
    }

    private fun dispatchPending() {
        if (closed) return
        for ((id, call) in pending) {
            if (!call.queued && call.permission in granted) {
                call.queued = true
                events.addLast(mapOf("id" to id, "method" to call.method, "params" to call.params, "granted" to listOf(call.permission)))
            }
        }
        if (prompt != null) return
        val next = pending.values.firstOrNull { !it.queued && it.permission !in granted && it.permission !in denied } ?: return
        val permission = next.permission
        promptPermission = permission
        val current = lease ?: return
        prompt = AlertDialog.Builder(this)
            .setTitle("允许“" + current.name + "”" + NativeFunctionSessions.labels[permission] + "？")
            .setMessage("功能：" + current.functionId + "  " + current.version +
                "\n调用权限仅在本次功能打开期间有效。你可以随时在右上角撤销。\n" +
                if (permission.endsWith(".read")) "仅提供与你当前账号有关的资料，不提供密码、密钥或密聊记录。"
                else if (permission.startsWith("ui.") || permission == "pet.show")
                    "外观和桌宠可保留至本次 JIMI 结束，也可在功能管理恢复。撤销权限会立即恢复对应效果。"
                else "只可保存或删除本功能自己的数据，不会改动其他功能或账号资料。")
            .setNegativeButton("不允许") { _, _ -> decide(permission, false) }
            .setPositiveButton("允许本次") { _, _ -> decide(permission, true) }
            .setOnCancelListener { decide(permission, false) }
            .create().also { it.setCanceledOnTouchOutside(false); it.show() }
    }
    private fun decide(permission: String, allow: Boolean) {
        prompt = null; promptPermission = null
        if (closed) return
        if (allow) granted.add(permission) else {
            denied.add(permission)
            pending.filterValues { it.permission == permission }.keys.toList().forEach { reject(it, "permission_denied", "你拒绝了该权限") }
        }
        dispatchPending()
    }
    private fun dismissPrompt() {
        prompt?.setOnCancelListener(null); prompt?.dismiss(); prompt = null; promptPermission = null
    }
    private fun showPermissions() {
        if (closed) return
        permissionMenu?.dismiss()
        val declared = lease?.permissions?.toList().orEmpty()
        val rows = declared.map { (if (it in granted) "已允许 · " else if (it in denied) "已拒绝 · " else "使用时询问 · ") + NativeFunctionSessions.labels[it] }
        permissionMenu = AlertDialog.Builder(this).setTitle("本次功能权限").setItems(rows.toTypedArray()) { _, index ->
            val permission = declared[index]
            if (permission in granted) {
                granted.remove(permission)
                pending.filterValues { it.permission == permission }.keys.toList().forEach { reject(it, "permission_revoked", "权限已撤销") }
                revokedEvent(permission)
            } else denied.remove(permission)
            // Resetting a refusal never grants silently; a fresh call still opens the native prompt.
        }.setNegativeButton("关闭", null).setNeutralButton("撤销全部") { _, _ ->
            val revoked = granted.toList()
            dismissPrompt(); granted.clear(); denied.clear()
            pending.keys.toList().forEach { reject(it, "permission_revoked", "权限已撤销") }
            revoked.forEach { revokedEvent(it) }
        }.create().also { dialog ->
            dialog.setOnDismissListener { if (permissionMenu === dialog) permissionMenu = null }
            dialog.show()
        }
    }

    private fun revokedEvent(permission: String) {
        // Reserved internal events are never accepted from JavaScript method dispatch.
        events.removeAll { it["method"] == "__permission_revoked__" && (it["params"] as? Map<*, *>)?.get("permission") == permission }
        events.addLast(mapOf("id" to "", "method" to "__permission_revoked__", "params" to mapOf("permission" to permission),
            "granted" to emptyList<String>()))
    }
    internal fun grantedPermissions(): List<String> = granted.toList()

    internal fun takeEvents(): List<Map<String, Any>> {
        if (closed) return emptyList()
        val batch = mutableListOf<Map<String, Any>>()
        while (events.isNotEmpty() && batch.size < 8) {
            val item = events.removeFirst()
            if (pending.containsKey(item["id"]) || item["method"] in setOf("__permission_revoked__", "__share__")) batch.add(item)
        }
        return batch
    }
    internal fun complete(args: Map<*, *>): Boolean {
        if (closed) return false
        val id = args["id"] as? String ?: return false
        val call = pending[id] ?: return false
        if (!call.queued || call.permission !in granted) return false
        if (SystemClock.elapsedRealtime() >= call.deadline) { reject(id, "timeout", "调用超时"); return false }
        val envelope = try {
            if (args.containsKey("error")) {
                val failure = args["error"] as? Map<*, *> ?: return false
                error((failure["code"] as? String)?.take(80) ?: "failed", (failure["message"] as? String)?.take(300) ?: "调用失败")
            } else JSONObject().put("result", JSONObject.wrap(args["result"]))
        } catch (_: Exception) { error("invalid_result", "返回数据无法读取") }
        if (envelope.toString().toByteArray(Charsets.UTF_8).size > 256 * 1024) {
            reject(id, "result_too_large", "返回内容过多，请分页读取"); return false
        }
        pending.remove(id)
        reply(call.wireId, envelope)
        return true
    }
    private fun reject(id: String, code: String, message: String) {
        val call = pending.remove(id) ?: return
        events.removeAll { it["id"] == id }
        reply(call.wireId, error(code, message))
    }
    private fun error(code: String, message: String) = JSONObject().put("error", JSONObject().put("code", code).put("message", message))
    private fun reply(id: String, envelope: JSONObject) {
        try { port?.postMessage(WebMessage(envelope.put("id", id).toString())) } catch (_: RuntimeException) { }
    }
    private fun objectMap(value: JSONObject): Map<String, Any?> = value.keys().asSequence().associateWith { jsonValue(value.get(it)) }
    private fun jsonValue(value: Any?): Any? = when (value) {
        null, JSONObject.NULL -> null
        is JSONObject -> objectMap(value)
        is JSONArray -> (0 until value.length()).map { jsonValue(value.get(it)) }
        else -> value
    }
    private fun resetDocument() {
        epoch++; dismissPrompt(); pending.clear()
        // Navigation invalidates page calls, but must not swallow trusted chrome revocation/share events.
        events.removeAll { it["method"] !in setOf("__permission_revoked__", "__share__") }
        try { port?.close() } catch (_: RuntimeException) { }
        port = null
    }
    internal fun closeSession() {
        if (closed) return
        closed = true; resetDocument(); events.clear(); granted.clear(); denied.clear()
        permissionMenu?.dismiss(); permissionMenu = null
        handler.removeCallbacksAndMessages(null)
        lease?.let { NativeFunctionSessions.detached(it.id, this) }
        web?.stopLoading()
        finish()
    }
    @Deprecated("System compatibility for activities without predictive-back callbacks")
    override fun onBackPressed() { closeSession() }
    override fun onStop() { super.onStop(); closeSession() }
    override fun onDestroy() {
        closeSession()
        web?.apply { stopLoading(); (parent as? android.view.ViewGroup)?.removeView(this); removeAllViews(); destroy() }
        web = null; lease = null
        super.onDestroy()
    }
    companion object {
        @JvmStatic fun open(activity: Activity?, args: Map<*, *>): Map<String, Any> {
            require(activity != null && !activity.isFinishing && !activity.isDestroyed)
            val root = args["root"] as? String ?: throw IllegalArgumentException()
            val entry = args["entry"] as? String ?: throw IllegalArgumentException()
            val files = FunctionFiles(activity, root, "validation.jimi-function.invalid")
            require(files.resolve(entry)?.extension?.lowercase() in setOf("html", "htm"))
            val id = args["session_id"] as? String ?: UUID.randomUUID().toString().replace("-", "")
            val functionId = args["function_id"] as? String ?: "legacy-function"
            val version = args["version"] as? String ?: "1.0.0"
            val digest = args["digest"] as? String ?: files.root.name
            require(Regex("[0-9a-f]{32}").matches(id) && Regex("[a-z][a-z0-9-]{0,47}").matches(functionId))
            require(Regex("[0-9a-f]{64}").matches(digest) && digest == files.root.name)
            require(version.length in 1..64 && version.none { it.code < 32 })
            require(args["sdk_version"] == null || args["sdk_version"] == 1)
            require(args["permissions"] == null || args["permissions"] is List<*>)
            val list = args["permissions"] as? List<*> ?: emptyList<Any>()
            require(list.size <= NativeFunctionSessions.labels.size && list.all {
                it is String && NativeFunctionSessions.labels.containsKey(it) } && list.distinct().size == list.size)
            val permissions = list.map { it as String }.toSet()
            val name = (args["name"] as? String).orEmpty().take(40)
            NativeFunctionSessions.create(NativeFunctionSessions.Lease(id, functionId, version, digest, permissions, name, files.root.path, entry))
            try { activity.startActivity(Intent(activity, NativeFunctionActivity::class.java).putExtra("session_id", id)) }
            catch (failure: RuntimeException) { NativeFunctionSessions.close(id); throw failure }
            return mapOf("opened" to true, "session_id" to id, "sdk_version" to 1)
        }
    }
}
