package com.jimi.liquidglass

import android.content.Context
import okhttp3.Call
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.io.InterruptedIOException

/**
 * Short fixed catalogue bundled in the APK, never populated from JS or search.
 * A track has a publisher credit, whole-file size and SHA-256. These are
 * recordings in their own right, not samples or previews of unrelated songs.
 */
internal class OpenVocal private constructor(
    val artist: String, val album: String, val address: HttpUrl, val lyrics: String,
) {
    companion object {
        private const val GIT_PATH = "/SoundSafari/CC0-1.0-Music/655388f987eacf6d08d73080fcc3e727f267bfde/freemusicarchive.org/"
        private val archiveIds = setOf("SunJuxianzhongchenbupasis1905VictorRecordC54719B10inch",
            "SUNJUXIANSANNIANGJIAOZIZ1908Victor48088BG", "1920333851")
        private val name = Regex("(archive-[0-9]+|fma-[0-9a-f]{16})\\.mp3")

        fun read(context: Context): List<OpenSong> {
            // The public-domain historical recordings have matching local LRCs.
            // Use the APK audio directly when present, even in airplane mode.
            val assets = context.assets.list("jimi_music").orEmpty().toSet()
            val root = context.assets.open("jimi_music/open-vocals.json").bufferedReader().use { JSONObject(it.readText()) }
            require(root.getInt("version") == 1 && root.getString("license") == "CC0-1.0")
            val rows = root.getJSONArray("tracks")
            require(rows.length() in 1..100)
            return List(rows.length()) { index ->
                val row = rows.getJSONObject(index)
                val url = row.getString("url").toHttpUrl()
                require(url.isHttps && url.port==443 && url.username.isEmpty() && url.password.isEmpty() &&
                    url.query==null && url.fragment==null && url.encodedPath.endsWith(".mp3"))
                val genre = row.getString("genre")
                val group = when (url.host) {
                    "archive.org" -> {
                        val parts = url.pathSegments
                        require(parts.size==3 && parts[0]=="download" && parts[1] in archiveIds && genre=="opera")
                        require(row.getString("credit")=="https://archive.org/details/"+parts[1])
                        "华语戏曲"
                    }
                    "raw.githubusercontent.com" -> {
                        require(url.encodedPath.startsWith(GIT_PATH) && genre=="indie-vocal")
                        require(row.getString("credit").startsWith("https://freemusicarchive.org/music/holiznacc0/"))
                        "独立人声"
                    }
                    else -> error("未收录的录音来源")
                }
                val bytes = row.getInt("bytes")
                val file = row.getString("file")
                require(name.matches(file) && bytes in 1..OpenMusic.MAX_ENTRY)
                // Timings are tied to the exact verified historical pressing.
                // No network lyric lookup or generated timestamps are needed.
                val lyrics = if (genre!="opera") "" else runCatching {
                    val lrc=file.removeSuffix(".mp3")+".lrc"
                    context.assets.open("jimi_music/"+lrc).bufferedReader().use { it.readText() }
                }.getOrDefault("")
                val vocal = OpenVocal(row.getString("artist"),row.getString("album"),url,lyrics)
                require(MusicDocuments.validKey(row.getString("sha")) && row.getLong("ms") in 1000L..900000L)
                require(listOf(row.getString("title"), vocal.album, vocal.artist).all { it.isNotBlank() && it.length<=180 })
                OpenSong(file,row.getString("title"),vocal.artist,group,genre,row.getLong("ms"),
                    0,bytes,bytes,row.getString("sha"),genre=="opera" && file in assets,vocal)
            }
        }
    }

    // Archive chooses a storage node. A redirect must stay on Archive, on TLS,
    // and name the same file. GitHub uses the exact pinned URL, no redirects.
    internal fun acceptsRedirect(next: HttpUrl): Boolean =
        address.host=="archive.org" && next.isHttps && next.port==443 &&
        next.username.isEmpty() && next.password.isEmpty() && next.host.endsWith(".archive.org") &&
        MusicSourceHttp.publicName(next.host) && next.pathSegments.last()==address.pathSegments.last()

    fun fetch(factory: Call.Factory, expected: Int, tmp: File, callChanged: (Call?) -> Unit) {
        var request = Request.Builder().url(address).header("Accept-Encoding","identity")
            .header("User-Agent","JIMI-OpenMusic/1.0").build()
        for (hop in 0..2) {
            val call = factory.newCall(request)
            callChanged(call)
            try {
                call.execute().use { reply ->
                    if (reply.isRedirect) {
                        val next = reply.header("Location")?.let(request.url::resolve)
                        if (next==null || hop==2 || !acceptsRedirect(next)) throw IOException("录音跳转不可用")
                        request = request.newBuilder().url(next).build()
                    } else {
                        val body = reply.body ?: throw IOException("录音无数据")
                        val length = body.contentLength()
                        if (reply.code!=200 || (length>=0 && length!=expected.toLong())) throw IOException("录音长度不符")
                        body.byteStream().use { source ->
                            tmp.outputStream().buffered().use { sink ->
                                val buffer = ByteArray(32768)
                                var left = expected
                                while (left>0) {
                                    if (Thread.currentThread().isInterrupted) throw InterruptedIOException()
                                    val count = source.read(buffer,0,minOf(buffer.size,left))
                                    if (count<=0) throw IOException("录音不完整")
                                    sink.write(buffer,0,count)
                                    left-=count
                                }
                                if (source.read()!=-1) throw IOException("录音长度不符")
                            }
                        }
                        // OpenMusicFiles.resolve checks the pinned digest before
                        // publishing the file or exposing any bytes to playback.
                        return
                    }
                }
            } finally { callChanged(null) }
        }
        throw IOException("录音请求失败")
    }
}
