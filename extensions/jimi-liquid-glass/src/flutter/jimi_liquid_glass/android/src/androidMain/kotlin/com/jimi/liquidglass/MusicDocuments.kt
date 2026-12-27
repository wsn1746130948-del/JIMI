package com.jimi.liquidglass

import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.os.Build
import android.provider.OpenableColumns
import android.util.AtomicFile
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.io.InputStream
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.nio.charset.Charset
import java.nio.charset.CodingErrorAction
import java.nio.ByteBuffer
import java.security.MessageDigest
import java.text.Normalizer

/** Only the user selection. Directory scans group siblings before pairing. */
internal data class MusicSelection(
    val tracks: List<MusicFile>, val lyrics: Map<String, Uri> = emptyMap(),
    val truncated: Boolean = false, val noFilenameMatch: Boolean = false,
) {
    companion object {
        private val audio = setOf("mp3", "m4a", "aac", "flac", "ogg", "opus", "wav", "oga", "webm")
        fun isAudio(name: String) = name.substringAfterLast('.', "").lowercase() in audio
        fun pair(files: List<Pair<Uri, String>>): MusicSelection {
            val songs = mutableListOf<MusicFile>()
            val groups = mutableMapOf<Pair<String?,String>,MutableList<String>>()
            val sidecars = mutableMapOf<Pair<String?,String>,MutableList<Uri>>()
            for ((uri,name) in files.distinctBy { it.first }.take(2 * MusicDocuments.LIMIT)) {
                if (!MusicDocuments.validUri(uri) || name.length !in 1..512) continue
                val base = name.substringBeforeLast('.', "").trim()
                if (base.isEmpty()) continue
                val key = uri.authority to Normalizer.normalize(base,Normalizer.Form.NFC).lowercase()
                when (name.substringAfterLast('.').lowercase()) {
                    "lrc" -> sidecars.getOrPut(key) { mutableListOf() }.add(uri)
                    in audio -> {
                        val song = MusicFile(uri,base.take(180))
                        songs.add(song)
                        groups.getOrPut(key) { mutableListOf() }.add(song.id)
                    }
                }
            }
            // Two differently encoded songs with the same name can have
            // different timings. In that case leave manual association intact.
            val pairs = buildMap {
                for ((key,ids) in groups) {
                    val song = ids.singleOrNull() ?: continue
                    val lyric = sidecars[key]?.singleOrNull() ?: continue
                    put(song,lyric)
                }
            }
            return MusicSelection(songs.take(MusicDocuments.LIMIT),pairs)
        }
    }
}

internal data class MusicFile(val uri: Uri, val name: String, val title: String = "", val artist: String = "",
                              val sourceId: String = "", val sourceName: String = "",
                              val text: String = "", val artwork: String = "",
                              val server: MusicLibraryServer? = null, val songId: String = "",
                              val openSong: OpenSong? = null, val instrumental: Boolean = false,
                              val providerId: String = "", val deliveryHosts: Set<String> = emptySet(),
                              val mirrors: List<String> = emptyList(), val album: String = "",
                              val seconds: Int = 0, val preset: Boolean = false, val fromFolder: Boolean = false) {
    val id = sourceId.ifEmpty { MusicDocuments.key("local\n" + uri) }
    val stream get() = sourceId.isNotEmpty()
    val readGrant get() = if (fromFolder) MusicFolder.parent(uri) ?: uri else uri
}

internal data class MusicShelf(
    val files: List<MusicFile> = emptyList(), val index: Int = 0,
    val position: Long = 0, val online: Boolean = false, val external: Boolean = false,
    val songSearch: Boolean = false, val mode: String = "all",
    val favorites: Set<String> = emptySet(), val openKey: String = "",
    val openPosition: Long = 0, val openFavorites: Set<String> = emptySet(),
    val publicLyrics: Boolean = true
)

/**
 * Private bookmarks, never copies of audio. Only the system document picker
 * supplies URIs. Dart sees indices and opaque keys, not paths or file handles.
 * All reads, artwork conversions and writes run on the serial media worker.
 */
internal class MusicDocuments(private val context: Context, private val scope: String) {
    private val resolver = context.contentResolver
    val lxIndex = LxIndex(resolver)
    private val dir = File(context.noBackupFilesDir, "life-music/" + scope)
    private val grants = File(context.noBackupFilesDir, "life-music/grants")

    init { require(validKey(scope)) }

