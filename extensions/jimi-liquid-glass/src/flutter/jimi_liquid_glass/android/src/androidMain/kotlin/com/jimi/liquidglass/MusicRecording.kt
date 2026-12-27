package com.jimi.liquidglass

import org.json.JSONObject
import java.text.Normalizer
import java.util.Locale
import kotlin.math.abs

/** Search keys only. Never use these for recording identity, stream URLs or
 * lyrics. A query may join credits and title directly or separate the two
 * with punctuation. A multiword query must still match every term. */
internal class MusicPlaylistQuery(text: String) {
    companion object {
        private val separators = Regex("""[\s\u200b\ufeff,;、:|/\\·._—–\-「」『』“”《》【】()\[\]!?。"'’‘]+""")

        fun fold(value: String) = Normalizer.normalize(value, Normalizer.Form.NFKC)
            .lowercase(Locale.ROOT).filter { it.isLetterOrDigit() }
    }

    val words = Normalizer.normalize(text, Normalizer.Form.NFKC)
        .split(separators).map(::fold).filter(String::isNotEmpty)
    val key = words.joinToString("")

    fun pair(title: String, artist: String): Boolean =
        title.isNotEmpty() && artist.isNotEmpty() && key.length == title.length + artist.length &&
            ((key.startsWith(title) && key.endsWith(artist)) ||
                (key.startsWith(artist) && key.endsWith(title)))
}

/** A search ticket belongs to exactly one approved source. Neither a URL
 * nor a caller-provided fingerprint can choose a different recording. */
internal class MusicRecording(
    val source: MusicProvider, val row: JSONObject,
) {
    val ref = source.reference(row)
    // Resolved addresses are transient. A fresh result can start immediately,
    // while a later tap must re-resolve potentially expired plugin URLs.
    private val resolvedAt = android.os.SystemClock.elapsedRealtime()
    fun freshAddress(): String? = row.optString("url").takeIf {
        it.isNotEmpty() && android.os.SystemClock.elapsedRealtime() - resolvedAt in 0L..45000L
    }
    private val title = row.optString("title").trim()
    private val artist = (row.opt("artist") as? String).orEmpty().trim()
    private val album = (row.opt("album") as? String).orEmpty().trim()
    val seconds = row.optInt("duration",0).takeIf { it in 1..86400 } ?: 0
    private val isrc = (row.opt("isrc") as? String)?.uppercase()?.replace("-","")
        ?.takeIf { code.matches(it) }.orEmpty()
    private val edition = normalize(album).takeIf(special::containsMatchIn).orEmpty()
    // No guess for unidentified artists or editions. Preserve Live, TV size,
    // remixes, language suffixes and featured performers verbatim.
    val identity = if (title.length !in 1..180 || artist.length !in 1..180 || seconds == 0 ||
        artist.lowercase() in unknown || title.any { it.isISOControl() } || artist.any { it.isISOControl() })
        "" else MusicDocuments.key(normalize(title)+"\n"+normalize(artist)+"\n"+edition)

    fun equivalent(other: MusicRecording): Boolean =
        identity.isNotEmpty() && identity == other.identity && source.digest != other.source.digest &&
            abs(seconds-other.seconds) <= 2 &&
            (isrc.isEmpty() || other.isrc.isEmpty() || isrc == other.isrc)

    fun basic() = mapOf("ref" to ref,"title" to title.take(180),"artist" to artist.take(180))
    fun summary(): Map<String,Any> = basic() + mapOf(
        "seconds" to seconds,"identity" to identity,"isrc" to isrc,"album" to album.take(180))

    companion object {
        private val spaces = Regex("""\s+""")
        private val code = Regex("[A-Z]{2}[A-Z0-9]{3}[0-9]{7}")
        private val special = Regex("""\b(live|acoustic|remix|edit|karaoke|mix|demo|cover|piano|instrumental|unplugged|remaster(ed)?|tv size|tour|concert|sped up|slowed)\b|现场|現場|演唱会|演唱會|伴奏|重制|翻唱|清唱|黑胶|黑膠|纯音乐|純音樂|ライブ|カラオケ|カバー""")
        private val unknown = setOf("unknown","unknown artist","various artists","未知歌手","未知","佚名","null")
        private fun normalize(s: String) =
            Normalizer.normalize(s,Normalizer.Form.NFKC).trim().lowercase().replace(spaces," ")

        fun eligible(row: JSONObject): Boolean {
            if (row.isNull("id") || row.optString("id").isBlank() ||
                (row.opt("title") as? String).isNullOrBlank()) return false
            if (!row.isNull("freeTrialInfo") || row.optBoolean("isPreview") || row.optBoolean("previewOnly") ||
                row.optBoolean("isTrial") || row.optBoolean("is_stream_gated") ||
                !row.optBoolean("is_streamable", true)) return false
            return true
        }

        // Some sources label a short audition as the full track. Only reject
        // a clear mismatch to a known recording. Unknown/estimated durations
        // and genuine short songs are common, especially on local libraries.
        fun shortSample(seconds:Int, actualMs:Long):Boolean =
            actualMs in 1000L..61000L && seconds>=45 &&
                seconds*1000L-actualMs>=15000L && actualMs<seconds*800L
    }
}

/** Order determines search priority. Query and POST consent always follow
 * this exact source, never the whole list or a display name. */
internal data class MusicAccess(
    val provider: MusicProvider,
    val ordinary: Boolean = false,
    val post: Boolean = provider.postAllowed,
) {
    fun summary() = provider.summary() + ("ordinary" to ordinary)
}

/** Bounded retry plan. Hold only the selected results, so entering a different
 * query cannot substitute a new URL or cause a failed source to loop. */
internal class MusicPlayPlan(primary: MusicRecording, others: List<MusicRecording>) {
    private val options = buildList {
        add(primary)
        for (song in others) {
            if (size == MusicDocuments.MAX_SOURCES) break
            if (all { it.equivalent(song) }) add(song)
        }
    }
    private var index = 0
    val current get() = options[index]
    val switched get() = index != 0
    var position = 0L
    var replacing: String? = null
    val asked = mutableSetOf<Pair<String,String>>()
    fun next(): Boolean {
        if (index >= options.lastIndex) return false
        index++
        return true
    }
}
