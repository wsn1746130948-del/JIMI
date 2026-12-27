package com.jimi.liquidglass

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.security.KeyStore
import java.util.Locale
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Native, opt-in OpenSubsonic account. Only this implementation has access
 * to the private library key. No browser, script or JIMI server participates.
 * URLs passed to Media3 contain a song ID and never a credential.
 */
internal class MusicLibraryServer private constructor(
    private val root: HttpUrl,
    private val secret: String,
    val id: String,
) {
    val host: String get() = root.host
    val hosts = setOf(root.host)
    private val prefix = root.encodedPath.trimEnd('/') + "/rest/"

    companion object {
        private val methods = setOf("ping", "search3", "stream", "getCoverArt", "getLyricsBySongId", "getLyrics")
        fun from(address: String, apiKey: String, id: String = MusicDocuments.key(UUID.randomUUID().toString())): MusicLibraryServer {
            val key = apiKey.trim()
            require(key.length in 1..1024 && key.none { it.isISOControl() } && MusicDocuments.validKey(id))
            val endpoint = address.trim().trimEnd('/').removeSuffix("/rest")
            val url = requireNotNull(endpoint.toHttpUrlOrNull())
            require(url.query == null && url.fragment == null &&
                MusicSourceHttp.approved(endpoint, setOf(url.host)) != null)
            return MusicLibraryServer(url, key, id)
        }

        fun parseLyrics(reply: JSONObject): String {
            val songs = reply.optJSONObject("lyricsList")?.optJSONArray("structuredLyrics") ?: return ""
            var fallback = ""
            for (i in 0 until minOf(10,songs.length())) {
                val song = songs.optJSONObject(i) ?: continue
                val lines = song.optJSONArray("line") ?: continue
                val synced = song.optBoolean("synced")
                val output = StringBuilder()
                val offset = song.optInt("offset",0).coerceIn(-60000,60000)
                if (synced && offset != 0) output.append("[offset:$offset]\n")
                var textRows = 0
                for (j in 0 until minOf(5000, lines.length())) {
                    val line = lines.optJSONObject(j) ?: continue
                    val value = (line.opt("value") as? String)?.replace('\n',' ')?.replace('\r',' ')?.take(2048) ?: continue
                    if (synced) {
                        val start = line.optLong("start",-1L)
                        if (start !in 0L..359999999L) continue
                        output.append(String.format(Locale.ROOT,"[%02d:%02d.%03d]",
                            start/60000,(start/1000)%60,start%1000))
                    }
                    if (value.isNotBlank()) textRows++
                    output.append(value).append('\n')
                    if (output.length > 150000) break
                }
                if (textRows == 0) continue
                if (synced) return output.toString()
                if (fallback.isEmpty()) fallback = output.toString()
            }
            return fallback
        }
    }

    fun url(method: String, vararg terms: Pair<String,String>): String {
        require(method in methods)
        val builder = root.newBuilder().encodedPath(prefix + method)
            .addQueryParameter("v","1.16.1").addQueryParameter("c","JIMI").addQueryParameter("f","json")
        for ((name,value) in terms) {
            require(name in setOf("id","size","query","songCount","artistCount","albumCount") ||
                method == "getLyrics" && name in setOf("title", "artist"))
            builder.addQueryParameter(name,value)
        }
        return builder.build().toString()
    }

    /** Always validate the full target before appending the OpenSubsonic key.
     * Redirects are disabled in MusicSourceHttp. */
    fun authorize(target: HttpUrl): HttpUrl {
        if (!target.isHttps || target.host != host || target.port != root.port ||
            target.encodedPath !in methods.map { prefix + it } || target.username.isNotEmpty() ||
            target.password.isNotEmpty() || target.fragment != null ||
            target.queryParameterNames.any { it.lowercase() in setOf("apikey","p","u","s","t") }) {
            throw IOException("曲库地址无效")
        }
        return target.newBuilder().addQueryParameter("apiKey",secret).build()
    }

    private fun request(text: String): JSONObject {
        val response = JSONObject(text).getJSONObject("subsonic-response")
        if (response.optString("status")!="ok") throw IOException("个人曲库未授权或不支持")
        return response
    }

    fun ping(http: MusicSourceHttp) { request(http.read(url("ping"))) }

    fun search(http: MusicSourceHttp, query: String): List<JSONObject> {
        val response = http.read(url("search3","query" to query, "artistCount" to "0",
            "albumCount" to "0","songCount" to "40"))
        return parseSearch(response)
    }

    internal fun parseSearch(text: String): List<JSONObject> {
        val songs = request(text).optJSONObject("searchResult3")?.optJSONArray("song") ?: JSONArray()
        val seen = hashSetOf<String>()
        return buildList {
            for (n in 0 until minOf(40,songs.length())) {
                val row = songs.optJSONObject(n) ?: continue
                if (row.optBoolean("isVideo") || row.optString("type") == "video") continue
                val itemId = row.optString("id")
                val title = row.optString("title").trim().take(180)
                if (row.isNull("id") || row.isNull("title") || itemId.length !in 1..512 ||
                    title.isBlank() || !seen.add(itemId)) continue
                val result = JSONObject().put("id",itemId).put("title", title)
                    .put("artist",row.optString("artist").take(180))
                    .put("album",row.optString("album").take(180)).put("duration",row.optInt("duration",0))
                    .put("isrc",row.optString("isrc").take(20))
                    .put("url",url("stream","id" to itemId))
                val cover = row.optString("coverArt")
                if (cover.length in 1..512 && !row.isNull("coverArt")) {
                    result.put("artwork",url("getCoverArt","id" to cover,"size" to "720"))
                }
                add(result)
            }
        }
    }

    fun lyrics(http: MusicSourceHttp, song: String, title: String = "", artist: String = ""): String {
        // Some servers only implement the older getLyrics endpoint. Reuse
        // credentials and credits from that exact server, never local tags or
        // another provider. Authentication failures must not trigger a retry.
        val indexed = try {
            val body = http.read(url("getLyricsBySongId", "id" to song))
            val response = JSONObject(body).getJSONObject("subsonic-response")
            if (response.optString("status") == "failed" &&
                response.optJSONObject("error")?.optInt("code") == 70) ""
            else parseLyrics(request(body))
        } catch (e: MusicResponseError) {
            if (e.status != 404 && e.status != 501) throw e
            ""
        }
        if (indexed.isNotBlank() || title.isBlank() || artist.isBlank()) return indexed
        val reply = request(http.read(url("getLyrics", "title" to title, "artist" to artist)))
            .optJSONObject("lyrics") ?: return ""
        // Legacy replies have no stable song identifier. Reject other
        // editions or an uncredited match rather than attach the wrong text.
        fun same(field: String, expected: String) =
            (reply.opt(field) as? String)?.trim()?.equals(expected.trim(), ignoreCase = true) == true
        if (!same("title", title) || !same("artist", artist)) return ""
        return (reply.opt("value") as? String)?.takeIf { it.length in 1..50000 && '\u0000' !in it }.orEmpty()
    }

    fun seal(vault: LibraryVault) = vault.seal(
        JSONObject().put("endpoint",root.toString()).put("token",secret).put("id",id).toString())
}

