package com.jimi.liquidglass

import android.content.ContextWrapper
import android.content.Intent
import android.content.ServiceConnection
import android.net.Uri
import android.os.Looper
import io.flutter.plugin.common.MethodChannel
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.LooperMode
import java.io.ByteArrayInputStream
import java.util.concurrent.Executor

/** All inputs are synthetic. The output recorder never contacts a server. */
@Config(sdk = [33])
@RunWith(RobolectricTestRunner::class)
@LooperMode(LooperMode.Mode.PAUSED)
class MusicMultipleTest {
    private val context = object : ContextWrapper(RuntimeEnvironment.getApplication()) {
        override fun bindService(service: Intent, connection: ServiceConnection, flags: Int) = false
    }
    private val io = Executor { it.run() }
    private val store get() = MusicDocuments(context,MusicDocuments.key("music-multi"))
    private val messages = mutableListOf<Map<String,Any?>>()
    private val player = Output()
    private val slots = linkedMapOf<String,MusicSourceSlot>()
    private val reply = Reply()
    private val asks = mutableListOf<String>()
    private var respond: ((Boolean)->Unit)? = null
    private val playback = MusicSourcePlayback(context,player,messages::add,slots) { _,site,done ->
        asks.add(site)
        respond = done
    }

    private class Reply : MethodChannel.Result {
        val events = mutableListOf<Any?>()
        override fun success(value: Any?) { events.add(value) }
        override fun error(code: String, message: String?, details: Any?) = fail(code)
        override fun notImplemented() = fail()
    }

    private class Output : MusicOutput {
        override var trackId = ""
        override val lyricsAllowed = false
        override var onStreamFailure: ((String,Long,String?) -> Unit)? = null
        override var onStreamPlaying: ((String)->Unit)? = null
        var immediate=true
        val stopped=mutableListOf<String>()
        override fun stopUnstartedStream(ref:String) { stopped.add(ref) }
        val selected = mutableListOf<Pair<String,Long>>()
        var order = emptyList<MusicFile>()
        var reject = ""
        override fun imported(queue: List<MusicFile>, ref: String, positionMs: Long, append: Boolean) {
            check(queue.any { it.id==ref })
            if (ref==reject) error("synthetic decoder failure")
            order=queue
            trackId=ref
            selected.add(ref to positionMs)
            if (immediate) onStreamPlaying?.invoke(ref)
        }
        override fun replaceStream(ref: String, file: MusicFile, positionMs: Long): Boolean {
            if (trackId != ref || order.none { it.id==ref }) return false
            order = order.map { if (it.id == ref) file else it }
            trackId = file.id
            selected.add(file.id to positionMs)
            if (immediate) onStreamPlaying?.invoke(file.id)
            return true
        }
    }

    private fun fixture(name:String, seconds:Int=210, title:String="清晨", singer:String="测试员",
                        album:String="录音室",isrc:String=""): MusicProvider {
        val json = JSONObject().put("title",title).put("artist",singer).put("album",album)
            .put("duration",seconds).put("isrc",isrc)
            .put("url","https://$name.example.invalid/sample.mp3?token=demo")
        return MusicProvider.parse(Uri.parse("content://example/$name"),json.toString())
    }

    private fun add(p: MusicProvider): String {
        val slot = MusicSourceSlot(MusicAccess(p))
        slots[p.digest] = slot
        val r = Reply()
        slot.matches(context,io,"清晨",false,r,true)
        val row = (r.events.single() as List<*>).single() as Map<*,*>
        assertFalse(row.toString().contains("token"))
        assertFalse(row.toString().contains("https"))
        return row["ref"] as String
    }

