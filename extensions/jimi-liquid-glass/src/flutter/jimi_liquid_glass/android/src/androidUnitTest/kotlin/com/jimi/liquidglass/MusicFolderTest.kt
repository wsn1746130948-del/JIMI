package com.jimi.liquidglass

import android.content.ContentProvider
import android.content.ContentValues
import android.content.res.AssetFileDescriptor
import android.database.MatrixCursor
import android.net.Uri
import android.os.CancellationSignal
import android.os.OperationCanceledException
import android.os.ParcelFileDescriptor
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import androidx.media3.datasource.ContentDataSource
import androidx.media3.datasource.DataSpec
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowContentResolver
import java.io.File
import java.security.MessageDigest

@RunWith(RobolectricTestRunner::class)
@Config(sdk=[33])
class MusicFolderTest {
    private val app get() = RuntimeEnvironment.getApplication()
    private val tree = DocumentsContract.buildTreeDocumentUri("music-test.documents","root")
    private class Folders(private val large:Boolean):ContentProvider() {
        val visited=mutableListOf<String>()
        val data=mutableMapOf<String,File>()
        val opened=mutableListOf<String>()
        var searchFixture = false
        var empty = false
        override fun openAssetFile(uri: Uri,mode:String): AssetFileDescriptor {
            check(mode=="r")
            val id=DocumentsContract.getDocumentId(uri)
            opened.add(id)
            val file=data.getValue(id)
            return AssetFileDescriptor(ParcelFileDescriptor.open(file,ParcelFileDescriptor.MODE_READ_ONLY),0,file.length())
        }
        override fun onCreate()=true
        override fun getType(uri:Uri)="vnd.android.document/directory"
        override fun insert(uri:Uri,values:ContentValues?):Uri?=null
        override fun delete(uri:Uri,selection:String?,selectionArgs:Array<out String>?)=0
        override fun update(uri:Uri,values:ContentValues?,selection:String?,selectionArgs:Array<out String>?)=0
        override fun query(uri:Uri,projection:Array<out String>?,selection:String?,args:Array<out String>?,order:String?):MatrixCursor {
            val folder=DocumentsContract.getDocumentId(uri)
            visited.add(folder)
            val result=MatrixCursor(arrayOf(Document.COLUMN_DOCUMENT_ID,Document.COLUMN_DISPLAY_NAME,
                Document.COLUMN_MIME_TYPE,Document.COLUMN_FLAGS,Document.COLUMN_SIZE))
            fun entry(id:String,name:String,type:String="audio/mpeg",flags:Int=0,size:Long=123L) {
                result.addRow(arrayOf<Any>(id,name,type,flags,size))
            }
            if (empty) return result
            if (searchFixture) {
                if (folder == "root") {
                    for (i in 1..120) entry("other-$i","无关曲目$i.mp3")
                    for (i in 1..90) entry("similar-$i","夜航（现场版$i）.flac")
                    entry("late","子目录",Document.MIME_TYPE_DIR)
                } else {
                    entry("match","02. 录音员 - 夜 航.mp3")
                    entry("bound","02. 录音员 - 夜 航.LRC","text/plain")
                    entry("next","03. 录音员 - 白昼.wav")
                    entry("other-lyric","03. 录音员 - 白昼.lrc","text/plain")
                }
                return result
            }
            if(large) {
                for(i in 1..120)entry("music-$i","第${i}首.mp3")
                return result
            }
            when(folder) {
                "root" -> {
                    entry("a","专辑甲",Document.MIME_TYPE_DIR)
                    entry("b","专辑乙",Document.MIME_TYPE_DIR)
                    entry("hidden","隐藏",Document.MIME_TYPE_DIR)
                    entry("empty","空音频.mp3",size=0L)
                    entry("cloud","虚拟文件.mp3",flags=Document.FLAG_VIRTUAL_DOCUMENT)
                    entry("secret",".hidden.flac")
                    entry("unknown","不可播放.ncm")
                    entry("video","录像.webm","video/webm")
                }
                "a" -> {
                    entry("root","循环",Document.MIME_TYPE_DIR)
                    entry("a1","同名.mp3")
                    entry("a2","同名.LRC","text/plain")
                }
                "b" -> {
                    entry("b1","同名.flac")
                    entry("b2","多个版本.mp3")
                    entry("b3","多个版本.m4a")
                    entry("b4","多个版本.lrc","text/plain")
                }
                "hidden" -> { entry("hidden1","录音.mp3");entry("hide",".nomedia","text/plain") }
            }
            return result
        }
    }
    private fun documents(large:Boolean=false):Folders {
        val storage=Folders(large)
        storage.attachInfo(app,android.content.pm.ProviderInfo().apply {
            authority=tree.authority
            name=Folders::class.java.name
            packageName=app.packageName
            applicationInfo=app.applicationInfo
            grantUriPermissions=true
        })
        ShadowContentResolver.registerProviderInternal(checkNotNull(tree.authority),storage)
        return storage
    }

    @Test fun keywordSearchRanksExactLateMatchBeforeLimitingAndNeverOpensMedia() {
        val stub = documents().apply { searchFixture = true }
        fun find(query: String) = MusicFolder.scan(app.contentResolver, tree, CancellationSignal(), query=query)
        val rows = find("夜航")
        assertEquals(80, rows.tracks.size)
        assertTrue(rows.truncated)
        assertEquals(listOf("root","late"),stub.visited)
        assertEquals("match", DocumentsContract.getDocumentId(rows.tracks.first().uri))
        assertTrue(rows.tracks.all { "夜" in it.name && it.fromFolder })
        assertEquals("bound",DocumentsContract.getDocumentId(rows.lyrics.getValue(rows.tracks.first().id)))
        assertEquals(1,rows.lyrics.size)
        for (q in listOf("夜航录音员","录音员《夜航》","夜航　录音员")) {
            val exact = find(q)
            assertFalse(exact.truncated)
            assertEquals(rows.tracks.first(),exact.tracks.single())
            assertEquals(rows.lyrics,exact.lyrics)
        }
        assertTrue(stub.opened.isEmpty())
    }

