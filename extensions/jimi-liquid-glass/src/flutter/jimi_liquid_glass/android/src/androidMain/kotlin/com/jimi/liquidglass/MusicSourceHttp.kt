package com.jimi.liquidglass

import android.net.Uri
import androidx.media3.common.C
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.BaseDataSource
import androidx.media3.datasource.DataSpec
import okhttp3.Call
import okhttp3.Dns
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Response
import java.io.IOException
import java.io.InputStream
import java.net.InetAddress
import java.net.Proxy
import java.net.UnknownHostException
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

/** Never include a stream path, query string or token in an approval request. */
internal class MusicSiteRequired(val site: String) : IOException("需要确认音频站点")
internal class MusicResponseError(val status: Int) : IOException("音乐来源请求失败")

/** No ambient authentication, cookies, app headers or arbitrary proxy
 * destinations. Redirects are permitted only for reviewed audio hosts.
 * Check the addresses actually used by OkHttp, not a preliminary DNS lookup. */
internal class MusicSourceHttp(private val hosts: Set<String>,
                               private val server: MusicLibraryServer? = null,
                               private val calls: Call.Factory = shared,
                               private val nativeMedia: Set<HttpUrl> = emptySet()) {
    companion object {
        const val MAX_POST = 32 * 1024
        fun approved(text: String, hosts: Set<String>): HttpUrl? =
            publicUrl(text)?.takeIf { it.host in hosts }

        private val nonAudio = Regex("""\.(?:html?|m3u8?|mpd|pls|jpg|jpeg|webp|png|gif|lrc|txt|json|xml)$""",
            RegexOption.IGNORE_CASE)

        fun mediaUrl(text: String): HttpUrl? = publicUrl(text)?.takeUnless {
            (it.encodedPath == "/" && it.query == null) || nonAudio.containsMatchIn(it.encodedPath)
        }

        fun publicUrl(text: String): HttpUrl? {
            val url = text.takeIf { it.length in 1..4096 }?.toHttpUrlOrNull() ?: return null
            if (!url.isHttps || url.port != 443 || url.username.isNotEmpty() || url.password.isNotEmpty() ||
                !publicName(url.host)) return null
            return url
        }

        fun publicName(name: String) = name.length <= 253 &&
            name.matches(Regex("([a-z0-9][a-z0-9-]{0,62}\\.)+[a-z]{2,63}")) &&
            !name.endsWith(".local") && !name.endsWith(".localhost") && !name.endsWith(".internal") &&
            name != "relay.example.invalid" && name != "local" && name != "localhost"

        fun routable(address: InetAddress): Boolean {
            if (address.isSiteLocalAddress || address.isAnyLocalAddress || address.isLinkLocalAddress ||
                address.isLoopbackAddress || address.isMulticastAddress) return false
            val raw = address.address
            val a = raw[0].toInt() and 255
            val b = raw[1].toInt() and 255
            if (raw.size == 16) {
                if (a !in 32..63 || (a == 32 && b == 2) || (a == 32 && b == 1 &&
                        raw[2].toInt() == 0 && raw[3].toInt() == 0)) return false
            } else if (raw.size != 4 || a == 0 || a >= 224 || a == 100 && b in 64..127 ||
                a == 198 && b in 18..19 || a == 192 && b == 0 || address.hostAddress == "192.0.2.10") return false
            return true
        }

        // Device-wide VPNs may represent every public name with a synthetic IP.
        // Never allow such a result for scripts, imports or personal libraries.
        // The native path is restricted to preselected credential-free HTTPS
        // requests with normal system certificate and hostname verification.
        fun usableAnswers(ips: List<InetAddress>, nativePreset: Boolean): Boolean {
            if (ips.isEmpty()) return false
            if (ips.all(::routable)) return true
            return nativePreset && ips.all { address ->
                val raw = address.address
                raw.size == 4 && (raw[0].toInt() and 255) == 198 && (raw[1].toInt() and 255) in 18..19
            }
        }

        // No connection reuse between native and strict DNS paths.
        private val shared by lazy { transport(false) }
        private val preset by lazy { transport(true) }
        private fun transport(nativePreset: Boolean) =
            OkHttpClient.Builder().proxy(Proxy.NO_PROXY)
                .dns(object : Dns {
                    override fun lookup(hostname: String): List<InetAddress> {
                        val ips = Dns.SYSTEM.lookup(hostname)
                        if (!usableAnswers(ips,nativePreset)) throw UnknownHostException()
                        return ips
                    }
                })
                .followRedirects(false).followSslRedirects(false).retryOnConnectionFailure(false)
                .connectTimeout(5, TimeUnit.SECONDS).readTimeout(9, TimeUnit.SECONDS).build()

        fun forFile(file: MusicFile): MusicSourceHttp {
            val exact = if (file.preset && file.server == null)
                (listOf(file.uri.toString(),file.artwork) + file.mirrors.take(3))
                    .mapNotNull { approved(it,file.deliveryHosts) }.toSet()
            else emptySet()
            return MusicSourceHttp(file.deliveryHosts,file.server,nativeMedia=exact)
        }
    }

    private val running = AtomicReference<Call?>()
    @Volatile private var stopped = false
    fun cancel() {
        stopped = true
        running.getAndSet(null)?.cancel()
    }

    fun open(text: String, offset: Long? = null, length: Long = -1L): Response {
        val url = approved(text, hosts) ?: throw IOException("音乐来源未授权")
        val req = Request.Builder().url(server?.authorize(url) ?: url).get().header("User-Agent", "JIMI-Music/1")
        if (offset != null) {
            req.header("Accept-Encoding", "identity")
            if (offset > 0 || length > 0) req.header("Range",
                "bytes=$offset-" + if (length > 0) (offset + length - 1).toString() else "")
        }
        var request = req.build()
        // A library request can carry an API key. Never redirect it, or
        // redirect script/API/cover requests, even within the same domain.
        if (offset == null || server != null) return execute(request,offset)
        for (hop in 0..3) {
            val reply = execute(request,offset,allowRedirect=true)
            if (!reply.isRedirect) return reply
            val next = reply.use {
                it.header("Location")?.let(request.url::resolve)?.let { url -> publicUrl(url.toString()) }
            } ?: throw IOException("音频跳转地址不可用")
            if (hop == 3) break
            if (next.host !in hosts) throw MusicSiteRequired(next.host)
            request = request.newBuilder().url(next).build()
        }
        throw IOException("音频跳转次数过多")
    }

    /** Explicit plugin-only capability. No custom request headers, cookies,
     * library credentials, redirects or raw binary inputs are forwarded. */
    fun postQuery(text: String, payload: String, mime: String, allowed: Boolean): String {
        if (server != null || !allowed || mime !in setOf("application/json","application/x-www-form-urlencoded"))
            throw IOException("未授权的插件查询")
        val url = approved(text, hosts) ?: throw IOException("站点未授权")
        val data = payload.toByteArray(Charsets.UTF_8)
        if (data.size > MAX_POST) throw IOException("请求过大")
        val request = Request.Builder().url(url).header("User-Agent","JIMI-Music/1")
            .post(data.toRequestBody(mime.toMediaType())).build()
        return readText(execute(request,null))
    }

    internal fun presetAddress(url: HttpUrl): Boolean =
        server == null && url in nativeMedia

    private fun execute(request: Request, offset: Long?, allowRedirect: Boolean = false,
                        catalogue: Boolean = false): Response {
        val factory = if (calls === shared && (catalogue || presetAddress(request.url))) preset else calls
        val call = factory.newCall(request)
        if (offset == null) call.timeout().timeout(6, TimeUnit.SECONDS)
        running.set(call)
        if (stopped) throw IOException("来源已关闭")
        val response = call.execute()
        if (allowRedirect && response.isRedirect) return response
        if (!response.isSuccessful || (offset != null && offset > 0L && response.code != 206)) {
            response.close()
            throw MusicResponseError(response.code)
        }
        return response
    }

    fun read(url: String): String = readText(open(url))

    /** Forty Audius results include the display metadata and the signed
     * replica list. Do not expand the response budget of imported scripts. */
    fun publicCatalogue(url: String): String {
        val target = requireNotNull(approved(url,setOf(MusicPublicCatalog.HOST)))
        require(server==null && target.host in hosts &&
            target.encodedPath in setOf("/v1/tracks/search","/v1/tracks/trending"))
        val request = Request.Builder().url(target).get().header("User-Agent","JIMI-Music/1")
            .header("Accept","application/json").build()
        return readText(execute(request,null,catalogue=true), limit=768*1024)
    }

    /** Only native code may query this credential-free catalogue. JavaScript
     * receives the matched identifiers, never this client or the search text. */
    fun lxCatalogue(address: String): String {
        val target = requireNotNull(approved(address, setOf(LxPublicSearch.HOST)))
        require(server == null && target.host in hosts && target.encodedPath == "/song_search_v2")
        val query = Request.Builder().url(target).get()
            .header("User-Agent","JIMI-Music/1").header("Accept","application/json").build()
        return readText(execute(query, null, catalogue = true), limit = 768 * 1024)
    }

    private fun readText(input: Response, limit: Int = 230000): String = input.use { response ->
        val body = response.body ?: throw IOException("无数据")
        val mime = body.contentType()
        if (mime != null && mime.type != "text" && mime.subtype !in setOf("json", "xml", "javascript") &&
            !mime.subtype.endsWith("+json")) throw IOException("非文本响应")
        if (body.contentLength() > limit) throw IOException("响应过长")
        val source = body.source()
        if (source.request(limit+1L)) throw IOException("响应过长")
        source.readUtf8().also { if (it.length > limit) throw IOException("响应过长") }
    }

    fun artwork(url: String): ByteArray? = open(url).use { response ->
        val body = response.body ?: return null
        if (body.contentType()?.type != "image" || body.contentLength() > 4194304L) return null
        val source = body.source()
        if (source.request(4194305L)) return null
        MusicDocuments.cover(source.readByteArray(), null)
    }
}

