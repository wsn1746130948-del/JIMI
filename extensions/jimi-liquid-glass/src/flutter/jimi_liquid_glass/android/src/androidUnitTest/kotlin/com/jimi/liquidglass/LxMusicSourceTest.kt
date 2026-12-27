package com.jimi.liquidglass

import android.content.ContentProvider
import android.content.ContentValues
import android.content.Intent
import android.content.pm.ProviderInfo
import android.content.res.AssetFileDescriptor
import android.database.MatrixCursor
import android.net.Uri
import android.os.ParcelFileDescriptor
import android.provider.OpenableColumns
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.shadows.ShadowContentResolver
import java.io.File

/** Fake content provider. No user files, scripts or network connections. */
@Config(sdk=[33])
@RunWith(RobolectricTestRunner::class)
class LxMusicSourceTest {
    private val app get()=RuntimeEnvironment.getApplication()
    private val js=Uri.parse("content://lx-fixture.documents/approved.js")
    private val list=Uri.parse("content://lx-fixture.documents/list.lxmc")
    private val sample="""/**
        * @name Only my recordings
        */
        const {on,send,EVENT_NAMES}=globalThis.lx
        on(EVENT_NAMES.request,async()=> 'https://test.example.invalid/song.mp3')
        send(EVENT_NAMES.inited,{sources:{local:{type:'music',actions:['musicUrl'],qualitys:[]}}})
    """.trimIndent()
    private val songs="""{"type":"playListPart_v2","data":{"list":[
        {"source":"local","name":"车站","singer":"演唱者","interval":"03:47",
          "meta":{"songId":"/private/library/secret.mp3","albumName":"测试唱片"}},
        {"source":"local","name":"月光","singer":"另一位","interval":"02:49"}
    ]}}"""

    private class Files:ContentProvider() {
        val files=mutableMapOf<Uri,File>()
        var reads=0
        override fun onCreate()=true
        override fun getType(uri:Uri)="application/octet-stream"
        override fun delete(uri:Uri,selection:String?,args:Array<out String>?)=0
        override fun insert(uri:Uri,values:ContentValues?):Uri?=null
        override fun update(uri:Uri,values:ContentValues?,selection:String?,args:Array<out String>?)=0
        override fun query(uri:Uri,projection:Array<out String>?,selection:String?,args:Array<out String>?,order:String?)=
            MatrixCursor(arrayOf(OpenableColumns.DISPLAY_NAME)).apply {addRow(arrayOf(uri.lastPathSegment))}
        override fun openAssetFile(uri:Uri,mode:String):AssetFileDescriptor {
            check(mode=="r")
            reads++
            val f=files.getValue(uri)
            return AssetFileDescriptor(ParcelFileDescriptor.open(f,ParcelFileDescriptor.MODE_READ_ONLY),0,f.length())
        }
    }

    private fun documents():Files {
        val p=Files()
        p.attachInfo(app,ProviderInfo().apply {
            authority=js.authority
            name=Files::class.java.name
            packageName=app.packageName
            applicationInfo=app.applicationInfo
            grantUriPermissions=true
        })
        ShadowContentResolver.registerProviderInternal(checkNotNull(js.authority),p)
        p.files[js]=File(app.cacheDir,"source.js").apply { writeText(sample) }
        p.files[list]=File(app.cacheDir,"list.lxmc").apply { writeText(songs) }
        return p
    }

