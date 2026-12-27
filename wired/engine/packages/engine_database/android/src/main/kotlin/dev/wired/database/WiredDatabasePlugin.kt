package dev.wired.database

import android.os.Handler
import android.os.Looper
import io.flutter.embedding.engine.plugins.FlutterPlugin
import io.flutter.plugin.common.MethodChannel
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit

/** One serial SQLite worker per host, created on demand and retired when idle. */
class WiredDatabasePlugin : FlutterPlugin {
    private var channel: MethodChannel? = null

    override fun onAttachedToEngine(binding: FlutterPlugin.FlutterPluginBinding) {
        val context = binding.applicationContext
        val main = Handler(Looper.getMainLooper())
        val worker = ThreadPoolExecutor(
            1, 1, 30, TimeUnit.SECONDS, ArrayBlockingQueue(32),
            { job -> Thread(job, "WiredRecords") },
        ).apply { allowCoreThreadTimeOut(true) }
        var store: RecordStore? = null
        var owner: Long? = null
        val bridge = MethodChannel(binding.binaryMessenger, "dev.wired.database/records")
        channel = bridge
        val drain = {
            try {
                store?.close()
            } finally {
                store = null
                owner = null
            }
        }
        bridge.setMethodCallHandler { call, result ->
            try {
                worker.execute {
                    try {
                        val args = call.arguments as Map<*, *>
                        val session = (args["session"] as Number).toLong()
                        check(owner == null || owner == session)
                        val response = if (call.method == "close") {
                            drain()
                            null
                        } else {
                            val db = store ?: RecordStore(context).also {
                                owner = session
                                store = it
                            }
                            db.execute(call.method, args)
                        }
                        main.post { if (bridge === channel) result.success(response) }
                    } catch (_: Exception) {
                        // Never echo SQL parameters, account tags or filesystem paths.
                        main.post {
                            if (bridge === channel) result.error("records", "Record operation failed", null)
                        }
                    }
                }
            } catch (_: RejectedExecutionException) {
                result.error("busy", "Record worker busy", null)
            }
        }
        release = {
            bridge.setMethodCallHandler(null)
            // The channel rejects new work before the close barrier is queued.
            Thread({
                worker.shutdown()
                while (!worker.awaitTermination(1, TimeUnit.SECONDS)) { /* drain */ }
                drain()
            }, "WiredRecordsClose").start()
        }
    }

    private var release: (() -> Unit)? = null

    override fun onDetachedFromEngine(binding: FlutterPlugin.FlutterPluginBinding) {
        channel = null
        release?.invoke()
        release = null
    }
}
