package dev.wired.network

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.net.ConnectivityManager
import android.net.Network
import android.os.Handler
import android.os.Looper
import io.flutter.embedding.engine.plugins.FlutterPlugin
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel

/** Registration is explicit and tied to the Flutter engine, not its Activity. */
class WiredNetworkPlugin : FlutterPlugin, MethodChannel.MethodCallHandler {
    private lateinit var context: Context
    private lateinit var channel: MethodChannel
    private var watcher: Watcher? = null

    override fun onAttachedToEngine(binding: FlutterPlugin.FlutterPluginBinding) {
        context = binding.applicationContext
        channel = MethodChannel(binding.binaryMessenger, "dev.wired.network/default_route")
        channel.setMethodCallHandler(this)
    }

    override fun onDetachedFromEngine(binding: FlutterPlugin.FlutterPluginBinding) {
        stop()
        channel.setMethodCallHandler(null)
    }

    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        val owner = call.argument<Number>("owner")?.toLong()
        if (owner == null) {
            result.error("session", "Missing observer owner", null)
            return
        }
        when (call.method) {
            "start" -> result.success(start(owner))
            "stop" -> {
                if (watcher?.owner == owner) stop()
                result.success(null)
            }
            else -> result.notImplemented()
        }
    }

    private fun start(owner: Long): String {
        stop()
        if (context.checkSelfPermission(Manifest.permission.ACCESS_NETWORK_STATE)
            != PackageManager.PERMISSION_GRANTED) return "permissionMissing"
        val manager = context.getSystemService(ConnectivityManager::class.java)
            ?: return "unavailable"
        val next = Watcher(owner, manager)
        return try {
            manager.registerDefaultNetworkCallback(next, Handler(Looper.getMainLooper()))
            watcher = next
            "monitoring"
        } catch (_: SecurityException) {
            "permissionMissing"
        } catch (_: RuntimeException) {
            "unavailable"
        }
    }

    @SuppressLint("MissingPermission")
    private fun stop() {
        val old = watcher ?: return
        watcher = null
        // Permission may have changed since registration. An already posted
        // callback cannot reach the next session even when unregister fails.
        runCatching { old.manager.unregisterNetworkCallback(old) }
    }

    private inner class Watcher(val owner: Long, val manager: ConnectivityManager) :
        ConnectivityManager.NetworkCallback() {
        private val state = DefaultRoute<Network>()

        override fun onAvailable(network: Network) {
            if (watcher !== this || !state.available(network)) return
            channel.invokeMethod("changed", mapOf("owner" to owner, "revision" to state.revision))
        }

        override fun onLost(network: Network) {
            if (watcher === this) state.lost(network)
        }
    }
}
