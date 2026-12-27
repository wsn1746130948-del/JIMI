package com.jimi.liquidglass

import android.net.Uri
import androidx.media3.datasource.DataSpec
import androidx.media3.extractor.DefaultExtractorInput
import androidx.media3.extractor.DiscardingTrackOutput
import androidx.media3.extractor.Extractor
import androidx.media3.extractor.ExtractorOutput
import androidx.media3.extractor.PositionHolder
import androidx.media3.extractor.SeekMap
import androidx.media3.extractor.TrackOutput
import androidx.media3.extractor.mp3.Mp3Extractor
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.io.IOException
import java.net.InetAddress

/** Real OkHttp request construction and Media3 reads, synthetic servers.
 * The only recording is an existing bundled CC0 example, never a live URL. */
@Config(sdk=[33])
@RunWith(RobolectricTestRunner::class)
@androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)
class MusicDeliveryTest {
    private val base = "https://first.example.invalid"
    private val cdn = "https://second.example.invalid"
    private val hosts = setOf("first.example.invalid","second.example.invalid")
    private val bytes = ByteArray(4096) { (it%127).toByte() }
    private val media = "audio/mpeg".toMediaType()

    @Test fun virtualDnsIsBoundToTheNativeRecordingNotToItsHostOrAnImportedList() {
        val proxy = listOf("198.18.0.43","198.19.255.3").map(InetAddress::getByName)
        assertTrue(MusicSourceHttp.usableAnswers(proxy,true))
        assertFalse(MusicSourceHttp.usableAnswers(proxy,false))
        assertFalse(MusicSourceHttp.usableAnswers(emptyList(),true))
        assertTrue(MusicSourceHttp.usableAnswers(listOf(InetAddress.getByName("8.8.8.8")),false))
        for (ip in listOf("10.0.0.1","127.0.0.1","192.168.0.1","169.254.169.254","::1","fc00::1")) {
            val answer=InetAddress.getByName(ip)
            assertFalse(MusicSourceHttp.usableAnswers(listOf(answer),true))
            assertFalse(MusicSourceHttp.usableAnswers(proxy+answer,true))
        }
        assertFalse(MusicSourceHttp.usableAnswers(proxy+InetAddress.getByName("8.8.8.8"),true))
        val native=MusicProvider.duru(RuntimeEnvironment.getApplication())
        val file=native.file(native.tracks.first())
        val client=MusicSourceHttp.forFile(file)
        val exact=file.uri.toString().toHttpUrl()
        assertTrue(client.presetAddress(exact))
        assertFalse(client.presetAddress(exact.newBuilder().addQueryParameter("other","1").build()))
        val imported=MusicProvider.parse(Uri.parse("content://example.invalid/my.m3u"),
            "#EXTM3U\n#EXTINF:64,Test - Control\n"+exact+"\n")
        assertFalse(MusicSourceHttp.forFile(imported.file(imported.tracks.single())).presetAddress(exact))
        val privateServer=MusicLibraryServer.from("https://example.invalid","synthetic")
        assertFalse(MusicSourceHttp.forFile(file.copy(server=privateServer)).presetAddress(exact))
        val remote=MusicProvider.audius()
        val response=JSONObject().put("data",JSONArray().put(track()))
        val row=MusicPublicCatalog.parse(response.toString()).single()
        val stream=MusicSourceHttp.forFile(remote.file(row))
        assertTrue(stream.presetAddress(row.getString("url").toHttpUrl()))
        assertTrue(stream.presetAddress(("$cdn/full").toHttpUrl()))
        assertFalse(stream.presetAddress(("$cdn/other").toHttpUrl()))
    }

