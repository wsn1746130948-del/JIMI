package com.jimi.liquidglass

import android.os.SystemClock
import java.lang.ref.WeakReference

/** A single foreground function lease. No user data or permission survives its owner. */
internal object NativeFunctionSessions {
    data class Lease(val id: String, val functionId: String, val version: String, val digest: String,
                     val permissions: Set<String>, val name: String, val root: String, val entry: String,
                     val appearance: FunctionChromeStyle = FunctionChromeStyle(),
                     val created: Long = SystemClock.elapsedRealtime(),
                     var released: Long = 0,
                     var owner: WeakReference<NativeFunctionActivity>? = null)
    private val leases = linkedMapOf<String, Lease>()
    private val cancelled = linkedSetOf<String>()
    private val sessionPattern = Regex("[0-9a-f]{32}")

    val methods = linkedMapOf(
        "account.get" to "account.read", "search.history.list" to "search.history.read",
        "personalization.get" to "personalization.read",
        "chat.conversations.list" to "chat.history.read", "chat.messages.list" to "chat.history.read",
        "ai.history.list" to "ai.history.read", "ai.usage.get" to "ai.usage.read",
        "ui.appearance.get" to "ui.appearance.read", "ui.appearance.set" to "ui.appearance.write",
        "ui.appearance.reset" to "ui.appearance.write", "ui.motion.set" to "ui.motion.write",
        "ui.motion.reset" to "ui.motion.write", "ui.decorate.set" to "ui.decorate",
        "ui.decorate.clear" to "ui.decorate", "pet.show" to "pet.show", "pet.hide" to "pet.show",
        "storage.get" to "storage.read", "storage.set" to "storage.write", "storage.remove" to "storage.write")
    val labels = mapOf("account.read" to "读取你的账号公开资料", "search.history.read" to "读取你的搜索记录",
        "personalization.read" to "读取你的个性化推荐兴趣标签",
        "chat.history.read" to "读取你的普通聊天记录", "ai.history.read" to "读取你的 AI 对话记录",
        "ai.usage.read" to "读取你的 AI 使用额度", "ui.appearance.read" to "读取当前外观设置",
        "ui.appearance.write" to "更改 JIMI 的外观", "ui.motion.write" to "更改 JIMI 的动画设置",
        "ui.decorate" to "在 JIMI 中添加界面装饰", "pet.show" to "在 JIMI 界面显示桌宠",
        "storage.read" to "读取本功能保存的数据", "storage.write" to "保存或删除本功能的数据")

    @JvmStatic fun create(lease: Lease) {
        require(sessionPattern.matches(lease.id) && !leases.containsKey(lease.id) && lease.id !in cancelled)
        // Opening a different pack invalidates the old owner and its delayed responses first.
        leases.keys.toList().forEach { close(it) }
        leases[lease.id] = lease
    }
    fun attach(id: String, activity: NativeFunctionActivity): Lease? {
        val lease = leases[id] ?: return null
        if (activity.isFinishing || activity.isDestroyed) return null
        val previous = lease.owner?.get()
        // A live owner keeps the lease; a destroyed owner (rotation / configuration
        // change) hands it over so the page is not closed just by recreating the window.
        if (previous != null && previous !== activity && !previous.isDestroyed) return null
        val now = SystemClock.elapsedRealtime()
        if (previous == null && now - (if (lease.released > 0) lease.released else lease.created) > 10_000) return null
        lease.owner = WeakReference(activity)
        lease.released = 0
        return lease
    }
    /** 释放已销毁的宿主但保留租约，让重建后的窗口继续显示同一页面。 */
    fun releaseOwner(id: String, owner: NativeFunctionActivity) {
        val lease = leases[id] ?: return
        if (lease.owner?.get() === owner) { lease.owner = null; lease.released = SystemClock.elapsedRealtime() }
    }
    fun owns(id: String, activity: NativeFunctionActivity) = leases[id]?.owner?.get() === activity

    @JvmStatic fun events(id: String?): Map<String, Any> {
        val lease = leases[id] ?: return mapOf("active" to false, "events" to emptyList<Any>())
        val owner = lease.owner?.get()
        val unattached = if (lease.released > 0) lease.released else lease.created
        if (owner == null && SystemClock.elapsedRealtime() - unattached > 10_000) {
            close(id)
            return mapOf("active" to false, "events" to emptyList<Any>())
        }
        return mapOf("active" to true, "events" to (owner?.takeEvents() ?: emptyList<Any>()),
            "granted" to (owner?.grantedPermissions() ?: emptyList<String>()))
    }
    @JvmStatic fun result(args: Map<*, *>): Map<String, Boolean> {
        val owner = leases[args["session_id"] as? String]?.owner?.get()
        return mapOf("accepted" to (owner?.complete(args) ?: false))
    }
    @JvmStatic fun close(id: String?): Map<String, Boolean> {
        rememberClosed(id)
        val lease = leases.remove(id)
        lease?.owner?.get()?.closeSession()
        return mapOf("closed" to (lease != null))
    }
    private fun rememberClosed(id: String?) {
        if (id != null && sessionPattern.matches(id)) {
            cancelled.add(id)
            while (cancelled.size > 64) cancelled.remove(cancelled.first())
        }
    }
    fun detached(id: String, owner: NativeFunctionActivity) {
        if (owns(id, owner)) { leases.remove(id); rememberClosed(id) }
    }
    @JvmStatic fun closeAll() { leases.keys.toList().forEach { close(it) } }
}
