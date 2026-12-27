package com.jimi.liquidglass

import okhttp3.HttpUrl.Companion.toHttpUrl
import org.json.JSONObject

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

    fun search(http: MusicSourceHttp, query: String): List<JSONObject> {
        val path = if (query.isBlank()) "trending" else "search"
        val address = "https://api.audius.co/v1/tracks/$path".toHttpUrl().newBuilder()
            .addQueryParameter("app_name","JIMI")
            .addQueryParameter("limit",PAGE.toString())
        if (query.isBlank()) address.addQueryParameter("time","week")
        else address.addQueryParameter("query",query)
        val rows = parse(http.publicCatalogue(address.build().toString()))
        if (query.isBlank()) return rows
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
