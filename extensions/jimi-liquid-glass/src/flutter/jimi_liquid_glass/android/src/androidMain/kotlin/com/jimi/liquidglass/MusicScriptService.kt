package com.jimi.liquidglass

import android.app.Service
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.os.Binder
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.Looper
import android.os.Message
import android.os.Messenger
import android.os.Parcel
import android.os.ParcelFileDescriptor
import android.os.Process
import com.whl.quickjs.android.QuickJSLoader
import com.whl.quickjs.wrapper.JSCallFunction
import com.whl.quickjs.wrapper.QuickJSContext
import org.json.JSONObject
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger

private const val CALL = 1
private const val RESULT = 2
private const val FETCH = IBinder.FIRST_CALL_TRANSACTION
private const val FAILURE = "{\"error\":\"plugin\"}"

/** Keep large JS bundles out of the shared, limited Binder transaction
 * buffer. The receiver only gets a single read end, never a filesystem URI. */
internal object MusicCodePipe {
    fun send(script: String, deliver: (ParcelFileDescriptor) -> Unit) {
        val (read,write) = ParcelFileDescriptor.createPipe()
        try {
            read.use { deliver(it) }
            Thread({
                runCatching {
                    ParcelFileDescriptor.AutoCloseOutputStream(write).use { out ->
                        val bytes = script.toByteArray(Charsets.UTF_8)
                        require(bytes.size <= MusicDocuments.MAX_SCRIPT_BYTES)
                        out.write(bytes)
                    }
                }
            },"MusicPluginTransfer").apply { isDaemon = true }.start()
        } catch (error: Exception) {
            write.close()
            throw error
        }
    }

    fun receive(read: ParcelFileDescriptor, expectedSize: Int): String =
        ParcelFileDescriptor.AutoCloseInputStream(read).use { input ->
            val bytes = MusicDocuments.bounded(input,MusicDocuments.MAX_SCRIPT_BYTES)
            val code = bytes.toString(Charsets.UTF_8)
            require(code.length == expectedSize && expectedSize in 1..MusicDocuments.MAX_SCRIPT_CHARS)
            code
        }
}

/**
 * Not exported. Android assigns an isolated UID, with no JIMI filesystem,
 * account or network permissions. Never run supplied code in the app process
 * as a fallback, including on older devices without a compatible native ABI.
 */
class MusicScriptService : Service() {
    private lateinit var thread: HandlerThread
    private lateinit var inbox: Messenger

    override fun onCreate() {
        super.onCreate()
        thread = HandlerThread("MusicProvider").apply { start() }
        inbox = Messenger(Handler(thread.looper) { msg ->
            if (msg.what != CALL || msg.replyTo == null || msg.sendingUid == Process.myUid())
                return@Handler true
            val result = runCatching {
                @Suppress("DEPRECATION")
                val reader = checkNotNull(msg.data.getParcelable<ParcelFileDescriptor>("codePipe"))
                val code = MusicCodePipe.receive(reader,msg.data.getInt("codeSize"))
                val input = checkNotNull(msg.data.getString("input"))
                val broker = checkNotNull(msg.data.getBinder("network"))
                require(input.length <= 20000)
                QuickJSLoader.init()
                QuickJSContext.create().use { js ->
                    js.setMemoryLimit((if(code.length>180000) 32 else 16) * 1024 * 1024)
                    js.setMaxStackSize(384 * 1024)
                    val global = js.globalObject
                    global.setProperty("__source", code)
                    global.setProperty("__input", input)
                    global.setProperty("__request", JSCallFunction { args ->
                        val url = args.firstOrNull() as? String ?: return@JSCallFunction null
                        if (url.length > 4096) return@JSCallFunction null
                        val body = args.getOrNull(1) as? String
                        if (body != null && body.length > MusicSourceHttp.MAX_POST) return@JSCallFunction null
                        val query = Parcel.obtain()
                        val answer = Parcel.obtain()
                        try {
                            query.writeString(url)
                            query.writeString(body)
                            query.writeString((args.getOrNull(2) as? String)?.take(50))
                            if (broker.transact(FETCH, query, answer, 0)) answer.readString() else null
                        } catch (_: Exception) {
                            null
                        } finally {
                            answer.recycle()
                            query.recycle()
                        }
                    })
                    val file = if (msg.data.getBoolean("lx")) "lx_host.js" else "provider_host.js"
                    val host = assets.open("jimi_music/"+file).bufferedReader().use { it.readText() }
                    js.evaluate(host, "music.js")
                    (js.evaluate("globalThis.__answer") as? String)?.takeIf { it.length <= 120000 } ?: FAILURE
                }
            }.getOrDefault(FAILURE)
            runCatching {
                msg.replyTo.send(Message.obtain(null, RESULT).apply { data.putString("json", result) })
            }
            true
        })
    }

