package com.jimi.liquidglass

import android.content.Context
import android.os.Handler
import android.os.Looper
import io.flutter.plugin.common.MethodChannel
import org.json.JSONObject

/** Internal handoff. Android owns URLs, grants, decoder errors and retry order. */
internal interface MusicOutput {
    val trackId: String
    val lyricsAllowed: Boolean
    val sourceLyricsAllowed get() = lyricsAllowed
    var onStreamFailure: ((String,Long,String?) -> Unit)?
    var onStreamPlaying: ((String)->Unit)?
    fun stopUnstartedStream(ref: String)
    fun imported(queue: List<MusicFile>, ref: String, positionMs: Long, append: Boolean)
    fun replaceStream(ref: String, file: MusicFile, positionMs: Long): Boolean = false
}

/**
 * One retry chain per explicit selection. Only results from sources that
 * already participated in the search can be alternatives. A failed source
 * never triggers a new search, a paywall retry, or a random track.
 */
internal class MusicSourcePlayback(
    private val context: Context, private val player: MusicOutput,
    private val send: (Map<String,Any?>) -> Unit,
    private val slots: Map<String,MusicSourceSlot>,
    private val ask: (String,String,(Boolean)->Unit)->Unit,
) {
    private var plan: MusicPlayPlan? = null
    private var pending: MethodChannel.Result? = null
    private var resolver: MusicScriptJob? = null
    private var lyric: MusicScriptJob? = null
    private var requesting = false
    private val queued = linkedMapOf<String,List<MusicRecording>>()

    private val main=Handler(Looper.getMainLooper())
    private var waitingFor: String? = null
    private val startupTimeout=Runnable {
        val ref=waitingFor ?: return@Runnable
        val selected=plan ?: return@Runnable
        if (selected.current.ref!=ref || player.trackId!=ref) {
            cancel(keepQueue=true)
            return@Runnable
        }
        player.stopUnstartedStream(ref)
        failed(ref,selected.position,null)
    }

    init {
        player.onStreamFailure = ::failed
        player.onStreamPlaying = ::playing
    }

    private fun clearWaiting() {
        main.removeCallbacks(startupTimeout)
        waitingFor=null
    }

    // Building an ExoPlayer queue does not imply any sound can be decoded.
    // Complete the request only when Media3 starts the corresponding item.
    private fun playing(ref:String) {
        val selected=plan ?: return
        if (waitingFor!=ref || player.trackId!=ref || selected.current.ref!=ref) return
        clearWaiting()
        reply(true)
        if (selected.switched) send(mapOf("kind" to "notice","reason" to "switchedSource",
            "source" to selected.current.source.name,"key" to ref))
    }

    private fun find(ref: String) = slots.values.firstNotNullOfOrNull { it.find(ref) }

    private fun reply(ok: Boolean) {
        val result = pending
        pending = null
        result?.success(ok)
    }

    fun stopLyrics() {
        lyric?.cancel()
        lyric = null
    }

    fun background() {
        // A URI already handed to Media3 may still be buffering when HOME
        // is pressed. Preserve its start confirmation, timeout and alternates.
        // An unapproved site or an unresolved plugin cannot start a new song
        // after leaving the app.
        if (requesting || resolver != null || plan?.current?.ref != player.trackId) {
            cancel(keepQueue = true)
        } else stopLyrics()
    }

    fun cancel(keepQueue: Boolean = false) {
        clearWaiting()
        plan = null
        if (!keepQueue) queued.clear()
        requesting = false
        resolver?.cancel()
        resolver = null
        stopLyrics()
        reply(false)
    }

    fun start(ref: String, alternatives: List<String>, result: MethodChannel.Result,
              routes: List<List<String>> = emptyList()) {
        cancel()
        val first = find(ref)
        if (first == null) {
            result.success(false)
            return
        }
        for (route in routes.take(MusicDocuments.LIMIT)) {
            val head = route.firstOrNull()?.let(::find) ?: continue
            if (head.source !== first.source) continue
            queued[head.ref] = listOf(head) + route.drop(1).take(MusicDocuments.MAX_SOURCES)
                .mapNotNull(::find).filter(head::equivalent)
        }
        if (ref !in queued) queued.clear()
        val next = MusicPlayPlan(first,alternatives.take(MusicDocuments.MAX_SOURCES).mapNotNull(::find))
        pending = result
        plan = next
        resolve(next)
    }

    private fun attemptNext(selected: MusicPlayPlan) {
        if (plan !== selected) return
        clearWaiting()
        stopLyrics()
        if (selected.next()) {
            resolve(selected)
        } else {
            plan = null
            if (pending == null) send(mapOf("kind" to "notice","reason" to "musicUnavailable",
                "key" to player.trackId))
            reply(false)
        }
    }

    /** Covers a real Media3 failure after the plugin already returned a
     * valid URL. End of track and pause are deliberately not failures. */
    private fun failed(ref: String, position: Long, site: String?) {
        if (player.trackId != ref || (waitingFor!=null && waitingFor!=ref) ||
            resolver != null || requesting) return
        clearWaiting()
        val selected = plan?.takeIf { it.current.ref == ref } ?: run {
            // The next approved song can fail even when the user has closed
            // the search sheet. Never launch a fresh query in the background.
            val row = queued[ref]
            val item = row?.firstOrNull() ?: find(ref)
            if (item==null || (site == null && (row == null || row.size < 2))) {
                send(mapOf("kind" to "notice","reason" to "musicUnavailable","key" to ref))
                reply(false)
                return
            }
            MusicPlayPlan(item,row?.drop(1).orEmpty()).also { plan = it }
        }
        selected.position = position.coerceAtLeast(0)
        selected.replacing = ref
        if (site != null) approve(selected,site) { resolve(selected) }
        else attemptNext(selected)
    }

    private fun approve(selected: MusicPlayPlan, site: String, retry: () -> Unit) {
        val song = selected.current
        val provider = song.source
        val id = provider.digest
        if (provider.server != null || provider.bundled || !MusicSourceHttp.publicName(site) ||
            selected.asked.size >= 3 || !selected.asked.add(id to site)) {
            attemptNext(selected)
            return
        }
        requesting = true
        ask(id,site) { granted ->
            if (plan !== selected || selected.current !== song || !requesting) return@ask
            requesting = false
            if (slots[id]?.provider !== provider || !granted ||
                runCatching { provider.allowAudio(site) }.isFailure) {
                attemptNext(selected)
            } else retry()
        }
    }

    private fun resolve(selected: MusicPlayPlan) {
        val song = selected.current
        val provider = song.source
        if (slots[provider.digest]?.provider !== provider) {
            attemptNext(selected)
            return
        }
        val script = provider.script
        if (script == null || provider.bundled || provider.playlistOnly) {
            ready(selected,song.row.optString("url"))
            return
        }
        song.freshAddress()?.let { ready(selected,it); return }
        val input = scriptInput(song,"resolve")
        val job = MusicScriptJob(context,script,input,provider.hosts,provider.postAllowed) { answer ->
            if (plan !== selected || selected.current !== song) return@MusicScriptJob
            resolver = null
            if (provider.useFallback(answer)) ready(selected,song.row.optString("url"))
            else ready(selected,answer.optString("url"))
        }
        resolver = job
        job.start()
    }

    private fun scriptInput(song: MusicRecording, op: String): JSONObject {
        val input=JSONObject().put("op",op)
        if (!song.source.lx) return input.put("item",song.row)
        return input.put("lx",true).put("allowPost",song.source.postAllowed)
            .put("item",song.row.optJSONObject("lxItem"))
    }

    private fun ready(selected: MusicPlayPlan, url: String) {
        if (plan !== selected) return
        if (selected.replacing != null && player.trackId != selected.replacing) {
            cancel(keepQueue=true)
            return
        }
        val song = selected.current
        val provider = song.source
        val slot = slots[provider.digest]?.takeIf { it.provider === provider } ?: return attemptNext(selected)
        val target = MusicSourceHttp.mediaUrl(url) ?: return attemptNext(selected)
        if (provider.lxOnline && !provider.publicLxDelivery(target.host)) return attemptNext(selected)
        if (!provider.audius && !provider.lxOnline && target.host !in provider.mediaHosts) {
            approve(selected,target.host) { ready(selected,url) }
            return
        }
        val ok = runCatching {
            waitingFor=song.ref
            main.postDelayed(startupTimeout,18000L)
            val single = provider.script != null && !provider.bundled
            val offset = if (song.seconds > 0) selected.position.coerceAtMost(song.seconds*1000L-1) else 0L
            if (!single) require(url == song.row.getString("url"))
            val file = provider.file(song.row,url)
            val previous = selected.replacing
            if (previous == null || !player.replaceStream(previous,file,offset)) {
                val queue = when {
                    provider.lx && song.ref in queued -> queued.values.mapNotNull { options ->
                        val candidate=options.first()
                        if (candidate.ref==song.ref) file else {
                            // Never queue an unapproved host, an expired address,
                            // or an unrelated item from the previous search.
                            val other=candidate.freshAddress() ?: return@mapNotNull null
                            if (provider.lxOnline && !provider.publicLxDelivery(
                                    MusicSourceHttp.mediaUrl(other)?.host.orEmpty())) null
                            else if (!provider.lxOnline && MusicSourceHttp.approved(other,provider.mediaHosts)==null) null
                            else provider.file(candidate.row,other)
                        }
                    }
                    single -> listOf(file)
                    song.ref in queued -> queued.values.map { provider.file(it.first().row) }
                    else -> slot.queue(song).map { provider.file(it.row) }
                }
                player.imported(queue,song.ref,offset,single && !provider.lx)
            }
        }.isSuccess
        if (!ok) return attemptNext(selected)
        if (provider.script == null || provider.bundled || !player.sourceLyricsAllowed || player.trackId != song.ref) return
        if (provider.lx && song.row.optJSONObject("lxItem")?.optString("source")!="local") return
        val input = scriptInput(song,"lyrics")
        val job = MusicScriptJob(context,provider.script,input,provider.hosts,provider.postAllowed) { response ->
            val text = response.optString("lrc")
            if (plan === selected && selected.current === song && player.sourceLyricsAllowed &&
                text.isNotBlank() && player.trackId == song.ref) {
                send(mapOf("kind" to "embedded","key" to song.ref,"lrc" to text))
            }
        }
        lyric = job
        job.start()
    }
}
