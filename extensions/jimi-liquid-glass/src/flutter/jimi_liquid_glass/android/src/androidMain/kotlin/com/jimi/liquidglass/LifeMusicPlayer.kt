package com.jimi.liquidglass

import android.content.Context
import android.graphics.Bitmap
import android.net.Uri
import android.os.Handler
import android.os.Looper
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.Player
import androidx.media3.common.PlaybackException
import androidx.media3.exoplayer.upstream.DefaultLoadErrorHandlingPolicy
import androidx.media3.exoplayer.upstream.LoadErrorHandlingPolicy
import androidx.media3.common.Tracks
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.source.ProgressiveMediaSource
import androidx.media3.datasource.DataSource
import androidx.media3.extractor.metadata.id3.BinaryFrame
import androidx.media3.extractor.metadata.vorbis.VorbisComment
import java.nio.charset.Charset
import java.util.concurrent.Executor
import java.util.concurrent.Executors
import java.util.concurrent.Future

/**
 * One owner per Oxygen scene. The card can be recycled independently of the
 * audio. Only discontinuities and a small position snapshot cross the bridge;
 * artwork and timed lyrics are never part of the progress callback.
 */
@androidx.annotation.OptIn(UnstableApi::class)
internal class LifeMusicPlayer(
    private val context: Context, private val files: MusicDocuments,
    private val io: Executor, private val send: (Map<String, Any?>) -> Unit,
) : Player.Listener, MusicOutput {
    private val main = Handler(Looper.getMainLooper())
    private var local: ExoPlayer? = null
    private var remote: MusicFreeSession? = null
    private var shelf = MusicShelf()
    private var catalog: OpenMusic? = null
    internal val knownReleases get() = catalog
    // Curated tracks have no Android document grant and never consume a
    // position in the user's 80-file shelf or the imported plugin queue.
    private var openQueue = emptyList<MusicFile>()
    private var openNetwork = false
    private val queue get() = openQueue.ifEmpty { shelf.files }
    private var active = true
    private var activated = false
    private var visible = true
    private var lastMeta: Any? = null
    private var artRevision = 0
    private var lyricRevision = 0
    private var indexRevision = 0
    override var onStreamFailure: ((String,Long,String?) -> Unit)? = null
    override var onStreamPlaying: ((String)->Unit)? = null

    override fun stopUnstartedStream(ref:String) {
        val engine=local ?: return
        if (trackId==ref && engine.currentMediaItem?.mediaId==ref && !engine.isPlaying) {
            engine.pause()
            engine.stop()
        }
    }
    private val streamErrors = object : DefaultLoadErrorHandlingPolicy(1) {
        override fun getRetryDelayMsFor(loadErrorInfo: LoadErrorHandlingPolicy.LoadErrorInfo): Long {
            if (loadErrorInfo.exception is MusicSiteRequired) return C.TIME_UNSET
            return super.getRetryDelayMsFor(loadErrorInfo)
        }
    }
    private val artworkWorker = Executors.newSingleThreadExecutor { r -> Thread(r, "JimiMusicArt") }
    private var artworkHttp: MusicSourceHttp? = null
    private var artworkJob: Future<*>? = null
    private var libraryLyricHttp: MusicSourceHttp? = null
    private var libraryLyricJob: Future<*>? = null
    private val lyricWorker = Executors.newSingleThreadExecutor { r -> Thread(r,"JimiLibraryLyrics") }
    // Public catalogue lookup is independent of uploading metadata from a
    // personally selected file. Only the latter requires the existing opt-in.
    override val lyricsAllowed get() = shelf.online
    override val sourceLyricsAllowed get() = shelf.publicLyrics || shelf.online
    override var trackId = ""
        private set
    private val tick = Runnable { progress() }

    fun open(saved: MusicShelf, playback: Boolean = true, music: OpenMusic? = null) {
        shelf = saved
        catalog = music
        if (music != null) send(mapOf("kind" to "openCatalog", "rows" to music.initialReport))
        library()
        if (playback) activate()
    }

    /** Opening ordinary search only needs the index. Do not prepare a decoder
     * or contact a companion service on every user's first general search. */
    fun activate() {
        if (activated || !active) return
        activated = true
        if (shelf.external) connect() else resumeShelf()
    }

    private fun notice(reason: String) = send(mapOf("kind" to "notice", "reason" to reason))
    private fun library() = send(mapOf("kind" to "library", "tracks" to shelf.files.map {
        mapOf("label" to it.name, "title" to it.title, "artist" to it.artist,
            "liked" to (it.id in shelf.favorites), "sourceName" to it.sourceName,
            "sourceId" to it.providerId, "queueKey" to it.id)
    }, "online" to shelf.online, "external" to shelf.external, "index" to shelf.index,
        "publicLyrics" to shelf.publicLyrics,
        "songSearch" to shelf.songSearch, "mode" to shelf.mode, "openFavorites" to shelf.openFavorites.toList()))

    private fun resumeShelf() {
        val music = catalog
        if (music != null && (shelf.openKey.isNotEmpty() || shelf.files.isEmpty())) {
            // Cold start never attaches an Internet loader. Three entire
            // tracks ship in assets, including on a completely offline device.
            val available = music.offlineTracks()
            val start = available.firstOrNull { it.key == shelf.openKey } ?: music.installed.first()
            val restored = if (start.key == shelf.openKey) shelf.openPosition.coerceIn(0,start.durationMs-1) else 0L
            openQueue = available.map(OpenSong::item)
            openNetwork = false
            shelf = shelf.copy(openKey = start.key,openPosition = restored)
        }
        loadLocal(false)
    }

    fun selectOpen(key: String, requested: List<String>, network: Boolean) {
        val music = checkNotNull(catalog)
        val chosen = requireNotNull(music.byKey[key])
        require(requested.size <= music.tracks.size)
        val group = requested.distinct().map { requireNotNull(music.byKey[it]) }.ifEmpty { listOf(chosen) }
        require(group.contains(chosen))
        val index = group.indexOf(chosen)
        if (local != null && openNetwork == network && openQueue.isNotEmpty() &&
            group.size == openQueue.size && group.indices.all { group[it].key == openQueue[it].id }) {
            local?.let {
                it.seekTo(index,0)
                if (it.playbackState == Player.STATE_IDLE) it.prepare()
                it.play()
            }
            refreshLocal()
            return
        }
        checkpoint()
        stopEngines()
        activated = true
        openQueue = group.map(OpenSong::item)
        openNetwork = network
        shelf = shelf.copy(external=false,openKey=key,openPosition=0)
        library()
        persist()
        loadLocal(true)
    }

    private fun persist() {
        val copy = shelf
        io.execute {
            runCatching { files.save(copy) }.onFailure {
                main.post { if (active) notice("storage") }
            }
        }
    }

    private fun checkpoint() {
        val player = local ?: return
        if (openQueue.isNotEmpty()) {
            val song = openQueue.getOrNull(player.currentMediaItemIndex) ?: return
            shelf = shelf.copy(openKey=song.id, openPosition=player.currentPosition.coerceAtLeast(0))
            return
        }
        if (player.currentMediaItemIndex in shelf.files.indices) {
            shelf = shelf.copy(index = player.currentMediaItemIndex, position = player.currentPosition.coerceAtLeast(0))
        }
    }

    fun visibility(value: Boolean) {
        visible = value
        if (!activated) return
        if (!value) {
            main.removeCallbacks(tick)
            checkpoint()
            persist()
        } else {
            if (shelf.external && remote?.connected != true) connect()
            progress()
        }
    }

    fun background() {
        if (!activated) return
        // The external player's own lifecycle and audio focus remain its own.
        local?.pause()
        checkpoint()
        persist()
    }

    fun pauseForSite() {
        if (local?.playWhenReady==true) {
            local?.pause()
            progress()
        }
    }

    fun selectSource(external: Boolean) {
        checkpoint()
        stopEngines()
        shelf = shelf.copy(external = external)
        activated = true
        library()
        if (external) connect() else resumeShelf()
        persist()
    }

    fun setOnline(value: Boolean, publicOnly: Boolean = false) {
        shelf = if (publicOnly) shelf.copy(publicLyrics=value) else shelf.copy(online=value)
        library()
        persist()
    }

    fun setSongSearch(value: Boolean) {
        shelf = shelf.copy(songSearch = value)
        library()
        persist()
    }

    fun favorite(key: String, liked: Boolean) {
        if (openQueue.isNotEmpty()) {
            require(key == trackId && catalog?.byKey?.containsKey(key) == true)
            shelf = shelf.copy(openFavorites=if (liked) shelf.openFavorites+key else shelf.openFavorites-key)
            checkpoint()
            library()
            persist()
            return
        }
        require(!shelf.external && key == trackId && shelf.files.any { it.id == key })
        checkpoint()
        shelf = shelf.copy(favorites = if (liked) shelf.favorites + key else shelf.favorites - key)
        library()
        persist()
    }

    fun mode(value: String) {
        require(!shelf.external && value in setOf("one", "all", "shuffle"))
        shelf = shelf.copy(mode = value)
        local?.let(::applyMode)
        library()
        persist()
    }

    private fun applyMode(player: ExoPlayer) {
        player.shuffleModeEnabled = shelf.mode == "shuffle"
        player.repeatMode = if (shelf.mode == "one") Player.REPEAT_MODE_ONE else Player.REPEAT_MODE_ALL
    }

    fun add(items: List<MusicFile>, sidecars: Map<String,Uri> = emptyMap(), truncated: Boolean = false): Boolean {
        if (items.isEmpty()) return false
        val all = (shelf.files.filterNot { it.stream } + items).distinctBy { it.uri }
        val selected = all.indexOfFirst { it.uri == items.first().uri }
        if (all.size > MusicDocuments.LIMIT) notice("limit")
        else if (truncated) notice("scanLimit")
        if (selected !in 0 until MusicDocuments.LIMIT) return false
        shelf = shelf.copy(files = all.take(MusicDocuments.LIMIT) + shelf.files.filter { it.stream })
        val requested = items.map { it.uri }.toSet()
        val accepted = shelf.files.filter { it.uri in requested }
        io.execute { files.retain(accepted) }
        select(selected)
        // Start playback first. Never hold the channel, file picker or first
        // lyric behind a batch of metadata reads for the rest of a playlist.
        indexTags(accepted.iterator(), sidecars=sidecars)
        return true
    }

    /** Connected audio is memory-only. Re-resolving the same track can
     * produce a new signed URL, so replace its MediaSource, not just the key. */
    override fun imported(queue: List<MusicFile>, ref: String, positionMs: Long, append: Boolean) {
        require(queue.size in 1..MusicDocuments.LIMIT)
        val owner = queue.first().providerId
        require(owner.isNotBlank() && queue.all { file ->
            file.stream && file.providerId == owner &&
                MusicSourceHttp.approved(file.uri.toString(),file.deliveryHosts) != null
        })
        require(queue.any { it.id == ref })
        val retained = shelf.files.filterNot { it.stream }
        val prior = if (append) shelf.files.filter { it.providerId == owner && it.id != ref }.takeLast(19)
                    else emptyList()
        checkpoint()
        stopEngines()
        shelf = shelf.copy(files = retained + prior + queue)
        select(shelf.files.indexOfFirst { it.id == ref },positionMs)
    }

    override fun replaceStream(ref: String, file: MusicFile, positionMs: Long): Boolean {
        val engine = local ?: return false
        val index = engine.currentMediaItemIndex
        if (!active || shelf.external || openQueue.isNotEmpty() || trackId != ref ||
            shelf.files.getOrNull(index)?.id != ref) return false
        require(file.stream && file.providerId.isNotBlank() &&
            MusicSourceHttp.approved(file.uri.toString(),file.deliveryHosts) != null)
        val queue = shelf.files.toMutableList()
        queue[index] = file
        stopEngines()
        shelf = shelf.copy(files=queue)
        select(index,positionMs)
        return true
    }

    fun dropStreams(providerId: String) {
        // A fallback can replace one element in an otherwise unrelated
        // playlist. Remove only tracks which depended on the revoked source.
        val removals = shelf.files.indices.filter { shelf.files[it].providerId == providerId }
        if (removals.isEmpty()) return
        checkpoint()
        val retained = shelf.files.filterNot { it.providerId == providerId }
        val removedCurrent = shelf.index in removals
        val usingShelf = !shelf.external && openQueue.isEmpty()
        if (usingShelf && removedCurrent) stopEngines()
        else if (usingShelf) local?.let { engine ->
            engine.removeListener(this)
            try {
                // Coalesce an entire playlist removal into a single event.
                var end = removals.size
                while (end>0) {
                    var start = end-1
                    while (start>0 && removals[start-1]+1==removals[start]) start--
                    engine.removeMediaItems(removals[start],removals[end-1]+1)
                    end=start
                }
            } finally { engine.addListener(this) }
        }
        val index = if (removedCurrent) 0 else shelf.index-removals.count { it < shelf.index }
        shelf = shelf.copy(files=retained,index=index,
            position=if (removedCurrent) 0 else shelf.position,
            favorites=shelf.favorites.intersect(retained.map { it.id }.toSet()))
        if (removedCurrent && usingShelf) resumeShelf()
        library()
        persist()
    }

    private fun indexTags(todo: Iterator<MusicFile>, batch: Int = 0, revision: Int = indexRevision,
                          sidecars: Map<String,Uri> = emptyMap()) {
        if (!active || revision != indexRevision || !todo.hasNext()) return
        val item = todo.next()
        val binding = lyricRevision
        io.execute {
            val text = sidecars[item.id]?.let {
                runCatching { files.importSidecar(item.id,it) }.getOrNull()
            }
            // A document tree can be backed by a cloud drive. Index its names,
            // not the contents of every song. Media3 supplies tags on playback.
            val tagged = if (item.fromFolder) item else files.tags(item)
            main.post {
                if (!active || indexRevision != revision) return@post
                if (text != null && binding == lyricRevision && item.id == trackId)
                    send(mapOf("kind" to "bound", "key" to item.id, "lrc" to text))
                if (tagged != item && shelf.files.any { it === item }) {
                    shelf = shelf.copy(files = shelf.files.map { if (it === item) tagged else it })
                    if (local?.currentMediaItem?.mediaId == item.id) {
                        lastMeta = null
                        refreshLocal()
                    }
                }
                // Coalesce index updates, not playback events. Even a large
                // import should not send the whole list once per file.
                val publish = batch >= 9 || !todo.hasNext()
                if (publish) {
                    library()
                    persist()
                }
                if (todo.hasNext()) indexTags(todo, if (publish) 0 else batch + 1, revision,sidecars)
            }
        }
    }

    fun select(index: Int, startPosition: Long = 0) {
        require(index in shelf.files.indices)
        val current = local
        if (current != null && openQueue.isEmpty() && current.mediaItemCount == shelf.files.size &&
            current.getMediaItemAt(index).mediaId == shelf.files[index].id) {
            // Choosing from search or the playlist should be as quick as
            // tapping next. Only rebuild the decoder for an actual new queue.
            current.seekTo(index, startPosition)
            if (current.playbackState == Player.STATE_IDLE) current.prepare()
            current.play()
            refreshLocal()
            return
        }
        stopEngines()
        activated = true
        shelf = shelf.copy(index = index, position = startPosition, external = false, openKey="", openPosition=0)
        library()
        persist()
        loadLocal(true)
    }

    fun clearLocal() {
        indexRevision++
        val reset = !shelf.external && openQueue.isEmpty()
        if (reset) stopEngines()
        val old = shelf.files
        io.execute { files.forget(old) }
        shelf = shelf.copy(files = emptyList(), index = 0, position = 0, favorites = emptySet())
        library()
        persist()
        if (reset && activated) resumeShelf()
    }

    private fun loadLocal(play: Boolean) {
        val currentQueue = queue
        if (currentQueue.isEmpty()) {
            setTrack("", "", "", "", null, null, null)
            progress()
            return
        }
        val player = ExoPlayer.Builder(context).build()
        local = player
        player.setAudioAttributes(AudioAttributes.Builder().setUsage(C.USAGE_MEDIA)
            .setContentType(C.AUDIO_CONTENT_TYPE_MUSIC).build(), true)
        player.setHandleAudioBecomingNoisy(true)
        player.trackSelectionParameters = player.trackSelectionParameters.buildUpon()
            .setTrackTypeDisabled(C.TRACK_TYPE_VIDEO, true).build()
        applyMode(player)
        val music = catalog
        val allowData = openNetwork
        val start = if (openQueue.isEmpty()) shelf.index else currentQueue.indexOfFirst { it.id==shelf.openKey }.coerceAtLeast(0)
        val resume = if (openQueue.isEmpty()) shelf.position else shelf.openPosition
        player.setMediaSources(currentQueue.map { file ->
            // No scheme fallback or remote manifests. A document can only
            // be opened by its picker grant, a stream only by its own hosts.
            val factory = DataSource.Factory {
                file.mediaDataSource(context,music,allowData) { current ->
                    val cached = current.cachedKeys()
                    main.post {
                        if (active && player === local)
                            send(mapOf("kind" to "openCached","keys" to cached))
                    }
                }
            }
            val builder = ProgressiveMediaSource.Factory(factory)
            if (file.stream) builder.setLoadErrorHandlingPolicy(streamErrors)
            builder.createMediaSource(
                MediaItem.Builder().setMediaId(file.id).setUri(file.uri).build())
        }, start, resume)
        player.addListener(this)
        refreshLocal()
        player.prepare()
        player.playWhenReady = play
    }

    override fun onPlayerError(error: PlaybackException) {
        val player = local ?: return
        val item = queue.getOrNull(player.currentMediaItemIndex) ?: return
        if (!active || !item.stream || !player.playWhenReady) return
        val position = player.currentPosition
        val site = generateSequence<Throwable>(error) { it.cause }.take(12)
            .filterIsInstance<MusicSiteRequired>().firstOrNull()?.site
        // Never release or rebuild ExoPlayer inside its own event dispatch.
        main.post {
            if (active && player === local && player.playerError === error && player.playWhenReady &&
                trackId == item.id) onStreamFailure?.invoke(item.id,position,site)
        }
    }

    override fun onEvents(player: Player, events: Player.Events) {
        if (player !== local || !active) return
        if (events.contains(Player.EVENT_MEDIA_ITEM_TRANSITION) ||
            events.contains(Player.EVENT_MEDIA_METADATA_CHANGED)) refreshLocal()
        val current=queue.getOrNull(player.currentMediaItemIndex)
        if (player.isPlaying && current?.stream==true && player.currentMediaItem?.mediaId==current.id &&
            current.id==trackId) {
            if (MusicRecording.shortSample(current.seconds,player.duration)) {
                // As with onPlayerError, don't replace a MediaSource while
                // still in the player's event dispatch.
                main.post {
                    if (active && player===local && player.isPlaying && trackId==current.id &&
                        MusicRecording.shortSample(current.seconds,player.duration)) {
                        player.pause()
                        player.stop()
                        onStreamFailure?.invoke(current.id,0L,null)
                    }
                }
            } else onStreamPlaying?.invoke(trackId)
        }
        if (events.contains(Player.EVENT_TRACKS_CHANGED)) {
            val embedded = embeddedLyrics(player.currentTracks)
            if (!embedded.isNullOrBlank()) send(mapOf("kind" to "embedded", "key" to trackId, "lrc" to embedded))
        }
        if (events.contains(Player.EVENT_POSITION_DISCONTINUITY) ||
            events.contains(Player.EVENT_PLAY_WHEN_READY_CHANGED)) {
            checkpoint()
            persist()
        }
        progress()
    }

    private fun refreshLocal() {
        val player = local ?: return
        val item = queue.getOrNull(player.currentMediaItemIndex) ?: return
        val meta: MediaMetadata = player.mediaMetadata
        if (item.openSong != null) {
            val song = item.openSong
            val vocal = song.vocal
            val changed = item.id != trackId
            setTrack(item.id,song.title,vocal?.artist ?: ("Open Lo-Fi · "+song.original),
                vocal?.album ?: song.group,meta,meta.artworkData,null,tagged=vocal!=null,
                publicTrack=vocal!=null,seconds=((song.durationMs+500)/1000).toInt())
            if (changed && vocal!=null && vocal.lyrics.isNotBlank()) {
                send(mapOf("kind" to "embedded","key" to item.id,"lrc" to vocal.lyrics))
            }
            progress()
            return
        }
        if (item.instrumental) {
            // A preset uses translated song names. Preserve those through
            // later ID3 callbacks and do not auto-query a lyrics service.
            setTrack(item.id,item.title,item.artist,item.sourceName,meta,meta.artworkData,null,
                tagged=false,instrumental=true)
            progress()
            return
        }
        val artist = (meta.artist ?: meta.albumArtist)?.toString().orEmpty().ifBlank { item.artist }
        val title = meta.title?.toString().orEmpty().ifBlank { item.title }
        val changed = item.id != trackId
        setTrack(item.id, title.ifBlank { item.name }, artist,
            meta.albumTitle?.toString().orEmpty().ifBlank { item.album }, meta, meta.artworkData, null, title.isNotBlank(),
            publicTrack=item.providerId==MusicPublicCatalog.key,seconds=item.seconds)
        if (changed && item.text.isNotEmpty())
            send(mapOf("kind" to "embedded", "key" to item.id, "lrc" to item.text))
        if (changed && item.server != null && item.songId.isNotEmpty()) {
            val server = item.server
            val http = MusicSourceHttp(server.hosts,server)
            libraryLyricHttp = http
            libraryLyricJob = lyricWorker.submit {
                val lrc = runCatching { server.lyrics(http,item.songId) }.getOrNull()
                main.post {
                    if (active && libraryLyricHttp === http && item.id == trackId && !lrc.isNullOrBlank())
                        send(mapOf("kind" to "embedded","key" to item.id,"lrc" to lrc))
                }
            }
        }
        if (item.stream && changed && item.artwork.isNotBlank() && meta.artworkData == null) {
            val fetch = MusicSourceHttp.forFile(item)
            artworkHttp = fetch
            artworkJob = artworkWorker.submit {
                val bytes = runCatching { fetch.artwork(item.artwork) }.getOrNull()
                main.post {
                    if (active && fetch === artworkHttp && trackId == item.id && bytes != null) {
                        send(mapOf("kind" to "cover", "key" to item.id, "bytes" to bytes))
                    }
                }
            }
        }
        progress()
    }

    private fun connect() {
        remote?.close()
        setTrack("", "", "", "", null, null, null)
        lateinit var current: MusicFreeSession
        current = MusicFreeSession(context, {
            if (active && remote === current) {
                val meta = current.metadata
                if (lastMeta !== meta || trackId.isEmpty()) {
                    val identity = listOf("MusicFree", current.id, current.title, current.artist, current.album)
                    val key = if (current.title.isEmpty()) "" else MusicDocuments.key(identity.joinToString("\n"))
                    setTrack(key, current.title, current.artist, current.album, meta, null, current.cover)
                }
                progress()
            }
        }, {
            if (active && remote === current) {
                remote = null
                setTrack("", "", "", "", null, null, null)
                progress()
                notice("connection")
            }
        })
        remote = current
        progress()
        current.connect()
    }

    private fun setTrack(id: String, title: String, artist: String, album: String, metadata: Any?,
                         raw: ByteArray?, image: Bitmap?, tagged: Boolean = true, instrumental: Boolean = false,
                         publicTrack: Boolean = false, seconds: Int = 0) {
        if (id == trackId && metadata === lastMeta && id.isNotEmpty()) return
        val changed = id != trackId
        if (changed) stopLibraryLyrics()
        if (changed || raw != null || image != null) stopArtwork()
        trackId = id
        lastMeta = metadata
        val revision = ++artRevision
        send(mapOf("kind" to "track", "key" to id, "title" to title.take(180), "artist" to artist.take(180),
            "album" to album.take(180), "tagged" to tagged, "instrumental" to instrumental,
            "publicTrack" to publicTrack, "seconds" to seconds,
            "index" to (if (openQueue.isEmpty()) local?.currentMediaItemIndex ?: -1 else -1)))
        if (changed && id.isNotEmpty()) {
            val binding = ++lyricRevision
            io.execute {
                val lrc = files.localLyrics(id)
                main.post {
                    if (active && trackId == id && binding == lyricRevision)
                        send(mapOf("kind" to "bound", "key" to id, "lrc" to lrc))
                }
            }
        }
        if (raw == null && image == null) return
        io.execute {
            val bytes = MusicDocuments.cover(raw, image)
            main.post {
                if (active && revision == artRevision && bytes != null)
                    send(mapOf("kind" to "cover", "key" to id, "bytes" to bytes))
            }
        }
    }

    fun bind(id: String, text: String?) {
        require(id == trackId && MusicDocuments.validKey(id))
        lyricRevision++
        io.execute {
            val saved = runCatching { files.bind(id, text) }.isSuccess
            main.post { if (active && !saved) notice("storage") }
        }
    }

    fun transport(command: String, position: Long = 0) {
        if (shelf.external) {
            if (remote?.transport(command, position) != true) notice("unavailable")
            return
        }
        val player = local ?: return
        when (command) {
            "play" -> {
                if (player.playbackState == Player.STATE_IDLE) player.prepare()
                player.play()
            }
            "pause" -> player.pause()
            "seek" -> if (player.isCurrentMediaItemSeekable) player.seekTo(position.coerceAtLeast(0))
            "previous", "next" -> {
                val step = if (command == "previous") -1 else 1
                val next = if (step < 0) player.previousMediaItemIndex else player.nextMediaItemIndex
                val index = if (shelf.mode == "shuffle" && next in queue.indices) next
                    else (player.currentMediaItemIndex + step + queue.size) % queue.size
                player.seekTo(index, 0)
                if (player.playbackState == Player.STATE_IDLE) player.prepare()
                player.play()
                refreshLocal()
            }
        }
        progress()
    }

    private fun progress() {
        main.removeCallbacks(tick)
        if (!visible || !active) return
        val p = local
        val r = remote
        val playing = r?.playing ?: (p?.isPlaying == true)
        val busy = if (r != null) !r.connected || r.buffering else p?.playbackState == Player.STATE_BUFFERING
        send(mapOf("kind" to "progress", "key" to trackId, "position" to (r?.position ?: p?.currentPosition ?: 0L),
            "duration" to (r?.duration ?: p?.duration ?: 0L).coerceAtLeast(0),
            "speed" to (r?.speed?.toDouble() ?: 1.0), "playing" to playing, "busy" to busy,
            "error" to (r?.error ?: (p?.playerError != null)),
            "seekable" to (r?.seekable ?: (p?.isCurrentMediaItemSeekable == true))))
        if (playing) main.postDelayed(tick, 240)
    }

    private fun stopArtwork() {
        artworkHttp?.cancel()
        artworkHttp = null
        artworkJob?.cancel(true)
        artworkJob = null
    }

    private fun stopLibraryLyrics() {
        libraryLyricHttp?.cancel()
        libraryLyricHttp = null
        libraryLyricJob?.cancel(true)
        libraryLyricJob = null
    }

    private fun stopEngines() {
        stopArtwork()
        stopLibraryLyrics()
        main.removeCallbacks(tick)
        remote?.close()
        remote = null
        local?.run { removeListener(this@LifeMusicPlayer); release() }
        local = null
        openQueue = emptyList()
        openNetwork = false
        lastMeta = null
    }

    fun close() {
        if (!active) return
        active = false
        onStreamFailure = null
        onStreamPlaying = null
        checkpoint()
        if (activated) persist()
        stopEngines()
        artworkWorker.shutdownNow()
        lyricWorker.shutdownNow()
    }

    // Containers sometimes carry LRC in a lyrics tag. Plain USLT text is
    // validated again in Dart, never distributed across guessed timestamps.
    private fun embeddedLyrics(tracks: Tracks): String? {
        for (group in tracks.groups) for (i in 0 until group.length) {
            if (!group.isTrackSelected(i)) continue
            val metadata = group.getTrackFormat(i).metadata ?: continue
            for (j in 0 until metadata.length()) {
                val entry = metadata[j]
                if (entry is VorbisComment && entry.key.equals("LYRICS", true))
                    return entry.value.take(MusicDocuments.MAX_LRC)
                if (entry is BinaryFrame && entry.id == "USLT" && entry.data.size in 5..MusicDocuments.MAX_LRC) {
                    val encoding: Charset = when (entry.data[0].toInt()) {
                        0 -> Charsets.ISO_8859_1
                        1 -> Charsets.UTF_16
                        2 -> Charsets.UTF_16BE
                        else -> Charsets.UTF_8
                    }
                    return String(entry.data, 4, entry.data.size - 4, encoding).substringAfter('\u0000').trimEnd('\u0000')
                }
            }
        }
        return null
    }
}
