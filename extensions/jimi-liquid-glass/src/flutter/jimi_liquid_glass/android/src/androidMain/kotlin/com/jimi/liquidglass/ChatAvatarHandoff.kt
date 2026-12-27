// 维护说明（职责与约束）
// 在列表头像与聊天标题头像之间传递位置和绘制状态，支撑同一个头像的连续过渡。
// 坐标和回调属于本次页面切换；旧页面销毁后不能再把旧位置写回新会话。

package com.jimi.liquidglass

import android.app.Activity
import android.graphics.Bitmap
import android.os.Handler
import android.os.Looper
import android.view.PixelCopy
import android.view.View
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.geometry.Rect
import io.flutter.plugin.common.MethodChannel
import org.json.JSONObject
import kotlin.math.roundToInt

/** Only the tapped Compose portrait crosses the platform-view boundary. */
internal class ChatAvatarHandoff(
    private val view: View,
    private val activity: Activity?,
    private val channel: MethodChannel,
) {
    var hidden by mutableStateOf("")
        private set
    private val positions = mutableMapOf<String, () -> Rect?>()
    private var maskedBounds: Rect? = null
    private val main = Handler(Looper.getMainLooper())
    private var serial = 0
    private var disposed = false

    fun attach(id: String, bounds: () -> Rect?) {
        if (id.isNotEmpty() && !disposed) positions[id] = bounds
    }

    // 同 ID 可能已挂载新头像；只有回调对象仍匹配时才移除旧锚点。
    fun detach(id: String, bounds: () -> Rect?) {
        if (positions[id] !== bounds) return
        positions.remove(id)
        positionChanged(id)
    }

    fun positionChanged(id: String) {
        if (id.isEmpty() || hidden != id || disposed) return
        val rect = positions[id]?.invoke()
        if (maskedBounds != rect) {
            maskedBounds = rect
            channel.invokeMethod("avatarPosition", mapOf("id" to id, "bounds" to logical(rect)))
        }
    }

    private fun logical(rect: Rect?): List<Double>? {
        val density = view.resources.displayMetrics.density.toDouble()
        return rect?.let { listOf(it.left / density, it.top / density, it.width / density, it.height / density) }
    }

    // 隐藏原生头像后由 Flutter 副本接棒；解除时等待绘制帧并设上限，避免两边同时消失。
    fun mask(id: String, result: MethodChannel.Result) {
        hidden = id
        maskedBounds = positions[id]?.invoke()
        if (id.isNotEmpty()) {
            result.success(logical(maskedBounds))
        } else if (!view.isAttachedToWindow || !view.isShown) {
            result.success(null)
        } else {
            // Let Compose reveal the real portrait before Flutter retires its identical copy.
            var sent = false
            val done = Runnable { if (!sent) { sent = true; result.success(null) } }
            main.postDelayed(done, 80)
            view.postOnAnimation { view.postOnAnimation { main.removeCallbacks(done); done.run() } }
        }
    }

    // 仅聊天点击截取有限头像区域；serial 淘汰旧采集，普通动作直接回传业务层。
    fun action(event: JSONObject) {
        if (event.optString("name") != "chat") {
            if (!disposed) channel.invokeMethod("action", event.toString())
            return
        }
        val request = ++serial
        val id = event.optJSONObject("payload")?.optString("flight_id").orEmpty()
        val rect = positions[id]?.invoke()
        val window = activity?.window
        fun fallback() { if (!disposed && request == serial) channel.invokeMethod("action", event.toString()) }
        if (id.isEmpty() || rect == null || window == null ||
            !view.isAttachedToWindow || rect.width < 1 || kotlin.math.abs(rect.width - rect.height) > 1 ||
            rect.left < 0 || rect.top < 0 || rect.right > view.width || rect.bottom > view.height) {
            fallback()
            return
        }
        val location = IntArray(2).also(view::getLocationInWindow)
        val source = android.graphics.Rect(rect.left.roundToInt(), rect.top.roundToInt(),
            rect.right.roundToInt(), rect.bottom.roundToInt()).apply { offset(location[0], location[1]) }
        val w = source.width()
        val h = source.height()
        if (w !in 1..512 || h !in 1..512) { fallback(); return }
        val bitmap = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
        // A suspended window may never provide pixels. Open the ordinary
        // route in that case rather than holding the tap behind a capture.
        // 采集超时仍走普通聊天导航，之后到达的 PixelCopy 结果不能再次打开同一个聊天。
        val timeout = Runnable { if (request == serial) { fallback(); ++serial } }
        main.postDelayed(timeout, 80)
        try {
            PixelCopy.request(window, source, bitmap, { status ->
                main.removeCallbacks(timeout)
                try {
                    if (disposed || request != serial) return@request
                    if (status != PixelCopy.SUCCESS || positions[id]?.invoke() != rect) { fallback(); return@request }
                    val colors = IntArray(w * h)
                    bitmap.getPixels(colors, 0, w, 0, 0, w, h)
                    val rgba = ByteArray(colors.size * 4)
                    colors.forEachIndexed { i, color ->
                        rgba[4 * i] = (color ushr 16).toByte()
                        rgba[4 * i + 1] = (color ushr 8).toByte()
                        rgba[4 * i + 2] = color.toByte()
                        rgba[4 * i + 3] = (color ushr 24).toByte()
                    }
                    channel.invokeMethod("chatAvatar", mapOf("event" to event.toString(),
                        "bounds" to logical(rect), "width" to w, "height" to h, "rgba" to rgba))
                } finally { bitmap.recycle() }
            }, main)
        } catch (_: IllegalArgumentException) {
            main.removeCallbacks(timeout)
            bitmap.recycle()
            fallback()
        }
    }

    // 销毁后禁止回传事件并释放锚点闭包；在途 PixelCopy 回调仍负责回收自己持有的 Bitmap。
    fun dispose() {
        disposed = true
        positions.clear()
    }
}
