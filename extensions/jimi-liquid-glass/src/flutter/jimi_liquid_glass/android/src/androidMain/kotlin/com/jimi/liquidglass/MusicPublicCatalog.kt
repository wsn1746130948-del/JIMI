package com.jimi.liquidglass

import android.os.Build
import okhttp3.HttpUrl.Companion.toHttpUrl
import org.json.JSONObject
import java.io.IOException
import java.text.Normalizer

/** Native access to the public Audius catalogue. The app never imports
 * community scripts for this provider. Only the catalogue at the fixed
 * origin can nominate its own distribution nodes for one track. */
internal object MusicPublicCatalog {
    const val HOST = "api.audius.co"
    val key = MusicDocuments.key("jimi/audius/public/1")
    private const val PAGE = 40
    private val spoken = setOf("podcasts","podcast","audiobooks","audiobook","sound effects","spoken word")
    private val collection = Regex("""(?i)\b(?:mixshow|megamix|radio show|dj set|full album|live set|podcast|vol\.?\s*\d+)\b|串烧|合集|歌单|电台节目|メドレー""")
    private val trackId = Regex("[a-zA-Z0-9_-]{1,80}")
    private val artworkSizes = listOf("480x480","150x150","1000x1000")

    private fun page(http: MusicSourceHttp, query: String): List<JSONObject> {
        val path = if (query.isBlank()) "trending" else "search"
        val address = "https://api.audius.co/v1/tracks/$path".toHttpUrl().newBuilder()
            .addQueryParameter("app_name","JIMI")
            .addQueryParameter("limit",PAGE.toString())
        if (query.isBlank()) address.addQueryParameter("time","week")
        else address.addQueryParameter("query",query)
        return parse(http.publicCatalogue(address.build().toString()))
    }

    // The catalogue can match one field but miss a combined song + artist
    // search. Only the same native source may receive a second keyword. Dart
    // still checks every result against the full original query and edition.
    private fun fallback(query: String, rows: List<JSONObject>): String? {
        val text = Normalizer.normalize(query, Normalizer.Form.NFKC)
        val lookup = MusicPlaylistQuery(text)
        val words = lookup.words
        if (words.size !in 1..2 || words.any { it.length < 2 }) return null
        val han = text.any { it in '\u3400'..'\u9fff' }
        if (!han && text == query) return null
        val fields = rows.map { row ->
            listOf("title", "artist", "album").map { MusicPlaylistQuery.fold(row.optString(it)) }
        }
        if (fields.any { row -> words.all { word -> row.any { word in it } } }) return null
        // Prefer the title if the first page already identified the artist.
        val term = if (words.size == 2 && han) {
            val artist = words.firstOrNull { word -> fields.any { it[1] == word } }
            words.firstOrNull { it != artist } ?: return null
        } else text
        val retry = if (han && Build.VERSION.SDK_INT >= 29) {
            runCatching {
                val simple = android.icu.text.Transliterator.getInstance("Traditional-Simplified")
                    .transliterate(term)
                // Try the opposite script only for a single, otherwise unchanged title.
                if (words.size == 1 && simple == term && term == query &&
                    term.none { it in '\u3040'..'\u30ff' })
                    android.icu.text.Transliterator.getInstance("Simplified-Traditional").transliterate(term)
                else simple
            }.getOrDefault(term)
        } else term
        return retry.takeIf { it != query && it.length in 2..120 }
    }

    fun search(http: MusicSourceHttp, query: String): List<JSONObject> {
        val first = page(http, query)
        if (query.isBlank()) return first
        val keyword = fallback(query, first)
        val rows = if (keyword == null) first else {
            val extra = try {
                page(http, keyword)
            } catch (_: IOException) {
                emptyList()
            } catch (_: org.json.JSONException) {
                emptyList()
            }
            // Keep the full second page even if all forty original rows were
            // weak matches. The slot accepts at most eighty approved handles.
            (first + extra).distinctBy { it.getString("id") }.take(MusicDocuments.LIMIT)
        }
        // Prefer established uploads within the same relevance class. The
        // presentation layer still ranks exact titles ahead of loose matches.
        return rows.sortedWith(compareByDescending<JSONObject> { it.optBoolean("verified") }
            .thenByDescending { it.optLong("plays") })
    }

    private fun text(row: JSONObject?, field: String): String =
        (row?.opt(field) as? String)?.trim().orEmpty()

    private fun link(value: Any?): String? = (value as? String)?.takeIf {
        MusicSourceHttp.publicUrl(it) != null
    }

    private fun released(t: JSONObject): Boolean {
        if (!t.optBoolean("is_streamable") || t.optBoolean("is_stream_gated",true) ||
            t.optBoolean("is_delete") || t.optBoolean("is_unlisted") || t.optBoolean("is_scheduled_release") ||
            !t.optBoolean("is_available") || t.optJSONObject("access")?.optBoolean("stream") != true ||
            !t.isNull("stream_conditions")) return false
        for (field in listOf("access_authorities","allowed_api_keys")) {
            if (!t.isNull(field) && t.optJSONArray(field)?.length() != 0) return false
        }
        return true
    }

    /** Keep the signed URL and mirrors in the native session only. Do not
     * reconstruct a URL from an ID, or substitute the separate preview. */
    fun parse(json: String): List<JSONObject> {
        val source = JSONObject(json).getJSONArray("data")
        val seen = mutableSetOf<String>()
        return buildList {
            for (i in 0 until minOf(PAGE,source.length())) {
                val raw = source.optJSONObject(i) ?: continue
                if (!released(raw)) continue
                val id = text(raw,"id")
                val title = text(raw,"title")
                val artist = text(raw.optJSONObject("user"),"name")
                val duration = raw.optInt("duration")
                if (text(raw,"genre").lowercase() in spoken ||
                    (duration > 900 && collection.containsMatchIn(title))) continue
                if (!trackId.matches(id) || title.isEmpty() || artist.isEmpty() || duration !in 1..86400) continue
                val stream = raw.optJSONObject("stream") ?: continue
                val urls = linkedSetOf<String>()
                link(stream.opt("url"))?.let(urls::add)
                stream.optJSONArray("mirrors")?.let { mirrors ->
                    for (j in 0 until minOf(3,mirrors.length())) link(mirrors.opt(j))?.let(urls::add)
                }
                if (urls.isEmpty() || !seen.add(id)) continue
                val art = raw.optJSONObject("artwork")
                val cover = artworkSizes.firstNotNullOfOrNull { link(art?.opt(it)) }
                add(JSONObject().put("id",id).put("artist",artist.take(180)).put("title",title.take(180))
                    .put("verified",raw.optJSONObject("user")?.optBoolean("is_verified")==true)
                    .put("plays",raw.optLong("play_count",0).coerceAtLeast(0L))
                    .put("duration",duration).put("album",text(raw.optJSONObject("album"),"title").take(180))
                    .put("isrc",text(raw,"isrc").take(20))
                    .put("url",urls.first()).put("mirrorUrls",org.json.JSONArray(urls.drop(1)))
                    .put("artwork",cover.orEmpty()))
            }
        }
    }
}
