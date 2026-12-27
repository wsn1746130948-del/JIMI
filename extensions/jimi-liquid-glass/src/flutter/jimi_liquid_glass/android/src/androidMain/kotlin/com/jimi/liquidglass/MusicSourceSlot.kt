package com.jimi.liquidglass

import android.content.Context
import android.net.Uri
import android.os.Handler
import android.os.Looper
import io.flutter.plugin.common.MethodChannel
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.Executor

/** Each source owns its own search, cancellation counter and result handles.
 * A slow response from one server cannot clear another source's results. */
internal class MusicSourceSlot(var access: MusicAccess) {
    val provider get() = access.provider
    val id get() = provider.digest
    private val main = Handler(Looper.getMainLooper())
    private var search: MusicScriptJob? = null
    private var lookup: MusicSourceHttp? = null
    @Volatile private var ticket = 0
    private val items = linkedMapOf<String,MusicRecording>()
    private var found = emptyList<MusicRecording>()

    fun find(ref: String) = items[ref]

    fun queue(selected: MusicRecording): List<MusicRecording> {
        // A search may expose a single member of a large imported playlist.
        // Keep next/previous inside the visible matches.
        return if (found.any { it.ref == selected.ref }) found else listOf(selected)
    }

    fun stop() {
        ticket++
        search?.cancel()
        search = null
        lookup?.cancel()
        lookup = null
    }

    fun clear() {
        stop()
        items.clear()
        found = emptyList()
    }

    private fun accept(rows: List<JSONObject>, details: Boolean, releases:OpenMusic?=null): List<Map<String,Any>> {
        val received = mutableListOf<MusicRecording>()
        for (row in rows.take(MusicDocuments.LIMIT)) {
            if (provider.lxOnline && !provider.publicLxDelivery(
                    MusicSourceHttp.mediaUrl(row.optString("url"))?.host.orEmpty())) continue
            if (!MusicRecording.eligible(row) || MusicSourceHttp.mediaUrl(row.optString("url")) == null ||
                (provider.script != null && row.toString().length > 13000)) continue
            val song = MusicRecording(provider,row)
            if (received.any { it.ref == song.ref }) continue
            items.remove(song.ref)
            if (items.size >= 100) items.remove(items.keys.first())
            items[song.ref] = song
            received.add(song)
        }
        found = received
        return received.map { song ->
            val summary=if (details) song.summary() else song.basic()
            // Never trust an ID asserted by a plugin. Only the native pinned
            // catalogue can recognize a matching URI and edition.
            val key=if (releases==null) null else runCatching {
                releases.exactRelease(song.source.file(song.row))?.key
            }.getOrNull()
            if (key==null) summary else summary+("releaseKey" to key)
        }
    }

    fun matches(context: Context, worker: Executor, q: String, general: Boolean, result: MethodChannel.Result,
                details: Boolean, releases:OpenMusic?=null) {
        val source = provider
        if (source.lyricsOnly || q.length > 120 || (general && (!access.ordinary || q.isBlank()))) {
            result.success(emptyList<Any>())
            return
        }
        stop()
        val serial = ticket
        when {
            source.lxOnline -> {
                if (q.isBlank()) {
                    result.success(emptyList<Any>())
                    return
                }
                val http = MusicSourceHttp(setOf(LxPublicSearch.HOST))
                lookup = http
                worker.execute {
                    val batch = if (ticket != serial) null else runCatching {
                        LxPublicSearch.search(http, q)
                    }.getOrNull()
                    main.post {
                        if (serial != ticket || lookup !== http) {
                            result.success(emptyList<Any>())
                            return@post
                        }
                        lookup = null
                        when {
                            batch == null -> result.error("lxOnline", "音乐目录暂不可用", null)
                            batch.length() == 0 -> result.success(emptyList<Any>())
                            else -> searchLx(context, source, batch, serial, result, details, releases)
                        }
                    }
                }
            }
            source.lx -> {
                val list = source.lxSource
                if (q.isBlank() || list==null) {
                    result.success(emptyList<Any>())
                    return
                }
                // Never send unmatched entries, paths or the export itself to a script.
                worker.execute {
                    val batch = if (ticket!=serial) null else runCatching { list.matches(q) }.getOrNull()
                    main.post {
                        if (serial!=ticket) result.success(emptyList<Any>())
                        else if (batch==null) result.error("lxList","歌单不可用或有变更，请重新导入",null)
                        else if (batch.length()==0) result.success(emptyList<Any>())
                        else searchLx(context,source,batch,serial,result,details,releases)
                    }
                }
            }
            source.server != null || source.audius -> {
                val http = MusicSourceHttp(source.hosts, source.server)
                lookup = http
                worker.execute {
                    val matches = runCatching {
                        if (source.audius) MusicPublicCatalog.search(http,q)
                        else checkNotNull(source.server).search(http,q)
                    }.getOrNull()
                    main.post {
                        if (ticket != serial || lookup !== http) {
                            result.success(emptyList<Any>())
                            return@post
                        }
                        lookup = null
                        if (matches == null) result.error(if (source.audius) "audius" else "library",
                            "曲库暂不可用",null)
                        else result.success(accept(matches,details))
                    }
                }
            }
            source.script == null || source.bundled || source.playlistOnly ->
                result.success(accept(source.playlistMatches(q),details))
            q.isBlank() && !source.bundled -> result.success(emptyList<Any>())
            else -> {
                val query = JSONObject().put("op","search").put("query",q).put("playableOnly",true)
                val job = MusicScriptJob(context,source.script,query,source.hosts,source.postAllowed) { reply ->
                    if (ticket != serial || reply.optString("error") == "cancelled") {
                        result.success(emptyList<Any>())
                        return@MusicScriptJob
                    }
                    search = null
                    val rows = reply.optJSONArray("data")
                    when {
                        source.useFallback(reply) -> result.success(accept(source.playlistMatches(q),details))
                        rows == null -> result.error("provider","插件暂时无法搜索",null)
                        else -> result.success(accept((0 until minOf(40,rows.length())).mapNotNull(rows::optJSONObject),details))
                    }
                }
                search = job
                job.start()
            }
        }
    }