    @Test fun backgroundPreservesAlreadyHandedOffStreamAndItsStartupConfirmation() {
        val lead = add(fixture("lead"))
        val backup = add(fixture("backup"))
        player.immediate = false
        playback.start(lead, listOf(backup), reply)
        slots.values.forEach { it.clear() }
        playback.background()
        assertTrue(reply.events.isEmpty())
        player.onStreamFailure?.invoke(lead, 42L, null)
        assertEquals(backup to 42L, player.selected.last())
        player.onStreamPlaying?.invoke(backup)
        assertEquals(listOf(true), reply.events)
        playback.cancel()
    }

    @Test fun compactPlaylistQueriesKeepTheOriginalRefAndOnlyVisibleAudio() {
        val p = MusicProvider.parse(Uri.parse("content://playlist/names"), """
            [{"title":"夜 航","artist":"录音员","album":"第１集","duration":210,"url":"https://one.example.invalid/a"},
             {"title":"夜 航","artist":"小样","album":"第２集","duration":213,"url":"https://one.example.invalid/b"},
             {"title":"夜 航","artist":"录音员","isPreview":true,"url":"https://one.example.invalid/c"}]
        """.trimIndent())
        val slot = MusicSourceSlot(MusicAccess(p))
        slots[p.digest] = slot
        val ref = p.reference(p.tracks.first())
        for (q in listOf("录音员夜航", "夜航录音员", "《夜航》·录音员", "第1集 夜航")) {
            val result = Reply()
            slot.matches(context, io, q, false, result, true)
            val rows = result.events.single() as List<*>
            assertEquals(q, 1, rows.size)
            assertEquals(q, ref, (rows.single() as Map<*, *>)["ref"])
        }
        assertEquals(2, p.playlistMatches("").size)
        assertTrue(p.playlistMatches("录音员 第2集").isEmpty())
        assertTrue(p.playlistMatches("《》").isEmpty())
        assertTrue(p.playlistMatches("one.example.invalid").isEmpty())
        playback.start(ref, emptyList(), reply)
        assertEquals(listOf(true), reply.events)
        assertEquals(listOf("夜 航"), player.order.map { it.title })
        assertEquals("https://one.example.invalid/a", player.order.single().uri.toString())
    }

    @Test fun nextFromSingleSearchResultNeverAddsUnrelatedPlaylistItems() {
        val p=MusicProvider.parse(Uri.parse("content://example.invalid/focused.m3u"),
            "#EXTM3U\n#EXTINF:183,测试员 - 清晨\nhttps://song.example.invalid/a.mp3\n"+
            "#EXTINF:178,测试员 - 午后\nhttps://song.example.invalid/b.mp3\n")
        val ref=add(p)
        playback.start(ref,emptyList(),reply)
        assertEquals(listOf(true),reply.events)
        assertEquals(listOf("清晨"),player.order.map { it.title })
        playback.cancel(keepQueue=true)
        player.onStreamFailure!!(ref,0L,null)
        assertEquals("musicUnavailable",messages.last()["reason"])
    }

    @Test fun equalRecordsUseAtMostOneAttemptPerProvider() {
        fun ticket(p:MusicProvider) = MusicRecording(p,p.tracks.single())
        val main=ticket(fixture("primary",isrc="CN-ABC-24-12345"))
        val good=ticket(fixture("second",212,isrc="CNABC2412345"))
        val bad = listOf(fixture("short",30),fixture("long",213),fixture("nolength",0),
            fixture("remix",title="清晨 (Remix)"),fixture("live",album="2023 LIVE"),
            fixture("singer",singer="翻唱者"),fixture("different",isrc="CNABC2412346"),
            fixture("unknown",singer="未知歌手"))
        assertTrue(main.equivalent(good))
        assertFalse(ticket(fixture("live-a",album="LIVE 2024")).equivalent(
            ticket(fixture("live-b",album="LIVE 2025"))))
        assertFalse(main.equivalent(main))
        for (source in bad) assertFalse(main.equivalent(ticket(source)))
        val plan=MusicPlayPlan(main,bad.map(::ticket)+good+good+main)
        assertTrue(plan.next())
        assertSame(good,plan.current)
        assertFalse(plan.next())
    }

