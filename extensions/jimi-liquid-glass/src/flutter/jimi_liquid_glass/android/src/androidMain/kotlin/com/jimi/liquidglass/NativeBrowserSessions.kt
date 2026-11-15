// 维护说明（职责与约束）
// 按随机会话 ID 管理浏览器 Activity 的创建、绑定和关闭，避免重复点击打开多个页面。
// 注册表持有 Activity 弱引用；取消请求和已关闭 ID 都有数量上限，用于拦截晚到的打开请求。
// 所有注册表操作同步化；close 先移除注册记录，再结束窗口，防止待执行的 onCreate 复活页面。

package com.jimi.liquidglass

import android.app.Activity
import android.content.ComponentName
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import java.lang.ref.WeakReference
import java.util.UUID

fun interface NativeBrowserClosedListener { fun onClosed(sessionId: String) }

/** Activity ownership only. Page content/progress never traverses Flutter. */
object NativeBrowserSessions {
    const val EXTRA_SESSION = "jimi_browser_session"
    const val EXTRA_ARGS = "jimi_browser_args"
    private data class Entry(val args: Map<String, Any?>,
                             var activity: WeakReference<NativeBrowserActivity>? = null)
    private val entries = linkedMapOf<String, Entry>()
    private val closed = java.util.ArrayDeque<String>()
    private val cancelledRequests = linkedSetOf<String>()
    private var activeId: String? = null
    private var listener: NativeBrowserClosedListener? = null

    @JvmStatic fun supported(activity: Activity?): Boolean {
        if (Build.VERSION.SDK_INT < 24 || activity == null || activity.isFinishing || activity.isDestroyed) return false
        return try {
            // A capability must describe the installed package, not merely the
            // presence of a Kotlin class. Missing merged declarations otherwise
            // turn every successful probe into ActivityNotFoundException.
            @Suppress("DEPRECATION")
            val info = activity.packageManager.getActivityInfo(
                ComponentName(activity, NativeBrowserActivity::class.java), 0)
            info.enabled && !info.exported && info.applicationInfo.enabled
        } catch (_: PackageManager.NameNotFoundException) { false }
        catch (_: RuntimeException) { false }
        catch (_: LinkageError) { false }
    }

    @JvmStatic @Synchronized fun setClosedListener(value: NativeBrowserClosedListener?) { listener = value }

    private fun checked(values: Map<*, *>): Map<String, Any?> {
        val url = values["url"] as? String ?: ""
        require(BrowserUrlPolicy.allowed(url)) { "Only safe HTTP(S) browser URLs are supported" }
        val query = (values["query"] as? String).orEmpty()
        require(query.length <= 4096) { "Browser query is too long" }
        val requestId = values["client_request_id"] ?: ""
        require(requestId is String && (requestId.isEmpty() || requestId.matches(Regex("[0-9a-f]{32}")))) {
            "Browser request identity is invalid"
        }
        val result = linkedMapOf<String, Any?>("url" to url, "query" to query,
            "dark" to (values["dark"] == true), "client_request_id" to requestId)
        for ((key, fallback) in listOf("bgcolor" to "#FFFFFF", "accent" to "#0088FF", "text_color" to "#202124")) {
            val value = values[key] as? String
            result[key] = value?.takeIf { it.length <= 16 } ?: fallback
        }
        val source = values["source_bounds"] as? List<*>
        if (source?.size == 4 && source.all { it is Number && it.toDouble().isFinite() }) {
            result["source_bounds"] = source.map { (it as Number).toDouble() }
        }
        return result
    }

    @JvmStatic @Synchronized fun open(owner: Activity, values: Map<*, *>): Map<String, Any> {
        // 原生注册先于 startActivity，关闭/取消可以赢过尚未执行的 onCreate；同请求只返回现有会话。
        require(supported(owner)) { "Native browser is unavailable" }
        val args = checked(values)
        require((args["client_request_id"] as String) !in cancelledRequests) { "Browser request was cancelled" }
        // A double tap or a delayed Python reply must not launch a second page
        // for the same controller. A genuinely new controller gets a new
        // session, so late close replies from the old one cannot close it.
        activeId?.let { id -> entries[id]?.let { existing ->
            if (existing.args["client_request_id"] == args["client_request_id"])
                return mapOf("opened" to true, "session_id" to id)
            close(id)
        } }
        val id = UUID.randomUUID().toString().replace("-", "")
        entries[id] = Entry(args)
        activeId = id
        try {
            owner.startActivity(Intent(owner, NativeBrowserActivity::class.java)
                .putExtra(EXTRA_SESSION, id))
        } catch (failure: RuntimeException) {
            entries.remove(id)
            activeId = null
            throw failure
        }
        return mapOf("opened" to true, "session_id" to id)
    }

    @JvmStatic @Synchronized fun state(id: String?): Map<String, Boolean> =
        mapOf("open" to (id != null && entries.containsKey(id)))

    @JvmStatic @Synchronized fun close(id: String?): Map<String, Boolean> {
        if (id == null) return mapOf("closed" to false)
        val entry = entries[id] ?: return mapOf("closed" to false)
        val activity = entry.activity?.get()
        // Close immediately in registry, including an Activity whose launch is
        // queued but whose onCreate has not yet run. It cannot resurrect later.
        markClosed(id)
        activity?.finish()
        return mapOf("closed" to true)
    }

    @JvmStatic @Synchronized fun cancelRequest(requestId: String?): Map<String, Boolean> {
        require(requestId != null && requestId.matches(Regex("[0-9a-f]{32}"))) {
            "Browser request identity is invalid"
        }
        cancelledRequests.add(requestId)
        while (cancelledRequests.size > 64) cancelledRequests.remove(cancelledRequests.first())
        // A timed-out launch may already have a native session, or may still
        // be waiting in the method queue. Cover both orders with the same
        // token, without ever closing a newer controller's browser.
        entries.filterValues { it.args["client_request_id"] == requestId }.keys.toList()
            .forEach { close(it) }
        return mapOf("cancelled" to true)
    }

    @Synchronized fun attach(id: String, activity: NativeBrowserActivity): Map<String, Any?>? {
        // 仅同进程配置重建可恢复；进程重启后孤立 Intent 不能绕过 Python 的账号/封禁/协议前置判断。
        if (!id.matches(Regex("[0-9a-f]{32}")) || id in closed) return null
        // An orphan restored Activity must not resurrect a web session before
        // Python has re-established account, full-ban and agreement gates.
        // Same-process configuration changes retain their registered entry.
        val original = entries[id] ?: return null
        val existing = original?.activity?.get()
        if (existing != null && existing !== activity && !existing.isDestroyed &&
            !existing.isChangingConfigurations) return null
        val entry = original
        entry.activity = WeakReference(activity)
        return entry.args
    }

    @Synchronized fun detached(id: String, activity: NativeBrowserActivity, closing: Boolean) {
        // 旧 Activity 的迟到销毁只清自己的弱引用，不得撤销已交接到新 Activity 的会话。
        val entry = entries[id] ?: return
        if (entry.activity?.get() !== activity) return
        entry.activity = null
        if (closing) markClosed(id)
    }

    private fun markClosed(id: String) {
        if (entries.remove(id) == null) return
        if (activeId == id) activeId = null
        if (closed.size >= 16) closed.removeFirst()
        closed.addLast(id)
        listener?.onClosed(id)
    }
}
