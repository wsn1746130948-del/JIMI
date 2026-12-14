package dev.example.engine_acceptance

import android.Manifest.permission
import android.app.Activity
import android.content.pm.PackageManager
import android.os.Build
import android.os.Handler
import android.os.Looper
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel

/** Main-thread ownership of user consent and Flutter replies. No radio work at startup. */
internal class InteropBridge(private val activity: Activity, messenger: BinaryMessenger) {
    private class Session(val token: String, val capabilities: Int, var start: MethodChannel.Result?) {
        var radio: BleRadio? = null
    }
    private val main = Handler(Looper.getMainLooper())
    private val channel = MethodChannel(messenger, "dev.example.engine_acceptance/interop")
    private var current: Session? = null
    private var visible = false
    private var asking = false

    init { channel.setMethodCallHandler(::handle) }

    fun onStart() { visible = true }

    // A permission prompt can pause the activity. Only a full stop cancels the session.
    fun onStop() {
        visible = false
        end("stopped")
    }

    fun dispose() {
        onStop()
        channel.setMethodCallHandler(null)
    }

    private fun handle(call: MethodCall, result: MethodChannel.Result) {
        val args = call.arguments as? Map<*, *>
        val token = args?.get("token") as? String
        when (call.method) {
            "start" -> {
                val caps = args?.get("capabilities") as? Int
                when {
                    token == null || !InteropWire.valid(token) || caps == null || caps !in 1..255 ->
                        result.success("failed")
                    current != null || asking -> result.success("busy")
                    !visible || activity.isDestroyed || activity.isFinishing -> result.success("stopped")
                    // Older Android would require location access for this scan.
                    // Keep the offline transport available without requesting it.
                    Build.VERSION.SDK_INT < Build.VERSION_CODES.S -> result.success("unsupported")
                    !activity.packageManager.hasSystemFeature(PackageManager.FEATURE_BLUETOOTH_LE) ->
                        result.success("unsupported")
                    else -> {
                        current = Session(token, caps, result)
                        if (permitted()) launch() else {
                            asking = true
                            try {
                                activity.requestPermissions(required, requestCode)
                            } catch (_: RuntimeException) {
                                asking = false
                                end("denied")
                            }
                        }
                    }
                }
            }
            "stop" -> {
                if (token != null && token == current?.token) end("stopped", notify = false)
                result.success(null)
            }
            "send" -> {
                val peer = args?.get("peer") as? String
                val capability = args?.get("capability") as? Int
                val opcode = args?.get("opcode") as? Int
                val session = current
                val radio = session?.radio
                if (session == null || radio == null || session.start != null ||
                    session.token != token || peer == null || !InteropWire.valid(peer) ||
                    capability == null || opcode == null || opcode !in 1..255) {
                    result.success(false)
                } else {
                    radio.send(peer, capability, opcode) { ack ->
                        main.post { result.success(current === session && ack) }
                    }
                }
            }
            else -> result.notImplemented()
        }
    }

    fun onPermissionResult(code: Int) {
        if (code != requestCode || !asking) return
        asking = false
        if (current == null) return
        if (permitted() && visible) launch() else end("denied")
    }

    private fun permitted() = required.all {
        activity.checkSelfPermission(it) == PackageManager.PERMISSION_GRANTED
    }

    private fun launch() {
        val session = current ?: return
        session.radio = BleRadio(
            activity.applicationContext, session.token, session.capabilities,
            receive = { signal, acknowledge ->
                main.post {
                    if (current !== session || session.start != null) {
                        acknowledge(false)
                        return@post
                    }
                    val fields = mapOf(
                        "token" to session.token, "peer" to signal.peer,
                        "capability" to signal.capability, "opcode" to signal.opcode
                    )
                    channel.invokeMethod("received", fields, object : MethodChannel.Result {
                        override fun success(result: Any?) = acknowledge(result == true && current === session)
                        override fun error(code: String, message: String?, details: Any?) = acknowledge(false)
                        override fun notImplemented() = acknowledge(false)
                    })
                }
            }
        ) { event, data ->
            main.post {
                if (current !== session) return@post
                when (event) {
                    "active" -> {
                        session.start?.success("active")
                        session.start = null
                    }
                    "ended" -> end(data["reason"] as String)
                    else -> channel.invokeMethod(event, data + ("token" to session.token))
                }
            }
        }.also { it.open() }
    }

    private fun end(reason: String, notify: Boolean = true) {
        val session = current ?: return
        current = null
        session.radio?.close()
        val pending = session.start
        if (pending != null) pending.success(reason)
        else if (notify) channel.invokeMethod("ended", mapOf("token" to session.token, "reason" to reason))
    }

    companion object {
        private const val requestCode = 0x4791
        private val required = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            arrayOf(permission.BLUETOOTH_SCAN, permission.BLUETOOTH_ADVERTISE, permission.BLUETOOTH_CONNECT)
        } else emptyArray()
    }
}