    @Test fun twoDocumentPairSurvivesRestartAndOnlyOneIndexIsKeptInMemory() {
        val files=documents()
        val account=MusicDocuments(app,MusicDocuments.key("one"))
        val provider=account.selectedProvider(listOf(list,js))
        assertTrue(provider.lx)
        assertEquals("Only my recordings",provider.name)
        assertEquals(setOf("test.example.invalid"),provider.hosts)
        val data=checkNotNull(provider.lxSource)
        assertFalse(data.restrictTo(JSONArray().put("kw")))
        assertTrue(data.restrictTo(JSONArray().put("local")))
        assertEquals(2,data.count)
        assertEquals(1,data.matches("演唱者 车站").length())
        assertTrue(data.matches("车站").toString().contains("local-1"))
        assertFalse(data.matches("车站").toString().contains("secret"))
        assertEquals(2,files.reads)
        account.saveSources(listOf(MusicAccess(provider,false)),true)
        val state=checkNotNull(account.sourceSettings())
        assertFalse(state.toString().contains("车站"))
        assertFalse(state.toString().contains("test.example.invalid"))
        assertTrue(app.contentResolver.persistedUriPermissions.map{it.uri}.containsAll(listOf(js,list)))
        assertNull(MusicDocuments(app,MusicDocuments.key("two")).sourceSettings())
        account.lxIndex.clear()
        val restored=MusicSourceSlot.restore(app,account,state)
        assertFalse(restored.access.ordinary)
        assertEquals(3,files.reads) // Restoring a source does not parse the entire playlist.
        val index=checkNotNull(restored.provider.lxSource)
        assertEquals(1,index.matches("车站").length())
        assertEquals(1,index.matches("月光").length())
        assertEquals(4,files.reads)
        account.lxIndex.clear()
        files.files.getValue(list).writeText(songs.replace("车站","广告"))
        assertTrue(runCatching { index.matches("广告") }.isFailure)
        files.files.getValue(js).appendText("\n// changed")
        assertTrue(runCatching { MusicSourceSlot.restore(app,account,state) }.isFailure)
        account.saveSources(emptyList(),true)
        assertTrue(app.contentResolver.persistedUriPermissions.none { it.uri==js || it.uri==list })
    }

    @Test fun sourceCantRenameRowsChangeDurationOrReturnNonAudio() {
        val batch=JSONArray(LxPlaylist.read(songs.byteInputStream()).matches("车站"))
        fun response(i:Int,url:String)=JSONObject().put("index",i).put("url",url)
            .put("title","假歌名").put("duration",1)
        val list=JSONArray().put(response(-1,"https://test.example.invalid/0"))
            .put(response(0,"file:///sample.mp3")).put(response(0,"https://127.0.0.1/1.mp3"))
            .put(response(0,"https://test.example.invalid/1.png"))
            .put(response(0,"https://test.example.invalid/1.mp3"))
            .put(response(0,"https://test.example.invalid/2.mp3"))
        val row=LxMusicSource.resolved(batch,list).single()
        assertEquals("车站",row.getString("title"))
        assertEquals(227,row.getInt("duration"))
        assertEquals("https://test.example.invalid/1.mp3",row.getString("url"))
        val p=MusicProvider.parse(js,sample)
        val rec=MusicRecording(p,row)
        assertFalse(rec.summary().toString().contains("https"))
        assertFalse(p.file(row).preset)
        assertTrue(runCatching { p.file(row,"https://intruder.example.invalid/song") }.isFailure)
    }

    @Test fun lxHandoffTargetsOnlyTheIntendedApplicationWithOneEncodedQuery() {
        val term="歌手 乐队-A + #1 & 2"
        val intent=checkNotNull(LifeMusicBridge.lxIntent(term))
        assertEquals("cn.toside.music.mobile",intent.getPackage())
        assertEquals(Intent.ACTION_VIEW,intent.action)
        val address=checkNotNull(intent.data)
        assertEquals("lxmusic",address.scheme)
        assertEquals("music",address.host)
        assertEquals("/searchPlay",address.path)
        assertEquals(setOf("data"),address.queryParameterNames)
        val data=JSONObject(address.getQueryParameter("data")!!)
        assertEquals(term,data.getString("name"))
        assertFalse(data.getBoolean("playLater"))
        assertEquals(2,data.length())
        assertNull(LifeMusicBridge.lxIntent("  "))
        assertNull(LifeMusicBridge.lxIntent("a".repeat(121)))
    }

    @Test fun knownSnippetsCannotBeReportedAsFullLengthTracks() {
        assertTrue(MusicRecording.shortSample(237,30000))
        assertTrue(MusicRecording.shortSample(200,59990))
        assertFalse(MusicRecording.shortSample(29,29000))
        assertFalse(MusicRecording.shortSample(0,30000))
        assertFalse(MusicRecording.shortSample(150,-1))
        assertFalse(MusicRecording.shortSample(150,149000))
    }
}