    @Test fun existingBookmarkKeysMatchTheOldFormat() {
        for(value in listOf("","本地歌单/測試","content://local/123", "new song 2/3", "🎧".repeat(99))) {
            val previous = java.security.MessageDigest.getInstance("SHA-256")
                .digest(value.toByteArray()).joinToString("") { "%02x".format(it) }
            assertEquals(previous,MusicDocuments.key(value))
        }
    }

    @Test fun importedBackupsAndSheetsCannotTurnPreviewRowsIntoFullTracks() {
        val uri = Uri.parse("content://test/backup.json")
        val rows = """[{"title":"sample","url":"https://example.invalid/sample","freeTrialInfo":{"end":30}},
            {"title":"preview","url":"https://example.invalid/short","isPreview":true},
            {"title":"locked","url":"https://example.invalid/locked","is_streamable":false},
            {"title":"demo","url":"https://example.invalid/full","isPreview":false,"duration":211}]"""
        for (payload in listOf(rows,"""{"sections":{"musicSheets":[{"musicList":$rows}]}}""")) {
            val media=MusicProvider.parse(uri,payload).tracks.single()
            assertEquals("demo",media.getString("title"))
            assertEquals(211,media.getInt("duration"))
        }
        val sheet=MusicProvider.parse(uri,"#EXTM3U\n#EXTINF:209.8,Test - 纸飞机\nhttps://example.invalid/song")
        assertEquals(209,sheet.tracks.single().optInt("duration"))
    }

    @Test fun preparingDoesNotConfirmPlaybackAndOnlyTheFinalActiveTrackCanReply() {
        player.immediate=false
        val a=add(fixture("first"))
        val b=add(fixture("fallback"))
        playback.start(a,listOf(b),reply)
        assertTrue(reply.events.isEmpty())
        player.onStreamFailure!!(a,0L,null)
        assertEquals(b,player.trackId)
        player.onStreamPlaying!!(a)
        assertTrue(reply.events.isEmpty())
        assertTrue(messages.isEmpty())
        player.onStreamPlaying!!(b)
        player.onStreamPlaying!!(b)
        assertEquals(listOf(true),reply.events)
        assertEquals("switchedSource",messages.single()["reason"])
        assertEquals(b,messages.single()["key"])
    }

    @Test fun noPlayingEventTimesOutAndAnOldRequestCannotOutliveItsReplacement() {
        player.immediate=false
        val a=add(fixture("first"))
        val b=add(fixture("second"))
        playback.start(a,emptyList(),reply)
        playback.start(b,emptyList(),reply)
        player.onStreamPlaying!!(a)
        assertEquals(listOf(false),reply.events)
        org.robolectric.Shadows.shadowOf(android.os.Looper.getMainLooper())
            .idleFor(19,java.util.concurrent.TimeUnit.SECONDS)
        assertEquals(listOf(b),player.stopped)
        assertEquals(listOf(false,false),reply.events)
        player.onStreamPlaying!!(b)
        assertEquals(2,reply.events.size)
    }

    @Test fun playerFailureUsesTheSameVersionAndTimeThenStopsWithoutLooping() {
        val a=add(fixture("one"))
        val live=add(fixture("live",title="清晨 (Live)"))
        val b=add(fixture("two",211))
        playback.start(a,listOf(live,b,a,b,"unknown"),reply)
        assertEquals(listOf(true),reply.events)
        player.onStreamFailure!!(a,23456,null)
        assertEquals(listOf(a to 0L,b to 23456L),player.selected)
        assertEquals("switchedSource",messages.last()["reason"])
        player.onStreamFailure!!(a,23456,null)
        player.onStreamFailure!!(b,24567,null)
        assertEquals(2,player.selected.size)
        assertEquals("musicUnavailable",messages.last()["reason"])
        assertEquals(1,reply.events.size)
    }