    @Test fun replayRedactedCatalogueIfSupplied() {
        // Optional catalogue-only probe. Captures contain no live URL.
        val path = System.getenv("JIMI_CATALOGUE_FIXTURE") ?: return
        val json = java.io.File(path).readText()
        val batches = JSONObject(json)
        val result = JSONObject()
        val catalogue = MusicProvider.audius()
        var accepted = 0
        for (key in batches.keys()) {
            val batch = batches.getJSONObject(key)
            val rows = MusicPublicCatalog.parse(batch.toString())
            assertEquals(batch.getInt("expected"),rows.size)
            result.put(key,JSONArray(rows.map { JSONObject(MusicRecording(catalogue,it).summary()) }))
            for (entry in rows) {
                val file = catalogue.file(entry)
                assertTrue(file.deliveryHosts.all { it.endsWith(".invalid") || it == MusicPublicCatalog.HOST })
                accepted++
            }
        }
        assertTrue(accepted > 0)
        // Optional handoff to the Flutter projection test: only the same
        // metadata fields sent by the normal platform channel, never URLs.
        System.getenv("JIMI_CATALOGUE_RESULTS")?.let { output ->
            check(!result.toString().contains("https://"))
            java.io.File(output).writeText(result.toString())
        }
        println("Redacted live catalogue batches=" + batches.length() + ", accepted=" + accepted)
    }

    private fun track(id:String="ABCD123") = JSONObject().put("id",id).put("title","示例曲目")
        .put("duration",203).put("user",JSONObject().put("name","示例歌手"))
        .put("is_streamable",true).put("is_stream_gated",false).put("is_available",true)
        .put("access",JSONObject().put("stream",true))
        .put("artwork",JSONObject().put("480x480","https://art.example.invalid/small"))
        .put("stream",JSONObject().put("url","$base/full?signature=fixture")
            .put("mirrors",JSONArray(listOf("$cdn/full","http://bad.example.invalid/","file:///secret"))))

    @Test fun publicOnlySearchAndWeeklyBrowseUseTheFirstPartyHostAndNoCredentials() {
        var count = 0
        val client=OkHttpClient.Builder().addInterceptor { chain ->
            val request=chain.request()
            count++
            assertNull(request.header("Authorization"))
            assertNull(request.header("Cookie"))
            assertEquals("api.audius.co",request.url.host)
            assertEquals("JIMI",request.url.queryParameter("app_name"))
            assertEquals("40",request.url.queryParameter("limit"))
            if (count==1) {
                assertEquals("/v1/tracks/trending",request.url.encodedPath)
                assertNull(request.url.queryParameter("query"))
                assertEquals("week",request.url.queryParameter("time"))
            } else {
                assertEquals("/v1/tracks/search",request.url.encodedPath)
                assertEquals("蓝 & Sky / 雨",request.url.queryParameter("query"))
            }
            val records=JSONArray().put(track()).put(track()).put(track("gated").put("is_stream_gated",true))
                .put(track("gated2").put("stream_conditions",JSONObject()))
                .put(track("gated3").put("access_authorities",JSONArray(listOf("restricted"))))
                .put(track("blocked").put("access",JSONObject().put("stream",false)))
                .put(track("private").put("is_unlisted",true))
                .put(track("locked").put("is_available",false))
                .put(track("private2").put("allowed_api_keys",JSONArray(listOf("restricted"))))
                .put(track("deleted").put("is_delete",true)).put(track("soon").put("is_scheduled_release",true))
                .put(track("preview").put("stream",JSONObject.NULL).put("preview",JSONObject().put("url","$base/preview")))
                .put(track("missing").apply { remove("is_stream_gated") })
                .put(track("../path")).put(track("private3").put("is_streamable",false))
                .put(track("local").put("stream",JSONObject().put("url","https://127.0.0.1/song")))
                .put(track("podcast").put("genre","Podcasts"))
                .put(track("long").put("title","Test DJ set").put("duration",3200))
            val output=JSONObject().put("data",records).put("padding","a".repeat(258000)).toString()
            Response.Builder().request(request).code(200).message("fake").protocol(Protocol.HTTP_1_1)
                .body(output.toResponseBody("application/json".toMediaType())).build()
        }.build()
        val source=MusicProvider.audius()
        val http=MusicSourceHttp(source.hosts,calls=client)
        for (term in listOf("","蓝 & Sky / 雨")) {
            val row=MusicPublicCatalog.search(http,term).single()
            assertEquals("ABCD123",row.getString("id"))
            val ticket=MusicRecording(source,row)
            val track=source.file(row)
            assertEquals(203,ticket.seconds)
            assertEquals(listOf("$cdn/full"),track.mirrors)
            assertEquals("https://art.example.invalid/small",track.artwork)
            assertFalse("signature" in ticket.summary().toString())
            assertFalse("second.example.invalid" in source.hosts)
            assertTrue("second.example.invalid" in track.deliveryHosts)
            assertTrue(runCatching { source.file(row,"https://other.example.invalid/unrelated") }.isFailure)
        }
        assertEquals(2,count)
    }

