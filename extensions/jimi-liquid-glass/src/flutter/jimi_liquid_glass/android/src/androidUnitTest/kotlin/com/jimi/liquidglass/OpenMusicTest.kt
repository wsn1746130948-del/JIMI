package com.jimi.liquidglass

import android.net.Uri
import androidx.media3.datasource.DataSpec
import okhttp3.OkHttpClient
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Protocol
import okhttp3.Response
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import org.robolectric.annotation.LooperMode
import java.io.ByteArrayOutputStream
import java.io.File
import java.security.MessageDigest
import java.util.concurrent.Executor
import java.util.zip.Deflater
import java.util.zip.DeflaterOutputStream

/** The offline tests use the three actual shipped CC0 MP3s. The download
 * tests return a raw DEFLATE entry from an interceptor, never a live network. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [33])
@LooperMode(LooperMode.Mode.PAUSED)
@androidx.annotation.OptIn(androidx.media3.common.util.UnstableApi::class)
class OpenMusicTest {
    private val context get() = RuntimeEnvironment.getApplication()
    private val store get() = MusicDocuments(context,MusicDocuments.key("open-test"))
    private fun digest(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes)
        .joinToString("") { "%02x".format(it) }

    @Test fun vocalCatalogueChecksRedirectsIntegrityAndOfflinePlayback() {
        val songs=OpenVocal.read(context)
        assertEquals(13,songs.size)
        assertEquals(3,songs.count { it.genre=="opera" })
        val entry=songs.single { it.title=="奇冤报" }
        assertEquals("孟小冬",entry.item().artist)
        val recording=checkNotNull(entry.vocal)
        val bytes=context.assets.open("jimi_music/last-train-home.mp3").use { it.readBytes() }
        val test=entry.copy(bytes=bytes.size,hash=digest(bytes))
        var hits=0
        val server=OkHttpClient.Builder().addInterceptor { chain ->
            val request=chain.request()
            hits++
            assertNull(request.header("Cookie"))
            assertNull(request.header("Authorization"))
            val builder=Response.Builder().request(request).protocol(Protocol.HTTP_1_1).message("fixture")
            if(request.url.host=="archive.org") {
                val target=request.url.newBuilder().host("dn1.ca.archive.org").build()
                assertTrue(recording.acceptsRedirect(target))
                assertFalse(recording.acceptsRedirect(target.newBuilder().host("notarchive.org").build()))
                assertFalse(recording.acceptsRedirect(target.newBuilder().scheme("http").build()))
                assertFalse(recording.acceptsRedirect(target.newBuilder().port(8443).build()))
                assertFalse(recording.acceptsRedirect("https://dn1.ca.archive.org/different.mp3".toHttpUrl()))
                builder.code(302).header("Location",target.toString()).body(ByteArray(0).toResponseBody()).build()
            } else builder.code(200).body(bytes.toResponseBody()).build()
        }.build()
        val store=OpenMusicFiles(File(context.cacheDir,"vocal-test"),server)
        assertTrue(runCatching { store.resolve(test,false){} }.isFailure)
        assertEquals(0,hits)
        assertTrue(runCatching { store.resolve(test.copy(hash="0".repeat(64)),true){} }.isFailure)
        assertTrue(store.cachedHashes().isEmpty())
        assertTrue(runCatching { store.resolve(test.copy(bytes=bytes.size-1),true){} }.isFailure)
        assertArrayEquals(bytes,store.resolve(test,true){}.readBytes())
        assertTrue(store.has(test))
        val count=hits
        assertArrayEquals(bytes,store.resolve(test,false){}.readBytes())
        assertEquals(count,hits)
    }

    @Test fun shippedAudioAndManifestAreConsistentAndSeekableWithoutNetwork() {
        val library = OpenMusic.load(context)
        val lofi=library.tracks.filter { it.vocal == null }
        assertEquals(166,lofi.size)
        assertEquals(166,lofi.map { it.hash }.toSet().size)
        assertEquals(10,lofi.map { it.group }.toSet().size)
        assertEquals(179,library.byKey.size)
        assertEquals(179,library.tracks.map { it.hash }.toSet().size)
        assertEquals(3,library.installed.count { it.vocal == null })
        val historical = library.installed.filter { it.vocal != null }
        assertEquals(setOf("archive-7.mp3","archive-36.mp3","archive-42.mp3"),
            historical.map { it.filename }.toSet())
        assertTrue(historical.all { it.vocal!!.lyrics.isNotBlank() })
        assertEquals(6,library.installed.size)
        val ranges = lofi.sortedBy { it.start }
        for ((a,b) in ranges.zipWithNext()) assertTrue(a.start+a.packed <= b.start)
        for (song in library.installed) {
            val source = OpenMusicDataSource(context,song,library.files,false) { fail("offline asset") }
            val data = ByteArrayOutputStream()
            val buffer = ByteArray(8192)
            try {
                source.open(DataSpec(song.locator))
                while(true) {
                    val n=source.read(buffer,0,buffer.size)
                    if(n<0) break
                    data.write(buffer,0,n)
                }
            } finally { source.close() }
            assertEquals(song.bytes,data.size())
            assertEquals(song.hash,digest(data.toByteArray()))
            try {
                source.open(DataSpec.Builder().setUri(song.locator).setPosition(50000).setLength(128).build())
                assertEquals(128,source.read(buffer,0,128))
                assertArrayEquals(data.toByteArray().copyOfRange(50000,50128),buffer.copyOf(128))
            } finally { source.close() }
        }
    }

    @Test fun freshAccountStartsPausedWithOfflineSongsAndKeepsLocalItemsSeparate() {
        val library=OpenMusic.load(context)
        val messages=mutableListOf<Map<String,Any?>>()
        val player=LifeMusicPlayer(context,store,Executor { it.run() }) { messages.add(it) }
        try {
            player.open(MusicShelf(),true,library)
            val rows=messages.first { it["kind"]=="openCatalog" }["rows"] as List<*>
            assertEquals(166,rows.count { (it as Map<*,*>)["singer"]=="" })
            assertEquals(13,rows.count { (it as Map<*,*>)["singer"]!="" })
            assertEquals(179,rows.size)
            val initial = messages.last { it["kind"] == "progress" }
            val stamp = initial["sampledAtMs"] as? Long
            assertTrue(stamp != null && stamp in 1L..System.currentTimeMillis())
            val first=library.installed.first()
            assertEquals(first.key,player.trackId)
            assertEquals(false,messages.last {it["kind"]=="progress"}["playing"])
            assertEquals(first.title,messages.last {it["kind"]=="track"}["title"])
            player.transport("previous")
            assertEquals(library.installed.last().key,player.trackId)
            player.transport("next")
            assertEquals(first.key,player.trackId)
            player.favorite(first.key,true)
            player.clearLocal()
            assertEquals(first.key,player.trackId)
            assertTrue(store.load().files.isEmpty())
            assertTrue(store.load().openFavorites.contains(first.key))
            assertTrue(runCatching {player.selectOpen("bogus",listOf("bogus"),true)}.isFailure)
            val group = library.installed.map { it.key }.take(2)
            player.selectOpen(group[1],group,false)
            player.transport("next")
            assertEquals(group[0],player.trackId)
        } finally { player.close() }
        assertEquals(library.installed.first().key,store.load().openKey)
        assertTrue(MusicDocuments(context,MusicDocuments.key("second")).load().openFavorites.isEmpty())
    }

    @Test fun existingQueueAndSearchOnlyModeArePreserved() {
        val library=OpenMusic.load(context)
        val events=mutableListOf<Map<String,Any?>>()
        val p=LifeMusicPlayer(context,store,Executor { it.run() }) { events.add(it) }
        val file=MusicFile(Uri.parse("content://offline/test"),"测试文件")
        try {
            p.open(MusicShelf(listOf(file)),false,library)
            assertTrue(events.none { it["kind"]=="track" || it["kind"]=="progress" })
            p.activate()
            assertEquals(file.id,p.trackId)
            p.selectOpen(library.installed[1].key,emptyList(),false)
            assertEquals(library.installed[1].key,p.trackId)
            p.select(0)
            assertEquals(file.id,p.trackId)
            assertEquals("",store.load().openKey)
        } finally { p.close() }
    }

    @Test fun selectingThePlayingRecordingCanNarrowTheOfflineQueue() {
        val library = OpenMusic.load(context)
        val player = LifeMusicPlayer(context, store, Executor { it.run() }) {}
        try {
            player.open(MusicShelf(), true, library)
            val first = library.installed.first().key
            val third = library.installed[2].key
            assertEquals(first, player.trackId)
            player.selectOpen(first, listOf(first, third), false)
            player.transport("next")
            assertEquals(third, player.trackId)
            player.transport("previous")
            assertEquals(first, player.trackId)
        } finally {
            player.close()
        }
    }

    @Test fun partialReadsValidateRangeHashAndPreventArchiveOrCrossHostFallback() {
        val sample=OpenMusic.load(context).installed.last { it.vocal == null }
        val bytes=context.assets.open("jimi_music/"+sample.filename).use { it.readBytes() }
        val coded=ByteArrayOutputStream()
        val compressor=Deflater(6,true)
        try { DeflaterOutputStream(coded,compressor).use { it.write(bytes) } } finally { compressor.end() }
        val packed=coded.toByteArray()
        val item=sample.copy(included=false,packed=packed.size)
        val end=item.start+packed.size-1
        var calls=0
        var mode="bad-host"
        val fixture=OkHttpClient.Builder().addInterceptor { chain ->
            calls++
            val req=chain.request()
            assertEquals("bytes=${item.start}-$end",req.header("Range"))
            val base=Response.Builder().request(req).protocol(Protocol.HTTP_1_1).message("offline")
            if(req.url.host=="github.com") {
                val host=if(mode=="bad-host")"untrusted.example.invalid" else "release-assets.githubusercontent.com"
                base.code(302).header("Location","https://$host/asset").body(ByteArray(0).toResponseBody()).build()
            } else {
                assertEquals("release-assets.githubusercontent.com",req.url.host)
                val payload=if(mode=="corrupt")ByteArray(packed.size) else packed
                base.code(if(mode=="ignored-range")200 else 206)
                    .header("Content-Range","bytes ${item.start}-$end/${OpenMusic.ARCHIVE_SIZE}")
                    .body(payload.toResponseBody()).build()
            }
        }.build()
        val cache=OpenMusicFiles(File(context.cacheDir,"open-test"),fixture)
        assertTrue(runCatching {cache.resolve(item,false){}}.isFailure)
        assertEquals(0,calls)
        for(bad in listOf("bad-host","ignored-range","corrupt")) {
            mode=bad
            assertTrue(runCatching {cache.resolve(item,true){}}.isFailure)
            assertFalse(cache.has(item))
        }
        mode="valid"
        val file=cache.resolve(item,true){}
        assertEquals(sample.hash,digest(file.readBytes()))
        val previous=calls
        assertEquals(file,cache.resolve(item,false){})
        assertEquals(previous,calls)
        file.writeBytes(ByteArray(bytes.size))
        assertTrue(runCatching {cache.resolve(item,false){}}.isFailure)
        assertFalse(cache.has(item))
        assertFalse(item.hash in cache.cachedHashes())
        assertEquals(previous,calls)
        assertEquals(item.hash,digest(cache.resolve(item,true){}.readBytes()))
    }
}