    @Test fun nextTrackAlsoRecoversWithoutInsertingHiddenRowsOrReorderingTheQueue() {
        val text = """[{"title":"清晨","artist":"测试员","duration":210,"url":"https://one.example.invalid/1"},
            {"title":"未展示","artist":"歌手","duration":212,"url":"https://one.example.invalid/2"},
            {"title":"晚风","artist":"测试员","duration":201,"url":"https://one.example.invalid/3"}]"""
        val source = MusicProvider.parse(Uri.parse("content://playlist/one"),text)
        val slot = MusicSourceSlot(MusicAccess(source))
        slots[source.digest] = slot
        val r=Reply()
        slot.matches(context,io,"",false,r,true)
        val refs=(r.events.single() as List<*>).map { (it as Map<*,*>)["ref"] as String }
        val secondary=fixture("alternate",201,title="晚风")
        val second=MusicSourceSlot(MusicAccess(secondary))
        slots[secondary.digest]=second
        second.matches(context,io,"",false,r,true)
        val alt=((r.events.last() as List<*>).single() as Map<*,*>)["ref"] as String
        playback.start(refs[0],emptyList(),reply,listOf(listOf(refs[0]),listOf(refs[2],alt)))
        assertEquals(listOf(refs[0],refs[2]),player.order.map { it.id })
        playback.cancel(keepQueue=true)
        player.trackId=refs[2]
        player.onStreamFailure!!(refs[2],7550,null)
        assertEquals(alt to 7550L,player.selected.last())
        assertEquals(listOf(refs[0],alt),player.order.map { it.id })
        assertFalse(player.order.any { it.id==refs[1] })
        assertEquals(listOf(true),reply.events)
    }

    @Test fun synchronousFailureUsesTheNextMatchButUnknownReferencesAreRejected() {
        val a=add(fixture("one"))
        val b=add(fixture("two"))
        player.reject=a
        playback.start(a,listOf(b),reply)
        assertEquals(listOf(b to 0L),player.selected)
        assertEquals(listOf(true),reply.events)
        playback.start("no-such-ref",listOf(b),reply)
        assertEquals(listOf(true,false),reply.events)
        assertEquals(1,player.selected.size)
    }

    @Test fun declinedExtraHostFallsBackAndNeverChangesScriptAccess() {
        val first=fixture("first")
        val a=add(first)
        val b=add(fixture("second"))
        playback.start(a,listOf(b),reply)
        player.onStreamFailure!!(a,12000,"cdn.example.invalid")
        assertEquals(listOf("cdn.example.invalid"),asks)
        respond!!(false)
        assertEquals(listOf(a to 0L,b to 12000L),player.selected)
        assertEquals(first.hosts,first.mediaHosts)
        assertEquals(1,reply.events.size)
    }

    @Test fun grantIsScopedToAudioAndAnOldDialogCannotResumeAfterANewSong() {
        val first=fixture("first")
        val a=add(first)
        val other=fixture("other")
        val b=add(other)
        playback.start(a,listOf(b),reply)
        player.onStreamFailure!!(a,23000,"cdn.example.invalid")
        respond!!(true)
        assertEquals(listOf(a to 0L,a to 23000L),player.selected)
        assertTrue("cdn.example.invalid" in first.mediaHosts)
        assertFalse("cdn.example.invalid" in first.hosts)
        assertFalse("cdn.example.invalid" in other.mediaHosts)
        player.onStreamFailure!!(a,25000,"another.example.invalid")
        playback.start(b,emptyList(),reply)
        respond!!(true)
        assertFalse("another.example.invalid" in first.mediaHosts)
        assertEquals(b,player.trackId)
        assertEquals(3,player.selected.size)
        playback.cancel()
        player.onStreamFailure!!(b,51000,null)
        assertEquals(3,player.selected.size)
    }