    override fun onBind(intent: Intent): IBinder = inbox.binder
    override fun onDestroy() {
        thread.quitSafely()
        super.onDestroy()
    }
}

/** A one-shot binding. The time budget applies to CPU loops as well as
 * I/O. Dropping the binding ends the isolated service. Responses from a
 * cancelled operation cannot act on a later song or a different account. */
internal class MusicScriptJob(
    private val context: Context,
    private val code: String,
    private val input: JSONObject,
    private val hosts: Set<String>,
    private val allowPost: Boolean = false,
    private val done: (JSONObject) -> Unit,
) : ServiceConnection {
    private var bound = false
    private val ended = AtomicBoolean(false)
    private val requests = AtomicInteger(0)
    private val main = Handler(Looper.getMainLooper())
    private val timeout = Runnable { finish(JSONObject().put("error", "timeout")) }
    private val http = MusicSourceHttp(hosts)
    private val network = object : Binder() {
        override fun onTransact(kind: Int, data: Parcel, reply: Parcel?, flags: Int): Boolean {
            if (kind != FETCH || reply == null || ended.get() || data.dataSize() > 9000 + 2*MusicSourceHttp.MAX_POST ||
                requests.incrementAndGet() > 6 || hosts.isEmpty()) return false
            val url = data.readString() ?: return false
            val body = data.readString()
            val mime = data.readString()
            if (body != null && !allowPost) return false
            // Called on a binder worker, never a frame or picker callback.
            val result = runCatching {
                if (body == null) http.read(url)
                else http.postQuery(url,body,mime.orEmpty(),allowPost)
            }.getOrNull()
            reply.writeString(result)
            return true
        }
    }
    private val listener = Messenger(Handler(Looper.getMainLooper()) { msg ->
        if (msg.what == RESULT && !ended.get()) {
            val json = runCatching { JSONObject(msg.data.getString("json").orEmpty()) }.getOrNull()
            finish(json ?: JSONObject(FAILURE))
        }
        true
    })

    fun start() {
        if (ended.get()) return
        main.postDelayed(timeout, if (hosts.isEmpty()) 5000L else 13000L)
        bound = runCatching {
            context.bindService(Intent(context, MusicScriptService::class.java), this, Context.BIND_AUTO_CREATE)
        }.getOrDefault(false)
        if (!bound) finish(JSONObject(FAILURE))
    }

    override fun onServiceConnected(name: ComponentName, service: IBinder) {
        if (ended.get()) return
        runCatching {
            MusicCodePipe.send(code) { reader ->
                Messenger(service).send(Message.obtain(null, CALL).apply {
                    data.putParcelable("codePipe", reader)
                    data.putInt("codeSize",code.length)
                    data.putBoolean("lx",input.optBoolean("lx"))
                    data.putString("input", input.toString())
                    data.putBinder("network", network)
                    replyTo = listener
                })
            }
        }.onFailure { finish(JSONObject(FAILURE)) }
    }

    override fun onServiceDisconnected(name: ComponentName) = finish(JSONObject(FAILURE))
    override fun onNullBinding(name: ComponentName) = finish(JSONObject(FAILURE))
    override fun onBindingDied(name: ComponentName) = finish(JSONObject(FAILURE))
    fun cancel() = finish(JSONObject().put("error", "cancelled"))

    private fun finish(result: JSONObject) {
        if (!ended.compareAndSet(false, true)) return
        main.removeCallbacks(timeout)
        http.cancel()
        if (bound) runCatching { context.unbindService(this) }
        bound = false
        done(result)
    }
}
