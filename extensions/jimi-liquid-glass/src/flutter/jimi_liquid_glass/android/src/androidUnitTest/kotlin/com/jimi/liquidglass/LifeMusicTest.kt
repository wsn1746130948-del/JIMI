package com.jimi.liquidglass

import android.content.ClipData
import android.content.Intent
import android.media.session.PlaybackState
import android.net.Uri
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.annotation.LooperMode
import java.io.ByteArrayInputStream
import java.nio.charset.Charset
import java.net.InetAddress
import java.util.concurrent.Executor

/** Only synthetic metadata and an empty engine. No account, network, or
 * external music app is involved in these Android protocol tests. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33])
@LooperMode(LooperMode.Mode.PAUSED)
class LifeMusicTest {
    @Test fun openMusicSiteIsFixedToItsOwnHttpsOriginAndDoesNotKeepPlaybackAliveAfterClose() {
        assertTrue(OpenMusicSite.allowed(Uri.parse(OpenMusicSite.HOME)))
        assertTrue(OpenMusicSite.allowed(Uri.parse("https://nullrights.com/track/demo")))
        for (url in listOf("https://nullrights.com.evil.invalid/", "https://nullrights.com@evil.invalid/",
            "https://nullrights.com:8096/", "https://nullrights.com/login", "https://nullrights.com/account",
            "http://nullrights.com/", "file:///tmp/sample", "content://nullrights.com/",
            "javascript:void(0)", "intent://nullrights.com/")) assertFalse(OpenMusicSite.allowed(Uri.parse(url)))
        val controller=org.robolectric.Robolectric.buildActivity(android.app.Activity::class.java).setup()
        var closes=0
        val site=OpenMusicSite(controller.get()) { closes++ }
        try {
            site.show()
            val dialog=org.robolectric.shadows.ShadowDialog.getLatestDialog()
            assertTrue(dialog.isShowing)
            val content=dialog.findViewById<android.view.ViewGroup>(android.R.id.content)
            val page=checkNotNull(content).getChildAt(0) as android.view.ViewGroup
            val web=page.getChildAt(page.childCount-1) as android.webkit.WebView
            assertEquals(OpenMusicSite.HOME,org.robolectric.Shadows.shadowOf(web).lastLoadedUrl)
            assertFalse(web.settings.allowFileAccess)
            assertFalse(web.settings.allowContentAccess)
            assertTrue(web.settings.mediaPlaybackRequiresUserGesture)
            site.close()
            assertFalse(dialog.isShowing)
            site.close()
            assertEquals(1,closes)
        } finally {
            site.close()
            controller.pause().stop().destroy()
        }
    }

    @Test fun phonePlaybackIsAnExplicitSearchRequestWithNoAccountOrMediaAddress() {
        assertNull(LifeMusicBridge.pointPlay("  "))
        assertNull(LifeMusicBridge.pointPlay("x".repeat(121)))
        assertNull(LifeMusicBridge.pointPlay("ab\ncd"))
        val command=checkNotNull(LifeMusicBridge.pointPlay("  录音员 小测试  "))
        assertEquals(android.provider.MediaStore.INTENT_ACTION_MEDIA_PLAY_FROM_SEARCH,command.action)
        assertEquals("录音员 小测试",command.getStringExtra(android.app.SearchManager.QUERY))
        assertEquals("vnd.android.cursor.item/*",command.getStringExtra(android.provider.MediaStore.EXTRA_MEDIA_FOCUS))
        assertNull(command.data)
        assertNull(command.clipData)
        assertEquals(2,checkNotNull(command.extras).size())
    }

    private val context get() = RuntimeEnvironment.getApplication()
    private val first get() = MusicDocuments(context, MusicDocuments.key("test-a"))
    private val second get() = MusicDocuments(context, MusicDocuments.key("test-b"))

    @Test fun onlyExplicitContentDocumentsAndBoundedSelectionsAreAccepted() {
        val uri = Uri.parse("content://local/1")
        val data = Intent().setData(uri)
        assertTrue(LifeMusicBridge.selection(null).isEmpty())
        assertEquals(listOf(uri), LifeMusicBridge.selection(data))
        val clip = ClipData.newRawUri("first", uri)
        clip.addItem(ClipData.Item(Uri.parse("https://example.invalid/song")))
        clip.addItem(ClipData.Item(Uri.parse("file:///data/test")))
        for (i in 2..100) clip.addItem(ClipData.Item(Uri.parse("content://local/$i")))
        data.clipData = clip
        val picked = LifeMusicBridge.selection(data)
        assertEquals(80, picked.size)
        assertEquals(80, picked.distinct().size)
        assertEquals(uri, picked.first())
        assertEquals("content://local/80", picked.last().toString())
        for (i in 101..182) clip.addItem(ClipData.Item(Uri.parse("content://local/$i")))
        assertEquals(160,LifeMusicBridge.selection(data,pairs=true).size)
        assertEquals(80,LifeMusicBridge.selection(data).size)
    }

    @Test fun pairedSelectionRequiresAnUnambiguousAudioAndLrcFromOneProvider() {
        fun item(n:Int,label:String) = Uri.parse("content://chosen/$n") to label
        val lrc = item(1,"TeSt.LRC")
        val song = item(2,"test.flac")
        val batch = MusicSelection.pair(listOf(lrc,song,item(3,"extra.aac"),song,
            item(4,"bad.js"),item(5,"ignore.txt"),Uri.parse("https://example.invalid/f") to "bad.mp3"))
        assertEquals(listOf("test","extra"),batch.tracks.map { it.name })
        assertEquals(mapOf(batch.tracks.first().id to lrc.first),batch.lyrics)
        assertTrue(MusicSelection.pair(listOf(song,lrc,item(6,"test.mp3"))).lyrics.isEmpty())
        assertTrue(MusicSelection.pair(listOf(song,lrc,item(7,"test.lrc"))).lyrics.isEmpty())
        assertTrue(MusicSelection.pair(listOf(song,Uri.parse("content://other/1") to "test.lrc")).lyrics.isEmpty())
        assertTrue(MusicSelection.pair(listOf(lrc)).tracks.isEmpty())
        val composed = MusicSelection.pair(listOf(item(8,"caf\u00e9.M4A"),item(9,"cafe\u0301.lrc")))
        assertEquals(1,composed.lyrics.size)
    }

    @Test fun importedSidecarIsAccountScopedAndCannotOverwriteManualLyrics() {
        val key = MusicDocuments.key("audio")
        val uri = Uri.parse("content://lyrics/import")
        val sample = "[00:02.45]本地时间轴测试"
        val resolver = org.robolectric.Shadows.shadowOf(context.contentResolver)
        resolver.registerInputStream(uri,ByteArrayInputStream(sample.toByteArray()))
        assertEquals(sample,first.importSidecar(key,uri))
        assertEquals(sample,first.localLyrics(key))
        assertNull(second.localLyrics(key))
        first.bind(key,"手动选择的歌词")
        assertNull(first.importSidecar(key,uri))
        assertEquals("手动选择的歌词",first.localLyrics(key))
        resolver.registerInputStream(uri,ByteArrayInputStream("not a timed file".toByteArray()))
        assertNull(second.importSidecar(key,uri))
        assertNull(second.localLyrics(key))
    }

    @Test fun automaticMatchingHasASeparatePublicPreference() {
        assertFalse(first.load().online)
        assertTrue(first.load().publicLyrics)
        first.save(MusicShelf(online=true,publicLyrics=false))
        assertTrue(first.load().online)
        assertFalse(first.load().publicLyrics)
        assertFalse(second.load().online)
        assertTrue(second.load().publicLyrics)
    }

    @Test fun libraryAndBindingsAreIsolatedAndNoAudioIsCopied() {
        val file = MusicFile(Uri.parse("content://test/bookmark"), "录音", "夜班车", "测试员")
        val shelf = MusicShelf(listOf(file), 0, 2275L, online = true, external = false, songSearch = true)
        first.save(shelf)
        first.bind(file.id, "[00:00.50]站台的屏幕亮了")
        assertEquals(shelf, first.load())
        assertEquals(MusicShelf(), second.load())
        assertNull(second.localLyrics(file.id))
        assertEquals("[00:00.50]站台的屏幕亮了", first.localLyrics(file.id))
        first.bind(file.id, null)
        assertNull(first.localLyrics(file.id))
        assertEquals(shelf, first.load())
        assertTrue(runCatching { MusicDocuments(context, "../test") }.isFailure)
        assertTrue(runCatching { first.bind("../test", "text") }.isFailure)
        assertTrue(runCatching { first.bind(file.id, "A".repeat(MusicDocuments.MAX_LRC + 1)) }.isFailure)
    }

    @Test fun handlesChineseEncodingsAndRejectsOversizedStreams() {
        val line = "[01:34.50]测试中文和换行\n"
        for (format in listOf(Charsets.UTF_16, Charsets.UTF_8, Charset.forName("GB18030"))) {
            assertEquals(line, MusicDocuments.decodeLyrics(line.toByteArray(format)))
        }
        assertEquals(line, MusicDocuments.decodeLyrics(("\uFEFF" + line).toByteArray()))
        val exact = ByteArray(MusicDocuments.MAX_LRC)
        assertArrayEquals(exact, MusicDocuments.bounded(ByteArrayInputStream(exact)))
        assertTrue(runCatching {
            MusicDocuments.bounded(ByteArrayInputStream(ByteArray(exact.size + 1)))
        }.isFailure)
    }

    @Test fun externalClockUsesActualPositionAndStopsWhilePausedOrBuffering() {
        fun value(state: Int, at: Long) = MusicFreeSession.positionAt(
            PlaybackState.Builder().setState(state, 1000L, 1.25f, 2000L).build(), at)
        assertEquals(0L, MusicFreeSession.positionAt(null, 200L))
        assertEquals(2250L, value(PlaybackState.STATE_PLAYING, 3000L))
        assertEquals(1000L, value(PlaybackState.STATE_PAUSED, 41000L))
        assertEquals(1000L, value(PlaybackState.STATE_BUFFERING, 31000L))
        assertEquals(1000L, value(PlaybackState.STATE_PLAYING, 100L))
        assertEquals("fun.upup.musicfree.audio.MusicFreeAudioService", MusicFreeSession.service.className)
    }

    @Test fun independentPermissionsAndNoEventsAfterClose() {
        val events = mutableListOf<Map<String, Any?>>()
        val player = LifeMusicPlayer(context, first, Executor { it.run() }) { events.add(it) }
        player.open(MusicShelf())
        assertFalse(first.load().online || first.load().songSearch)
        player.setSongSearch(true)
        assertEquals(true, events.last()["songSearch"])
        val json = java.io.File(context.noBackupFilesDir, "life-music/" +
            MusicDocuments.key("test-a") + "/queue.json").readText()
        assertTrue(json, first.load().songSearch)
        assertFalse(first.load().online)
        player.setOnline(true)
        player.setSongSearch(false)
        assertTrue(first.load().online)
        assertFalse(first.load().songSearch)
        assertTrue(events.any { it["kind"] == "progress" && it["playing"] == false })
        assertTrue(events.none { "uri" in it || "scope" in it })
        assertTrue(runCatching { player.select(0) }.isFailure)
        player.visibility(false)
        val count = events.size
        player.background()
        player.close()
        player.close()
        assertEquals(count, events.size)
        assertEquals(MusicShelf(online = true), first.load())
    }

    @Test fun fullShelfAcceptsAnExistingMatchButNeverEvictsAnUnrelatedTrack() {
        val player = LifeMusicPlayer(context, first, Executor { it.run() }) {}
        val local = List(MusicDocuments.LIMIT) { MusicFile(Uri.parse("content://test/$it"), "曲目$it") }
        try {
            player.open(MusicShelf(local), playback = false)
            assertFalse(player.shelfFullFor(local.last()))
            assertTrue(player.shelfFullFor(MusicFile(Uri.parse("content://test/new"), "新曲")))
        } finally { player.close() }
    }

    @Test fun searchCanReadAnIndexWithoutConnectingOrStartingPlayback() {
        val events = mutableListOf<Map<String, Any?>>()
        val player = LifeMusicPlayer(context, first, Executor { it.run() }) { events.add(it) }
        val item = MusicFile(Uri.parse("content://test/recording"), "录音", "通勤", "甲")
        val saved = MusicShelf(listOf(item), position = 2573, external = true)
        first.save(saved)
        player.open(saved, playback = false)
        player.visibility(false)
        player.background()
        player.visibility(true)
        player.close()
        assertEquals(listOf("library"), events.map { it["kind"] })
        assertFalse(events.single().toString().contains("content://"))
        assertEquals(saved, first.load())
    }

    @Test fun clearingOneOfTwoAccountsPreservesTheOtherAccountsGrantAndLyrics() {
        val item = MusicFile(Uri.parse("content://test/shared"), "录音")
        val files = listOf(item)
        first.retain(files)
        second.retain(files)
        first.bind(item.id, "[00:01]甲")
        second.bind(item.id, "[00:01]乙")
        val grants = java.io.File(context.noBackupFilesDir, "life-music/grants/" + item.id)
        assertEquals(2, grants.listFiles()?.size)
        first.forget(files)
        assertEquals(1, grants.listFiles()?.size)
        assertNull(first.localLyrics(item.id))
        assertEquals("[00:01]乙", second.localLyrics(item.id))
        second.forget(files)
        assertFalse(grants.exists())
        assertFalse(context.contentResolver.persistedUriPermissions.any { it.uri == item.uri })
    }

    @Test fun actualExoPlayerQueueAndSelectionSurviveCardRecycling() {
        // A placeholder URI permits testing synchronous Media3 transitions and
        // cleanup without decoding a protected song or using a real account.
        val events = mutableListOf<Map<String, Any?>>()
        val player = LifeMusicPlayer(context, first, Executor { it.run() }) { events.add(it) }
        val a = MusicFile(Uri.parse("content://test/first"), "示例一")
        val b = MusicFile(Uri.parse("content://test/second"), "示例二")
        try {
            player.open(MusicShelf(listOf(a, b), index = 1, position = 3456))
            assertEquals(b.id, player.trackId)
            player.favorite(b.id, true)
            player.mode("one")
            assertTrue(first.load().favorites.contains(b.id))
            assertEquals("one", first.load().mode)
            assertTrue(runCatching { player.favorite(a.id,true) }.isFailure)
            assertTrue(runCatching { player.mode("bad") }.isFailure)
            player.mode("all")
            assertEquals(3456L, events.last { it["kind"] == "progress" }["position"])
            player.visibility(false)
            player.visibility(true)
            assertEquals(b.id, player.trackId)
            player.transport("next")
            assertEquals(a.id, player.trackId)
            player.transport("previous")
            assertEquals(b.id, player.trackId)
            player.select(0)
            assertEquals(a.id, player.trackId)
            player.transport("pause")
            player.clearLocal()
            assertEquals("", player.trackId)
        } finally {
            player.close()
        }
        assertTrue(first.load().files.isEmpty())
    }

    @Test fun importM3uAndMusicFreePlaylistWithoutContactingAnOrigin() {
        val uri = Uri.parse("content://picked/1")
        val provider = MusicProvider.parse(uri,
            "#EXTM3U\n#EXTINF:12,甲 - 海边\nhttps://one.example.invalid/1.wav\n" +
                "file:///x\nhttp://one.example.invalid/reject\nhttps://one.example.invalid/2.wav")
        assertEquals(2,provider.tracks.size)
        assertEquals("海边", provider.file(provider.tracks[0]).title)
        assertEquals("甲", provider.file(provider.tracks[0]).artist)
        assertEquals("2", provider.file(provider.tracks[1]).title)
        assertEquals(setOf("one.example.invalid"),provider.hosts)
        assertNull(provider.script)
        assertTrue(runCatching { MusicProvider.parse(uri, "#EXTM3U\n#EXT-X-VERSION:3\nhttps://one.example.invalid/1.ts") }.isFailure)
        val list = MusicProvider.parse(uri,
            """{"title":"用户曲库","musicList":[{"id":4,"title":"一","url":"https://one.example.invalid/2.wav?token=private-sample","artwork":"https://other.example.invalid/1.jpg"},{"id":5,"title":"二"}]}""")
        assertEquals("用户曲库",list.name)
        assertEquals(1,list.tracks.size)
        val stream = list.file(list.tracks.single())
        assertTrue(stream.stream)
        assertTrue(stream.artwork.isEmpty())
        assertTrue(runCatching { list.file(list.tracks.single(), "https://other.example.invalid/test") }.isFailure)
        assertFalse(list.summary().toString().contains("private-sample"))
        first.save(MusicShelf(listOf(stream), position = 7123))
        assertTrue(first.load().files.isEmpty())
        assertEquals(0L,first.load().position)
        first.saveSource(list, true)
        val saved = checkNotNull(first.sourceSettings())
        assertTrue(saved.getBoolean("ordinary"))
        assertEquals(list.digest,saved.getString("digest"))
        assertFalse(saved.toString().contains("private-sample"))
        assertNull(second.sourceSettings())
        first.saveSource(null,false)
        assertNull(first.sourceSettings())
    }

    @Test fun scriptParsingDoesNotExecuteAndFileChangesRequireAnotherReview() {
        val uri = Uri.parse("content://picked/extension")
        val code = """throw Error(); module.exports={platform:'离线演示',url:'https://api.example.invalid/list'}"""
        val provider = MusicProvider.parse(uri,code)
        val timed = MusicProvider.parse(uri,"module.exports = {supportedSearchType: ['lyric'], platform:'时间轴'}")
        assertTrue(timed.lyricsOnly)
        assertFalse(provider.lyricsOnly)
        assertEquals("离线演示",provider.name)
        assertEquals(setOf("api.example.invalid"),provider.hosts)
        assertNotEquals(provider.digest, MusicProvider.parse(uri,code+" ").digest)
        assertFalse(provider.summary().toString().contains("module.exports"))
        assertTrue(runCatching { MusicProvider.parse(uri, "module.exports="+"A".repeat(180000)) }.isFailure)
        assertTrue(runCatching { MusicProvider.parse(uri, "[]") }.isFailure)
    }

    @Test fun sourceTransportPermitsOnlyApprovedPublicHttpsOrigins() {
        val allowed = setOf("one.example.invalid")
        assertNotNull(MusicSourceHttp.approved("https://one.example.invalid/ok.wav", allowed))
        for (bad in listOf("https://two.example.invalid/a","http://one.example.invalid/a",
            "https://one.example.invalid:444/a","https://user:password@one.example.invalid/a",
            "https://one.example.invalid@different.example.invalid/a","content://test/private","file:///data/file")) {
            assertNull(MusicSourceHttp.approved(bad,allowed))
        }
        for (address in listOf("127.0.0.1","0.0.0.0","10.0.0.4","192.168.1.1","169.254.169.254",
            "172.20.0.1","100.64.1.2","::1","fe80::1","fc00::8")) {
            assertFalse(MusicSourceHttp.routable(InetAddress.getByName(address)))
        }
        assertTrue(MusicSourceHttp.routable(InetAddress.getByAddress(byteArrayOf(8,8,8,8))))
    }

    @Test fun pluginRuntimeIsAnIsolatedPrivateServiceAndHostAssetShips() {
        val service = context.packageManager.getServiceInfo(
            android.content.ComponentName(context,MusicScriptService::class.java),0)
        assertFalse(service.exported)
        assertTrue(service.flags and android.content.pm.ServiceInfo.FLAG_ISOLATED_PROCESS != 0)
        val js = context.assets.open("jimi_music/provider_host.js").bufferedReader().use { it.readText() }
        assertTrue(js.contains("plugin.search(") && js.contains("plugin.getMediaSource("))
    }
}
