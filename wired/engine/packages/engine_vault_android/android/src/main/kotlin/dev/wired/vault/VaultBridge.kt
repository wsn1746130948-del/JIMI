package dev.wired.vault

import android.app.Activity
import android.app.KeyguardManager
import android.os.Handler
import android.os.Looper
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.security.keystore.UserNotAuthenticatedException
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import java.io.File
import java.security.UnrecoverableKeyException
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.RejectedExecutionException
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit

/** One activity, no exported component. File and Keystore operations share one
 * bounded, serial worker across activity recreation in this app process. */
internal class VaultBridge(
    activity: Activity, messenger: BinaryMessenger
) {
    private companion object {
        val id = Regex("[a-zA-Z0-9._@:-]{1,128}")
        val worker = ThreadPoolExecutor(
            1, 1, 10, TimeUnit.SECONDS, ArrayBlockingQueue(24),
            java.util.concurrent.ThreadFactory { runnable -> Thread(runnable, "wired-vault") }
        ).apply { allowCoreThreadTimeOut(true) }
    }
    private val channel = MethodChannel(messenger, "wired/vault/v1")
    private val main = Handler(Looper.getMainLooper())
    private val lock = requireNotNull(activity.getSystemService(KeyguardManager::class.java))
    private val storage by lazy {
        VaultStore(File(activity.noBackupFilesDir, "wired_vault"), AndroidVaultKeys())
    }

    @Volatile private var closed = false
    @Volatile private var foreground = false
    @Volatile private var epoch = 0L

    private class Request(
        val method: String, val account: String, val kind: String,
        val record: String, val bytes: ByteArray?, val result: MethodChannel.Result
    ) {
        val usesData get() = method == "read" || method == "write"
        fun error(code: String) {
            bytes?.fill(0)
            result.error(code, null, null)
        }
    }

    init { channel.setMethodCallHandler(::receive) }

    private fun receive(call: MethodCall, result: MethodChannel.Result) {
        val args = call.arguments as? Map<*, *>
        val request = Request(
            call.method, args?.get("account") as? String ?: "",
            args?.get("kind") as? String ?: "", args?.get("record") as? String ?: "",
            args?.get("value") as? ByteArray, result
        )
        val isClear = request.method == "clearCredentials" || request.method == "erase"
        if (!id.matches(request.account) ||
            (!isClear && !id.matches(request.record)) ||
            (request.kind == "password" && request.record != "login") ||
            ((request.method == "write") != (request.bytes != null)) ||
            (request.bytes?.isEmpty() == true)
        ) return request.error("invalid")
        val limit = if (request.kind == "password") 1024 else 1048576
        if ((request.bytes?.size ?: 0) > limit) return request.error("too_large")
        if (closed) return request.error("unavailable")
        if (request.usesData && !foreground) return request.error("not_foreground")
        execute(request)
    }

    private fun execute(r: Request) {
        val generation = epoch
        try {
            worker.execute {
                var value: ByteArray? = null
                var failure: String? = null
                try {
                    if (closed) throw VaultFailure("unavailable")
                    if (r.usesData) {
                        if (!foreground || generation != epoch) throw VaultFailure("not_foreground")
                        if (lock.isDeviceLocked) throw VaultFailure("locked")
                    }
                    when (r.method) {
                        "read" -> value = storage.read(r.account, r.kind, r.record)
                        "write" -> storage.write(r.account, r.kind, r.record, r.bytes!!)
                        "remove" -> storage.remove(r.account, r.kind, r.record)
                        "clearCredentials" -> storage.clearCredentials(r.account)
                        "erase" -> storage.erase(r.account)
                        else -> throw VaultFailure("invalid")
                    }
                } catch (e: Exception) {
                    failure = when (e) {
                        is VaultFailure -> e.code
                        is UserNotAuthenticatedException -> "auth_required"
                        is KeyPermanentlyInvalidatedException, is UnrecoverableKeyException -> "key_lost"
                        else -> "storage_error"
                    }
                } finally {
                    r.bytes?.fill(0)
                }
                main.post {
                    try {
                        when {
                            closed -> Unit
                            failure != null -> r.error(requireNotNull(failure))
                            r.method == "read" && (!foreground || epoch != generation) -> r.error("not_foreground")
                            r.method == "read" && lock.isDeviceLocked -> r.error("locked")
                            else -> r.result.success(value)
                        }
                    } finally {
                        value?.fill(0)
                    }
                }
            }
        } catch (_: RejectedExecutionException) {
            r.error("busy")
        }
    }

    fun onResume() { foreground = true }
    fun onPause() { foreground = false; epoch++ }
    fun close() {
        closed = true
        channel.setMethodCallHandler(null)
    }
}
