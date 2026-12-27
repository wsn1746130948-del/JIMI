package com.jimi.liquidglass

import android.app.Activity
import android.app.SearchManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Handler
import android.os.CancellationSignal
import android.os.Looper
import android.provider.MediaStore
import io.flutter.embedding.engine.plugins.activity.ActivityPluginBinding
import io.flutter.plugin.common.BinaryMessenger
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel
import io.flutter.plugin.common.PluginRegistry
import org.json.JSONObject
import java.util.concurrent.Executors

/** No general-purpose file opener. Each command and picker result must belong
 * to the active Oxygen host, even if the account changes with a picker open. */
class LifeMusicBridge(private val context: Context, messenger: BinaryMessenger) :
    MethodChannel.MethodCallHandler, PluginRegistry.ActivityResultListener {
    private val channel = MethodChannel(messenger, "jimi/life_music")
    private val main = Handler(Looper.getMainLooper())
    private val io = Executors.newSingleThreadExecutor { task -> Thread(task, "JimiMusicFiles") }
    private var binding: ActivityPluginBinding? = null
    private var session = -1L
    private var docs: MusicDocuments? = null
    private var player: LifeMusicPlayer? = null
    private var sources: MusicProviderHost? = null
    private var pending: Selection? = null
    private var folderScan: CancellationSignal? = null
    private var site: OpenMusicSite? = null
    private var nextCode = 0x5680
    private var ended = false

    private data class Selection(val code: Int, val owner: Long,
                                 val key: String?, val result: MethodChannel.Result, val source: Boolean,
                                 val pairs: Boolean, val folder: Boolean,
                                 val lx: MusicProvider? = null, val query: String? = null)

    init { channel.setMethodCallHandler(this) }

    fun attach(value: ActivityPluginBinding) {
        binding = value
        value.addActivityResultListener(this)
    }

    fun detachActivity(configChange: Boolean) {
        site?.close()
        binding?.removeActivityResultListener(this)
        binding = null
        if (!configChange) release()
    }

    fun dispose() {
        detachActivity(false)
        ended = true
        channel.setMethodCallHandler(null)
        io.shutdown()
    }

    private fun release() {
        session = -1L
        site?.close()
        folderScan?.cancel()
        folderScan = null
        pending?.result?.success(null)
        pending = null
        sources?.close()
        sources = null
        player?.close()
        player = null
        docs = null
    }

    private fun start(owner: Long, scope: String, playback: Boolean, result: MethodChannel.Result) {
        require(owner > 0 && MusicDocuments.validKey(scope))
        release()
        session = owner
        val documents = MusicDocuments(context, scope)
        docs = documents
        io.execute {
            val saved = documents.load()
            val music = runCatching { OpenMusic.load(context) }.getOrNull()
            // Capability only. Never enumerate apps, send a search or launch a
            // player until the user taps the separate point-of-play action.
            val handoff = runCatching {
                Intent(MediaStore.INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH)
                    .resolveActivity(context.packageManager) != null
            }.getOrDefault(false)
            val hasLx=runCatching {
                lxIntent("music")?.resolveActivity(context.packageManager)?.packageName==LX_PACKAGE
            }.getOrDefault(false)
            main.post {
                if (ended || docs !== documents) {
                    result.success(false)
                    return@post
                }
                val broadcast: (Map<String, Any?>) -> Unit = { event ->
                    if (docs === documents && owner == session) {
                        channel.invokeMethod("event", event + ("session" to owner))
                    }
                }
                val active = LifeMusicPlayer(context, documents, io, broadcast)
                player = active
                active.onSystemTransport = { sources?.interruptPlayback(keepQueue = true) }
                try {
                    active.open(saved, playback, music)
                    if (handoff) broadcast(mapOf("kind" to "phonePlayer"))
                    if (hasLx) broadcast(mapOf("kind" to "lxPlayer"))
                    if (music == null) broadcast(mapOf("kind" to "notice","reason" to "catalog"))
                    sources = MusicProviderHost(context, documents, io, active, broadcast).also { host ->
                        host.askSite = { sourceId, site, reply ->
                            if (docs !== documents || session != owner || ended) reply(false)
                            else channel.invokeMethod("musicSite",mapOf("session" to owner,
                                "source" to sourceId,"host" to site),object : MethodChannel.Result {
                                override fun success(value: Any?) =
                                    reply(value == true && docs === documents && session == owner && !ended)
                                override fun error(code: String, message: String?, details: Any?) = reply(false)
                                override fun notImplemented() = reply(false)
                            })
                        }
                        host.restore()
                    }
                    result.success(true)
                } catch (_: Exception) {
                    release()
                    result.error("open", "无法打开本机播放列表", null)
                }
            }
        }
    }

    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        try {
            val owner = call.argument<Number>("session")?.toLong() ?: -1L
            if (call.method == "open") {
                start(owner, call.argument<String>("scope").orEmpty(), call.argument<Boolean>("playback") != false, result)
                return
            }
            if (owner != session || ended) {
                result.success(false)
                return
            }
            if (call.method == "close") {
                release()
                result.success(true)
                return
            }
            val active = checkNotNull(player)
            val providers = checkNotNull(sources)
            when (call.method) {
                "choose","pause","previous","next" -> providers.interruptPlayback(keepQueue=true)
                "chooseOpen","source","clear","pick","pickPairs","pickFolder" -> providers.interruptPlayback()
            }
            when (call.method) {
                "activate" -> active.activate()
                "visible" -> active.visibility(call.argument<Boolean>("value") == true)
                "background" -> { site?.close(); providers.pause(); active.background() }
                "source" -> active.selectSource(call.argument<Boolean>("external") == true)
                "online" -> {
                    val enabled = call.argument<Boolean>("value") == true
                    if (!enabled) providers.stopLyrics()
                    active.setOnline(enabled,publicOnly=call.argument<Boolean>("publicTrack")==true)
                }
                "songSearch" -> active.setSongSearch(call.argument<Boolean>("value") == true)
                "favorite" -> active.favorite(call.argument<String>("key").orEmpty(), call.argument<Boolean>("liked") == true)
                "mode" -> active.mode(call.argument<String>("mode").orEmpty())
                "choose" -> active.select(checkNotNull(call.argument<Number>("index")).toInt())
                "chooseOpen" -> active.selectOpen(
                    checkNotNull(call.argument<String>("key")),
                    call.argument<List<String>>("queue").orEmpty(),
                    call.argument<Boolean>("network") == true)
                "clear" -> {
                    folderScan?.cancel()
                    active.clearLocal()
                }
                "pickLxPlaylist" -> {
                    val staged=providers.pendingLx(call.argument<String>("id").orEmpty())
                    if (staged==null) result.success(null)
                    else pick(null,result,true,false,false,staged)
                    return
                }
                "pick", "pickLyrics", "pickProvider", "pickPairs", "pickFolder" -> {
                    val key = if (call.method == "pickLyrics") active.trackId else null
                    val folder = call.method == "pickFolder"
                    val query = if (folder) call.argument<String>("query") else null
                    require(query == null || (query.isNotBlank() && query.length <= 120 && query.none(Char::isISOControl)))
                    pick(key, result, source=call.method == "pickProvider", pairs=call.method == "pickPairs",
                        folder=folder, query=query)
                    return
                }
                "forgetCandidate" -> providers.cancelPending()
                "pickDuru" -> { providers.pickDuru(result); return }
                "pickLxOnline" -> { providers.pickPreset(result, lx = true); return }
                "pickAudius" -> { result.success(providers.stage(MusicProvider.audius())); return }
                "providerRemove" -> { providers.remove(call.argument<String>("id").orEmpty(),result); return }
                "providerPrefer" -> { providers.prefer(call.argument<String>("id").orEmpty(),result); return }
                "connectLibrary" -> {
                    providers.connectLibrary(call.argument<String>("address").orEmpty(),
                        call.argument<String>("token").orEmpty(),result)
                    return
                }
                "providerChange" -> {
                    providers.change(checkNotNull(call.argument<String>("id")),
                        call.argument<Boolean>("ordinary") == true, result, call.argument<Boolean>("post"))
                    return
                }
                "providerSearch" -> {
                    providers.matches(call.argument<String>("id").orEmpty(), call.argument<String>("query").orEmpty(),
                        call.argument<Boolean>("ordinary") == true, result,call.argument<Boolean>("details") == true)
                    return
                }
                "providerPlay" -> {
                    providers.play(call.argument<String>("ref").orEmpty(),result,
                        call.argument<List<String>>("alternatives").orEmpty(),
                        call.argument<List<List<String>>>("routes").orEmpty())
                    return
                }
                "providerLyrics" -> {
                    providers.matchLyrics(call.argument<String>("id").orEmpty(), call.argument<String>("key").orEmpty(),
                        call.argument<String>("title").orEmpty(), call.argument<String>("artist").orEmpty(),
                        call.argument<Number>("seconds")?.toInt() ?: 0, result)
                    return
                }
                "bind" -> active.bind(call.argument<String>("key").orEmpty(), call.argument<String>("lrc"))
                "openMusicSite" -> {
                    val activity=checkNotNull(binding?.activity)
                    if (site==null) {
                        lateinit var page: OpenMusicSite
                        page=OpenMusicSite(activity) { if(site===page) site=null }
                        site=page
                        try {
                            page.show()
                            providers.interruptPlayback(keepQueue=true)
                            active.pauseForSite()
                        } catch (_:Exception) {
                            page.close()
                            result.error("site","站内播放器不可用",null)
                            return
                        }
                    }
                }
                "playOnPhone", "playOnLx" -> {
                    val activity = binding?.activity
                    val query=call.argument<String>("query").orEmpty()
                    val intent = if (call.method=="playOnLx") lxIntent(query) else pointPlay(query)
                    // This acknowledges dispatch only. The other app decides
                    // availability and access. Never emit a JIMI playback state.
                    val sent = activity != null && !activity.isFinishing && intent!=null && runCatching {
                        if (intent.resolveActivity(activity.packageManager)==null) false
                        else { activity.startActivity(intent); true }
                    }.getOrDefault(false)
                    result.success(sent)
                    return
                }
                "releasePage" -> {
                    val uri = Uri.parse("https://github.com/maotoumao/MusicFree/releases/latest")
                    checkNotNull(binding?.activity).startActivity(Intent(Intent.ACTION_VIEW, uri))
                }
                "launch" -> {
                    val activity = checkNotNull(binding?.activity)
                    val intent = activity.packageManager.getLaunchIntentForPackage(MusicFreeSession.PACKAGE)
                    if (intent == null) {
                        result.success(false)
                        return
                    }
                    activity.startActivity(intent)
                }
                "play", "pause", "next", "previous", "seek" ->
                    active.transport(call.method, call.argument<Number>("position")?.toLong() ?: 0L)
                else -> { result.notImplemented(); return }
            }
            result.success(true)
        } catch (_: Exception) {
            result.error("music", "当前无法完成音乐操作", null)
        }
    }

    private fun pick(key: String?, result: MethodChannel.Result, source: Boolean, pairs: Boolean,
                     folder: Boolean, lx: MusicProvider? = null, query: String? = null) {
        val activity = checkNotNull(binding?.activity)
        check(!activity.isFinishing && pending == null && folderScan==null)
        require(key == null || MusicDocuments.validKey(key))
        val intent = if (folder) Intent(Intent.ACTION_OPEN_DOCUMENT_TREE).apply {
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION)
        } else Intent(Intent.ACTION_OPEN_DOCUMENT).apply {
            addCategory(Intent.CATEGORY_OPENABLE)
            // LRC MIME types vary between providers, often application/octet-stream.
            type = if (key != null || source || pairs) "*/*" else "audio/*"
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            if (key == null) {
                addFlags(Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION)
                if (!source || lx==null) putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true)
            }
        }
        nextCode = if (nextCode >= 0x56ff) 0x5680 else nextCode + 1
        activity.startActivityForResult(intent, nextCode)
        // Keep the optional query in this account's pending operation only.
        // It does not go into the Android intent or the folder's provider.
        pending = Selection(nextCode, session, key, result, source,pairs,folder,lx,query=query)
    }

    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?): Boolean {
        val request = pending ?: return false
        if (request.code != requestCode) return false
        pending = null
        val selected = if (request.folder) listOfNotNull(data?.data?.takeIf(MusicDocuments::validUri))
            else selection(data,request.pairs)
        val store = docs
        if (request.owner != session || resultCode != Activity.RESULT_OK || selected.isEmpty() || store == null) {
            request.result.success(null)
            return true
        }
        val scan = if (request.folder) CancellationSignal().also { folderScan=it } else null
        io.execute {
            if (request.lx!=null) {
                val list=runCatching { store.lxIndex.select(selected.first()) }.getOrNull()
                main.post {
                    val host=sources
                    when {
                        docs!==store || host?.pendingLx(request.lx.digest)!==request.lx -> request.result.success(null)
                        list==null || list.document==request.lx.uri -> request.result.error("lxList","请选择洛雪导出的歌单",null)
                        else -> request.result.success(host?.pairLx(request.lx,list))
                    }
                }
                return@execute
            }
            if (request.source) {
                val parsed = runCatching { store.selectedProvider(selected) }
                main.post {
                    val provider = parsed.getOrNull()
                    if (docs !== store) request.result.success(null)
                    else if (parsed.exceptionOrNull() is MusicDocuments.UnsupportedList)
                        request.result.error("lxSource","歌单没有内置适配器可识别的曲目",null)
                    else if (parsed.exceptionOrNull() is MusicDocuments.BadList)
                        request.result.error("lxList","无法读取洛雪歌单",null)
                    else if (parsed.exceptionOrNull() is MusicFreeSheets.MissingAudio)
                        request.result.error("noAudio","歌单中没有可用的直连音频",null)
                    else if (provider==null && selected.size>1)
                        request.result.error("lxPair","请选择一个洛雪源和一个对应歌单",null)
                    else if (provider == null) request.result.error("format", "请检查歌单或插件格式", null)
                    else request.result.success(sources?.stage(provider))
                }
                return@execute
            }
            val key = request.key
            val content = runCatching {
                when {
                    key != null -> null to store.readLyrics(selected.first())
                    scan != null -> MusicFolder.scan(context.contentResolver,selected.first(),scan,query=request.query) to null
                    request.pairs -> store.selectedPairs(selected) to null
                    else -> MusicSelection(store.selectedAudio(selected)) to null
                }
            }.getOrNull()
            main.post {
                if (scan!=null && folderScan===scan) folderScan=null
                val active = player
                when {
                    scan?.isCanceled==true -> request.result.success(null)
                    store !== docs || active == null || (key != null && key != active.trackId) -> request.result.success(null)
                    scan != null && content?.first?.noFilenameMatch == true ->
                        request.result.error("folderNoMatch", "没有匹配的音频文件名", null)
                    scan!=null && (content==null || content.first?.tracks.isNullOrEmpty()) ->
                        request.result.error("folder", "文件夹内没有可读取的歌曲", null)
                    content == null -> request.result.error("read", "所选文件不可用或过大", null)
                    key != null -> request.result.success(content.second)
                    request.query != null && content.first?.tracks?.firstOrNull()?.let(active::shelfFullFor) == true ->
                        request.result.error("shelfFull", "本机播放列表已满", null)
                    else -> {
                        val added = runCatching {
                            val batch = checkNotNull(content.first)
                            active.add(batch.tracks,batch.lyrics,batch.truncated)
                        }.getOrDefault(false)
                        request.result.success(added)
                    }
                }
            }
        }
        return true
    }

    internal companion object {
        const val LX_PACKAGE = "cn.toside.music.mobile"
        // Mobile LX's documented searchPlay action selects its first hit.
        // A data object preserves literal punctuation and hyphens in titles.
        fun lxIntent(value:String):Intent? {
            val query=value.trim()
            if (query.length !in 1..120 || query.any(Char::isISOControl)) return null
            val payload=JSONObject().put("name",query).put("playLater",false)
            val address=Uri.Builder().scheme("lxmusic").authority("music").appendPath("searchPlay")
                .appendQueryParameter("data",payload.toString()).build()
            return Intent(Intent.ACTION_VIEW,address).setPackage(LX_PACKAGE)
        }

        fun pointPlay(value: String): Intent? {
            val term=value.trim()
            if (term.length !in 1..120 || term.any(Char::isISOControl)) return null
            return Intent(MediaStore.INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH)
                .putExtra(MediaStore.EXTRA_MEDIA_FOCUS, "vnd.android.cursor.item/*")
                .putExtra(SearchManager.QUERY,term)
        }

        fun selection(data: Intent?, pairs: Boolean = false): List<Uri> = buildList {
            val maxItems = if (pairs) MusicDocuments.LIMIT * 2 else MusicDocuments.LIMIT
            data?.data?.let { if (MusicDocuments.validUri(it)) add(it) }
            data?.clipData?.let { clip ->
                for (i in 0 until clip.itemCount) {
                    if (size == maxItems) break
                    val uri = clip.getItemAt(i).uri ?: continue
                    if (MusicDocuments.validUri(uri) && uri !in this) add(uri)
                }
            }
        }
    }
}
