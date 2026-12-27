package com.jimi.liquidglass

import okhttp3.MediaType.Companion.toMediaType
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
import org.robolectric.annotation.Config
import java.io.IOException

/** Synthetic catalogue replies. No remote metadata or media is requested. */
@Config(sdk = [33])
@RunWith(RobolectricTestRunner::class)
class MusicCatalogRetryTest {
    private val queries = mutableListOf<String?>()
    private fun track(id: String, title: String = "远航", artist: String = "音乐小组") =
        JSONObject().put("id", id).put("title", title)
            .put("user", JSONObject().put("name", artist)).put("duration", 204)
            .put("is_streamable", true).put("is_stream_gated", false)
            .put("access", JSONObject().put("stream", true)).put("is_available", true)
            .put("stream", JSONObject().put("url", "https://media.example.invalid/$id"))

    private fun search(query: String, reply: (String?) -> List<JSONObject>): List<String> {
        val client = OkHttpClient.Builder().addInterceptor { chain ->
            val request = chain.request()
            assertEquals("GET", request.method)
            assertEquals(MusicPublicCatalog.HOST, request.url.host)
            assertEquals("https", request.url.scheme)
            assertEquals("application/json", request.header("Accept"))
            assertNull(request.header("Authorization"))
            assertNull(request.header("Cookie"))
            val term = request.url.queryParameter("query")
            assertEquals(setOf("app_name", "limit", if (term == null) "time" else "query"),
                request.url.queryParameterNames)
            queries.add(term)
            val data = JSONObject().put("data", JSONArray(reply(term)))
            Response.Builder().request(request).code(200).message("fixture")
                .protocol(Protocol.HTTP_1_1)
                .body(data.toString().toResponseBody("application/json".toMediaType())).build()
        }.build()
        val http = MusicSourceHttp(setOf(MusicPublicCatalog.HOST), calls = client)
        return MusicPublicCatalog.search(http, query).map { it.getString("id") }
    }

    @Test fun combinedTitleAndArtistCanMatchOnSecondPageWithoutWeakeningAccess() {
        val ids = search("远航 音乐小组") { term ->
            if (term != "远航") emptyList() else listOf(
                track("ok"), track("ok"), track("locked").put("is_stream_gated", true),
                track("denied").put("access", JSONObject().put("stream", false)),
                track("preview").put("stream", JSONObject.NULL),
                track("protected").put("allowed_api_keys", JSONArray(listOf("private"))))
        }
        assertEquals(listOf("远航 音乐小组", "远航"), queries)
        assertEquals(listOf("ok"), ids)
    }

    @Test fun fullFirstPageCannotDisplaceTheOnlyMatchingCandidate() {
        val ids = search("音乐小组 远航") { term ->
            if (term == "远航") listOf(track("match")) else List(40) { track("other$it", title = "别的歌") }
        }
        assertEquals(listOf("音乐小组 远航", "远航"), queries)
        assertTrue("match" in ids)
    }

    @Test fun keepFirstPageIfSecondKeywordFails() {
        val ids = search("音乐小组 远航") { term ->
            if (term == "远航") throw IOException("offline")
            listOf(track("prior", title = "其他"))
        }
        assertEquals(listOf("音乐小组 远航", "远航"), queries)
        assertEquals(listOf("prior"), ids)
    }

    @Test fun noRetryForMatchTrendAmbiguousInputOrError() {
        search("远航 音乐小组") { listOf(track("ok")) }
        search("") { emptyList() }
        search("蓝 & Sky / 雨") { emptyList() }
        val failure = runCatching { search("歌手 星辰") { throw IOException("offline") } }
        assertTrue(failure.exceptionOrNull() is IOException)
        assertEquals(listOf("远航 音乐小组", null, "蓝 & Sky / 雨", "歌手 星辰"), queries)
    }

    @Test fun fullWidthTextGetsOneNormalizedAttemptEvenWhenBothPagesAreEmpty() {
        assertTrue(search("ＡＢＣ") { emptyList() }.isEmpty())
        assertEquals(listOf("ＡＢＣ", "ABC"), queries)
    }

    @Test fun traditionalTitleTriesSimplifiedSpellingOnlyAfterAMiss() {
        val ids = search("遠航") { if (it == "远航") listOf(track("same")) else emptyList() }
        assertEquals(listOf("遠航", "远航"), queries)
        assertEquals(listOf("same"), ids)
    }

    @Test fun simplifiedTitleCanMatchAnExclusivelyTraditionalEntry() {
        val ids = search("远航") { if (it == "遠航") listOf(track("ok",title="遠航")) else emptyList() }
        assertEquals(listOf("远航","遠航"), queries)
        assertEquals(listOf("ok"), ids)
    }
}