    @Test fun defaultSourcesWorkWithoutImportsAndExplicitRemovalSurvivesRestart() {
        val root=store
        val output=LifeMusicPlayer(context,root,io) {}
        fun open(): MusicProviderHost {
            val host=MusicProviderHost(context,root,io,output,messages::add)
            host.restore()
            shadowOf(Looper.getMainLooper()).idle()
            return host
        }
        var host=open()
        try {
            val rows=(messages.last()["sources"] as List<*>).map { it as Map<*,*> }
            assertEquals(3,rows.size)
            assertEquals(true,rows[0]["audius"])
            assertEquals(false,rows[0]["ordinary"])
            assertEquals(true,rows[1]["bundled"])
            assertEquals(true,rows[2]["lxOnline"])
            assertEquals(false,rows[2]["ordinary"])
            assertEquals(false,rows[2]["requestsPost"])
            host.matches(rows[2]["id"] as String,"私人查询",true,reply,true)
            assertEquals(emptyList<Any>(),reply.events.last())
            host.matches(rows[2]["id"] as String,"",false,reply,true)
            assertEquals(emptyList<Any>(),reply.events.last())
            host.matches(rows[1]["id"] as String,"星系",true,reply,true)
            assertEquals("星系相遇",((reply.events.last() as List<*>).single() as Map<*,*>)["title"])
            host.matches(rows[0]["id"] as String,"私人查询",true,reply,true)
            assertEquals(emptyList<Any>(),reply.events.last())
            host.remove(rows[2]["id"] as String,reply)
            shadowOf(Looper.getMainLooper()).idle()
            host.close()
            host=open()
            val original=(messages.last()["sources"] as List<*>).map { it as Map<*,*> }
            assertEquals(rows.take(2),original)
            host.remove(rows[0]["id"] as String,reply)
            shadowOf(Looper.getMainLooper()).idle()
            host.close()
            host=open()
            val kept=(messages.last()["sources"] as List<*>).single() as Map<*,*>
            assertEquals(rows[1]["id"],kept["id"])
            host.remove(kept["id"] as String,reply)
            shadowOf(Looper.getMainLooper()).idle()
            host.close()
            assertTrue(root.sourceList().isEmpty())
            assertFalse(root.initialSources().second)
            messages.clear()
            host=open()
            assertTrue(messages.none { it["kind"]=="provider" && (it["sources"] as List<*>).isNotEmpty() })
            assertTrue(MusicDocuments(context,MusicDocuments.key("another-scope")).initialSources().second)
        } finally {host.close();output.close()}
    }

    @Test fun onlineLxIsAccountScopedAndRestoresWithoutPlaylistOrAnyScriptGrant() {
        val source = MusicProvider.onlineLx(context)
        val root = store
        assertEquals(setOf("wwwapi.kugou.com"), source.hosts)
        assertTrue(source.lxOnline)
        assertNull(source.uri)
        assertNull(source.lxSource)
        root.saveSources(listOf(MusicAccess(source)), presetsConfigured = true)
        val saved = root.sourceList().single()
        assertEquals("lx_online", saved.getString("preset"))
        assertFalse(saved.has("uri") || saved.has("lxList") || saved.has("library"))
        val restored = MusicSourceSlot.restore(context,root,saved)
        assertEquals(source.digest,restored.id)
        assertFalse(restored.access.ordinary)
        assertFalse(restored.provider.postAllowed)
        val row=JSONObject().put("title","测试").put("id","opaque")
        val good=source.file(row,"https://media.kugou.com/demo.mp3")
        assertEquals(setOf("media.kugou.com"),good.deliveryHosts)
        for (bad in listOf("http://media.kugou.com/demo.mp3","https://notkugou.com/demo.mp3",
                "https://cdn.kugou.com.example.invalid/track","https://songsearch.kugou.com/demo")) {
            assertTrue(runCatching { source.file(row,bad) }.isFailure)
        }
        assertTrue(MusicDocuments(context,MusicDocuments.key("new-account")).sourceList().isEmpty())
    }

