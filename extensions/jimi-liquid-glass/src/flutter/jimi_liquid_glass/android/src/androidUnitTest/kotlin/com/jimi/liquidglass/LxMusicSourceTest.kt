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

    private val exported = """{"type":"playListPart_v2","data":{"list":[
        {"source":"tx","name":"练习曲","singer":"小组","meta":{"songId":"demo_123"}},
        {"source":"kg","name":"无散列","singer":"小组","meta":{"songId":"demo_456"}},
        {"source":"wy","name":"无适配器","singer":"小组","meta":{"songId":"demo_789"}},
        {"source":"mg","name":"试听","singer":"小组","meta":{"songId":"demo_321","isTrial":true}},
        {"source":"local","name":"本地","singer":"小组","meta":{"songId":"/device/private/file.mp3"}}
    ]}}"""

    @Test fun explicitSingleExportUsesOnlyItsSupportedPlatformsAndRequiresApprovalForPlaybackHosts() {
        val files=documents()
        java.util.zip.GZIPOutputStream(files.files.getValue(list).outputStream()).bufferedWriter().use { it.write(exported) }
        val account=MusicDocuments(app,MusicDocuments.key("builtin"))
        val source=account.selectedProvider(listOf(list))
        assertNull(account.sourceSettings())
        assertTrue(app.contentResolver.persistedUriPermissions.none { it.uri==list })
        assertTrue(source.lxBuiltin && source.lx && !source.bundled)
        assertEquals(true,source.summary()["lxBuiltin"])
        assertFalse(source.requestsPost)
        assertEquals(setOf("u.y.qq.com"),source.hosts)
        val entries=checkNotNull(source.lxSource)
        assertEquals(1,entries.count)
        assertEquals(setOf("tx"),entries.platforms)
        val selected=entries.matches("小组")
        assertEquals(1,selected.length())
        assertFalse(selected.toString().contains("private"))
        assertEquals("练习曲",selected.getJSONObject(0).getJSONObject("musicInfo").getString("name"))
        val row=JSONObject().put("id",1).put("title","测试")
        assertTrue(runCatching { source.file(row,"https://cdn.example.invalid/file.mp3") }.isFailure)
        source.allowAudio("cdn.example.invalid")
        assertNotNull(source.file(row,"https://cdn.example.invalid/file.mp3"))
        assertTrue(runCatching { source.file(row,"http://cdn.example.invalid/file.mp3") }.isFailure)
        assertFalse("cdn.example.invalid" in source.hosts)
        account.saveSources(listOf(MusicAccess(source)),true)
        val stored=checkNotNull(account.sourceSettings())
        assertEquals("lx_builtin",stored.getString("preset"))
        assertFalse(stored.has("uri") || stored.has("post"))
        assertFalse(stored.toString().contains("cdn.example.invalid") || stored.toString().contains("练习曲"))
        assertNull(MusicDocuments(app,MusicDocuments.key("independent")).sourceSettings())
        account.lxIndex.clear()
        val restored=MusicSourceSlot.restore(app,account,stored)
        assertFalse(restored.access.ordinary)
        assertFalse(restored.provider.postAllowed)
        assertEquals(source.digest,restored.id)
        assertEquals(setOf("u.y.qq.com"),restored.provider.mediaHosts)
        val tampered=JSONObject(stored.toString()).put("lxPlatforms",JSONArray().put("tx").put("mg"))
        assertTrue(runCatching{ MusicSourceSlot.restore(app,account,tampered) }.isFailure)
        files.files.getValue(list).writeText(exported.replace("练习曲","新录音"))
        assertTrue(runCatching{ restored.provider.lxSource!!.matches("新录音") }.isFailure)
        val changed=account.selectedProvider(listOf(list))
        assertNotEquals(source.digest,changed.digest)
        assertEquals(1,MusicSourceSlot.withSource(listOf(restored.access),MusicAccess(changed)).size)
        account.saveSources(emptyList(),true)
        assertTrue(app.contentResolver.persistedUriPermissions.none { it.uri==list })
    }

    @Test fun independentExportsCoexistWithUserScriptsAndRemovalDropsOnlyTheRightGrant() {
        val files=documents()
        val account=MusicDocuments(app,MusicDocuments.key("separate-lists"))
        val json=Uri.parse("content://lx-fixture.documents/second.json")
        files.files.getValue(list).writeText(exported)
        files.files[json]=File(app.cacheDir,"second.json").apply { writeText(exported) }
        val a=account.selectedProvider(listOf(list))
        val b=account.selectedProvider(listOf(json))
        assertNotEquals(a.digest,b.digest)
        val custom=account.selectedProvider(listOf(js,list))
        assertTrue(custom.lx && !custom.lxBuiltin)
        assertTrue(custom.lxSource!!.restrictTo(JSONArray().put("local")))
        var slots=listOf(MusicAccess(custom))
        for(source in listOf(a,b))slots=MusicSourceSlot.withSource(slots,MusicAccess(source))
        assertEquals(3,slots.size)
        account.saveSources(slots,true)
        assertEquals(slots.map { it.provider.digest },
            account.sourceList().map { MusicSourceSlot.restore(app,account,it).id })
        account.saveSources(slots.drop(1),true)
        val kept=app.contentResolver.persistedUriPermissions.map { it.uri }
        assertTrue(list in kept && js in kept && json !in kept)
        account.saveSources(emptyList(),true)
        assertTrue(app.contentResolver.persistedUriPermissions.none { it.uri in setOf(list,js,json) })
    }

    @Test fun ordinaryJsonKeepsItsDirectSourceAndUnsupportedDocumentsNeverEnableTheAdapter() {
        val files=documents()
        val account=MusicDocuments(app,MusicDocuments.key("plain-source"))
        val json=Uri.parse("content://lx-fixture.documents/ordinary.json")
        val file=File(app.cacheDir,"ordinary.json")
        files.files[json]=file
        file.writeText("""{"title":"测试音乐","url":"https://audio.example.invalid/local.mp3"}""")
        val direct=account.selectedProvider(listOf(json))
        assertFalse(direct.lx)
        assertEquals(1,direct.tracks.size)
        file.writeText("""{"list":[{"source":"mg","songmid":"demo","name":"未标明的格式"}]}""")
        assertTrue(runCatching { account.selectedProvider(listOf(json)) }.isFailure)
        assertTrue(runCatching { account.selectedProvider(listOf(list)) }
            .exceptionOrNull() is MusicDocuments.UnsupportedList)
        files.files.getValue(list).writeText("""{"type":"allData_v2","data":{"list":[]}}""")
        assertTrue(runCatching { account.selectedProvider(listOf(list)) }
            .exceptionOrNull() is MusicDocuments.BadList)
        assertNull(account.sourceSettings())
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
