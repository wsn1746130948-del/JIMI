package com.jimi.liquidglass

import android.content.Context
import android.net.Uri
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.AssetDataSource
import androidx.media3.datasource.DataSource
import androidx.media3.datasource.DataSpec
import androidx.media3.datasource.FileDataSource
import androidx.media3.datasource.TransferListener
import okhttp3.Call
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.io.InterruptedIOException
import java.security.MessageDigest
import java.util.concurrent.TimeUnit
import java.util.zip.Inflater
import java.util.zip.InflaterInputStream

/** Fixed public-domain release. Only these signed-off byte ranges and local
 * asset names can be requested. Imported providers cannot supply URLs here. */
internal data class OpenSong(
    val filename: String, val title: String, val original: String, val group: String, val genre: String,
    val durationMs: Long, val start: Long, val packed: Int, val bytes: Int, val hash: String,
    val included: Boolean, val vocal: OpenVocal? = null,
) {
    val key = MusicDocuments.key(if (vocal == null) "open-lofi/1/" + filename else "open-vocals/1/" + hash)
    val locator: Uri = Uri.parse("asset:///jimi_music/" + filename)
    fun item() = MusicFile(locator,original,title,vocal?.artist ?: "Open Lo-Fi",key,
        if (vocal==null) "Open Lo-Fi" else group,openSong=this)
    fun summary(cached: Boolean) = mapOf(
        "id" to key, "title" to title, "original" to original, "group" to group,
        "genre" to genre, "duration" to durationMs, "included" to included, "cached" to cached,
        "singer" to vocal?.artist.orEmpty(), "album" to vocal?.album.orEmpty())
}

/** Catalogue parsing never opens an audio stream or initializes Media3. */
internal class OpenMusic private constructor(
    val tracks: List<OpenSong>, val files: OpenMusicFiles,
) {
    val byKey = tracks.associateBy { it.key }
    private val publicFiles = tracks.mapNotNull { track -> track.vocal?.let { it.address to track } }.toMap()

    // Reuse the existing verified byte cache only for the very same release
    // URL. Never substitute a title match, accept extra query parameters,
    // or pass a library credential to a public host.
    fun exactRelease(file: MusicFile): OpenSong? {
        if (file.server!=null || !file.stream || file.openSong!=null || file.mirrors.isNotEmpty()) return null
        val address=MusicSourceHttp.approved(file.uri.toString(),file.deliveryHosts) ?: return null
        val song=publicFiles[address] ?: return null
        return song.takeIf { it.title==file.title && it.vocal?.artist==file.artist &&
            (file.album.isEmpty() || file.album==it.vocal.album) &&
            (file.seconds==0 || kotlin.math.abs(file.seconds*1000L-it.durationMs)<=2000L) }
    }
    val installed = tracks.filter { it.included }
    // Refresh on the loader thread when a transfer finishes or fails. The
    // main thread can then rebuild a queue without disk I/O or stale entries.
    @Volatile private var cached = scanCache()
    val initialReport = tracks.map { it.summary(it.key in cached) }
    fun offlineTracks(): List<OpenSong> {
        val ready = cached
        return tracks.filter { it.included || it.key in ready }
    }
    private fun scanCache(): Set<String> {
        val stored = files.cachedHashes()
        return tracks.filter { !it.included && it.hash in stored && files.has(it) }
            .mapTo(linkedSetOf()) { it.key }
    }
    fun cachedKeys(): List<String> {
        val keys = scanCache()
        cached = keys
        return keys.toList()
    }

    companion object {
        const val ARCHIVE_SIZE = 554502698L
        const val RELEASE = "https://github.com/btahir/open-lofi/releases/download/v1.0.0/openlofi.zip"
        const val MAX_ENTRY = 8 * 1024 * 1024
        fun load(context: Context): OpenMusic {
            val root = context.assets.open("jimi_music/open-lofi.json").bufferedReader().use { JSONObject(it.readText()) }
            require(root.getString("license") == "CC0-1.0" && root.getString("release") == "v1.0.0")
            val entries = root.getJSONArray("tracks")
            require(entries.length() == 166)
            val songs = ArrayList<OpenSong>(entries.length())
            val filenames = hashSetOf<String>()
            val hashes = hashSetOf<String>()
            val safe = Regex("[a-z0-9-]{1,96}\\.mp3")
            val assets = context.assets.list("jimi_music").orEmpty().toSet()
            for (i in 0 until entries.length()) {
                val row = entries.getJSONObject(i)
                val song = OpenSong(row.getString("file"),row.getString("zh"),row.getString("name"),
                    row.getString("group"),row.getString("genre"),row.getLong("ms"),row.getLong("start"),
                    row.getInt("packed"),row.getInt("bytes"),row.getString("sha"),row.getBoolean("asset"))
                require(safe.matches(song.filename) && filenames.add(song.filename))
                require(hashes.add(song.hash) && MusicDocuments.validKey(song.hash))
                require(song.packed in 1..MAX_ENTRY && song.bytes in 1..MAX_ENTRY &&
                    song.start in 0..ARCHIVE_SIZE-song.packed && song.durationMs in 1000L..900000L)
                require(!song.included || song.filename in assets)
                songs.add(song)
            }
            require(songs.count { it.included } == 3)
            // An incomplete optional catalogue must not disable offline music.
            val vocals = runCatching { OpenVocal.read(context) }.getOrDefault(emptyList())
            for (song in vocals) {
                if (filenames.add(song.filename) && hashes.add(song.hash)) songs.add(song)
            }
            return OpenMusic(songs, OpenMusicFiles(File(context.cacheDir, "jimi-open-lofi-v1")))
        }
    }
}