    @Test fun podcastWebPageAndImageLinksAreNotSongs() {
        for (suffix in listOf("landing.html","img.JPEG","list.m3u8?size=1","song.lrc","index.json","")) {
            assertNull(MusicSourceHttp.mediaUrl("https://media.example.invalid/"+suffix))
        }
        assertNotNull(MusicSourceHttp.mediaUrl("https://media.example.invalid/audio?track=test"))
        assertNotNull(MusicSourceHttp.mediaUrl("https://media.example.invalid/1.mp3"))
    }

    @Test fun multipleGrantsPersistAndOneBrokenFileCannotHideOtherProviders() {
        val root=store
        val p=MusicProvider.duru(context)
        val online=MusicProvider.audius()
        val missing=fixture("missing")
        root.saveSource(p,true)
        assertEquals(1,root.sourceList().size)
        val members=listOf(MusicAccess(p,true),MusicAccess(missing),MusicAccess(online))
        root.saveSources(members)
        val data=root.sourceSettings()!!.toString()
        assertFalse(data.contains("token=demo"))
        assertFalse(data.contains("https"))
        assertEquals(3,root.sourceList().size)
        val realPlayer=LifeMusicPlayer(context,root,io) {}
        val host=MusicProviderHost(context,root,io,realPlayer,messages::add)
        try {
            host.restore()
            shadowOf(Looper.getMainLooper()).idle()
            val sourceList=(messages.last()["sources"] as List<*>).map { it as Map<*,*> }
            assertEquals(listOf(p.digest,online.digest,MusicProvider.onlineLxId),sourceList.map { it["id"] })
            assertEquals(listOf(true,false,false),sourceList.map { it["ordinary"] })
            assertTrue(messages.any {it["reason"]=="sourceChanged"})
            // No network call when an unapproved provider is queried by general search.
            host.matches(online.digest,"夏天",true,reply)
            assertEquals(emptyList<Any>(),reply.events.last())
            host.prefer(online.digest,reply)
            shadowOf(Looper.getMainLooper()).idle()
            assertEquals("audius",root.sourceList().first().getString("preset"))
            host.remove(MusicProvider.onlineLxId,reply)
            shadowOf(Looper.getMainLooper()).idle()
            assertEquals(listOf("audius","duru"),root.sourceList().map { it.getString("preset") })
            host.remove(online.digest,reply)
            shadowOf(Looper.getMainLooper()).idle()
            assertEquals("duru",root.sourceSettings()!!.getString("preset"))
            assertTrue(root.sourceSettings()!!.getBoolean("ordinary"))
            assertNull(MusicDocuments(context,MusicDocuments.key("other-account")).sourceSettings())
        } finally {host.close();realPlayer.close()}
    }

    @Test fun changingTheImportedFileInvalidatesOnlyThatGrant() {
        val file=Uri.parse("content://my-music/file")
        val code="module.exports={platform:'test',search:async(q)=>axios.post('https://approved.example.invalid/list',{q})}"
        val first=MusicProvider.parse(file,code)
        first.approvePost(true)
        val other=MusicProvider.audius()
        val old=listOf(MusicAccess(first,true),MusicAccess(other))
        store.saveSources(old)
        val replacement=code.replace("approved.example","another.example")
        shadowOf(context.contentResolver).registerInputStream(file,ByteArrayInputStream(replacement.toByteArray()))
        assertTrue(runCatching { MusicSourceSlot.restore(context,store,store.sourceList().first()) }.isFailure)
        val updated=MusicSourceSlot.withSource(old,MusicAccess(MusicProvider.parse(file,replacement)))
        assertEquals(2,updated.size)
        assertFalse(updated.first().ordinary)
        assertFalse(updated.first().post)
        assertSame(other,updated.last().provider)
    }
}
