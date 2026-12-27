package com.jimi.liquidglass

import okhttp3.HttpUrl.Companion.toHttpUrl
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import java.util.Locale

/**
 * A metadata candidate is never a playable result. Only a bounded set of
 * matching recording identifiers may be submitted to the normal LX resolver.
 * Never copy a URL, preview, alternate quality or account data from this page.
 */
internal object LxPublicSearch {
    const val HOST = "songsearch.kugou.com"
    private const val PAGE = 16
    private const val LIMIT = 4
    private val hashText = Regex("[0-9a-fA-F]{32}")
    private val digits = Regex("[0-9]{1,19}")
    private val highlight = Regex("</?em>", RegexOption.IGNORE_CASE)
    private val unsafe = Regex("""[\p{Cc}\p{Cf}<>\\]|://|(?:^|\s)(?:www\.|/|(?:https?|file|data|content|javascript):)|\b(?:token|cookie|authorization|api[_-]?key|password)\s*[:=]""",
        RegexOption.IGNORE_CASE)
    private val restricted = listOf("IsTrial", "isTrial", "IsPreview", "isPreview", "previewOnly",
        "is_stream_gated", "IsVip", "isVip", "needPay", "NeedPay", "fee", "pay", "IsPay", "IsVideo")

    private fun valid(query: String) = query.length in 1..120 && !query.any(Char::isISOControl) &&
        MusicPlaylistQuery.fold(query).isNotEmpty()

    fun search(http: MusicSourceHttp, query: String): JSONArray {
        if (!valid(query)) return JSONArray()
        val url = "https://$HOST/song_search_v2".toHttpUrl().newBuilder()
            .addQueryParameter("keyword", query.trim())
            .addQueryParameter("page", "1")
            .addQueryParameter("pagesize", PAGE.toString())
            .addQueryParameter("userid", "0")
            .addQueryParameter("clientver", "")
            .addQueryParameter("platform", "WebFilter")
            .addQueryParameter("filter", "2")
            .addQueryParameter("iscorrection", "1")
            .build()
        return parse(http.lxCatalogue(url.toString()), query)
    }

    // optInt defaults a missing value to zero and truncates nonzero fractions.
    // Neither is acceptable for the catalogue's rights and price fields.
    private fun JSONObject.integer(field: String): Long? {
        val raw = opt(field)?.toString() ?: return null
        return raw.takeIf(digits::matches)?.toLongOrNull()
    }

    private fun available(row: JSONObject): Boolean {
        if (row.integer("Privilege") != 0L || row.integer("PayType") != 0L ||
            row.integer("Price") != 0L || row.integer("Publish") != 1L ||
            row.integer("FailProcess") != 0L || row.integer("Bitrate") != 128L ||
            !row.optString("ExtName").equals("mp3",ignoreCase=true)) return false
        if (!row.isNull("freeTrialInfo") || !row.isNull("FreeTrialInfo") || !row.isNull("stream_conditions")) return false
        fun explicitlyDenied(obj: JSONObject, key: String) =
            obj.has(key) && obj.opt(key) != true && obj.integer(key) != 1L
        if (explicitlyDenied(row,"is_streamable") || explicitlyDenied(row,"is_available") ||
            row.optJSONObject("access")?.let { explicitlyDenied(it,"stream") } == true) return false
        return restricted.none {
            !row.isNull(it) && row.opt(it) != false && row.integer(it) != 0L
        }
    }

    private fun label(value: Any?): String? {
        if (value == null || value === JSONObject.NULL) return ""
        if (value !is String || value.length > 1024) return null
        val text = value.replace(highlight,"").replace("&amp;","&").trim()
        return text.takeIf { it.length <= 180 && !unsafe.containsMatchIn(it) }
    }

    private data class Hit(val rank: Int, val hash: String, val metadata: JSONObject)

    private fun candidate(row: JSONObject, lookup: MusicPlaylistQuery): Hit? {
        if (!available(row)) return null
        val hash = row.optString("FileHash").takeIf(hashText::matches) ?: return null
        val id = row.integer("Audioid")?.takeIf { it > 0 } ?: return null
        val albumId = row.integer("AlbumID") ?: return null
        val seconds = row.integer("Duration")?.takeIf { it in 1L..86400L } ?: return null
        if ((row.integer("FileSize") ?: 0L) <= 0L) return null
        val title = label(row.opt("OriSongName"))?.takeIf { it.isNotBlank() } ?: return null
        val singer = label(row.opt("SingerName"))?.takeIf { it.isNotBlank() } ?: return null
        val album = label(row.opt("AlbumName")) ?: return null
        val suffix = label(row.opt("Suffix")) ?: return null
        val base = MusicPlaylistQuery.fold(title)
        val artist = MusicPlaylistQuery.fold(singer)
        if (base.isEmpty() || artist.isEmpty()) return null
        val name = when {
            suffix.isEmpty() || base.endsWith(MusicPlaylistQuery.fold(suffix)) -> title
            suffix.startsWith("(") || suffix.startsWith("（") -> "$title $suffix"
            else -> "$title ($suffix)"
        }
        if (name.length > 180) return null
        val full = MusicPlaylistQuery.fold(name)
        val rank = when {
            lookup.pair(full,artist) || lookup.key == full -> 0
            lookup.key == artist -> 1
            lookup.pair(base,artist) || lookup.key == base -> 2
            lookup.words.all { it in full || it in artist } -> 3
            else -> return null
        }
        val interval = String.format(Locale.ROOT,"%02d:%02d",seconds / 60,seconds % 60)
        val info = JSONObject().put("source","kg").put("name",name).put("singer",singer)
            .put("songmid",id.toString()).put("hash",hash).put("albumId",albumId.toString())
            .put("albumName",album).put("interval",interval)
            .put("types",JSONArray().put(JSONObject().put("type","128k").put("hash",hash)))
            .put("_types",JSONObject().put("128k",JSONObject().put("hash",hash)))
        return Hit(rank,hash.lowercase(Locale.ROOT),JSONObject().put("source","kg").put("musicInfo",info))
    }

    fun parse(text: String, query: String): JSONArray {
        val result = JSONArray()
        if (!valid(query) || text.length > 768 * 1024) return result
        val root = try { JSONObject(text) } catch (_: JSONException) { return result }
        if (root.integer("status") != 1L || root.integer("error_code") != 0L) return result
        val rows = root.optJSONObject("data")?.optJSONArray("lists") ?: return result
        val lookup = MusicPlaylistQuery(query)
        val hits = mutableListOf<Hit>()
        for (i in 0 until minOf(PAGE,rows.length())) {
            val row = rows.optJSONObject(i) ?: continue
            candidate(row,lookup)?.let(hits::add)
            // Group members carry their own rights, credits and quality.
            // A missing field must not inherit permission from the first row.
            val group = row.optJSONArray("Grp") ?: continue
            for (j in 0 until minOf(PAGE,group.length())) {
                val other = group.optJSONObject(j) ?: continue
                candidate(other,lookup)?.let(hits::add)
            }
        }
        hits.sortedBy { it.rank }.distinctBy { it.hash }.take(LIMIT)
            .forEach { result.put(it.metadata) }
        return result
    }
}