    private fun searchLx(context:Context,source:MusicProvider,items:JSONArray,serial:Int,
                         result:MethodChannel.Result,details:Boolean,releases:OpenMusic?) {
        val input=JSONObject().put("op","search").put("lx",true)
            .put("allowPost",source.postAllowed).put("items",items)
        val job = MusicScriptJob(context,checkNotNull(source.script),input,source.hosts,source.postAllowed) { reply ->
            if (serial!=ticket || reply.optString("error")=="cancelled") {
                result.success(emptyList<Any>())
                return@MusicScriptJob
            }
            search=null
            val data=reply.optJSONArray("data")
            if (data==null && source.lxOnline && reply.optString("error")=="plugin") {
                // No full recording was offered. Leave other catalogues visible.
                result.success(emptyList<Any>())
            }
            else if (data==null) result.error("lxSource","洛雪来源未能返回可用录音",null)
            else result.success(accept(LxMusicSource.resolved(items,data),details,releases))
        }
        search=job
        job.start()
    }

    companion object {
        fun restore(context: Context, store: MusicDocuments, settings: JSONObject): MusicSourceSlot {
            val source = when {
                settings.has("library") -> MusicProvider.library(store.restoreLibrary(settings))
                settings.optString("preset") == "duru" -> MusicProvider.duru(context)
                settings.optString("preset") == "audius" -> MusicProvider.audius()
                settings.optString("preset") == "lx_online" -> MusicProvider.onlineLx(context)
                settings.optString("preset") == "lx_builtin" -> store.restoreBuiltin(settings)
                else -> {
                    val uri = Uri.parse(settings.getString("uri"))
                    require(MusicDocuments.validUri(uri))
                    store.selectedSource(uri)
                }
            }
            if (source.server == null) check(settings.getString("digest") == source.digest)
            if (source.lx && !source.lxBuiltin) source.pair(LxMusicSource.restore(settings,store.lxIndex))
            source.approvePost(settings.optBoolean("post"))
            val ordinary = !source.lyricsOnly && settings.optBoolean("ordinary")
            return MusicSourceSlot(MusicAccess(source,ordinary))
        }

        /** Importing a new source prepends it. Refreshing the same document,
         * the single private server or the lyrics-only slot replaces just it. */
        fun withSource(list: List<MusicAccess>, next: MusicAccess): List<MusicAccess> {
            val value = next.provider
            return listOf(next) + list.filterNot { old ->
                val source = old.provider
                source.digest == value.digest || (source.uri != null && source.uri == value.uri) ||
                    (source.lxBuiltin && value.lxBuiltin && source.lxSource?.document == value.lxSource?.document) ||
                    (source.server != null && value.server != null) || (source.lyricsOnly && value.lyricsOnly)
            }
        }
    }
}