    fun load(): MusicShelf = runCatching {
        val data = JSONObject(AtomicFile(File(dir, "queue.json")).readFully().toString(Charsets.UTF_8))
        val array = data.getJSONArray("tracks")
        val files = buildList {
            for (i in 0 until minOf(array.length(), LIMIT)) {
                val row = array.getJSONObject(i)
                val uri = Uri.parse(row.getString("uri"))
                if (validUri(uri)) add(MusicFile(uri, row.getString("label").take(180),
                    row.optString("title").take(180), row.optString("artist").take(180),
                    fromFolder=row.optBoolean("folder",false)))
            }
        }
        val liked = data.optJSONArray("favorites")
        val favoriteKeys = buildSet {
            if (liked != null) for (i in 0 until minOf(LIMIT, liked.length())) {
                liked.optString(i).takeIf { validKey(it) }?.let(::add)
            }
        }
        MusicShelf(files, data.optInt("index").coerceIn(0, maxOf(0, files.lastIndex)),
            data.optLong("position").coerceAtLeast(0), data.optBoolean("online"),
            data.optBoolean("external"), data.optBoolean("songSearch"),
            data.optString("mode").takeIf { it == "one" || it == "shuffle" } ?: "all",
            favoriteKeys.intersect(files.map { it.id }.toSet()),
            data.optString("openKey").takeIf(::validKey).orEmpty(),
            data.optLong("openPosition").coerceAtLeast(0),
            buildSet {
                data.optJSONArray("openFavorites")?.let { keys ->
                    for (i in 0 until minOf(keys.length(),200)) keys.optString(i).takeIf(::validKey)?.let(::add)
                }
            },publicLyrics=data.optBoolean("publicLyrics",true))
    }.getOrDefault(MusicShelf())

    fun save(shelf: MusicShelf) {
        val tracks = JSONArray()
        for (track in shelf.files) if (!track.stream) tracks.put(JSONObject().put("uri", track.uri.toString()).put("label", track.name)
            .put("title", track.title).put("artist", track.artist).apply { if (track.fromFolder) put("folder",true) })
        val selected = shelf.files.getOrNull(shelf.index)
        val localIndex = if (selected == null || selected.stream) 0
            else shelf.files.take(shelf.index).count { !it.stream }
        val data = JSONObject().put("tracks", tracks).put("index", localIndex)
            .put("position", if (selected?.stream == true) 0L else shelf.position)
            .put("external", shelf.external).put("online", shelf.online)
            .put("publicLyrics",shelf.publicLyrics)
            .put("songSearch", shelf.songSearch).put("mode", shelf.mode)
            .put("openKey",shelf.openKey).put("openPosition",shelf.openPosition)
            .put("openFavorites", JSONArray(shelf.openFavorites))
            .put("favorites", JSONArray(shelf.favorites.filter { validKey(it) }.takeLast(LIMIT)))
        write("queue.json", data.toString())
    }

    private fun displayName(uri: Uri) = runCatching {
            resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use {
                if (it.moveToFirst()) it.getString(0) else null
            }
        }.getOrNull()

    fun selectedAudio(uris: List<Uri>): List<MusicFile> = uris.distinct().take(LIMIT).mapNotNull { uri ->
        if (!validUri(uri)) return@mapNotNull null
        val name = displayName(uri)?.substringBeforeLast('.')?.trim()?.take(180)
        MusicFile(uri, name?.takeIf { it.isNotEmpty() } ?: "本地歌曲")
    }

    fun selectedPairs(uris: List<Uri>): MusicSelection = MusicSelection.pair(
        uris.distinct().filter(::validUri).take(2 * LIMIT).map { it to displayName(it).orEmpty() })

    fun importSidecar(id: String, uri: Uri): String? {
        if (localLyrics(id) != null) return null
        val lrc = readLyrics(uri)
        if (lrc.isBlank() || '\u0000' in lrc || !Regex("""\[\d{1,3}:\d{2}""").containsMatchIn(lrc)) return null
        bind(id,lrc)
        return lrc
    }