    @Test fun media3ReadsTheEntireBundledMp3AcrossAServiceFailureAndAnInterruptedMirror() {
        val app=RuntimeEnvironment.getApplication()
        val song=OpenMusic.load(app).installed.first()
        val original=app.assets.open("jimi_music/"+song.filename).use { it.readBytes() }
        val cut=original.size/3+17
        val called=mutableListOf<String>()
        val transport=OkHttpClient.Builder().addInterceptor { chain ->
            val request=chain.request()
            called.add(request.url.encodedPath)
            val response=Response.Builder().request(request).protocol(Protocol.HTTP_1_1).message("test")
            when (request.url.encodedPath) {
                "/first" -> response.code(503).body(ByteArray(0).toResponseBody()).build()
                "/replica" -> response.code(206).body(original.copyOf(cut).toResponseBody(media)).build()
                "/finish" -> {
                    assertEquals("bytes=$cut-${original.size-1}",request.header("Range"))
                    response.code(206).header("Content-Range","bytes $cut-${original.size-1}/${original.size}")
                        .body(original.copyOfRange(cut,original.size).toResponseBody(media)).build()
                }
                else -> throw AssertionError("Unexpected destination")
            }
        }.build()
        val source = MusicStream(hosts, createTransport={ MusicSourceHttp(hosts,calls=transport) },
            mirrors=listOf("$cdn/replica","$cdn/finish"))
        var frames=0
        var lastUs=0L
        val collector=object : TrackOutput by DiscardingTrackOutput() {
            override fun sampleMetadata(timeUs: Long, flags: Int, size: Int, offset: Int,
                                        cryptoData: TrackOutput.CryptoData?) {
                assertTrue(timeUs>=lastUs)
                lastUs=timeUs
                frames++
            }
        }
        val extractor=Mp3Extractor()
        try {
            val length=source.open(DataSpec.Builder().setUri("$base/first").setLength(original.size.toLong()).build())
            val input=DefaultExtractorInput(source,0,length)
            extractor.init(object : ExtractorOutput {
                override fun track(id:Int,type:Int): TrackOutput = collector
                override fun endTracks() {}
                override fun seekMap(seekMap:SeekMap) {}
            })
            val pos=PositionHolder()
            for (step in 0..50000) {
                val result=extractor.read(input,pos)
                if (result==Extractor.RESULT_END_OF_INPUT) break
                assertEquals(Extractor.RESULT_CONTINUE,result)
            }
            assertEquals(listOf("/first","/replica","/finish"),called)
            assertTrue(frames>1000)
            assertTrue(kotlin.math.abs(lastUs/1000-song.durationMs)<500)
            println("CC0 recording, frames="+frames+", last timestamp in ms="+lastUs/1000)
        } finally {
            source.close()
            extractor.release()
        }
    }

