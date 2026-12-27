package com.jimi.liquidglass

import android.content.Context
import android.net.Uri
import android.os.Handler
import android.os.Looper
import io.flutter.plugin.common.MethodChannel
import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener
import java.util.concurrent.Executor
import java.util.concurrent.Executors

/** Input comes from the Android picker. Reading this description does not run
 * code or initiate requests. JS is executable only after local confirmation. */
internal class MusicProvider private constructor(
    val uri: Uri?, val name: String, val script: String?, val hosts: Set<String>,
    val digest: String, val tracks: List<JSONObject>, val server: MusicLibraryServer? = null,
    val bundled: Boolean = false, val listed: Int = 0, val audius: Boolean = false,
    val lx: Boolean = false, val lxOnline: Boolean = false,
) {
    // Imported JS always has its own document URI. Only a fixed adapter
    // shipped in this APK can service an online directory or a playlist alone.
    val lxBuiltin get() = lx && uri == null
    var lxSource: LxMusicSource? = null
        private set
    fun pair(source:LxMusicSource) {
        require(lx && source.document!=uri && lxSource==null)
        lxSource=source
    }
    // Exact host permissions for this account session only. The JS broker
    // continues to receive only 'hosts', even after a playback grant.
    private val additional = linkedSetOf<String>()
    val mediaHosts get() = hosts + additional
    // The native public index can only nominate the provider's own HTTPS CDN.
    // An imported playlist or JS cannot inherit its approval by using the same name.
    fun publicLxDelivery(host: String): Boolean = lxOnline &&
        host.endsWith(".kugou.com") && host !in hosts && host != LxPublicSearch.HOST
    fun allowAudio(host: String) {
        require(server == null && !bundled && MusicSourceHttp.publicName(host) && additional.size < 24)
        additional.add(host)
    }
    // The disclosure is chosen before execution. Only a literal lyric-only
    // declaration is eligible to receive matching metadata. Confirm its
    // runtime value in the sandbox before saving the new source.
    val lyricsOnly = !lx && script != null && Regex("""['"]?supportedSearchType['"]?\s*:\s*\[\s*['"]lyric['"]\s*,?\s*]""")
        .containsMatchIn(script)
    val requestsPost = !lxBuiltin && script != null && Regex("""(?:\.\s*post\s*\(|['"]?method['"]?\s*:\s*['"]post['"])""",
        RegexOption.IGNORE_CASE).containsMatchIn(script)
    var postAllowed = false
        private set
    var playlistOnly = false
        private set
    // Only the shipped catalogue has a non-executable equivalent. A
    // cancelled request must never pick a different playback path.
    fun useFallback(response: JSONObject): Boolean {
        if (!bundled || tracks.isEmpty() || response.optString("error") !in
            setOf("plugin","timeout","unsupported","unavailable")) return false
        playlistOnly = true
        return true
    }

    fun playlistMatches(query:String): List<JSONObject> {
        if (query.isBlank()) return tracks
        val lookup = MusicPlaylistQuery(query)
        return tracks.filter { row ->
            val title = MusicPlaylistQuery.fold(row.optString("title"))
            val artist = MusicPlaylistQuery.fold(row.optString("artist"))
            if (lookup.pair(title, artist)) return@filter true
            val tags = if (!bundled) "" else {
                val id=row.getString("id")
                val group=if ("zoneout" in id) "放空时刻 舒缓 睡眠 放松" else "像素与节拍 像素 游戏"
                " $id " + id.replace('-',' ') + " $group 音乐 纯音乐"
            }
            // A symbol-only title is searchable literally. Never let an empty
            // normalized query match the entire playlist or search URL fields.
            if (lookup.words.isEmpty()) return@filter listOf("title","artist","album")
                .any { row.optString(it).contains(query.trim()) }
            val album = MusicPlaylistQuery.fold(row.optString("album"))
            val aliases = MusicPlaylistQuery.fold(tags)
            lookup.words.all { it in title || it in artist || it in album || it in aliases }
        }
    }
    fun approvePost(value: Boolean) { postAllowed = requestsPost && value }
    fun summary() = mapOf("id" to digest, "name" to name, "script" to (script != null), "server" to (server != null),
        "requestsPost" to requestsPost, "postAllowed" to postAllowed, "bundled" to bundled,
        "hosts" to (if (lxOnline) (hosts + LxPublicSearch.HOST) else hosts).sorted(),
        "count" to (lxSource?.count ?: tracks.size),
        "lyricsOnly" to lyricsOnly,"listed" to listed, "lx" to lx, "lxBuiltin" to lxBuiltin,
        "audius" to audius, "lxOnline" to lxOnline)

    companion object {
        internal val builtinSites = mapOf(
            "kg" to "wwwapi.kugou.com", "tx" to "u.y.qq.com", "mg" to "app.c.nf.migu.cn"
        )

        val onlineLxId = MusicDocuments.key("jimi/lx/public/kg/1")
        fun onlineLx(context: Context): MusicProvider {
            val adapter = context.assets.open("jimi_music/lx_builtin.js").bufferedReader().use { it.readText() }
            require(LxMusicSource.recognizes(adapter))
            return MusicProvider(null, "洛雪 · 酷狗", adapter, setOf(builtinSites.getValue("kg")),
                onlineLxId, emptyList(), lx = true, lxOnline = true)
        }

        fun builtinLx(context: Context, playlist: LxMusicSource, label: String?): MusicProvider {
            val platforms = playlist.platforms.sorted()
            require(platforms.isNotEmpty() && platforms.all { it in builtinSites })
            val sites = platforms.mapTo(linkedSetOf()) { builtinSites.getValue(it) }
            val script = context.assets.open("jimi_music/lx_builtin.js").bufferedReader().use { it.readText() }
            require(script.length in 1..MusicDocuments.MAX_SCRIPT_CHARS && LxMusicSource.recognizes(script))
            // Reapproval is required if the APK adapter, document, approved
            // platforms or file digest changed. A copied list stays independent.
            val id = MusicDocuments.key(listOf("lx_builtin/1", MusicDocuments.key(script),
                MusicDocuments.key(playlist.document.toString()), playlist.digest,
                playlist.count.toString(), platforms.joinToString(",")).joinToString("\n"))
            val name = "内置洛雪 · " + (label?.take(32) ?: "歌单 " + id.take(6))
            return MusicProvider(null,name,script,sites,id,emptyList(),lx=true).also { it.pair(playlist) }
        }

        fun audius() = MusicProvider(null,"Audius",null,setOf(MusicPublicCatalog.HOST),
            MusicPublicCatalog.key,emptyList(),audius=true)
        // Fixed code embedded in the application. An imported file can
        // never opt in to the trust or browse behavior of this preset.
        fun duru(context: Context): MusicProvider {
            val source = context.assets.open("jimi_music/jimi-duru.js").bufferedReader().use { it.readText() }
            val list = context.assets.open("jimi_music/DURU-CC0.m3u").bufferedReader().use { it.readText() }
            val hosts = setOf("raw.githubusercontent.com")
            val tracks = mutableListOf<JSONObject>()
            parseM3u(list) { row ->
                val url = checkNotNull(MusicSourceHttp.approved(row.getString("url"),hosts))
                val id = url.pathSegments.last().removeSuffix(".mp3")
                require(id.matches(Regex("[a-z0-9-]+")) && tracks.none { it.optString("id")==id })
                tracks.add(row.put("id",id))
            }
            require(tracks.size==26)
            return MusicProvider(null, "DURU 独立配乐", source, hosts,
                MusicDocuments.key(source), tracks, bundled = true)
        }
        fun library(server: MusicLibraryServer) =
            MusicProvider(null, "个人曲库", null, server.hosts, server.id, emptyList(), server)
        private val namePattern = Regex("""(?:['"]?platform['"]?)\s*:\s*['"]([^'"\r\n]{1,44})['"]""")
        private val origin = Regex("""https://([a-zA-Z0-9.-]+)""", RegexOption.IGNORE_CASE)
        private val exports = Regex("""module\s*\.\s*exports\s*=""")
        fun parse(uri: Uri, text: String, fileLabel: String? = null): MusicProvider {
            require(MusicDocuments.validUri(uri) && text.length in 1..MusicDocuments.MAX_SCRIPT_CHARS &&
                text.toByteArray().size <= MusicDocuments.MAX_SCRIPT_BYTES && '\u0000' !in text)
            val digest = MusicDocuments.key(text)
            if (LxMusicSource.recognizes(text)) {
                val hosts = origin.findAll(text).map { it.groupValues[1].lowercase() }
                    .filter(MusicSourceHttp::publicName).toSet()
                require(hosts.size <= 48)
                return MusicProvider(uri,LxMusicSource.label(text) ?: fileLabel ?: "洛雪自定义源",
                    text,hosts,digest,emptyList(),lx=true)
            }
            if (!text.startsWith("{") && !text.startsWith("[") && exports.containsMatchIn(text)) {
                // An export on its own, with no module body, cannot resolve a provider.
                require(!Regex("""^module\s*\.\s*exports\s*=\s*[A-Za-z_][A-Za-z_0-9]*\s*;?$""").matches(text))
                val name = namePattern.find(text)?.groupValues?.get(1) ?: fileLabel ?: "本机音乐插件"
                val hosts = origin.findAll(text).map { it.groupValues[1].lowercase() }
                    .filter(MusicSourceHttp::publicName).toSet()
                require(hosts.size <= 48)
                return MusicProvider(uri, name, text, hosts, digest, emptyList())
            }

            val backup = MusicFreeSheets.looksLikeBackup(text)
            require(backup || (text.length <= 180000 && text.toByteArray().size <= MusicDocuments.MAX_LRC))
            val tracks = mutableListOf<JSONObject>()
            var listed = 0
            val hosts = linkedSetOf<String>()
            var name = fileLabel ?: "我的歌单"
            fun add(row: JSONObject) {
                if (tracks.size >= MusicDocuments.LIMIT) return
                if (!row.isNull("freeTrialInfo") || row.optBoolean("isPreview") ||
                    row.optBoolean("isTrial") || row.optBoolean("previewOnly") ||
                    row.optBoolean("is_stream_gated") || !row.optBoolean("is_streamable",true)) return
                val url = row.optString("url").trim()
                val host = origin.matchAt(url, 0)?.groupValues?.get(1)?.lowercase() ?: return
                if (MusicSourceHttp.mediaUrl(url)?.host != host) return
                if (tracks.any { it.optString("url") == url }) return
                val title = row.optString("title").ifBlank { row.optString("name") }.trim()
                if (title.isEmpty()) return
                hosts.add(host)
                tracks.add(JSONObject().put("id", tracks.size).put("title", title.take(180))
                    .put("artist", row.optString("artist").take(180)).put("url", url)
                    .put("duration",row.optInt("duration",0)).put("album",row.optString("album").take(180))
                    .put("isrc",row.optString("isrc").take(20))
                    .put("artwork", row.optString("artwork").takeIf {
                        MusicSourceHttp.approved(it, setOf(host)) != null }.orEmpty())
                    .put("lrc", row.optString("lrc").take(50000)))
            }
            if (backup) {
                name = fileLabel ?: "MusicFree 歌单"
                listed = MusicFreeSheets.read(text,::add)
                if (listed > 0 && tracks.isEmpty()) throw MusicFreeSheets.MissingAudio()
            } else if (text.startsWith("{") || text.startsWith("[")) {
                val data = JSONTokener(text).nextValue()
                fun walk(value: Any?, depth: Int) {
                    if (depth > 4 || tracks.size == MusicDocuments.LIMIT) return
                    when (value) {
                        is JSONArray -> for (i in 0 until minOf(value.length(), 500)) walk(value.opt(i), depth+1)
                        is JSONObject -> {
                            if (depth == 0) name = value.optString("title").ifBlank { name }.take(44)
                            if (value.has("url")) add(value)
                            else for (k in listOf("songs", "musicList", "tracks", "sheets", "data", "list")) {
                                if (value.has(k)) walk(value.opt(k), depth+1)
                            }
                        }
                    }
                }
                walk(data, 0)
            } else {
                parseM3u(text,::add)
            }
            require(tracks.isNotEmpty() && hosts.size <= 12)
            return MusicProvider(uri, name, null, hosts, digest, tracks,listed=listed)
        }

        private fun parseM3u(text: String, add: (JSONObject) -> Unit) {
            // Never treat HLS segments, encryption-key URIs or arbitrary
            // file paths as songs. Callers also check each parsed host.
            require(!text.contains("#EXT-X-", ignoreCase = true))
            var label = ""
            var duration = 0
            for (raw in text.lineSequence()) {
                val line = raw.trim()
                if (line.startsWith("#EXTINF:", true)) {
                    label = line.substringAfter(',', "").trim()
                    duration = line.substringAfter(':').substringBefore(',').trim()
                        .toDoubleOrNull()?.takeIf { it in 1.0..86400.0 }?.toInt() ?: 0
                }
                else if (line.startsWith("https://", true)) {
                    val title = label.substringAfter(" - ").ifBlank {
                        Uri.parse(line).lastPathSegment?.substringBeforeLast('.') ?: "音乐"
                    }
                    add(JSONObject().put("title", title).put("artist", label.substringBefore(" - ", ""))
                        .put("duration",duration).put("url", line))
                    label = ""
                    duration = 0
                } else if (line.isNotEmpty() && !line.startsWith("#")) {
                    label = ""
                    duration = 0
                }
            }
        }
    }

    fun reference(row: JSONObject): String =
        MusicDocuments.key(digest + "\n" + row.optString("id") + "\n" + row.optString("title").trim().take(180))

    fun file(row: JSONObject, url: String = row.optString("url")): MusicFile {
        val allowed = mediaHosts.toMutableSet()
        if (lxOnline) {
            val target = requireNotNull(MusicSourceHttp.mediaUrl(url))
            require(publicLxDelivery(target.host))
            allowed.clear()
            allowed.add(target.host)
        }
        val mirrors = mutableListOf<String>()
        val art = row.optString("artwork")
        if (audius) {
            // Only our native catalogue validates a service-provided stream
            // envelope. Neither imports nor JS can opt in to this trust.
            require(row.getString("url")==url)
            allowed.add(checkNotNull(MusicSourceHttp.publicUrl(url)).host)
            MusicSourceHttp.publicUrl(art)?.let { allowed.add(it.host) }
            row.optJSONArray("mirrorUrls")?.let { links ->
                for (i in 0 until minOf(3,links.length())) {
                    val link=links.getString(i)
                    allowed.add(checkNotNull(MusicSourceHttp.publicUrl(link)).host)
                    mirrors.add(link)
                }
            }
        }
        require(MusicSourceHttp.approved(url, allowed) != null)
        val title = row.getString("title").trim().take(180)
        return MusicFile(Uri.parse(url), title, title, row.optString("artist").take(180),
            reference(row), name, row.optString("lrc").take(50000),
            art.takeIf { MusicSourceHttp.approved(it, if (audius) allowed else hosts) != null }.orEmpty(),
            server, if (server != null) row.getString("id") else "",instrumental=bundled,
            providerId=digest, deliveryHosts=allowed,mirrors=mirrors,album=row.optString("album").take(180),
            seconds=row.optInt("duration",0).coerceIn(0,86400),preset=bundled || audius || lxOnline)
    }
}