/**
 * Only the requested MP3 is fetched. A server ignoring Range must not make
 * the device download the full archive. Never follow redirects to third-party
 * plugin domains. A partial file is never visible to the playback engine.
 */
internal class OpenMusicFiles(private val dir: File, private val factory: Call.Factory = client) {
    companion object {
        const val MAX_DISK = 40L * 1024 * 1024
        private val trusted = setOf("release-assets.githubusercontent.com","objects.githubusercontent.com")
        private val client by lazy {
            OkHttpClient.Builder().connectTimeout(7,TimeUnit.SECONDS).readTimeout(12,TimeUnit.SECONDS)
                .callTimeout(30,TimeUnit.SECONDS).followRedirects(false).followSslRedirects(false).build()
        }
        private val writeLock = Any()
    }

    private fun target(song: OpenSong) = File(dir, song.hash + ".mp3")
    fun cachedHashes(): Set<String> = dir.listFiles().orEmpty().asSequence()
        .filter { it.extension == "mp3" }.map { it.nameWithoutExtension }.toSet()
    fun has(song: OpenSong) = target(song).let { it.isFile && it.length() == song.bytes.toLong() }
    private fun check(song: OpenSong, file: File): Boolean {
        if (!file.isFile || file.length() != song.bytes.toLong()) return false
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().buffered().use { input ->
            val buffer = ByteArray(32768)
            while (true) {
                val n = input.read(buffer)
                if (n < 0) break
                digest.update(buffer,0,n)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it) } == song.hash
    }

    private fun expand(song: OpenSong, compressed: InputStream, tmp: File) {
        val inflater = Inflater(true)
        try {
            val source = InflaterInputStream(compressed,inflater,32768)
            var written = 0
            tmp.outputStream().buffered().use { output ->
                val buffer = ByteArray(32768)
                while (true) {
                    if (Thread.currentThread().isInterrupted) throw InterruptedIOException()
                    val count = source.read(buffer)
                    if (count < 0) break
                    written += count
                    if (written > song.bytes) throw IOException("曲目长度不符")
                    output.write(buffer,0,count)
                }
            }
            if (written != song.bytes || !inflater.finished() || inflater.bytesRead != song.packed.toLong())
                throw IOException("曲目不完整")
        } finally {
            inflater.end()
        }
    }