/** Media3 gets only ranged reads against the approved HTTPS resource. No
 * credential-bearing source URL is serialized into search history or disk. */
@androidx.annotation.OptIn(UnstableApi::class)
internal class MusicStream(private val hosts: Set<String>,
                           private val server: MusicLibraryServer? = null,
                           private val createTransport: () -> MusicSourceHttp =
                               { MusicSourceHttp(hosts, server) },
                           private val mirrors: List<String> = emptyList()) : BaseDataSource(true) {
    constructor(file: MusicFile) : this(file.deliveryHosts, file.server,
        createTransport = { MusicSourceHttp.forFile(file) }, mirrors = file.mirrors)

    private var current: Uri? = null
    private var client: MusicSourceHttp? = null
    private var response: Response? = null
    private var stream: InputStream? = null
    private var remaining = -1L
    private var cursor = 0L
    private var candidates = emptyList<String>().iterator()

    override fun getUri(): Uri? = current
    override fun open(dataSpec: DataSpec): Long {
        transferInitializing(dataSpec)
        val primary = dataSpec.uri.toString()
        candidates = (if (server == null) (listOf(primary) + mirrors.take(3)).distinct()
                      else listOf(primary)).iterator()
        cursor = dataSpec.position
        remaining = dataSpec.length
        connect()
        current = dataSpec.uri
        transferStarted(dataSpec)
        return remaining
    }

    // Mirrors here are transport replicas of one public track, never URLs
    // obtained from another provider. Cross-source recovery uses time, not bytes.
    private fun connect() {
        var failure: IOException? = null
        while (candidates.hasNext() && !Thread.currentThread().isInterrupted) {
            val address = candidates.next()
            try {
                val transport = createTransport()
                client = transport
                val result = transport.open(address, cursor, remaining)
                response = result
                val body = result.body ?: throw IOException("音频为空")
                val type = body.contentType()
                if (type?.type in setOf("text","image") || type?.subtype in setOf("json","xml","mpegurl","vnd.apple.mpegurl") ||
                    body.contentLength() == 0L) throw IOException("音频格式不可用")
                val range = result.header("Content-Range")
                if (range != null && !range.startsWith("bytes $cursor-")) throw IOException("音频位置不符")
                if (remaining < 0) remaining = body.contentLength()
                stream = body.byteStream()
                return
            } catch (e: IOException) {
                disconnect()
                if (e is MusicSiteRequired) throw e
                failure = e
            }
        }
        throw failure ?: IOException("音频已取消")
    }

    override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
        if (length == 0) return 0
        if (remaining == 0L) return C.RESULT_END_OF_INPUT
        val count = if (remaining >= 0L) minOf(remaining, length.toLong()).toInt() else length
        val n = try {
            val bytes = stream?.read(buffer, offset, count) ?: C.RESULT_END_OF_INPUT
            if (bytes < 0 && remaining > 0) throw IOException("音频提前结束")
            bytes
        } catch (e: IOException) {
            if (!candidates.hasNext()) throw e
            disconnect()
            connect()
            return read(buffer,offset,length)
        }
        if (n > 0) {
            cursor += n
            if (remaining >= 0) remaining -= n
            bytesTransferred(n)
        }
        return n
    }

    private fun disconnect() {
        client?.cancel()
        client = null
        response?.close()
        response = null
        stream = null
    }

    override fun close() {
        candidates = emptyList<String>().iterator()
        disconnect()
        if (current != null) transferEnded()
        current = null
    }
}
