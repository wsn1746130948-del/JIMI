package com.jimi.liquidglass

import android.util.JsonReader
import android.util.JsonToken
import okio.Buffer
import okio.ForwardingSource
import okio.GzipSource
import okio.HashingSource
import okio.Source
import okio.buffer
import okio.source
import org.json.JSONArray
import org.json.JSONObject
import java.io.FilterReader
import java.io.IOException
import java.io.InputStream
import java.io.InputStreamReader
import java.nio.charset.CodingErrorAction
import java.text.Normalizer

/**
 * Only a user-selected LX playlist, never an application backup or executable source.
 * LX Desktop saveLxConfigFile uses GZIP(JSON), and toOldMusicInfo exposes flattened
 * fields to an API. Read only those fields that identify a recording. A local LX
 * songId is a filesystem path, so it must not become an identifier outside LX.
 */
internal class LxPlaylist private constructor(
    val digest: String,
    private val songs: List<Entry>,
    val typedExport: Boolean,
) {
    val size get() = songs.size
    val availableSources = songs.mapTo(linkedSetOf()) { it.source }
    fun builtinCounts(platforms: Set<String>): Map<String, Int> = songs.asSequence()
        .filter { it.source in platforms && it.builtinReady }
        .groupingBy { it.source }.eachCount()

    companion object {
        private const val MAX_RAW = 4L * 1024 * 1024
        private const val MAX_JSON = 16L * 1024 * 1024
        private const val MAX_TRACKS = 5000
        private val sources = setOf("kw","kg","tx","wy","mg","local")
        private val qualities = setOf("128k","320k","flac","flac24bit")
        private val identifier = Regex("[a-zA-Z0-9_-]{1,128}")
        private val sizeLabel = Regex("""\d{1,8}(?:\.\d{1,4})?\s*(?:[kmg]i?b?|b)?""", RegexOption.IGNORE_CASE)
        private val interval = Regex("""(?:[0-9]{1,3}|[0-9]{1,2}:[0-5][0-9]):[0-5][0-9]""")
        private val unsafe = Regex(
            """[\\<>]|://|(?:https?|content|file|javascript|data|intent):|%(?:2f|5c|3a)|(?:^|[\s(])(?:www\.|[a-z]:/|(?:\.\.?)?/\S)|\b(?:cookie|authorization|token|api[_-]?key|password|bearer)\s*[:= ]|[\p{Cc}\p{Cf}]""",
            RegexOption.IGNORE_CASE
        )
        private val version = Regex(
            """\b(?:live|cover|remix|karaoke|instrumental|demo|acoustic|remaster(?:ed)?|sped up|slowed)\b|现场|現場|翻唱|演唱[会會]|伴奏|清唱|重制|重製|纯音乐|純音樂|钢琴版|鋼琴版""",
            RegexOption.IGNORE_CASE
        )

        // Count the original bytes before decoding so the persisted identity
        // changes even when only gzip metadata changes. GzipSource verifies CRC
        // and rejects data after the member. No partial results on failure.
        fun read(input: InputStream): LxPlaylist {
            try {
                val hash = HashingSource.sha256(Bounded(input.source(),MAX_RAW))
                hash.buffer().use { raw ->
                    val compressed = raw.request(2) && raw.buffer[0]==0x1f.toByte() && raw.buffer[1]==0x8b.toByte()
                    val source = if (compressed) GzipSource(raw) else raw
                    val decoder = Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                        .onUnmappableCharacter(CodingErrorAction.REPORT)
                    val data = Bounded(source,MAX_JSON)
                    val (songs,typed) = JsonReader(CheckedText(InputStreamReader(data.buffer().inputStream(),decoder))).use { reader ->
                        val parser = Parser(reader)
                        val result = parser.parse()
                        // JsonReader treats EOFException after a valid root as a normal
                        // EOF, even when it came from a truncated gzip trailer. Only
                        // accept a clean end after GzipSource verified both CRC and size.
                        require(reader.peek()==JsonToken.END_DOCUMENT && data.complete && result.isNotEmpty())
                        result to parser.typedExport
                    }
                    return LxPlaylist(hash.hash.hex(),songs,typed)
                }
            } catch (_: Exception) {
                // Android JSON errors can include values and private path fragments.
                throw IOException("LX 歌单不可读、超过限制或没有可用曲目")
            }
        }
    }

    /** Filter source grants before selecting the best rows. Export order is
     * the tiebreaker. A match never mutates the retained metadata. */
    fun matches(query: String, limit: Int = 8, sources: Set<String>? = null,
                builtin: Boolean = false): List<JSONObject> {
        if (limit<=0 || query.length !in 1..120 || sources?.isEmpty()==true) return emptyList()
        val lookup = MusicPlaylistQuery(query)
        val words = lookup.words
        if (words.isEmpty()) return emptyList()
        val key = lookup.key
        val special = version.containsMatchIn(query)
        val count = minOf(40,limit)
        val bins = Array(8) { ArrayList<Entry>() }
        for (item in songs) {
            if (sources!=null && item.source !in sources) continue
            if (builtin && !item.builtinReady) continue
            val rank = when {
                item.titleKey==key || lookup.pair(item.titleKey,item.artistKey) -> 0
                item.artistKey==key -> 1
                words.all { it in item.titleKey || it in item.artistKey } -> 2
                key.startsWith(item.artistKey) && item.artistKey.isNotEmpty() &&
                    item.titleKey.startsWith(key.removePrefix(item.artistKey)) -> 3
                item.albumKey.isNotEmpty() && words.all {
                    it in item.titleKey || it in item.artistKey || it in item.albumKey
                } -> 3
                else -> continue
            }
            val bucket = bins[rank+if (!special && item.alternate) 4 else 0]
            if (bucket.size<count) bucket.add(item)
        }
        return bins.asSequence().flatten().take(count).map(Entry::export).toList()
    }

    private class Bounded(source: Source, private var remaining: Long) : ForwardingSource(source) {
        var complete=false
            private set

        override fun read(sink: Buffer, byteCount: Long): Long {
            if (Thread.currentThread().isInterrupted) throw IOException()
            val n = super.read(sink,minOf(byteCount,remaining+1))
            if (n == -1L) complete=true
            if (n>remaining) throw IOException()
            if (n>0) remaining-=n
            return n
        }
    }

    // JsonReader.skipValue() must also be bounded for untrusted ignored
    // properties. This guard counts raw UTF-16 units, not decoded escapes.
    private class CheckedText(reader: InputStreamReader) : FilterReader(reader) {
        private var depth=0
        private var quoted=false
        private var escaped=false
        private var length=0
        override fun read(buffer: CharArray, offset: Int, count: Int): Int {
            val n=super.read(buffer,offset,count)
            for (i in offset until offset+n) {
                val ch=buffer[i]
                if (quoted) {
                    require(++length<=65536)
                    if (escaped) escaped=false
                    else if (ch=='\\') escaped=true
                    else if (ch=='"') quoted=false
                } else when (ch) {
                    '"' -> { quoted=true; length=0 }
                    '[','{' -> require(++depth<=24)
                    ']','}' -> require(--depth>=0)
                }
            }
            return n
        }
    }

    private data class Quality(val type:String,val size:String?,val hash:String?)
    private data class Entry(
        val source:String, val name:String, val singer:String, val songmid:Any,
        val duration:String?, val album:String, val ids:Map<String,Any>, val formats:List<Quality>,
    ) {
        val titleKey=MusicPlaylistQuery.fold(name)
        val artistKey=MusicPlaylistQuery.fold(singer)
        val albumKey=MusicPlaylistQuery.fold(album)
        // The embedded adapter advertises only 128k. The sandbox accepts an
        // unspecified quality, but rejects any explicit list without 128k.
        // Filter before counting or taking six results, never for user JS.
        val builtinReady: Boolean
            get() {
                val standard = formats.firstOrNull { it.type == "128k" }
                if (formats.isNotEmpty() && standard == null) return false
                return source != "kg" || ids["hash"] != null || standard?.hash != null
            }
        val alternate=version.containsMatchIn(name) || version.containsMatchIn(album)

        fun export(): JSONObject {
            val types=JSONArray()
            val byType=JSONObject()
            for (format in formats) {
                fun fields() = JSONObject().put("size",format.size ?: JSONObject.NULL)
                    .apply { if (source=="kg" && format.hash!=null) put("hash",format.hash) }
                types.put(fields().put("type",format.type))
                byType.put(format.type,fields())
            }
            val info=JSONObject().put("name",name).put("singer",singer).put("source",source)
                .put("songmid",songmid).put("albumName",album).put("interval",duration ?: JSONObject.NULL)
                .put("types",types).put("_types",byType)
            for ((key,value) in ids) info.put(key,value)
            return JSONObject().put("source",source).put("musicInfo",info)
        }
    }

    private class Parser(private val input: JsonReader) {
        private val entries=linkedSetOf<Entry>()
        var typedExport = false
            private set
        private var total=0

        fun parse(): List<Entry> {
            var type:String?=null
            var single:Boolean?=null
            var plain=false
            input.beginObject()
            while (input.hasNext()) when (input.nextName()) {
                "type" -> { require(type==null);type=input.nextString() }
                "data" -> {
                    require(single==null)
                    single=input.peek()==JsonToken.BEGIN_OBJECT
                    if (single) playlist() else {
                        input.beginArray()
                        var groups=0
                        while(input.hasNext()) { require(++groups<=256);playlist() }
                        input.endArray()
                    }
                }
                "list" -> { require(single==null);single=true;plain=true;tracks() }
                else -> input.skipValue()
            }
            input.endObject()
            require(when {
                plain -> type==null
                single==true -> type=="playListPart_v2" || type=="playListPart" || type=="defautlList"
                single==false -> type=="playList_v2" || type=="playList"
                else -> false
            })
            typedExport = !plain
            return entries.toList()
        }

        private fun playlist() {
            var found=false
            input.beginObject()
            while(input.hasNext()) {
                if(input.nextName()=="list") { require(!found);found=true;tracks() }
                else input.skipValue()
            }
            input.endObject()
            require(found)
        }

        private fun tracks() {
            input.beginArray()
            while(input.hasNext()) {
                require(++total<=MAX_TRACKS)
                if(input.peek()!=JsonToken.BEGIN_OBJECT) input.skipValue()
                else track()?.let(entries::add)
            }
            input.endArray()
        }

        private fun text(max: Int=180): String? {
            if (input.peek()!=JsonToken.STRING) { input.skipValue();return null }
            val value=input.nextString().trim()
            return value.takeIf {
                it.length in 1..max && !unsafe.containsMatchIn(Normalizer.normalize(it,Normalizer.Form.NFKC))
            }
        }

        private fun id(): Any? {
            val numeric=input.peek()==JsonToken.NUMBER
            if (!numeric && input.peek()!=JsonToken.STRING) { input.skipValue();return null }
            val value=input.nextString()
            if (!identifier.matches(value)) return null
            if (numeric) return value.toLongOrNull()?.takeIf { it>=0 }
            return value
        }

        private fun formats(map:Boolean, results:MutableMap<String,Quality>) {
            if (input.peek()!=(if(map) JsonToken.BEGIN_OBJECT else JsonToken.BEGIN_ARRAY)) {
                input.skipValue()
                return
            }
            if (map) input.beginObject() else input.beginArray()
            var n=0
            while(input.hasNext()) {
                var type=if (map) input.nextName() else null
                if (++n>12 || input.peek()!=JsonToken.BEGIN_OBJECT) { input.skipValue();continue }
                var size:String?=null
                var hash:String?=null
                input.beginObject()
                while(input.hasNext()) when(input.nextName()) {
                    "type" -> if (!map) type=text(12) else input.skipValue()
                    "size" -> size=text(20)?.takeIf(sizeLabel::matches)
                    "hash" -> hash=id()?.toString()
                    else -> input.skipValue()
                }
                input.endObject()
                val quality=if(type=="flac32bit") "flac24bit" else type
                if (quality!=null && quality in qualities) {
                    val old=results[quality]
                    results[quality]=Quality(quality,size ?: old?.size,hash ?: old?.hash)
                }
            }
            if (map) input.endObject() else input.endArray()
        }

        private fun track():Entry? {
            var source:String?=null
            var name:String?=null
            var singer=""
            var duration:String?=null
            var album=""
            var blocked=false
            val codes=mutableMapOf<String,Any>()
            val audioTypes=mutableMapOf<String,Quality>()
            fun fields(meta:Boolean) {
                input.beginObject()
                while(input.hasNext()) when(val key=input.nextName()) {
                    "name" -> if (!meta) name=text() else input.skipValue()
                    "singer" -> if (!meta) singer=text().orEmpty() else input.skipValue()
                    "source" -> if (!meta) source=text(8) else input.skipValue()
                    "interval" -> if (!meta) duration=text(8)?.takeIf(interval::matches) else input.skipValue()
                    "meta" -> if (!meta && input.peek()==JsonToken.BEGIN_OBJECT) fields(true) else input.skipValue()
                    "albumName" -> album=text().orEmpty()
                    "id","songId","songmid","albumId","albumMid","strMediaMid","hash","albumAudioId","copyrightId" -> {
                        val field=when {
                            meta && key=="id" -> "songId"
                            meta && key=="songId" -> "songmid"
                            !meta && key=="id" -> null
                            else -> key
                        }
                        if (field==null) input.skipValue()
                        else id()?.let {codes[field]=it}
                    }
                    "qualitys","types" -> formats(false,audioTypes)
                    "_qualitys","_types" -> formats(true,audioTypes)
                    "freeTrialInfo" -> { if (input.peek()!=JsonToken.NULL) blocked=true;input.skipValue() }
                    "isTrial","previewOnly","isPreview","is_stream_gated","is_streamable" -> {
                        if (input.peek()!=JsonToken.BOOLEAN) { blocked=true;input.skipValue() }
                        else if (input.nextBoolean()!=(key=="is_streamable")) blocked=true
                    }
                    else -> input.skipValue()
                }
                input.endObject()
            }
            fields(false)
            val platform=source ?: return null
            val title=name ?: return null
            if (blocked || platform !in sources || MusicPlaylistQuery.fold(title).isEmpty()) return null
            if (platform=="local") return Entry(platform,title,singer,"local-$total",duration,album,emptyMap(),emptyList())
            val songmid=codes["songmid"] ?: return null
            val safeIds=codes.filterKeys { it=="albumId" || when(platform) {
                "kg" -> it=="hash" || it=="albumAudioId"
                "tx" -> it=="strMediaMid" || it=="songId" || it=="albumMid"
                "mg" -> it=="copyrightId"
                else -> false
            } }
            return Entry(platform,title,singer,songmid,duration,album,safeIds,audioTypes.values.toList())
        }
    }
}
