package com.jimi.liquidglass

import android.content.ContentResolver
import android.net.Uri
import android.os.CancellationSignal
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import java.text.Normalizer

/**
 * A single Android directory grant. Only names and document IDs are read during
 * discovery. Do not open audio (a cloud provider might download a whole song)
 * or pair an LRC with another album just because their base names match.
 */
internal object MusicFolder {
    private const val MAX_ENTRIES = 4096
    private const val MAX_FOLDERS = 64
    private val columns = arrayOf(Document.COLUMN_DOCUMENT_ID,Document.COLUMN_DISPLAY_NAME,
        Document.COLUMN_MIME_TYPE,Document.COLUMN_FLAGS,Document.COLUMN_SIZE)

    fun parent(uri: Uri): Uri? = runCatching {
        require(MusicDocuments.validUri(uri) && DocumentsContract.isTreeUri(uri))
        val id = DocumentsContract.getTreeDocumentId(uri)
        require(id.isNotBlank())
        DocumentsContract.buildTreeDocumentUri(checkNotNull(uri.authority),id)
    }.getOrNull()

    fun scan(resolver: ContentResolver, tree: Uri, stop: CancellationSignal): MusicSelection {
        require(parent(tree) == tree)
        val pending = ArrayDeque<String>()
        val seen = mutableSetOf<String>()
        val root = DocumentsContract.getTreeDocumentId(tree)
        pending.add(root)
        seen.add(root)
        val songs = linkedMapOf<Uri,MusicFile>()
        val lyrics = mutableMapOf<String,Uri>()
        var left = MAX_ENTRIES
        var truncated = false
        while (pending.isNotEmpty() && left>0 && songs.size < MusicDocuments.LIMIT) {
            stop.throwIfCanceled()
            val folder = pending.removeFirst()
            val rows = mutableListOf<Pair<Uri,String>>()
            val children = mutableListOf<String>()
            var hidden = false
            val grant = DocumentsContract.buildChildDocumentsUriUsingTree(tree,folder)
            val cursor = try {
                resolver.query(grant,columns,null,null,null,stop)
            } catch (e:Exception) {
                stop.throwIfCanceled()
                if (folder==root) throw e
                null
            }
            cursor?.use {
                val idCol = it.getColumnIndexOrThrow(Document.COLUMN_DOCUMENT_ID)
                val nameCol = it.getColumnIndexOrThrow(Document.COLUMN_DISPLAY_NAME)
                val mimeCol = it.getColumnIndexOrThrow(Document.COLUMN_MIME_TYPE)
                val flags = it.getColumnIndex(Document.COLUMN_FLAGS)
                val size = it.getColumnIndex(Document.COLUMN_SIZE)
                while (left>0 && it.moveToNext()) {
                    left--
                    stop.throwIfCanceled()
                    val name = it.getString(nameCol) ?: continue
                    if (name.equals(".nomedia",ignoreCase=true)) { hidden=true; break }
                    if (name.length !in 1..512 || name.startsWith('.') || name.any(Char::isISOControl)) continue
                    val id = it.getString(idCol)?.takeIf { value -> value.length in 1..2048 } ?: continue
                    val mime = it.getString(mimeCol).orEmpty()
                    if (mime==Document.MIME_TYPE_DIR) {
                        if (seen.size<MAX_FOLDERS && seen.add(id)) children.add(id)
                        else if (id !in seen) truncated=true
                        continue
                    }
                    if (mime.startsWith("video/",ignoreCase=true) ||
                        (flags>=0 && it.getInt(flags) and Document.FLAG_VIRTUAL_DOCUMENT != 0) ||
                        (size>=0 && !it.isNull(size) && it.getLong(size)==0L)) continue
                    if (MusicSelection.isAudio(name) || name.endsWith(".lrc",true))
                        rows.add(DocumentsContract.buildDocumentUriUsingTree(tree,id) to name)
                }
            }
            if (hidden) continue
            pending.addAll(children)
            val groups=rows.groupBy { Normalizer.normalize(it.second.substringBeforeLast('.'),
                Normalizer.Form.NFC).trim().lowercase() }
            for (group in groups.toSortedMap().values) {
                if (songs.size>=MusicDocuments.LIMIT) { truncated=true; break }
                if (group.size>MusicDocuments.LIMIT*2) { truncated=true; continue }
                val selected=MusicSelection.pair(group)
                for (song in selected.tracks) {
                    if (songs.size>=MusicDocuments.LIMIT) { truncated=true; break }
                    songs[song.uri] = song.copy(fromFolder=true)
                    selected.lyrics[song.id]?.let { lyrics[song.id]=it }
                }
            }
        }
        stop.throwIfCanceled()
        return MusicSelection(songs.values.toList(),lyrics,truncated || pending.isNotEmpty() || left==0)
    }
}
