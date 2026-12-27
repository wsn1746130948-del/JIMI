package dev.wired.media

import android.app.Activity
import android.app.Application
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.OpenableColumns
import io.flutter.embedding.engine.plugins.FlutterPlugin
import io.flutter.embedding.engine.plugins.activity.ActivityAware
import io.flutter.embedding.engine.plugins.activity.ActivityPluginBinding
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import io.flutter.plugin.common.PluginRegistry
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

/** Document grants and callbacks are confined to one in-memory owner. */
class WiredMediaPlugin : FlutterPlugin, ActivityAware, MethodChannel.MethodCallHandler,
    PluginRegistry.ActivityResultListener, Application.ActivityLifecycleCallbacks {
    private val main = Handler(Looper.getMainLooper())
    private var files: ExecutorService? = null
    private fun reader() = files ?: Executors.newSingleThreadExecutor {
        Thread(it, "WiredDocuments")
    }.also { files = it }
    private lateinit var app: Application
    private lateinit var channel: MethodChannel
    private var binding: ActivityPluginBinding? = null
    private var foreground = false
    private var visible = true
    private var owner: Long? = null
    private var player: LocalAudio? = null
    private var requestCode = 0x5730
    private var pending: Request? = null
    private val selected = mutableMapOf<String, Uri>()

    private class Request(val code: Int, val text: Boolean, val reply: MethodChannel.Result) {
        var reading = false
    }

    override fun onAttachedToEngine(engine: FlutterPlugin.FlutterPluginBinding) {
        app = engine.applicationContext as Application
        channel = MethodChannel(engine.binaryMessenger, "dev.wired.media/local")
        channel.setMethodCallHandler(this)
    }

    override fun onAttachedToActivity(binding: ActivityPluginBinding) {
        this.binding = binding
        binding.addActivityResultListener(this)
        app.registerActivityLifecycleCallbacks(this)
        foreground = binding.activity.hasWindowFocus()
    }

    private fun detach() {
        binding?.removeActivityResultListener(this)
        app.unregisterActivityLifecycleCallbacks(this)
        binding = null
        foreground = false
        player?.pause()
    }

    override fun onDetachedFromActivityForConfigChanges() = detach()
    override fun onReattachedToActivityForConfigChanges(binding: ActivityPluginBinding) =
        onAttachedToActivity(binding)

    override fun onDetachedFromActivity() {
        detach()
        cancelPicker()
        player?.fail()
    }

    override fun onDetachedFromEngine(engine: FlutterPlugin.FlutterPluginBinding) {
        if (binding != null) detach()
        close()
        channel.setMethodCallHandler(null)
    }

    override fun onActivityStarted(activity: Activity) {
        if (activity === binding?.activity) foreground = true
    }

    override fun onActivityResumed(activity: Activity) = onActivityStarted(activity)
    override fun onActivityStopped(activity: Activity) {
        if (activity === binding?.activity) {
            foreground = false
            player?.pause()
        }
    }

    override fun onActivityCreated(activity: Activity, state: Bundle?) {}
    override fun onActivityPaused(activity: Activity) {}
    override fun onActivitySaveInstanceState(activity: Activity, state: Bundle) {}
    override fun onActivityDestroyed(activity: Activity) {}

    private fun cancelPicker() {
        pending?.reply?.success(null)
        pending = null
    }

    private fun close() {
        cancelPicker()
        player?.release()
        player = null
        files?.shutdownNow()
        files = null
        selected.clear()
        owner = null
    }

    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        try {
            val id = requireNotNull(call.argument<Number>("owner")).toLong()
            if (call.method == "open") {
                close()
                owner = id
                visible = call.argument<Boolean>("visible") ?: true
            } else if (owner != id) {
                result.error("closed", "Media session closed", null)
                return
            } else when (call.method) {
                "close" -> close()
                "pickAudio", "pickTimedText" -> {
                    pick(call.method == "pickTimedText", result)
                    return
                }
                "visible" -> {
                    visible = call.argument<Boolean>("visible") == true
                    player?.visibility(visible)
                }
                "load" -> {
                    val token = requireNotNull(call.argument<Number>("token")).toLong()
                    val uri = requireNotNull(selected[call.argument<String>("id")])
                    player?.release()
                    val audio = LocalAudio(app, token, visible) { values ->
                        if (owner == id && player?.token == token) {
                            channel.invokeMethod("event", values + mapOf("owner" to id, "token" to token))
                        }
                    }
                    player = audio
                    audio.load(uri, reader())
                }
                "play", "pause", "seek", "stop" -> {
                    val audio = player
                    if (audio != null && audio.token == call.argument<Number>("token")?.toLong()) {
                        when (call.method) {
                            "play" -> audio.play(foreground)
                            "pause" -> audio.pause()
                            "seek" -> audio.seek(requireNotNull(call.argument<Number>("position")).toLong())
                            "stop" -> {
                                audio.release()
                                player = null
                            }
                        }
                    }
                }
                else -> {
                    result.notImplemented()
                    return
                }
            }
            result.success(null)
        } catch (_: Exception) {
            result.error("media", "Cannot complete media operation", null)
        }
    }

    private fun pick(text: Boolean, reply: MethodChannel.Result) {
        val activity = checkNotNull(binding?.activity)
        check(!activity.isFinishing && !activity.isDestroyed && pending == null)
        val intent = Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            // LRC and SRT files frequently have no consistent MIME type.
            type = if (text) "*/*" else "audio/*"
            putExtra(Intent.EXTRA_LOCAL_ONLY, true)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        requestCode = if (requestCode == 0x57ff) 0x5730 else requestCode + 1
        activity.startActivityForResult(intent, requestCode)
        pending = Request(requestCode, text, reply)
    }

    override fun onActivityResult(code: Int, resultCode: Int, data: Intent?): Boolean {
        val request = pending ?: return false
        if (code != request.code) return false
        if (request.reading) return true
        val uri = data?.data
        if (resultCode != Activity.RESULT_OK || uri?.scheme != "content" ||
            uri.authority.isNullOrEmpty() || (data.clipData?.itemCount ?: 0) > 1) {
            cancelPicker()
            return true
        }
        request.reading = true
        reader().execute {
            val value = runCatching {
                val resolver = app.contentResolver
                val name = resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)
                    ?.use { if (it.moveToFirst()) it.getString(0) else null }.orEmpty().trim()
                if (request.text) {
                    require(name.substringAfterLast('.', "").lowercase() in setOf("lrc", "srt", "txt"))
                    requireNotNull(resolver.openInputStream(uri)).use { readTimedText(it) }
                } else {
                    require(resolver.getType(uri)?.startsWith("audio/") == true)
                    name.take(256).ifBlank { "本地音频" }
                }
            }.getOrNull()
            main.post {
                // Cancelling or changing accounts while a provider is reading
                // must not acknowledge a recycled picker or retain its URI.
                if (pending !== request) return@post
                pending = null
                if (value == null) {
                    request.reply.error("document", "Cannot read selected document", null)
                } else if (request.text) {
                    request.reply.success(value)
                } else {
                    val existing = selected.entries.firstOrNull { it.value == uri }?.key
                    if (existing == null && selected.size >= 256) {
                        request.reply.error("limit", "Document limit reached", null)
                        return@post
                    }
                    val key = existing ?: "$owner-${selected.size}"
                    selected[key] = uri
                    request.reply.success(mapOf("id" to key, "title" to value, "uri" to uri.toString()))
                }
            }
        }
        return true
    }
}
