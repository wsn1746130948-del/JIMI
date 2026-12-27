package com.jimi.liquidglass

import android.net.Uri
import android.content.ContextWrapper
import android.content.Intent
import android.content.ServiceConnection
import android.os.Looper
import android.os.ParcelFileDescriptor
import io.flutter.plugin.common.MethodChannel
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import okhttp3.MediaType.Companion.toMediaType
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
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/** Local fixtures only. Do not execute community scripts as part of a build. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33])
class MusicPluginTest {
    private val fixtureUri = Uri.parse("content://music.mock/fixture.js")

    @Test
    @LooperMode(LooperMode.Mode.PAUSED)
    fun missingScriptServiceStillLetsTheSelectedAccountBrowseAndRestoreDuru() {
        val context = object : ContextWrapper(RuntimeEnvironment.getApplication()) {
            override fun bindService(service:Intent, connection:ServiceConnection, flags:Int) = false
        }
        val store = MusicDocuments(context,MusicDocuments.key("fallback"))
        val io = Executor { it.run() }
        val player = LifeMusicPlayer(context,store,io) {}
        val events = mutableListOf<Map<String,Any?>>()
        var host = MusicProviderHost(context,store,io,player,events::add)
        val received = mutableListOf<Any?>()
        val result = object : MethodChannel.Result {
            override fun success(data:Any?) { received.add(data) }
            override fun error(code:String,message:String?,details:Any?) = fail(code)
            override fun notImplemented() = fail()
        }
        try {
            val id = MusicProvider.duru(context).digest
            host.pickDuru(result)
            shadowOf(Looper.getMainLooper()).idle()
            assertEquals(id,(received.single() as Map<*,*>)["id"])
            assertNull(store.sourceSettings())
            host.change(id,false,result)
            shadowOf(Looper.getMainLooper()).idle()
            assertEquals(true,received.last())
            assertEquals(false,events.last()["ordinary"])
            host.matches(id,"",false,result)
            assertEquals(26,(received.last() as List<*>).size)
            host.matches(id,"回旋曲",true,result)
            assertEquals(emptyList<Any>(),received.last())
            host.close()
            host = MusicProviderHost(context,store,io,player,events::add)
            host.restore()
            shadowOf(Looper.getMainLooper()).idle()
            host.matches(id,"回旋曲",false,result)
            val song=(received.last() as List<*>).single() as Map<*,*>
            assertEquals("回旋曲",song["title"])
            assertEquals(setOf("title","artist","ref"),song.keys)
            assertFalse(song.toString().contains("https://"))
            host.change("",false,result)
            shadowOf(Looper.getMainLooper()).idle()
            assertNull(store.sourceSettings())
            host.matches(id,"回旋曲",false,result)
            assertEquals(emptyList<Any>(),received.last())
        } finally {
            host.close()
            player.close()
        }
    }

    @Test fun musicFreeBackupImportsOnlyApprovedSongsFromThePlaylistSections() {
        val tracks = """[{"id":"sheet","title":"demo","musicList":[
            {"title":"曲目甲","artist":"甲","url":"https://cdn.example.invalid/song.mp3","headers":{"Cookie":"ignored"}},
            {"title":"重复","url":"https://cdn.example.invalid/song.mp3"},
            {"title":"无地址","id":"X"},{"title":"私有路径","url":"file:///secret"},
            {"title":"未授权","url":"http://untrusted.example.invalid/test.mp3"}]}]"""
        for (text in listOf(
            """{"musicSheets":$tracks,"plugins":[{"url":"https://other.example.invalid/file.js"}]}""",
            """{"version":1,"musicSheets":$tracks}""",
            """{"version":2,"sections":{"musicSheets":$tracks,"settings":{"token":"ignored","url":"https://bad.example.invalid"}}}""",
            """{"version":2,"sections":{"starredPlaylists":$tracks,"plugins":{"installed":[]}}}""")) {
            val list=MusicProvider.parse(fixtureUri,text)
            assertNull(list.script)
            assertEquals(5,list.listed)
            assertEquals("曲目甲",list.tracks.single().getString("title"))
            assertEquals(setOf("cdn.example.invalid"),list.hosts)
            assertFalse(list.tracks.toString().contains("ignored"))
            assertFalse(list.summary().toString().contains("song.mp3"))
        }
        val namesOnly = """{"musicSheets":[{"musicList":[{"title":"没有音频"}]}]}"""
        assertTrue(runCatching { MusicProvider.parse(fixtureUri,namesOnly) }
            .exceptionOrNull() is MusicFreeSheets.MissingAudio)
    }

    @Test fun packagedCatalogueIsNotAFileGrantAndPrivateCopiesAreNotPresets() {
        val context = RuntimeEnvironment.getApplication()
        val preset = MusicProvider.duru(context)
        assertTrue(preset.bundled)
        assertEquals(true, preset.summary()["bundled"])
        assertEquals(setOf("raw.githubusercontent.com"), preset.hosts)
        assertNull(preset.uri)
        preset.approvePost(true)
        assertFalse(preset.postAllowed)
        assertFalse(preset.lyricsOnly)
        val copy = MusicProvider.parse(fixtureUri,checkNotNull(preset.script))
        assertEquals(preset.digest,copy.digest)
        assertFalse(copy.bundled)
        val failed = org.json.JSONObject().put("error","plugin")
        assertFalse(copy.useFallback(failed))
        assertFalse(preset.useFallback(org.json.JSONObject().put("error","cancelled")))
        assertFalse(preset.playlistOnly)
        assertTrue(preset.useFallback(failed))
        assertTrue(preset.playlistOnly)
        assertEquals(26,preset.playlistMatches("").size)
        assertEquals(16,preset.playlistMatches("放空时刻").size)
        assertEquals(10,preset.playlistMatches("像素").size)
        assertEquals("回旋曲",preset.playlistMatches("DURU rondo").single().getString("title"))
        val song = preset.file(preset.playlistMatches("星系").single())
        assertEquals("raw.githubusercontent.com",song.uri.host)
        assertEquals("hyak-ep6-galaxy.mp3",song.uri.lastPathSegment)
        assertTrue(song.instrumental)
        val m3u = context.assets.open("jimi_music/DURU-CC0.m3u").bufferedReader().use { it.readText() }
        val backup = MusicProvider.parse(fixtureUri,m3u)
        assertNull(backup.script)
        assertEquals(26,backup.tracks.size)
        assertEquals(preset.hosts,backup.hosts)
        assertEquals(song.uri,backup.file(backup.playlistMatches("星系").single()).uri)
        val settings = MusicDocuments(context,MusicDocuments.key("preset"))
        settings.saveSource(preset,false)
        val saved = checkNotNull(settings.sourceSettings())
        assertEquals(setOf("digest","preset","ordinary"), saved.keys().asSequence().toSet())
        assertEquals("duru",saved.getString("preset"))
        assertEquals(MusicProvider.duru(context).digest,saved.getString("digest"))
        assertFalse(saved.getBoolean("ordinary"))
        assertNull(MusicDocuments(context,MusicDocuments.key("elsewhere")).sourceSettings())
        settings.saveSource(null,false)
        assertNull(settings.sourceSettings())
    }

    @Test fun checkLargeUtf8ModuleAndSeparateDocumentLimits() {
        val domainNames = (0 until 40).joinToString("\n") { "https://d$it.example.invalid/query" }
        val text = "/*"+domainNames+"中".repeat(120000)+"A".repeat(750000)+"*/\n"+
            "module.exports={platform:'合成插件',search:async()=>axios.post('https://d1.example.invalid/query',{})}"
        val document = MusicProvider.parse(fixtureUri,text)
        assertEquals(40,document.hosts.size)
        assertTrue(document.requestsPost)
        assertFalse(document.postAllowed)
        val bytes = text.toByteArray()
        assertTrue(bytes.size>1048576)
        assertEquals(text,MusicDocuments.decodeLyrics(MusicDocuments.bounded(
            ByteArrayInputStream(bytes),MusicDocuments.MAX_SCRIPT_BYTES)))
        assertTrue(runCatching {MusicDocuments.bounded(ByteArrayInputStream(bytes))}.isFailure)
        assertTrue(runCatching {
            MusicProvider.parse(fixtureUri, text+"中".repeat(230000))
        }.isFailure)
        val settings = MusicDocuments(RuntimeEnvironment.getApplication(),MusicDocuments.key("plugin-test"))
        settings.saveSource(document,false)
        assertFalse(settings.sourceSettings()!!.optBoolean("post"))
        document.approvePost(true)
        settings.saveSource(document,false)
        assertTrue(settings.sourceSettings()!!.optBoolean("post"))
        assertFalse(settings.sourceSettings()!!.optBoolean("ordinary"))
        assertTrue(runCatching {MusicProvider.parse(fixtureUri,
            "/*"+(0..48).joinToString("\n"){"https://d$it.example.invalid/"}+"*/ module.exports={}")}.isFailure)
    }

    @Test fun receiverRejectsATruncatedPipeAndReadsValidUtf8() {
        val pool=Executors.newSingleThreadExecutor()
        try {
            val code = "/*"+"试".repeat(120000)+"Q".repeat(700000)+"*/ module.exports={}"
            for (expected in listOf(code.length,code.length+1)) {
                val (read,write)=ParcelFileDescriptor.createPipe()
                val writer=pool.submit {
                    ParcelFileDescriptor.AutoCloseOutputStream(write).use { it.write(code.toByteArray()) }
                }
                // Robolectric backs createPipe with two handles on a plain
                // temp file. A read before the first write sees immediate EOF.
                writer.get(8,TimeUnit.SECONDS)
                val received=runCatching { MusicCodePipe.receive(read,expected) }
                if (expected==code.length) assertEquals(code,received.getOrThrow())
                else assertTrue(received.isFailure)
            }
        } finally { pool.shutdownNow() }
    }

    @Test fun postIsOptInHostBoundAndCannotInheritPrivateCredentials() {
        var sent=0
        val host="media.example.invalid"
        val url="https://$host/search"
        val client=OkHttpClient.Builder().addInterceptor { chain ->
            sent++
            val req=chain.request()
            assertEquals("POST",req.method)
            assertNull(req.header("Authorization"))
            assertNull(req.header("Cookie"))
            assertNull(req.url.queryParameter("apiKey"))
            Response.Builder().request(req).protocol(Protocol.HTTP_1_1).message("local")
                .code(200).body("{}".toResponseBody("application/json".toMediaType())).build()
        }.build()
        val broker=MusicSourceHttp(setOf(host),calls=client)
        val json="application/json"
        assertTrue(runCatching { broker.postQuery(url,"{}",json,false) }.isFailure)
        assertTrue(runCatching { broker.postQuery("https://denied.example.invalid/","{}",json,true) }.isFailure)
        assertTrue(runCatching { broker.postQuery(url,"{}","image/png",true) }.isFailure)
        assertTrue(runCatching { broker.postQuery(url,"中".repeat(12000),json,true) }.isFailure)
        val server=MusicLibraryServer.from("https://$host","test-fixture")
        assertTrue(runCatching {MusicSourceHttp(server.hosts,server,client).postQuery(url,"{}",json,true)}.isFailure)
        assertEquals(0,sent)
        assertEquals("{}",broker.postQuery(url,"{}",json,true))
        assertEquals("{}",broker.postQuery(url,"term=a","application/x-www-form-urlencoded",true))
        assertEquals(2,sent)
    }
}