    /** Android grants are app-wide, while playlists are account-scoped. Only
     * claim the accepted rows and never release an unrelated existing grant.
     * Empty markers contain hashes only, not the titles or paths of other users.
     * All stores of this engine share the same single-threaded executor. */
    fun retain(items: List<MusicFile>) {
        val existing = runCatching {
            resolver.persistedUriPermissions.filter { it.isReadPermission }.map { it.uri }.toSet()
        }.getOrNull() ?: return
        for (grant in items.map { it.readGrant }.distinct()) runCatching {
            val owners = File(grants, key("local\n" + grant))
            if (grant in existing && !owners.isDirectory) return@runCatching
            if (grant !in existing) {
                // Transient-only providers may throw here. The current
                // selection can still be played without persistence.
                resolver.takePersistableUriPermission(grant, Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            check(owners.isDirectory || owners.mkdirs())
            File(owners, scope).createNewFile()
        }
    }

    fun forget(items: List<MusicFile>) {
        for (item in items) runCatching { bind(item.id, null) }
        for (grant in items.filterNot { it.stream }.map { it.readGrant }.distinct()) runCatching {
            val owners = File(grants, key("local\n" + grant))
            if (File(owners, scope).delete() && owners.delete()) {
                resolver.releasePersistableUriPermission(grant, Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
        }
    }

    /** Only index user-picked audio. This is never a device-wide library scan. */
    fun tags(track: MusicFile): MusicFile = runCatching {
        val reader = MediaMetadataRetriever()
        try {
            reader.setDataSource(context, track.uri)
            track.copy(
                title = reader.extractMetadata(MediaMetadataRetriever.METADATA_KEY_TITLE)?.trim()?.take(180).orEmpty(),
                artist = reader.extractMetadata(MediaMetadataRetriever.METADATA_KEY_ARTIST)?.trim()?.take(180).orEmpty()
            )
        } finally { reader.release() }
    }.getOrDefault(track)

    fun readLyrics(uri: Uri): String {
        require(validUri(uri))
        return checkNotNull(resolver.openInputStream(uri)).use { decodeLyrics(bounded(it)) }
    }

    fun sourceText(uri: Uri): String {
        require(validUri(uri))
        val input = checkNotNull(resolver.openInputStream(uri)).use { bounded(it,MAX_SCRIPT_BYTES) }
        return decodeLyrics(input).trim().also {
            require(it.length in 1..MAX_SCRIPT_CHARS && '\u0000' !in it && it.toByteArray().size <= MAX_SCRIPT_BYTES)
        }
    }

    // In particular two untitled M3U lists must not both appear as "我的歌单".
    // Read the picker display name only, never derive a label from the URI.
    private fun sourceLabel(name: String?) = name?.substringBeforeLast('.')?.trim()?.takeIf { label ->
        label.isNotEmpty() && label.none { it.isISOControl() || it in "\\/:?#=" }
    }?.take(44)

    fun selectedSource(uri: Uri): MusicProvider {
        val text = sourceText(uri)
        return MusicProvider.parse(uri,text,sourceLabel(displayName(uri)))
    }

    internal class UnsupportedList : IllegalArgumentException()
    internal class BadList : IllegalArgumentException()

    fun restoreBuiltin(settings: JSONObject): MusicProvider {
        val list = LxMusicSource.restore(settings,lxIndex)
        return MusicProvider.builtinLx(context,list,sourceLabel(displayName(list.document)))
    }

    // A playlist alone may opt into the embedded adapter only through an
    // explicit file picker. Never treat arbitrary JSON or JS as a preset.
    private fun singleProvider(uri: Uri): MusicProvider {
        val name = displayName(uri)
        val extension = name?.substringAfterLast('.', "")?.lowercase()
        if (extension != "lxmc" && extension != "json") return selectedSource(uri)
        val list = try { lxIndex.open(uri) } catch (_: Exception) {
            if (extension == "lxmc") throw BadList()
            return selectedSource(uri)
        }
        if (extension == "json" && !list.typedExport) {
            lxIndex.clear()
            return selectedSource(uri)
        }
        val counts = list.builtinCounts(MusicProvider.builtinSites.keys)
        if (counts.isEmpty()) {
            lxIndex.clear()
            throw UnsupportedList()
        }
        val source = LxMusicSource(uri,list.digest,counts.values.sum(),lxIndex,
            available=counts.keys,builtin=true)
        check(source.restrictTo(JSONArray(counts.keys.toList())))
        return MusicProvider.builtinLx(context,source,sourceLabel(name))
    }

    // Allow one gesture in the Android picker for a JS + LX playlist pair.
    // Never use selection order to decide which document is executable.
    fun selectedProvider(selected:List<Uri>): MusicProvider {
        if (selected.size==1) return singleProvider(selected.single())
        require(selected.size==2 && selected.distinct().size==2)
        val names=selected.associateWith { displayName(it)?.substringAfterLast('.')?.lowercase() }
        val js=names.filterValues { it=="js" }.keys.single()
        val list=names.filterValues { it=="lxmc" || it=="json" }.keys.single()
        val source=selectedSource(js)
        require(source.lx)
        source.pair(lxIndex.select(list))
        return source
    }

    // Save a bookmark and digest only. Reapproval is mandatory if a file
    // manager or cloud drive later replaces the script or its approved hosts.
    private fun sourceBook(): JSONObject? = runCatching {
        JSONObject(AtomicFile(File(dir, "source.json")).readFully().toString(Charsets.UTF_8))
    }.getOrNull()

    fun sourceSettings(): JSONObject? = sourceBook()?.takeUnless { it.optJSONArray("sources")?.length() == 0 }

    // An empty saved selection is an explicit opt-out. A missing book
    // or one created before bundled sources existed needs initial defaults.
    fun initialSources(): Pair<List<JSONObject>,Boolean> {
        val state = sourceBook()
        return sourceRows(state) to (state?.optBoolean("presetsConfigured") != true)
    }

    // Users with a previous public catalogue get this new preset once. An
    // explicitly empty, local-only or manually edited current book stays so.
    fun upgradeLxSearch(rows: List<JSONObject>) =
        rows.any { it.optString("preset") == "audius" } &&
        rows.none { it.optString("preset") == "lx_online" } &&
        sourceBook()?.optBoolean("lxSearchConfigured") != true

    fun restoreLibrary(settings: JSONObject) =
        LibraryVault(scope).open(settings.getString("library"))

    /** One source keeps its legacy representation. The first addition upgrades
     * the same account file atomically. No search term or resolved URL is saved. */
    fun sourceList(): List<JSONObject> = sourceRows(sourceSettings())

    private fun sourceRows(saved: JSONObject?): List<JSONObject> {
        if (saved == null) return emptyList()
        val rows = saved.optJSONArray("sources") ?: return listOf(saved)
        return (0 until minOf(MAX_SOURCES,rows.length())).mapNotNull(rows::optJSONObject)
    }

    fun saveSource(source: MusicProvider?, ordinary: Boolean, post: Boolean = source?.postAllowed == true) =
        saveSources(listOfNotNull(source?.let { MusicAccess(it,ordinary,post) }))

    fun saveSources(sources: List<MusicAccess>, presetsConfigured: Boolean = false) {
        require(sources.size <= MAX_SOURCES && sources.distinctBy { it.provider.digest }.size == sources.size)
        require(sources.count { it.provider.server != null } <= 1 && sources.count { it.provider.lyricsOnly } <= 1)
        val old = sourceList()
        val prior = old.flatMap { row -> listOf("uri","lxList").mapNotNull { field ->
            row.optString(field).takeIf(String::isNotBlank)?.let(Uri::parse)
        } }
            .filter(::validUri).toSet()
        val rows = sources.map { access ->
            val source = access.provider
            val row = JSONObject().put("ordinary",access.ordinary && !source.lyricsOnly)
            when {
                source.audius -> row.put("preset","audius").put("digest",source.digest)
                source.bundled -> row.put("preset","duru").put("digest",source.digest)
                source.lxOnline -> row.put("preset","lx_online").put("digest",source.digest)
                source.lxBuiltin -> row.put("preset","lx_builtin").put("digest",source.digest)
                source.server != null -> row.put("library",source.server.seal(LibraryVault(scope)))
                else -> row.put("uri",checkNotNull(source.uri).toString()).put("digest",source.digest)
                    .put("post",source.requestsPost && access.post)
            }
            if (source.lx && !source.lxOnline) checkNotNull(source.lxSource).save(row)
            row
        }
        val incoming = sources.flatMap { listOfNotNull(it.provider.uri,it.provider.lxSource?.document) }.toSet()
        val granted = (incoming-prior).map { MusicFile(it,"音乐来源") }
        retain(granted)
        try {
            when {
                rows.isEmpty() && !presetsConfigured -> {
                    val file = AtomicFile(File(dir,"source.json"))
                    file.delete()
                    check(!file.baseFile.exists())
                }
                else -> {
                    val page = rows.singleOrNull() ?: JSONObject().put("sources",JSONArray(rows))
                    if (presetsConfigured) page.put("presetsConfigured",true).put("lxSearchConfigured",true)
                    write("source.json",page.toString())
                }
            }
        } catch (failure: Exception) {
            forget(granted)
            throw failure
        }
        if (old.any { it.has("library") } && sources.none { it.provider.server != null })
            runCatching { LibraryVault(scope).remove() }
        forget((prior-incoming).map { MusicFile(it,"音乐来源") })
    }

    fun localLyrics(id: String): String? {
        require(validKey(id))
        return runCatching { AtomicFile(File(dir, id + ".lrc")).readFully().toString(Charsets.UTF_8) }.getOrNull()
    }

    fun bind(id: String, lrc: String?) {
        require(validKey(id))
        if (lrc == null) AtomicFile(File(dir, id + ".lrc")).delete()
        else {
            require(lrc.length <= MAX_LRC)
            write(id + ".lrc", lrc)
        }
    }

    private fun write(name: String, content: String) {
        check(dir.isDirectory || dir.mkdirs())
        // AtomicFile.finishWrite() can return normally when the final rename
        // fails. A stale opt-in must not be reported as a successful write.
        // Use checked, same-directory replacement wherever NIO is available.
        if (Build.VERSION.SDK_INT >= 26) {
            val temporary = File(dir, name + ".tmp")
            try {
                FileOutputStream(temporary).use {
                    it.write(content.toByteArray())
                    it.fd.sync()
                }
                Files.move(temporary.toPath(), File(dir, name).toPath(),
                    StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
            } finally {
                if (temporary.exists()) temporary.delete()
            }
            return
        }
        val target = AtomicFile(File(dir, name))
        val output = target.startWrite()
        try {
            output.write(content.toByteArray())
            target.finishWrite(output)
        } catch (error: Exception) {
            target.failWrite(output)
            throw error
        }
    }

    companion object {
        const val LIMIT = 80
        const val MAX_SOURCES = 8
        const val MAX_LRC = 256 * 1024
        // Scripts travel through a pipe, never a multi-megabyte Binder parcel.
        // LRC and plain-text selections keep their independent small limit.
        const val MAX_SCRIPT_BYTES = 1536 * 1024
        const val MAX_SCRIPT_CHARS = 1250000
        private val keyFormat = Regex("[0-9a-f]{64}")
        fun validKey(value: String) = keyFormat.matches(value)
        fun validUri(uri: Uri) = uri.scheme == "content" && !uri.authority.isNullOrEmpty() &&
            uri.toString().length <= 4096
        // The exact lowercase digest is part of existing bookmarks. Avoid
        // constructing a Formatter per byte for each search hit on Android.
        private const val HEX = "0123456789abcdef"
        fun key(source: String): String {
            val digest = MessageDigest.getInstance("SHA-256").digest(source.toByteArray())
            return buildString(64) {
                for (byte in digest) {
                    val value = byte.toInt() and 255
                    append(HEX[value ushr 4])
                    append(HEX[value and 15])
                }
            }
        }

        fun bounded(input: InputStream, limit: Int = MAX_LRC): ByteArray {
            val bytes = ByteArrayOutputStream()
            val block = ByteArray(8192)
            while (true) {
                val n = input.read(block)
                if (n < 0) break
                require(n > 0 && bytes.size() + n <= limit)
                bytes.write(block, 0, n)
            }
            return bytes.toByteArray()
        }

        fun decodeLyrics(bytes: ByteArray): String {
            val bom = bytes.size >= 2 && ((bytes[0] == 0xff.toByte() && bytes[1] == 0xfe.toByte()) ||
                (bytes[1] == 0xff.toByte() && bytes[0] == 0xfe.toByte()))
            if (bom) return bytes.toString(Charsets.UTF_16)
            return runCatching {
                Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                    .decode(ByteBuffer.wrap(bytes)).toString().removePrefix("\uFEFF")
            }.getOrElse { bytes.toString(Charset.forName("GB18030")) }
        }

        // Embedded cover art can be larger than the rest of a short recording.
        // Decode at the card's maximum useful resolution, off the main thread.
        fun cover(raw: ByteArray?, external: Bitmap?): ByteArray? {
            if (raw == null && external == null) return null
            return runCatching {
                val bitmap = external ?: run {
                    val bytes = checkNotNull(raw)
                    require(bytes.size in 1..(8 * 1024 * 1024))
                    val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                    BitmapFactory.decodeByteArray(bytes, 0, bytes.size, options)
                    val edge = maxOf(options.outWidth, options.outHeight)
                    require(edge in 1..32768)
                    while (edge / options.inSampleSize > 960) options.inSampleSize *= 2
                    options.inJustDecodeBounds = false
                    checkNotNull(BitmapFactory.decodeByteArray(bytes, 0, bytes.size, options))
                }
                val scale = minOf(1f, 720f / maxOf(bitmap.width, bitmap.height))
                val small = Bitmap.createScaledBitmap(bitmap, maxOf(1, (bitmap.width * scale).toInt()),
                    maxOf(1, (bitmap.height * scale).toInt()), true)
                ByteArrayOutputStream().use {
                    check(small.compress(Bitmap.CompressFormat.JPEG, 91, it))
                    it.toByteArray()
                }
            }.getOrNull()
        }
    }
}