    @Test fun streamMirrorCanRecoverAfterTruncationExactlyAtTheMissingByte() {
        val calls=mutableListOf<String>()
        val client = OkHttpClient.Builder().addInterceptor { chain ->
            val request=chain.request()
            calls.add(request.url.host)
            val builder=Response.Builder().request(request).message("fake").protocol(Protocol.HTTP_1_1)
            if (request.url.host=="first.example.invalid") {
                assertEquals("bytes=0-4095",request.header("Range"))
                builder.code(206).body(bytes.copyOf(111).toResponseBody(media)).build()
            } else {
                assertNull(request.header("Cookie"))
                assertNull(request.header("Authorization"))
                assertEquals("bytes=111-4095",request.header("Range"))
                builder.code(206).header("Content-Range","bytes 111-4095/4096")
                    .body(bytes.copyOfRange(111,bytes.size).toResponseBody(media)).build()
            }
        }.build()
        val stream=MusicStream(hosts,createTransport={MusicSourceHttp(hosts,calls=client)},
            mirrors=listOf("$cdn/full"))
        val dest=ByteArray(bytes.size)
        try {
            val spec=DataSpec.Builder().setUri("$base/full").setLength(bytes.size.toLong()).build()
            assertEquals(bytes.size.toLong(),stream.open(spec))
            var total=0
            while (total<bytes.size) {
                val size=stream.read(dest,total,minOf(350,bytes.size-total))
                assertTrue(size>0)
                total+=size
            }
            assertArrayEquals(bytes,dest)
            assertEquals(-1,stream.read(dest,0,1))
            assertEquals(listOf("first.example.invalid","second.example.invalid"),calls)
        } finally { stream.close() }
    }

    @Test fun approvalPrecedesAnyRedirectAndNeverExpandsApiOrPrivateServerAccess() {
        var target="$cdn/full?opaque=no-display"
        var calls=0
        val client=OkHttpClient.Builder().addInterceptor { chain ->
            val req=chain.request()
            calls++
            val response=Response.Builder().request(req).protocol(Protocol.HTTP_1_1).message("fixture")
            if (req.url.host=="first.example.invalid") {
                response.code(302).header("Location",target).body(ByteArray(0).toResponseBody()).build()
            } else {
                assertEquals("second.example.invalid",req.url.host)
                assertNull(req.header("Authorization"))
                assertNull(req.header("Cookie"))
                assertNull(req.url.queryParameter("apiKey"))
                assertEquals("bytes=32-63",req.header("Range"))
                response.code(206).header("Content-Range","bytes 32-63/4096")
                    .body(bytes.copyOfRange(32,64).toResponseBody(media)).build()
            }
        }.build()
        val api=MusicSourceHttp(setOf("first.example.invalid"),calls=client)
        val refused=runCatching { api.open("$base/song",0) }.exceptionOrNull()
        assertTrue(refused is MusicSiteRequired)
        assertEquals("second.example.invalid",(refused as MusicSiteRequired).site)
        assertFalse(refused.toString().contains("opaque"))
        assertEquals(1,calls)
        val permitted=MusicSourceHttp(hosts,calls=client)
        permitted.open("$base/song",32,32).use { assertEquals(206,it.code) }
        assertEquals(3,calls)
        assertTrue(runCatching { permitted.read("$base/search") }.isFailure)
        val privateServer=MusicLibraryServer.from(base,"local-test")
        val personal=MusicSourceHttp(hosts,privateServer,client)
        assertTrue(runCatching { personal.open(privateServer.url("stream","id" to "1"),0) }.isFailure)
        assertEquals(5,calls)
        for (denied in listOf("http://second.example.invalid/a","https://localhost/a",
            "https://127.0.0.1/","https://[::1]/a","https://name:secret@second.example.invalid/a",
            "https://second.example.invalid:444/music","https://x.local/audio")) {
            target=denied
            val e=runCatching { permitted.open("$base/song",0) }.exceptionOrNull()
            assertTrue(e is IOException && e !is MusicSiteRequired)
        }
        target="$base/loop"
        val before=calls
        assertTrue(runCatching { permitted.open("$base/song",0) }.isFailure)
        assertEquals(4,calls-before)
    }

    @Test fun failedMirrorIsBoundedAndMarkupDoesNotReachDecoder() {
        var calls=0
        val client=OkHttpClient.Builder().addInterceptor { chain ->
            calls++
            Response.Builder().request(chain.request()).code(200).message("fixture").protocol(Protocol.HTTP_1_1)
                .body("<html>not music</html>".toResponseBody("text/html".toMediaType())).build()
        }.build()
        val stream=MusicStream(hosts,createTransport={MusicSourceHttp(hosts,calls=client)},
            mirrors=(0..12).map { "$cdn/$it" })
        try { assertTrue(runCatching { stream.open(DataSpec(Uri.parse("$base/song"))) }.isFailure) }
        finally { stream.close() }
        assertEquals(4,calls)
    }
}
