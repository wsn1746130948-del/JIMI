// 维护说明（职责与约束）
// 过滤或合并主页面模型变化，减少无业务变化时的整树更新。
// 模型相等性必须覆盖实际影响显示的字段；忽略字段会造成旧内容常驻，比较过宽则会增加刷新。

package com.jimi.liquidglass

import org.json.JSONObject

/** Coalesce business payloads while the real primary spring is moving.
 * No glass layer, animation, or frame clock is paused. Navigation/focus/insets
 * remain immediate, while expensive lists are committed once at rest.
 */
internal class PrimaryModelGate(initial: JSONObject) {
    var current: JSONObject = initial
        private set
    var moving: Boolean = false
        private set
    private var latest = initial
    private var pending: JSONObject? = null

    // 壳层增量只能用于当前 generation 与内容版本，防止旧导航确认嫁接到新账号模型。
    fun acceptShell(shell: JSONObject): JSONObject? {
        if (shell.optString("generation") != latest.optString("generation") ||
            shell.optLong("content_revision") != latest.optLong("content_revision")) return null
        val next = copy(latest)
        for (name in IMMEDIATE_FIELDS) {
            if (shell.has(name)) next.put(name, shell.get(name))
        }
        return accept(next)
    }

    // 先按代次/修订拒绝旧输入；转场中延迟昂贵内容，但导航、焦点和安全区仍即时发布。
    fun accept(next: JSONObject): JSONObject? {
        val generationChanged = next.optString("generation") != latest.optString("generation")
        if (!generationChanged && next.optLong("revision") < latest.optLong("revision")) return null
        latest = next
        if (generationChanged) {
            moving = false
            pending = null
            return publish(next)
        }
        if (!moving || themeChanged(next)) {
            pending = null
            return publish(next)
        }
        if (next.optLong("content_revision") == current.optLong("content_revision")) {
            pending = null
            if (!immediateChanged(next)) return null
            return publish(next)
        }
        // 只保留最新待提交业务快照；即时字段单独覆盖 current，保持旧内容图直到动画稳定。
        pending = next
        // A revision/heartbeat is bookkeeping, not a visible shell change.
        // Publishing a new JSONObject here invalidates the whole Compose root
        // even though the content graph is deliberately held until settle.
        // Keep that work off the native animation's UI thread entirely.
        if (!immediateChanged(next)) return null
        val immediate = copy(current)
        for (name in IMMEDIATE_FIELDS) {
            if (next.has(name)) immediate.put(name, next.get(name)) else immediate.remove(name)
        }
        // Its content_revision and content object graph deliberately remain
        // old, so remember(content_revision) never rebuilds cards mid-spring.
        return publish(immediate)
    }

    // 旧 composition 的 dispose 回调不能释放新代次的门禁；停止时一次性提交最后待处理内容。
    fun motionChanged(value: Boolean, generation: String = current.optString("generation")): JSONObject? {
        // A disposed old composition must not release a new generation's gate.
        if (generation != current.optString("generation")) return null
        moving = value
        if (value) return null
        val ready = pending ?: return null
        pending = null
        return publish(ready)
    }

    private fun themeChanged(next: JSONObject): Boolean = THEME_FIELDS.any {
        current.opt(it)?.toString() != next.opt(it)?.toString()
    }

    private fun immediateChanged(next: JSONObject): Boolean = IMMEDIATE_FIELDS.any {
        it != "revision" && current.opt(it)?.toString() != next.opt(it)?.toString()
    }

    private fun publish(value: JSONObject): JSONObject? {
        // Model revision/order is already checked on arrival. Never serialize
        // the complete friends/results graph twice just to acknowledge a tab.
        if (current === value) return null
        current = value
        return value
    }

    private fun copy(value: JSONObject) = JSONObject().also { output ->
        value.keys().forEach { key -> output.put(key, value.get(key)) }
    }

    private companion object {
        val IMMEDIATE_FIELDS = listOf("revision", "tab", "nav_ack", "dismiss_focus", "safe_insets")
        val THEME_FIELDS = listOf("dark", "accent", "advanced", "wallpaper", "ui_version")
    }
}