/** Encrypted with an account-specific Android Keystore key. Removing the
 * source also removes its key. A missing key is a reconnect, not a plaintext
 * fallback. The optional test key is never used by the application. */
internal class LibraryVault(private val scope: String, private val testKey: SecretKey? = null) {
    init { require(MusicDocuments.validKey(scope)) }
    private val alias = "jimi.library.$scope"
    private fun store() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
    private fun key(create: Boolean): SecretKey {
        testKey?.let { return it }
        (store().getKey(alias,null) as? SecretKey)?.let { return it }
        check(create)
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES,"AndroidKeyStore").apply {
            init(KeyGenParameterSpec.Builder(alias,KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setKeySize(256).setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
        }.generateKey()
    }
    fun seal(text: String): String {
        val cipher=Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE,key(true))
        cipher.updateAAD(alias.toByteArray())
        check(cipher.iv.size==12)
        return Base64.encodeToString(cipher.iv+cipher.doFinal(text.toByteArray()),Base64.NO_WRAP)
    }
    fun open(blob: String): MusicLibraryServer {
        require(blob.length in 40..32768)
        val bytes=Base64.decode(blob,Base64.NO_WRAP)
        val cipher=Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE,key(false),GCMParameterSpec(128,bytes,0,12))
        cipher.updateAAD(alias.toByteArray())
        val record=JSONObject(String(cipher.doFinal(bytes,12,bytes.size-12),Charsets.UTF_8))
        return MusicLibraryServer.from(record.getString("endpoint"),record.getString("token"),record.getString("id"))
    }
    fun remove() { store().deleteEntry(alias) }
}
