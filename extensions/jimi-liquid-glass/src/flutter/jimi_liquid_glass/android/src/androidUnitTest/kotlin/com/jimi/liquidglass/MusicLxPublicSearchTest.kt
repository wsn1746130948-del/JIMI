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

/** No external catalogue, playback, credentials or real recordings. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk=[33])
class MusicLxPublicSearchTest {
    private fun row(n: Int = 1, title: String = "纸页", artist: String = "录音组") =
        JSONObject().put("OriSongName",title).put("SingerName",artist)
            .put("Suffix","").put("AlbumName","测试集")
            .put("Audioid",n).put("AlbumID","35").put("FileHash",n.toString(16).padStart(32,'0'))
            .put("ExtName","mp3").put("Bitrate",128).put("Duration",193).put("FileSize",3088000)
            .put("Privilege",0).put("PayType",0).put("Price",0).put("Publish",1).put("FailProcess",0)

    private fun page(vararg rows: JSONObject) = JSONObject().put("status",1).put("error_code",0)
        .put("data",JSONObject().put("lists",JSONArray(rows.toList())))

    private fun candidates(vararg rows: JSONObject, query: String = "纸页") =
        LxPublicSearch.parse(page(*rows).toString(),query)

    @Test fun exactCreditsLeadAndOnlyMetadataCrossesIntoTheResolver() {
        val item = row(2,"<em>纸页</em>","<em>录音组</em>")
            .put("FileUrl","https://secret.invalid/file.mp3").put("token","private")
            .put("lyrics","private").put("HQFileHash","private")
        val items = candidates(row(1,"纸页的另一个版本"),item,row(3,"无关内容"),query="录音组 纸页")
        assertEquals(2,items.length())
        val first = items.getJSONObject(0)
        assertEquals("kg",first.getString("source"))
        val info = first.getJSONObject("musicInfo")
        assertEquals("纸页",info.getString("name"))
        assertEquals("录音组",info.getString("singer"))
        assertEquals("2",info.getString("songmid"))
        assertEquals("03:13",info.getString("interval"))
        assertEquals("35",info.getString("albumId"))
        assertEquals(1,info.getJSONArray("types").length())
        assertEquals(item.getString("FileHash"),info.getJSONObject("_types").getJSONObject("128k").getString("hash"))
        assertFalse(items.toString().contains("private") || items.toString().contains("https://"))
        assertTrue(LxMusicSource.resolved(items,JSONArray()).isEmpty())
        val approved = JSONArray().put(JSONObject().put("index",0).put("url","https://demo.example.invalid/audio.mp3"))
        assertEquals(193,LxMusicSource.resolved(items,approved).single().getInt("duration"))
        assertEquals(1,candidates(item,query="纸页录音组").length())
    }

    @Test fun missingOrRestrictedFlagsAndInvalidAudioNeverBecomeCandidates() {
        for (property in listOf("Privilege","PayType","Price","Publish","FailProcess","FileHash",
            "ExtName","Bitrate","Audioid","AlbumID","Duration","FileSize","OriSongName","SingerName")) {
            assertEquals(property,0,candidates(row().apply { remove(property) }).length())
        }
        for ((field,value) in listOf("Privilege" to 8,"PayType" to 1,"Price" to 0.5,
            "Publish" to 0,"FailProcess" to 4,"Privilege" to "bad","Price" to JSONObject.NULL,
            "isPreview" to true,"IsTrial" to 1,"freeTrialInfo" to JSONObject(),"ExtName" to "mp4",
            "IsVideo" to 1,"is_available" to 0,"access" to JSONObject().put("stream",false),
            "Bitrate" to 320,"Duration" to 0,"FileSize" to 0,"FileHash" to "not-a-hash",
            "AlbumID" to "1#token","OriSongName" to "纸页https://private.invalid/")) {
            assertEquals(field,0,candidates(row().put(field,value)).length())
        }
        for (p in listOf(page(row()).put("error_code",5),page(row()).put("status",0),JSONObject())) {
            assertEquals(0,LxPublicSearch.parse(p.toString(),"纸页").length())
        }
        assertEquals(0,LxPublicSearch.parse("malformed","纸页").length())
    }

    @Test fun groupsAreCheckedIndependentlyAndRankedBeforeTheFourItemLimit() {
        val group = JSONArray().put(row(9).put("PayType",1))
            .put(row(11).apply { remove("Price") })
            .put(row(12,"无关录音").put("AlbumName","纸页"))
            .put(row(13).put("Suffix","Live"))
        val main = row(10).put("Grp",group)
        val items = candidates(main,main,row(14).put("FileHash",main.getString("FileHash").uppercase()))
        assertEquals(2,items.length())
        assertEquals("纸页 (Live)",items.getJSONObject(1).getJSONObject("musicInfo").getString("name"))
        val many = Array(10) { row(it+1,"纸页与装订") }
        val ranked = candidates(*many,row(20))
        assertEquals(4,ranked.length())
        assertEquals("20",ranked.getJSONObject(0).getJSONObject("musicInfo").getString("songmid"))
    }

    @Test fun onlyExplicitEncodedMetadataQueryUsesThePinnedPublicEndpoint() {
        var calls = 0
        val query = "纸页 & 小组+1 #2"
        val client = OkHttpClient.Builder().addInterceptor { chain ->
            val request = chain.request()
            calls++
            assertEquals("GET",request.method)
            assertTrue(request.url.isHttps)
            assertEquals("songsearch.kugou.com",request.url.host)
            assertEquals("/song_search_v2",request.url.encodedPath)
            assertNull(request.header("Authorization"))
            assertNull(request.header("Cookie"))
            val params = mapOf("keyword" to query,"page" to "1","pagesize" to "16","userid" to "0",
                "clientver" to "","platform" to "WebFilter","filter" to "2","iscorrection" to "1")
            assertEquals(params.keys,request.url.queryParameterNames)
            for ((key,value) in params) assertEquals(value,request.url.queryParameter(key))
            val data = page(row(title=query)).toString()
            Response.Builder().request(request).protocol(Protocol.HTTP_1_1).code(200).message("fixture")
                .body(data.toResponseBody("application/json".toMediaType())).build()
        }.build()
        val http = MusicSourceHttp(setOf(LxPublicSearch.HOST), calls=client)
        for (text in listOf("","《》","a".repeat(121),"test\nvalue")) {
            assertEquals(0,LxPublicSearch.search(http,text).length())
        }
        assertEquals(0,calls)
        assertEquals(1,LxPublicSearch.search(http,query).length())
        assertEquals(1,calls)
    }
}
