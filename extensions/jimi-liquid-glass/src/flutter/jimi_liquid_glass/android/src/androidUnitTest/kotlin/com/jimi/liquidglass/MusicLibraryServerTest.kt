package com.jimi.liquidglass

import android.net.Uri
import androidx.media3.datasource.DataSpec
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.ByteOrder
import javax.crypto.KeyGenerator

/** No external connection. A first application interceptor serves metadata
 * and a one-second, mono PCM silence fixture, including range replies. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33])
@androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)
class MusicLibraryServerTest {
    private val sample = "synthetic%+value"
    private val server = MusicLibraryServer.from("https://collection.example.invalid/media/rest/",sample)

    @Test fun olderServerCanProvideMatchingLyricsWithoutChangingOriginOrIgnoringDenial() {
        var firstCode = 404
        var returnedTitle = "测试 & 录音"
        var fallbackCalls = 0
        val client = OkHttpClient.Builder().addInterceptor { chain ->
            val req = chain.request()
            assertEquals(server.host, req.url.host)
            assertEquals(sample, req.url.queryParameter("apiKey"))
            val legacy = req.url.pathSegments.last() == "getLyrics"
            val lyrics = JSONObject().put("title",returnedTitle).put("artist","合成测试")
                .put("value","[00:01.00]测试用例")
            if (legacy) {
                fallbackCalls++
                assertEquals("测试 & 录音",req.url.queryParameter("title"))
                assertEquals("合成测试",req.url.queryParameter("artist"))
            }
            val reply = JSONObject().put("subsonic-response",JSONObject()
                .put("status","ok").put("lyrics",lyrics))
            Response.Builder().protocol(Protocol.HTTP_1_1).request(req).message("fixture")
                .code(if (legacy) 200 else firstCode)
                .body(reply.toString().toResponseBody("application/json".toMediaType())).build()
        }.build()
        fun load() = server.lyrics(MusicSourceHttp(server.hosts, server, client),
            "recording-id","测试 & 录音","合成测试")
        assertEquals("[00:01.00]测试用例",load())
        returnedTitle += " (Live)"
        assertEquals("",load())
        firstCode = 403
        assertTrue(runCatching { load() }.exceptionOrNull() is IOException)
        assertEquals(2,fallbackCalls)
    }
    private val reply = """{"subsonic-response":{"status":"ok","searchResult3":{"song":[
        {"id":"a&b","title":"测试片段","artist":"测试员","coverArt":"art/1","duration":1},
        {"id":"a&b","title":"重复值"},{"id":"b","title":"视频","isVideo":true},{"title":"坏数据"}]}}}"""

    @Test fun connectSearchLyricsAndRangeReadUseOnlyTheSelectedServer() {
        val audio = ByteBuffer.allocate(16044).order(ByteOrder.LITTLE_ENDIAN)
            .put("RIFF".toByteArray()).putInt(16036).put("WAVEfmt ".toByteArray()).putInt(16)
            .putShort(1).putShort(1).putInt(8000).putInt(16000).putShort(2).putShort(16)
            .put("data".toByteArray()).putInt(16000).array()
        val calls = mutableListOf<String>()
        val fake = OkHttpClient.Builder().addInterceptor { chain ->
            val request = chain.request()
            val url = request.url
            assertEquals("collection.example.invalid",url.host)
            assertEquals(sample,url.queryParameter("apiKey"))
            assertNull(url.queryParameter("p"))
            assertNull(url.queryParameter("u"))
            val method = url.encodedPath.removePrefix("/media/rest/")
            calls.add(method)
            val response = Response.Builder().request(request).message("test").code(200).protocol(Protocol.HTTP_1_1)
            if (method == "stream") {
                assertEquals("a&b",url.queryParameter("id"))
                val range = request.header("Range")
                val body = if (range == null) audio else {
                    assertEquals("bytes=44-75",range)
                    response.code(206)
                    audio.copyOfRange(44,76)
                }
                response.body(body.toResponseBody("audio/wav".toMediaType())).build()
            } else {
                val payload = when(method) {
                    "ping" -> """{"subsonic-response":{"status":"ok"}}"""
                    "search3" -> {
                        assertEquals("测试 & 你好",url.queryParameter("query"))
                        reply
                    }
                    "getLyricsBySongId" -> """{"subsonic-response":{"status":"ok","lyricsList":{"structuredLyrics":[
                        {"synced":false,"line":[{"value":"测试原文"}]},
                        {"synced":true,"offset":80,"line":[{"start":501,"value":"测试一"},{"start":901,"value":"第二行"}]}]}}}"""
                    else -> throw AssertionError(method)
                }
                response.body(payload.toResponseBody("application/json".toMediaType())).build()
            }
        }.build()
        fun source() = MusicSourceHttp(server.hosts,server,fake)
        server.ping(source())
        val items = server.search(source(),"测试 & 你好")
        assertEquals(1,items.size)
        val provider = MusicProvider.library(server)
        val track = provider.file(items.single())
        assertFalse(track.toString().contains("apiKey"))
        assertFalse(provider.summary().toString().contains(sample))
        assertEquals("a&b",track.songId)
        val stream = MusicStream(server.hosts,server,::source)
        try {
            assertEquals(16044L,stream.open(DataSpec(track.uri)))
            val actual = ByteArray(audio.size)
            var total = 0
            while (total < actual.size) {
                val count = stream.read(actual,total, minOf(300,actual.size-total))
                assertTrue(count > 0)
                total += count
            }
            assertArrayEquals(audio,actual)
            assertEquals(-1,stream.read(ByteArray(1),0,1))
        } finally { stream.close() }
        try {
            assertEquals(32L,stream.open(DataSpec.Builder().setUri(track.uri).setPosition(44).setLength(32).build()))
            assertEquals(32,stream.read(ByteArray(128),0,128))
            assertEquals(-1,stream.read(ByteArray(128),0,128))
        } finally { stream.close() }
        val lyrics = server.lyrics(source(),track.songId)
        assertEquals("[offset:80]\n[00:00.501]测试一\n[00:00.901]第二行\n",lyrics)
        assertEquals(listOf("ping","search3","stream","stream","getLyricsBySongId"),calls)
    }

    @Test fun rejectInvalidTargetsAndServiceErrorsWithoutLeakingCredentials() {
        for (target in listOf("http://media.example.invalid","https://127.0.0.1/",
            "https://alpha.example.invalid:8000","https://user:pwd@alpha.example.invalid",
            "https://alpha.example.invalid?apiKey=other")) {
            assertTrue(runCatching { MusicLibraryServer.from(target,sample) }.isFailure)
        }
        for (target in listOf("https://other.example.invalid/media/rest/stream",
            "https://collection.example.invalid/media/rest/stream?apiKey=extra",
            "https://collection.example.invalid/media/rest/deleteUser")) {
            assertTrue(runCatching { server.authorize(target.toHttpUrl()) }.isFailure)
        }
        val bad = """{"subsonic-response":{"status":"failed","error":{"message":"$sample"}}}"""
        val error=runCatching { server.parseSearch(bad) }.exceptionOrNull()
        assertTrue(error is IOException)
        assertFalse(error.toString().contains(sample))
        val denied = OkHttpClient.Builder().addInterceptor { throw IOException("offline") }.build()
        assertTrue(runCatching { server.ping(MusicSourceHttp(server.hosts,server,denied)) }.isFailure)
    }

    @Test fun settingsAreAccountBoundAndRestoreOnlyTheChosenEndpoint() {
        val key = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()
        val vault = LibraryVault(MusicDocuments.key("a"),key)
        val stored = server.seal(vault)
        assertFalse(stored.contains(sample))
        val restored = vault.open(stored)
        assertEquals(server.host,restored.host)
        assertEquals(server.id,restored.id)
        assertEquals(sample,restored.authorize(restored.url("ping").toHttpUrl()).queryParameter("apiKey"))
        assertTrue(runCatching { LibraryVault(MusicDocuments.key("b"),key).open(stored) }.isFailure)
    }

    @Test fun untimedLyricsRemainUntimed() {
        val plain = JSONObject("""{"lyricsList":{"structuredLyrics":[{"synced":false,"line":[{"value":"仅文字"}]}]}}""")
        assertEquals("仅文字\n",MusicLibraryServer.parseLyrics(plain))
        assertEquals("",MusicLibraryServer.parseLyrics(JSONObject()))
    }
}
