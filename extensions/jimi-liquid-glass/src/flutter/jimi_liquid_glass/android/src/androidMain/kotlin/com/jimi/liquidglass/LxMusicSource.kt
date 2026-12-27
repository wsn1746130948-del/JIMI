package com.jimi.liquidglass

import android.content.ContentResolver
import android.net.Uri
import org.json.JSONArray
import org.json.JSONObject
import java.util.LinkedHashSet

/**
 * An LX script resolves known recordings; it is not a search engine. The user
 * picks an LX export separately. Only a handful of matching, sanitized
 * records enter the isolated service. The script never sees a document URI,
 * a local path, the rest of the playlist or a JIMI account.
 */
internal class LxMusicSource(
    val document: Uri, val digest: String, val count: Int, private val index: LxIndex,
    private val available: Set<String> = identifiers,
    private val builtin: Boolean = false,
) {
    var platforms: Set<String> = emptySet()
        private set

    fun restrictTo(names: JSONArray?): Boolean {
        if (names==null || names.length() !in 1..6) return false
        val supported = LinkedHashSet<String>()
        for (i in 0 until names.length()) {
            val value=names.optString(i)
            if (value !in identifiers) return false
            supported.add(value)
        }
        platforms=supported.intersect(available)
        return platforms.isNotEmpty()
    }

    fun save(row: JSONObject) {
        require(platforms.isNotEmpty())
        row.put("lxList",document.toString()).put("lxHash",digest)
            .put("lxCount",count).put("lxPlatforms",JSONArray(platforms.toList()))
    }

    /** Worker thread only. Re-opening an evicted index checks its digest. */
    fun matches(text: String): JSONArray {
        if (text.isBlank() || platforms.isEmpty()) return JSONArray()
        val list=index.open(document,digest)
        val rows=JSONArray()
        var bytes=0
        for (row in list.matches(text,6,platforms,builtin=builtin)) {
            val cost = row.toString().length+1
            if (cost>7600 || bytes+cost>18000) continue
            rows.put(row)
            bytes+=cost
        }
        return rows
    }

    companion object {
        val identifiers = setOf("kw","kg","tx","wy","mg","local")
        private val initPattern = Regex("""(?:\b(?:globalThis|window)\s*\.\s*lx\b|\blx\s*\.\s*(?:on|send|EVENT_NAMES|request)\b|=\s*lx\b)""")
        private val alias = Regex("""(?m)^\s*(?:\*|//)?\s*@name\s+([^\r\n*]{1,44})""")
        fun recognizes(script:String):Boolean = script.isNotBlank() && script.first() !in listOf('{','[') &&
            initPattern.containsMatchIn(script) && (script.contains("inited") || script.contains("EVENT_NAMES"))
        fun label(script:String) = alias.find(script)?.groupValues?.get(1)?.trim()
            ?.takeIf { it.isNotBlank() && it.none(Char::isISOControl) }

        fun restore(settings:JSONObject, index:LxIndex):LxMusicSource {
            val uri=Uri.parse(settings.getString("lxList"))
            val digest=settings.getString("lxHash")
            val count=settings.getInt("lxCount")
            require(MusicDocuments.validUri(uri) && MusicDocuments.validKey(digest) && count in 1..5000)
            return LxMusicSource(uri,digest,count,index,builtin=settings.optString("preset")=="lx_builtin").also {
                require(it.restrictTo(settings.getJSONArray("lxPlatforms")))
            }
        }

        private fun seconds(text:String):Int {
            val parts=text.split(':')
            if(parts.size !in 2..3 || parts.any { it.isBlank() || it.length>4 || it.any { c -> c !in '0'..'9' } }) return 0
            val numbers=parts.map(String::toInt)
            if (numbers.drop(1).any { it>59 }) return 0
            return numbers.fold(0) { sum,n -> sum*60+n }.takeIf { it in 1..86400 } ?: 0
        }

        // The sandbox can return only a media candidate and an index. All
        // credits, IDs and durations come from the original approved record.
        fun resolved(items:JSONArray, answers:JSONArray):List<JSONObject> = buildList {
            val selected=mutableSetOf<Int>()
            for (n in 0 until minOf(answers.length(),6)) {
                val answer=answers.optJSONObject(n) ?: continue
                val i=answer.opt("index") as? Int ?: continue
                if (i !in 0..5 || i in selected) continue
                val input=items.optJSONObject(i) ?: continue
                val info=input.optJSONObject("musicInfo") ?: continue
                val title=info.optString("name").trim()
                val url=answer.optString("url")
                if (title.isEmpty() || MusicSourceHttp.mediaUrl(url)==null) continue
                val row=JSONObject().put("id",MusicDocuments.key(input.toString()))
                    .put("title",title.take(180)).put("artist",info.optString("singer").take(180))
                    .put("album",info.optString("albumName").take(180))
                    .put("duration",seconds(info.optString("interval")))
                    .put("url",url).put("lxItem",input)
                selected.add(i)
                add(row)
            }
        }
    }
}

/** A single account-scoped hot index, even if eight scripts use different
 * catalogues. Drop it when leaving music. Other threads can keep a local
 * reference only for the duration of the current lookup. */
internal class LxIndex(private val resolver:ContentResolver) {
    private val publication=Any()
    @Volatile private var generation=0
    @Volatile private var hot: Pair<Uri,LxPlaylist>? = null

    @Synchronized
    fun open(uri:Uri,expected:String?=null):LxPlaylist {
        require(MusicDocuments.validUri(uri))
        if (expected!=null) hot?.let { (file,rows) ->
            if (file==uri && rows.digest==expected) return rows
        }
        val epoch=generation
        val rows=checkNotNull(resolver.openInputStream(uri)).use { LxPlaylist.read(it) }
        require(rows.size>0 && (expected==null || rows.digest==expected))
        synchronized(publication) { if (epoch==generation) hot=uri to rows }
        return rows
    }

    fun select(uri:Uri):LxMusicSource {
        val rows=open(uri)
        return LxMusicSource(uri,rows.digest,rows.size,this,rows.availableSources)
    }

    // Clearing must never wait for a slow file provider holding the I/O lock.
    fun clear() = synchronized(publication) { generation++; hot=null }
}