    @Test fun missedNamesAreDifferentFromEmptyTreesAndCannotImportOtherTracks() {
        val stub = documents()
        fun find(query: String) = MusicFolder.scan(app.contentResolver, tree, CancellationSignal(), query=query)
        for (q in listOf("录音","未知 版本","《》","录像")) {
            val result = find(q)
            assertTrue(result.noFilenameMatch)
            assertTrue(result.tracks.isEmpty() && result.lyrics.isEmpty())
        }
        assertTrue(find("多个版本").lyrics.isEmpty())
        assertEquals(2,find("同名").tracks.size)
        stub.empty = true
        assertFalse(find("未知").noFilenameMatch)
        assertTrue(runCatching { find(" ") }.isFailure)
        assertTrue(runCatching { find("a".repeat(121)) }.isFailure)
        val cancelled = CancellationSignal().apply { cancel() }
        assertTrue(runCatching { MusicFolder.scan(app.contentResolver, tree, cancelled, query="同名") }
            .exceptionOrNull() is OperationCanceledException)
        assertTrue(stub.opened.isEmpty())
    }
    @Test fun readsOnlyApprovedNamesAndPairsOnlyWithinTheSameDirectory() {
        val stub=documents()
        val batch=MusicFolder.scan(app.contentResolver,tree,CancellationSignal())
        assertEquals(4,batch.tracks.size)
        assertEquals(1,batch.lyrics.size)
        assertEquals(listOf("root","a","b","hidden"),stub.visited)
        val one=batch.tracks.single { DocumentsContract.getDocumentId(it.uri)=="a1" }
        assertEquals("a2",DocumentsContract.getDocumentId(batch.lyrics.getValue(one.id)))
        assertTrue(batch.tracks.all { it.fromFolder && it.readGrant==tree && !it.stream })
        val first=MusicDocuments(app,MusicDocuments.key("one"))
        val second=MusicDocuments(app,MusicDocuments.key("two"))
        first.save(MusicShelf(files=batch.tracks))
        assertTrue(first.load().files.all { it.readGrant==tree })
        assertEquals(batch.tracks,first.load().files)
        assertTrue(second.load().files.isEmpty())
        first.retain(batch.tracks)
        second.retain(batch.tracks)
        fun hasPermission()=app.contentResolver.persistedUriPermissions.any {it.uri==tree && it.isReadPermission}
        assertTrue(hasPermission())
        first.forget(batch.tracks)
        assertTrue(hasPermission())
        second.forget(batch.tracks)
        assertFalse(hasPermission())
    }
    @androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)
    @Test fun selectedSongFlowsFromFolderToMedia3AndItsLyricStaysInTheSelectedAccount() {
        val provider=documents()
        val sample=OpenMusic.load(app).installed.first()
        val mp3=File(app.cacheDir,"folder-audio.mp3")
        app.assets.open("jimi_music/"+sample.filename).use { input ->
            mp3.outputStream().use { output -> input.copyTo(output) }
        }
        val cue="[00:12.96]测试标记"
        provider.data["a1"]=mp3
        provider.data["a2"]=File(app.cacheDir,"folder-text.lrc").apply { writeText(cue) }
        val result=MusicFolder.scan(app.contentResolver,tree,CancellationSignal())
        assertTrue(provider.opened.isEmpty())
        val song=result.tracks.single { result.lyrics.containsKey(it.id) }
        val first=MusicDocuments(app,MusicDocuments.key("folder-host-one"))
        val second=MusicDocuments(app,MusicDocuments.key("folder-host-two"))
        assertEquals(cue,first.importSidecar(song.id,result.lyrics.getValue(song.id)))
        assertNull(second.localLyrics(song.id))
        val audio=ContentDataSource(app)
        val digest=MessageDigest.getInstance("SHA-256")
        var size=0
        try {
            audio.open(DataSpec(song.uri))
            val buffer=ByteArray(8192)
            while (true) {
                val n=audio.read(buffer,0,buffer.size)
                if(n<0)break
                assertTrue(n>0)
                digest.update(buffer,0,n)
                size+=n
            }
        } finally {audio.close()}
        assertEquals(sample.bytes,size)
        assertEquals(sample.hash,digest.digest().joinToString("") { "%02x".format(it) })
        assertEquals(listOf("a2","a1"),provider.opened)
        first.forget(result.tracks)
        assertNull(first.localLyrics(song.id))
        assertEquals(size.toLong(),mp3.length())
    }

    @Test fun selectionIsBoundedAndRejectsFilesOrCancelledScans() {
        val stub=documents(true)
        val stop=CancellationSignal().apply { cancel() }
        assertTrue(runCatching { MusicFolder.scan(app.contentResolver,tree,stop) }.exceptionOrNull() is OperationCanceledException)
        val bad=DocumentsContract.buildDocumentUriUsingTree(tree,"other")
        assertTrue(runCatching { MusicFolder.scan(app.contentResolver,bad,CancellationSignal()) }.isFailure)
        assertTrue(stub.visited.isEmpty())
        val batch=MusicFolder.scan(app.contentResolver,tree,CancellationSignal())
        assertTrue(batch.truncated)
        assertEquals(80,batch.tracks.size)
        assertEquals(80,batch.tracks.distinctBy { it.uri }.size)
    }
}
