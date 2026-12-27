package com.jimi.liquidglass

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream
import java.security.MessageDigest
import java.util.zip.GZIPOutputStream

/** Small synthetic LX exports. No external file, script, provider or song. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk=[33])
class LxMusicPlaylistTest {
    private fun track(id:Any,title:String="小站",artist:String="录音员",source:String="wy") =
        JSONObject().put("name",title).put("singer",artist).put("source",source)
            .put("interval","03:12").put("meta",JSONObject().put("songId",id)
                .put("albumName","六月").put("albumId","album42"))

    private fun group(vararg songs:JSONObject) = JSONObject().put("list",JSONArray(songs.toList()))
    private fun part(vararg songs:JSONObject) = JSONObject().put("type","playListPart_v2")
        .put("data",group(*songs)).toString()
    private fun read(data:String)=LxPlaylist.read(data.byteInputStream())

    @Test fun creditsAndAlbumMatchWithoutChangingTheApprovedItemOrSourceFilter() {
        val sheet = read(part(
            track("one", "小站", "录音员、甲", source="kw"),
            track("two", "小站", "录音员、乙", source="tx")
        ))
        for (q in listOf("录音员《小站》", "小站 六月", "六月－小站")) {
            val result = sheet.matches(q, 1, setOf("tx")).single().getJSONObject("musicInfo")
            assertEquals("two", result.getString("songmid"))
            assertEquals("录音员、乙", result.getString("singer"))
        }
        assertTrue(sheet.matches("小站 七月").isEmpty())
        assertTrue(sheet.matches("《》").isEmpty())
    }
    @Test fun builtinQualityFilterRunsBeforeCountingAndLimitingWithoutChangingScriptResults() {
        val premium = Array(6) { n ->
            track("high$n", source="tx").apply {
                getJSONObject("meta").put("qualitys", JSONArray().put(JSONObject().put("type","320k")))
            }
        }
        val restricted = track("lossless", source="kg").apply {
            getJSONObject("meta").put("hash","generic")
                .put("_qualitys",JSONObject().put("flac",JSONObject().put("hash","lossless")))
        }
        val standard = track("valid", source="kg").apply {
            getJSONObject("meta").put("_qualitys",JSONObject()
                .put("320k",JSONObject().put("hash","high"))
                .put("128k",JSONObject().put("hash","standard")))
        }
        val sheet = read(part(*premium, restricted, standard, track("unknown", source="mg")))
        val sites = setOf("tx","kg","mg")
        assertEquals(mapOf("kg" to 1,"mg" to 1), sheet.builtinCounts(sites))
        val builtIn = sheet.matches("小站",6,sites,builtin=true)
        assertEquals(listOf("valid","unknown"), builtIn.map { it.getJSONObject("musicInfo").getString("songmid") })
        val custom = sheet.matches("小站",9,sites)
        assertEquals(9,custom.size)
        assertTrue(custom.first().getJSONObject("musicInfo").getJSONObject("_types").has("320k"))
        assertTrue(custom[6].getJSONObject("musicInfo").getJSONObject("_types").has("flac"))
    }

    private fun gzip(data:String,paddingBlocks:Int=0):ByteArray {
        val bytes=ByteArrayOutputStream()
        GZIPOutputStream(bytes).use { zip ->
            zip.write(data.toByteArray())
            val spaces=ByteArray(8192){32}
            repeat(paddingBlocks) { zip.write(spaces) }
        }
        return bytes.toByteArray()
    }

    @Test fun gzipAndPlainKeepDistinctOriginalHashesAndHandleMultipleLists() {
        val first=track(7)
        val second=track(8,"小站 (Live)")
        val data=JSONObject().put("data",JSONArray().put(group(first)).put(group(first,second)))
            .put("type","playList_v2").toString()
        val raw=gzip(data)
        val lx=LxPlaylist.read(raw.inputStream())
        assertEquals(2,lx.size)
        assertEquals(MessageDigest.getInstance("SHA-256").digest(raw).joinToString(""){"%02x".format(it)},lx.digest)
        assertNotEquals(lx.digest,read(data).digest)
        val song=lx.matches("录音员小站").first().getJSONObject("musicInfo")
        assertEquals("小站",song.getString("name"))
        assertEquals(7,song.getInt("songmid"))
        assertEquals("03:12",song.getString("interval"))
        assertEquals("album42",song.getString("albumId"))
        assertEquals("六月",song.getString("albumName"))
        song.put("name","changed")
        assertEquals("小站",lx.matches("小站").first().getJSONObject("musicInfo").getString("name"))
    }

    @Test fun sourceFilterPrecedesLimitAndVersionsAreNotMerged() {
        val rows=Array(10) { track(it,"曲目 (Live)",source="kw") }
        val sheet=read(part(*rows,track("a","曲目",source="tx"),track("b","曲目",source="tx"),
            track(9,"曲目 伴奏",source="kg")))
        val results=sheet.matches("《曲目》 录音员",2)
        assertEquals(listOf("a","b"),results.map {it.getJSONObject("musicInfo").getString("songmid")})
        assertEquals(1,sheet.matches("录音员曲目",1,setOf("kg")).size)
        assertEquals("kg",sheet.matches("曲目",1,setOf("kg")).single().getString("source"))
        assertEquals(8,sheet.matches("曲目").size)
        assertEquals("kw",sheet.matches("曲目 live",1).single().getString("source"))
        assertTrue(sheet.matches("曲目",1,emptySet()).isEmpty())
        assertTrue(sheet.matches("曲目",0).isEmpty())
        assertTrue(sheet.matches("未知歌曲").isEmpty())
        assertTrue(sheet.matches("  ").isEmpty())
    }

    @Test fun identifiersAreSourceScopedAndNoPathOrImportedCodeIsForwarded() {
        val local=track("file:///sdcard/private/private.mp3","本地曲",source="local")
            .put("id","local_private").put("filePath","/sdcard/private")
        local.getJSONObject("meta").put("filePath","/sdcard/private").put("picUrl","https://private.invalid/pic")
        val kg=track("001",source="kg").put("cookie","private").put("script","private")
        kg.getJSONObject("meta").put("hash","aa12").put("albumAudioId",123)
            .put("qualitys",JSONArray().put(JSONObject().put("type","128k").put("hash","aa33")
                .put("size","3.4M").put("url","https://private.invalid")))
            .put("_qualitys",JSONObject().put("flac32bit",JSONObject().put("hash","bb44")))
            .put("strMediaMid","private").put("toggleMusicInfo",track("private"))
        val tx=track("S01",source="tx")
        tx.getJSONObject("meta").put("id",500).put("albumMid","A1").put("strMediaMid","AA55").put("hash","private")
        val mg=track(321,source="mg")
        mg.getJSONObject("meta").put("copyrightId","M123").put("lrcUrl","https://private.invalid/lrc")
        val sheet=read(part(kg,tx,mg,local))
        val matches=sheet.matches("录音员")
        assertEquals(4,matches.size)
        assertFalse(matches.toString().contains("private"))
        fun record(source:String)=matches.single{it.getString("source")==source}.getJSONObject("musicInfo")
        assertEquals("local-4",record("local").getString("songmid"))
        assertFalse(record("local").has("filePath"))
        assertEquals("001",record("kg").getString("songmid"))
        assertEquals("aa12",record("kg").getString("hash"))
        assertEquals("aa33",record("kg").getJSONArray("types").getJSONObject(0).getString("hash"))
        assertEquals("bb44",record("kg").getJSONObject("_types").getJSONObject("flac24bit").getString("hash"))
        assertEquals(500,record("tx").getInt("songId"))
        assertEquals("AA55",record("tx").getString("strMediaMid"))
        assertEquals("M123",record("mg").getString("copyrightId"))
    }

    @Test fun oldSinglePlaylistAndBadEntries() {
        val old=JSONObject().put("name","Ｅｃｈｏ").put("singer","Studio Test")
            .put("source","kw").put("songmid","a-b").put("img","private")
            .put("types",JSONArray().put(JSONObject().put("type","320k").put("size","14MB")))
        val list=group(old,track(5,"https://private.invalid"),track(6,"C:\\private\\demo.mp3"),
            track(13,"C:/private/song.flac"),track(14,"ｈｔｔｐｓ：／／private.invalid"),
            track(7,source="bad"),track("https://private.invalid"),track(11,"<script>private</script>"),
            track(12).put("freeTrialInfo",JSONObject()),track(13).put("is_streamable",false))
        val legacy=JSONObject().put("type","playListPart").put("data",list).toString()
        for (json in listOf(legacy,list.toString())) {
            val sheet=read(json)
            assertEquals("Unexpected rows: "+sheet.matches("录音员"),1,sheet.size)
            val row=sheet.matches("echo studio test").single()
            assertFalse(row.toString().contains("private"))
            assertEquals("320k",row.getJSONObject("musicInfo").getJSONArray("types").getJSONObject(0).getString("type"))
        }
    }

    @Test fun rejectBackupsMalformedOrOversizeDocumentsWithoutPartialOutput() {
        val json=part(track("s"))
        val huge=JSONObject().put("type","playListPart_v2")
            .put("data",JSONObject().put("list",JSONArray().apply{repeat(5001){put(1)}}))
        val deep=json.dropLast(1)+",\"untrusted\":"+"[".repeat(32)+"1"+"]".repeat(32)+"}"
        for ((index,bytes) in listOf(
            "module.exports={private:true}".toByteArray(),json.replace("playListPart_v2","allData_v2").toByteArray(),
            json.dropLast(2).toByteArray(),(json+" private").toByteArray(),deep.toByteArray(),huge.toString().toByteArray(),
            gzip(json).dropLast(3).toByteArray(),gzip(json)+"private".toByteArray(),gzip(json,2048)).withIndex()) {
            val failure=runCatching { LxPlaylist.read(bytes.inputStream()) }.exceptionOrNull()
            assertTrue("Incorrect rejection at fixture $index",failure is IOException)
            assertFalse(failure.toString().contains("private"))
        }
        // Endless whitespace must fail without allocating a whole input buffer.
        var readCount=0
        val endless=object:InputStream() {
            override fun read():Int=throw AssertionError("unbuffered read")
            override fun read(b:ByteArray,off:Int,len:Int):Int {
                b.fill(32,off,off+len)
                readCount+=len
                check(readCount<=4*1024*1024+1)
                return len
            }
        }
        assertTrue(runCatching { LxPlaylist.read(endless) }.exceptionOrNull() is IOException)
        assertEquals(4*1024*1024+1,readCount)
    }
}