/** Ordered providers in one signed-in scope. A stale response can neither
 * replace the new result list nor enqueue a track after switching sources. */
internal class MusicProviderHost(
    private val context: Context, private val store: MusicDocuments, private val io: Executor,
    private val player: LifeMusicPlayer, private val send: (Map<String, Any?>) -> Unit,
) {
    private val main = Handler(Looper.getMainLooper())
    private val slots = linkedMapOf<String,MusicSourceSlot>()
    private val accesses get() = slots.values.map { it.access }
    private var pending: MusicProvider? = null
    private var closed = false
    private var restoring = false
    private var saving = false
    private var inspect: MusicScriptJob? = null
    private var lyrics: MusicScriptJob? = null
    private val libraryWorker = Executors.newFixedThreadPool(2) { r -> Thread(r,"JimiMusicLibrary") }
    private var connection: MusicSourceHttp? = null
    var askSite: (String,String,(Boolean)->Unit)->Unit = { _,_,done -> done(false) }
    private val playback = MusicSourcePlayback(context,player,send,slots) { id,site,callback ->
        askSite(id,site,callback)
    }

    fun restore() {
        restoring = true
        io.execute {
            val (rows, initialize) = store.initialSources()
            val sources = rows.mapNotNull {
                runCatching { MusicSourceSlot.restore(context,store,it) }.getOrNull()
            }.distinctBy { it.id }.toMutableList()
            val damaged = rows.size != sources.size
            // Never reorder a user's chosen source. Presets make no network
            // requests until a dedicated music search or an explicit opt-in.
            fun append(source: MusicProvider, localOnly: Boolean) {
                if (sources.size < MusicDocuments.MAX_SOURCES && sources.none { it.id == source.digest })
                    sources.add(MusicSourceSlot(MusicAccess(source,ordinary=localOnly)))
            }
            if (initialize) {
                append(MusicProvider.audius(),false)
                runCatching { MusicProvider.duru(context) }.getOrNull()?.let { append(it,true) }
            }
            if (initialize || store.upgradeLxSearch(rows)) {
                runCatching { MusicProvider.onlineLx(context) }.getOrNull()?.let { append(it,false) }
            }
            main.post {
                restoring = false
                if (closed) return@post
                for (source in sources) slots[source.id] = source
                if (damaged) send(mapOf("kind" to "notice", "reason" to "sourceChanged"))
                if (slots.isNotEmpty()) publish()
            }
        }
    }

    fun stage(value: MusicProvider): Map<String, Any> {
        pending = value
        return value.summary()
    }

    fun pendingLx(id:String) = pending?.takeIf { !closed && it.lx && !it.lxBuiltin && it.digest==id && it.lxSource==null }

    fun pairLx(source:MusicProvider, list:LxMusicSource):Map<String,Any>? {
        if (pendingLx(source.digest)!==source) return null
        source.pair(list)
        return source.summary()
    }

    fun pickDuru(result: MethodChannel.Result) = pickPreset(result, lx = false)

    fun pickPreset(result: MethodChannel.Result, lx: Boolean) {
        io.execute {
            val item = runCatching {
                if (lx) MusicProvider.onlineLx(context) else MusicProvider.duru(context)
            }.getOrNull()
            main.post {
                if (closed || item == null) result.success(null)
                else result.success(stage(item))
            }
        }
    }

    private fun publish() {
        val first = slots.values.firstOrNull()?.access
        send(mapOf("kind" to "provider", "info" to first?.provider?.summary(),
            "ordinary" to (first?.ordinary == true), "sources" to accesses.map { it.summary() }))
    }

    fun connectLibrary(address: String, token: String, result: MethodChannel.Result) {
        val server = runCatching { MusicLibraryServer.from(address,token) }.getOrNull()
        if (server == null) {
            result.error("address","需使用 HTTPS 公开域名和专用密钥",null)
            return
        }
        connection?.cancel()
        val http = MusicSourceHttp(server.hosts,server)
        connection = http
        libraryWorker.execute {
            val ok = runCatching { server.ping(http) }.isSuccess
            main.post {
                if (closed || connection !== http) {
                    result.success(false)
                } else {
                    connection = null
                    if (!ok) result.error("library","无法连接或密钥无效",null)
                    else {
                        val source = MusicProvider.library(server)
                        pending = source
                        change(source.digest, false, result)
                    }
                }
            }
        }
    }

    private fun commit(next: List<MusicAccess>, result: MethodChannel.Result) {
        if (closed || restoring || saving) { result.success(false); return }
        if (next.size > MusicDocuments.MAX_SOURCES) {
            result.error("sourceLimit","音乐来源已达上限",null)
            return
        }
        saving = true
        io.execute {
            val ok = runCatching { store.saveSources(next,presetsConfigured=true) }.isSuccess
            main.post {
                saving = false
                if (!ok || closed) {
                    result.success(false)
                    return@post
                }
                val prior = slots.toMap()
                val invalid = prior.values.filter { old -> next.none { it.provider === old.provider } }
                val changedPermissions = next.any { item ->
                    val old = prior[item.provider.digest]?.access
                    old != null && old != item
                }
                if (invalid.isNotEmpty() || changedPermissions) {
                    playback.cancel()
                    stopLyrics()
                }
                for (slot in invalid) {
                    slot.clear()
                    player.dropStreams(slot.id)
                }
                if (invalid.any { it.provider.lx }) store.lxIndex.clear()
                slots.clear()
                for (entry in next) {
                    val source = entry.provider
                    val existing = prior[source.digest]?.takeIf { it.provider === source }
                    if (existing != null && existing.access != entry) existing.stop()
                    source.approvePost(entry.post)
                    val slot = existing ?: MusicSourceSlot(entry)
                    slot.access = entry
                    slots[source.digest] = slot
                }
                pending = null
                publish()
                result.success(true)
            }
        }
    }

    fun remove(id: String, result: MethodChannel.Result) {
        if (!slots.containsKey(id)) { result.success(false); return }
        commit(accesses.filterNot { it.provider.digest == id },result)
    }

    fun prefer(id: String, result: MethodChannel.Result) {
        val entry = slots[id]?.access
        if (entry == null || entry.provider.lyricsOnly) { result.success(false); return }
        commit(listOf(entry) + accesses.filterNot { it.provider.digest == id },result)
    }

    fun change(id: String, include: Boolean, result: MethodChannel.Result, allowPost: Boolean? = null) {
        if (closed || restoring || saving || inspect != null) { result.success(false); return }
        if (id.isEmpty()) {
            remove(slots.keys.firstOrNull().orEmpty(),result)
            return
        }
        val candidate = pending?.takeIf { it.digest == id }
        val source = candidate ?: slots[id]?.provider
        if (source == null) { result.success(false); return }
        val access = MusicAccess(source,include && !source.lyricsOnly,
            source.requestsPost && (allowPost ?: source.postAllowed))
        if (candidate == null) {
            commit(accesses.map { if (it.provider === source) access else it },result)
            return
        }
        val next = MusicSourceSlot.withSource(accesses,access)
        if (source.script == null || source.lxOnline) {
            commit(next,result)
            return
        }
        // Inspect untrusted code only after the user approved this exact
        // digest. No network is enabled for the inspection itself.
        val input = JSONObject().put("op","inspect").put("lx",source.lx)
        val job = MusicScriptJob(context,source.script,input,emptySet()) { reply ->
            inspect = null
            when {
                closed || pending !== candidate -> result.success(false)
                source.lx && (!reply.optBoolean("lx") || !reply.optBoolean("media") ||
                    source.lxSource?.restrictTo(reply.optJSONArray("platforms"))!=true) ->
                    result.error("lxSource","此文件不是兼容的洛雪音乐源",null)
                candidate.useFallback(reply) -> commit(next,result)
                reply.has("error") || reply.optBoolean("lyricsOnly") != source.lyricsOnly ||
                    (source.lyricsOnly && !reply.optBoolean("lyric")) -> result.success(false)
                else -> commit(next,result)
            }
        }
        inspect = job
        job.start()
    }

    fun cancelPending() {
        if (pending?.lx==true) store.lxIndex.clear()
        pending = null
    }
    fun stopLyrics() { lyrics?.cancel(); lyrics = null; playback.stopLyrics() }
    fun interruptPlayback(keepQueue: Boolean = false) = playback.cancel(keepQueue)
    fun pause() {
        store.lxIndex.clear()
        connection?.cancel()
        connection = null
        inspect?.cancel()
        inspect = null
        // The phone discards the matching Flutter result cache on pause too.
        // Keep only the active queue's handles, not previous searches.
        slots.values.forEach { it.clear() }
        stopLyrics()
        playback.background()
    }
    fun close() {
        closed = true
        pause()
        playback.cancel()
        player.onStreamFailure = null
        player.onStreamPlaying = null
        slots.values.forEach { it.clear() }
        slots.clear()
        pending = null
        // Queued work must complete its result, even on a fast account switch.
        libraryWorker.shutdown()
    }

    fun matches(id: String, q: String, general: Boolean, result: MethodChannel.Result, details: Boolean = false) {
        val source = slots[id]
        if (closed || source == null) result.success(emptyList<Any>())
        else source.matches(context,libraryWorker,q,general,result,details,player.knownReleases)
    }

    fun matchLyrics(id: String, key: String, title: String, artist: String, seconds: Int,
                    result: MethodChannel.Result) {
        val provider = slots[id]?.provider
        if (provider?.script == null || !provider.lyricsOnly || id != provider.digest ||
            key.isBlank() || key != player.trackId || !player.lyricsAllowed ||
            title.length !in 1..180 || artist.length !in 1..180 || seconds < 1) {
            result.success("")
            return
        }
        stopLyrics()
        val request = JSONObject().put("op","match").put("title",title).put("artist",artist).put("seconds",seconds)
        lyrics = MusicScriptJob(context, provider.script, request, provider.hosts, provider.postAllowed) { answer ->
            val valid = !closed && slots[id]?.provider === provider && player.lyricsAllowed && key == player.trackId
            result.success(if (valid) answer.optString("lrc").take(75000) else "")
        }.also { it.start() }
    }

    fun play(ref: String, result: MethodChannel.Result, alternatives: List<String> = emptyList(),
             routes: List<List<String>> = emptyList()) {
        stopLyrics()
        playback.start(ref,alternatives,result,routes)
    }
}