    private fun fetch(song: OpenSong, tmp: File, callChanged: (Call?) -> Unit) {
        song.vocal?.let { return it.fetch(factory,song.bytes,tmp,callChanged) }
        val end = song.start + song.packed - 1
        var request = Request.Builder().url(OpenMusic.RELEASE)
            .header("Range","bytes=${song.start}-$end")
            .header("Accept-Encoding","identity").header("User-Agent","JIMI-OpenMusic/1.0").build()
        for (hop in 0..1) {
            val call = factory.newCall(request)
            callChanged(call)
            try {
                call.execute().use { reply ->
                    if (hop == 0 && reply.isRedirect) {
                        val next = reply.header("Location")?.let { request.url.resolve(it) }
                        if (next == null || !next.isHttps || next.port != 443 || next.host !in trusted ||
                            next.username.isNotEmpty() || next.password.isNotEmpty())
                            throw IOException("曲库跳转不可用")
                        request = request.newBuilder().url(next).build()
                    } else {
                        val body = reply.body ?: throw IOException("曲库无数据")
                        val expected = "bytes ${song.start}-$end/${OpenMusic.ARCHIVE_SIZE}"
                        if (reply.code != 206 || reply.header("Content-Range") != expected ||
                            (body.contentLength() >= 0 && body.contentLength()!=song.packed.toLong()))
                            throw IOException("曲库不支持分段读取")
                        expand(song,body.byteStream(),tmp)
                        return
                    }
                }
            } finally { callChanged(null) }
        }
        throw IOException("曲库请求失败")
    }

    fun resolve(song: OpenSong, allowNetwork: Boolean, callChanged: (Call?) -> Unit): File {
        val found = target(song)
        synchronized(writeLock) {
            if (check(song,found)) {
                found.setLastModified(System.currentTimeMillis())
                return found
            }
            // An interrupted or damaged cache entry must stop showing up in
            // "offline". This directory contains only our own verified media.
            if (found.isFile) found.delete()
        }
        if (!allowNetwork) throw IOException("当前曲目尚未缓存")
        if (!dir.isDirectory && !dir.mkdirs() && !dir.isDirectory) throw IOException("无法打开缓存")
        val tmp = File.createTempFile("open-", ".part", dir)
        try {
            fetch(song,tmp,callChanged)
            if (!check(song,tmp)) throw IOException("曲目校验失败")
            synchronized(writeLock) {
                if (!tmp.renameTo(found) && !check(song,found)) throw IOException("缓存保存失败")
                var used=found.length()
                for (file in dir.listFiles().orEmpty().filter { it!=found && it.extension=="mp3" &&
                    MusicDocuments.validKey(it.nameWithoutExtension) }.sortedByDescending { it.lastModified() }) {
                    used+=file.length()
                    if (used>MAX_DISK) file.delete()
                }
            }
            return found
        } finally { tmp.delete() }
    }
}

/** One source selection path for the player and integration tests. */
@androidx.annotation.OptIn(UnstableApi::class)
internal fun MusicFile.mediaDataSource(context: Context, music: OpenMusic?, allowNetwork: Boolean,
                                      cached: (OpenMusic) -> Unit): DataSource {
    val song = openSong ?: music?.exactRelease(this)
    return when {
        song!=null && music!=null -> OpenMusicDataSource(context,song,music.files,
            if (openSong!=null) allowNetwork else true) { cached(music) }
        stream -> MusicStream(this)
        else -> androidx.media3.datasource.ContentDataSource(context)
    }
}

/** Blocking work occurs on Media3's loader, not the main or Flet thread. */
@androidx.annotation.OptIn(UnstableApi::class)
internal class OpenMusicDataSource(
    context: Context, private val song: OpenSong, private val files: OpenMusicFiles,
    private val network: Boolean, private val progress: () -> Unit,
) : DataSource {
    private val delegate: DataSource = if(song.included) AssetDataSource(context) else FileDataSource()
    @Volatile private var call: Call? = null
    @Volatile private var closed = false
    override fun addTransferListener(listener: TransferListener) = delegate.addTransferListener(listener)
    override fun getUri(): Uri = song.locator
    override fun open(spec: DataSpec): Long {
        closed = false
        if (song.included) return delegate.open(spec.withUri(song.locator))
        val file = try {
            files.resolve(song,network) {
                call = it
                if (it != null && closed) it.cancel()
            }
        } catch (error: IOException) {
            progress()
            throw error
        }
        val bytes = delegate.open(spec.withUri(Uri.fromFile(file)))
        progress()
        return bytes
    }
    override fun read(buffer: ByteArray, offset: Int, length: Int) = delegate.read(buffer,offset,length)
    override fun close() {
        closed = true
        call?.cancel()
        call=null
        delegate.close()
    }
}
