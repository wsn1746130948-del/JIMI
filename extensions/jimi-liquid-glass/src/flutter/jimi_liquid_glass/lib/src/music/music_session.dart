import 'dart:async';
import 'dart:collection';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';

import 'lyric_catalog.dart';
import 'music_names.dart';
import 'open_music.dart';
import 'timed_lyrics.dart';

part 'music_choices.dart';

Future<bool> lifeMusicSupported() async {
  if (kIsWeb || defaultTargetPlatform != TargetPlatform.android) return false;
  try {
    return await const MethodChannel('jimi/liquid_glass/performance')
        .invokeMethod<bool>('lifeMusicSupported').timeout(const Duration(milliseconds: 500)) == true;
  } catch (_) {
    return false;
  }
}

class MusicSourceInfo {
  MusicSourceInfo(Map row)
      : id = row['id'] as String, name = row['name'] as String, script = row['script'] == true,
        lyricsOnly = row['lyricsOnly'] == true, server = row['server'] == true,
        requestsPost = row['requestsPost'] == true, postAllowed = row['postAllowed'] == true,
        ordinary = row['ordinary'] == true, audius = row['audius'] == true, lx = row['lx']==true,
        lxBuiltin = row['lxBuiltin'] == true, lxOnline = row['lxOnline'] == true,
        bundled = row['bundled'] == true, listed = row['listed'] as int? ?? 0,
        hosts = List<String>.from(row['hosts'] as List), count = row['count'] as int;
  final String id, name;
  final bool script;
  final bool lyricsOnly;
  final bool server;
  final bool requestsPost,postAllowed;
  final bool bundled, ordinary, audius, lx, lxBuiltin, lxOnline;
  bool eligible(String text, bool general) => !lyricsOnly && text.length <= 120 &&
      (!general || ordinary) && (text.isNotEmpty || (!general && (!script || bundled)));
  final List<String> hosts;
  final int count, listed;
}

class LibrarySong {
  const LibrarySong(this.index, this.label, this.title, this.artist, {this.liked = false,
    this.source = '', this.ref = '', this.openId = '', this.order = const [], this.network = false,
    this.sourceId = '', this.seconds = 0, this.album = '', this.identity = '', this.isrc = '',
    this.queueKey = '', this.releaseKey = '', this.alternatives = const [], this.routes = const []});
  final List<List<String>> routes;
  final int seconds;
  final String sourceId, identity, isrc, album, queueKey, releaseKey;
  final List<String> alternatives;
  final int index;
  final bool liked;
  final String source, ref;
  final String openId;
  final List<String> order;
  final bool network;
  final String label, title, artist;
  String get name => title.isEmpty ? label : title;
  String get searchLabel => album.isEmpty ? label : label.isEmpty ? album : '$label\n$album';
  bool matches(String query) => query.trim().isEmpty || MusicNames.matchesLocal(query,title,artist,searchLabel);

  // Pass only opaque handles for this source's visible rows. In particular
  // never enqueue unrelated full-text results discarded by the UI.
  LibrarySong withQueue(List<LibrarySong> displayed, bool limitToMatches) {
    final choices = displayed.where((s)=>s.sourceId==sourceId).take(80).toList();
    if (!limitToMatches && (choices.length<2 || !choices.any((s)=>s.alternatives.isNotEmpty))) return this;
    return LibrarySong(index,label,title,artist,source:source,ref:ref,sourceId:sourceId,
        album:album,seconds:seconds,identity:identity,isrc:isrc,alternatives:alternatives,releaseKey:releaseKey,
        routes:[for(final item in choices) [item.ref,...item.alternatives]]);
  }
}

/// A single channel owner per Flutter engine. A navigation transition can mount
/// a fresh scene before disposing its predecessor. Both sides check session ID,
/// then track key, then the query generation within that track.
class MusicSession extends ChangeNotifier with WidgetsBindingObserver {
  MusicSession(this.scope, {LyricCatalog? catalog, LyricCatalog? searchCatalog, MethodChannel? channel})
      : _catalog = catalog ?? LyricCatalog(),
        _search = searchCatalog ?? LyricCatalog(),
        _channel = channel ?? const MethodChannel('jimi/life_music');

  static int _serial = 0;
  static MusicSession? _owner;
  final int id = ++_serial;
  final String scope;
  final MethodChannel _channel;
  final LyricCatalog _catalog;
  final LyricCatalog _search;
  String _lastQuery = '';
  Future<List<SongInfo>>? _matches;
  int _queriedAt = 0;
  final _watch = Stopwatch()..start();
  final MusicClock clock = MusicClock();
  final _lyricsCache = LinkedHashMap<LyricQuery, TimedLyrics>();
  final _corrections = <String, int>{};
  Timer? _resolveTimer, _messageTimer;
  int _request = 0, _readers = 0;
  bool _started = false, _closed = false, _foreground = true, _opening = false;
  bool _activated = false;
  bool _tagged = false, _bindingLoaded = false, _instrumental = false;
  LyricQuery? _attempt;
  TimedLyrics _manual = TimedLyrics.empty, _embedded = TimedLyrics.empty,
      _matched = TimedLyrics.empty;
  List<LibrarySong> library = const [];
  Map<String,OpenTrack> collection = const {};
  Set<String> collectionLiked = const {};
  final _cached = <String>{};
  int catalogueRevision = 0;
  bool networkApproved = false;
  OpenTrack? get currentOpen => collection[key];
  bool onDevice(OpenTrack t) => t.included || _cached.contains(t.id);
  String key = '', title = '', artist = '', album = '', message = '';
  int index = -1;
  Uint8List? cover;
  bool ready = false, busy = false, error = false, external = false;
  bool phonePlayer = false, lxPlayer = false;
  bool reading = false;
  String mode = 'all';
  List<MusicSourceInfo> sources = const [];
  Iterable<MusicSourceInfo> get audioSources => sources.where((s)=>!s.lyricsOnly);
  MusicSourceInfo? get primaryMusic => audioSources.firstOrNull;
  MusicSourceInfo? get lyricProvider => sources.where((s)=>s.lyricsOnly).firstOrNull;
  MusicSourceInfo? get provider => sources.firstOrNull;
  bool get ordinaryProvider => audioSources.any((s)=>s.ordinary);
  Future<bool> Function(MusicSourceInfo source,String site)? confirmSite;
  bool _asking = false;
  String resolving = '';
  int _playAttempt = 0;
  final _sourceLookups = <String,_SourceLookup>{};
  int sourceGeneration = 0;
  String get origin => currentOpen != null ? (onDevice(currentOpen!) ? '离线' : '在线') :
      external ? '联动' : index < 0 || index >= library.length ||
      library[index].source.isEmpty ? '本机' : library[index].source;
  bool get liked => currentOpen != null ? collectionLiked.contains(key)
      : !external && index >= 0 && index < library.length && library[index].liked;
  Future<Object?> toggleFavorite() => call('favorite', {'key': key, 'liked': !liked});
  Future<Object?> cycleMode() => call('mode', {'mode': switch (mode) {
    'all' => 'one', 'one' => 'shuffle', _ => 'all',
  }});
  bool songSearch = false, seekable = false, looking = false;
  bool _privateLyrics = false, _publicLyrics = true, _publicTrack = false;
  int _catalogSeconds = 0;
  bool get publicTrack => _publicTrack;
  bool get online => _publicTrack ? _publicLyrics : _privateLyrics;
  int get _lyricSeconds => duration >= 1000 ? (duration/1000).round() : _catalogSeconds;
  bool failedSearch = false, picking = false;
  final closed = ValueNotifier(false);

  int get position => clock.at(_watch.elapsedMilliseconds);
  int get duration => clock.durationMs;
  bool get playing => clock.running;
  bool get hasTrack => key.isNotEmpty;
  String get taggedTitle => _tagged ? title : '';
  bool get hasBound => _manual.hasText;
  int get delayMs => _corrections[key] ?? 0;
  TimedLyrics get lyrics {
    if (hasBound) return _manual;
    if (_embedded.cues.isNotEmpty) return _embedded;
    if (_matched.cues.isNotEmpty) return _matched;
    return _embedded.hasText ? _embedded : _matched;
  }
  int get cue => lyrics.indexAt(position, delayMs: delayMs);
  bool get _visible => _readers > 0 && _foreground;
  String get lyricStatus {
    if (!hasTrack) return external ? '在 MusicFree 中选择歌曲' : '选择歌曲';
    if (lyrics.plain.isNotEmpty) return '纯文字歌词 · 无时间轴';
    if (hasBound) return '本地 LRC';
    if (_embedded.cues.isNotEmpty) return '歌曲内嵌歌词';
    if (_matched.cues.isNotEmpty) return lyricProvider != null ? '在线同步歌词' : 'LRCLIB 同步歌词';
    if (currentOpen?.vocal == false) return '轻音乐 · 暂无歌词';
    if (_instrumental) return '纯音乐 · 暂无歌词';
    if (looking) return '正在匹配歌词…';
    if (!online) return '导入或匹配歌词';
    if (!_tagged || artist.isEmpty) return '补充歌名和歌手';
    if (failedSearch) return '歌词获取失败，点此重试';
    return '暂无同步歌词';
  }

  void attach({bool playback = true}) {
    if (_closed) return;
    _readers++;
    if (playback && !_activated) {
      _activated = true;
      if (ready) unawaited(call('activate'));
    }
    if (!_started || (_readers == 1 && !ready && !_opening && _owner == this)) {
      unawaited(_open());
    } else if (_readers == 1 && ready) {
      unawaited(call('visible', {'value': _visible}));
      _resolve();
    }
  }

  void detach() {
    if (_closed || _readers < 1 || --_readers != 0) return;
    _stopQuery();
    if (ready) unawaited(call('visible', {'value': false}));
  }

  Future<void> retryOpen() async {
    if (_closed || _opening || ready || _owner != this || !_visible) return;
    error = false;
    _sourceLookups.clear();
    sourceGeneration++;
    notifyListeners();
    await _open();
  }

  Future<void> _open() async {
    if (_opening || _closed) return;
    _opening = true;
    if (!_started) {
      _started = true;
      _owner = this;
      WidgetsBinding.instance.addObserver(this);
      _channel.setMethodCallHandler((call) async {
        if (call.method == 'musicSite' && call.arguments is Map) return _askMediaSite(call.arguments as Map);
        if (call.method == 'event' && call.arguments is Map) receive(call.arguments as Map);
        return null;
      });
    }
    final playback = _activated;
    final success = await call('open', {'scope': scope, 'playback': playback})
        .timeout(const Duration(seconds: 16), onTimeout: () => false);
    _opening = false;
    if (_closed || _owner != this) return;
    ready = success == true;
    if (ready && !playback && _activated) unawaited(call('activate'));
    if (ready && !_visible) unawaited(call('visible', {'value': false}));
    if (!ready) error = true;
    notifyListeners();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (_closed || !ready) return;
    if (state == AppLifecycleState.paused || state == AppLifecycleState.detached) {
      _foreground = false;
      _stopQuery();
      _forgetSearch();
      _lyricsCache.clear();
      _sourceLookups.clear();
      sourceGeneration++;
      unawaited(call('background'));
      unawaited(call('visible', {'value': false}));
    } else if (state == AppLifecycleState.resumed && !_foreground) {
      _foreground = true;
      if (_visible) {
        unawaited(call('visible', {'value': true}));
        _resolve();
        notifyListeners();
      }
    }
  }

  Future<Object?> call(String command, [Map<String, Object?> args = const {}]) async {
    if (_closed) return null;
    try {
      return await _channel.invokeMethod<Object?>(command, {'session': id, ...args});
    } on PlatformException catch (e) {
      inform(switch (e.code) {
        'read' => '文件不可读或大于 256 KB',
        'site' => '暂时无法打开音乐站，请检查系统 WebView',
        'lxList' => '请从洛雪导出歌曲列表，选择 .lxmc 或 JSON 歌单，勿选设置或完整备份',
        'lxPair' => '请一起选择一个洛雪源 JS 和一份对应歌单，其他文件请单独导入',
        'lxSource' => '这个洛雪源不兼容或没有可用的播放能力',
        'folder' => '文件夹内没有可读取的歌曲，请检查授权和音乐格式',
        'folderNoMatch' => '所选文件夹中没有匹配的歌曲文件名',
        'shelfFull' => '本机列表已满，请先移除不需要的歌曲',
        'format' => '请选择兼容的 JS 插件或含 HTTPS 音频地址的歌单',
        'noAudio' => '这份 MusicFree 歌单没有 HTTPS 音频直链。可以选择本机歌曲或导入对应的音乐插件。',
        'provider' => '这个来源暂时无法搜索',
        'sourceLimit' => '最多同时启用 8 个音乐来源，请先移除一个',
        'address' => '请输入 HTTPS 公网域名和曲库专用 API Key',
        'library' => '个人曲库暂不可用，请检查地址和 API Key',
        _ => '音乐操作未完成，请重试',
      });
    } on MissingPluginException {
      inform('请使用支持音乐的安卓版本');
    }
    return null;
  }

  void inform(String text) {
    if (_closed) return;
    message = text;
    _messageTimer?.cancel();
    _messageTimer = text.isEmpty ? null : Timer(const Duration(seconds: 3), () {
      message = '';
      notifyListeners();
    });
    notifyListeners();
  }

  void receive(Map event) {
    if (_closed || event['session'] != id) return;
    final kind = event['kind'];
    if (event.containsKey('key') && kind != 'track' && key != event['key']) return;
    switch (kind) {
      case 'phonePlayer':
        phonePlayer = true;
      case 'lxPlayer':
        lxPlayer = true;
      case 'openCatalog':
        final rows = event['rows'];
        if (rows is! List) return;
        catalogueRevision++;
        final songs = rows.whereType<Map>().map(OpenTrack.decode).whereType<OpenTrack>();
        collection = {for(final item in songs) item.id:item};
        _cached.clear();
        _cached.addAll(collection.values.where((e)=>e.initiallyCached).map((e)=>e.id));
      case 'openCached':
        final keys = event['keys'];
        if (keys is! List) return;
        catalogueRevision++;
        _cached
          ..clear()
          ..addAll(keys.whereType<String>().where(collection.containsKey));
      case 'provider':
        final oldLyrics = lyricProvider?.id;
        _sourceLookups.clear();
        sourceGeneration++;
        final list = event['sources'];
        sources = list is List
            ? list.whereType<Map>().map(MusicSourceInfo.new).toList(growable:false)
            : [if (event['info'] is Map) MusicSourceInfo({...event['info'] as Map,'ordinary':event['ordinary']})];
        if (oldLyrics != lyricProvider?.id) {
          _stopQuery();
          _lyricsCache.clear();
          _matched = TimedLyrics.empty;
          _attempt = null;
        }
      case 'library':
        catalogueRevision++;
        collectionLiked = (event['openFavorites'] as List? ?? const []).whereType<String>().toSet();
        final rows = event['tracks'] as List;
        library = [
          for (final (i, row) in rows.indexed)
            LibrarySong(i, row['label'], row['title'], row['artist'], liked: row['liked'] == true,
                source: row['sourceName'] as String? ?? '',sourceId:row['sourceId'] as String? ?? '',
                queueKey:row['queueKey'] as String? ?? ''),
        ];
        external = event['external'] == true;
        mode = event['mode'] as String? ?? 'all';
        index = external || currentOpen != null ? -1 : event['index'] as int;
        if (songSearch && event['songSearch'] != true) _forgetSearch();
        songSearch = event['songSearch'] == true;
        final oldOnline = online;
        _privateLyrics = event['online'] == true;
        _publicLyrics = event['publicLyrics'] != false;
        if (oldOnline && !online) {
          _stopQuery();
          _attempt = null;
          _lyricsCache.clear();
          _matched = TimedLyrics.empty;
        }
      case 'track':
        final changed = key != event['key'];
        if (changed || title != event['title'] || artist != event['artist'] || album != event['album']) {
          _stopQuery();
          _attempt = null;
          _matched = TimedLyrics.empty;
          failedSearch = false;
        }
        if (changed) {
          cover = null;
          message = '';
          _manual = _embedded = TimedLyrics.empty;
          _bindingLoaded = false;
          clock.sample(positionMs: 0, durationMs: 0, running: false, nowMs: _watch.elapsedMilliseconds);
        }
        key = event['key'];
        index = event['index'] as int;
        title = event['title'];
        artist = event['artist'];
        album = event['album'];
        _publicTrack = event['publicTrack'] == true;
        _catalogSeconds = (event['seconds'] as num?)?.toInt() ?? 0;
        if (_catalogSeconds < 1 || _catalogSeconds>86400) _catalogSeconds=0;
        _tagged = event['tagged'] == true;
        _instrumental = event['instrumental'] == true;
      case 'cover':
        cover = event['bytes'] as Uint8List?;
      case 'bound':
        _bindingLoaded = true;
        _manual = TimedLyrics.read(event['lrc'] as String? ?? '');
        if (hasBound) _stopQuery();
      case 'embedded':
        final parsed = TimedLyrics.read(event['lrc'] as String);
        if (parsed.cues.isNotEmpty || !_embedded.hasText) _embedded = parsed;
        if (_embedded.cues.isNotEmpty) _stopQuery();
      case 'progress':
        final old = (playing, duration, busy, error, seekable);
        final oldPosition = position;
        final sampledAt = event['sampledAtMs'];
        clock.sample(positionMs: (event['position'] as num).toInt(),
            durationMs: (event['duration'] as num).toInt(),
            running: event['playing'] == true && event['busy'] != true,
            nowMs: _watch.elapsedMilliseconds,
            sampledAtMs: sampledAt is int ? sampledAt : null,
            receivedAtMs: sampledAt is int ? DateTime.now().millisecondsSinceEpoch : null,
            speed: (event['speed'] as num?)?.toDouble() ?? 1);
        seekable = event['seekable'] == true;
        busy = event['busy'] == true;
        error = event['error'] == true;
        // A progressive stream may supply an accurate timeline late. Never
        // keep lyrics for a catalogue edition with a different duration.
        if (duration >= 1000 && old.$2 != duration && _attempt != null &&
            (_attempt!.seconds-_lyricSeconds).abs() > 2) {
          _stopQuery();
          _attempt = null;
          _matched = TimedLyrics.empty;
        }
        // Smooth scrolling and lyric timing are driven by the visible card's
        // frame clock. A normal position sample should not rebuild the page.
        if (old == (playing, duration, busy, error, seekable) &&
            (playing || (oldPosition - position).abs() < 80)) return;
      case 'notice':
        inform(switch (event['reason']) {
          'storage' => '未能保存播放记录',
          'limit' => '播放列表最多保留 80 首',
          'scanLimit' => '只导入了部分歌曲，可以选择更小的音乐文件夹',
          'connection' => '请打开 MusicFree 并播放一首歌',
          'backgroundUnavailable' => '系统未允许后台播放，切回前台可继续',
          'switchedSource' => '已切换到 ${event['source']}',
          'musicUnavailable' => '此曲目的可用来源均播放失败',
          'sourceChanged' => '音乐来源已更改或不可用，请重新导入',
          'catalog' => '内置曲库暂不可用，仍可播放本机歌曲',
          _ => '当前播放器暂不支持这个操作',
        });
        return;
      default: return;
    }
    _resolve();
    notifyListeners();
  }

  // Loading, offline, and successful ordinary-search states can replace one
  // another in a few milliseconds. Reuse just this query for that transition,
  // never cache a search term on disk or across account/consent changes.
  Future<List<SongInfo>> findSongs(String query) async {
    final text = query.trim();
    if (_closed || !_foreground || !songSearch || text.isEmpty || text.length > 120) return const [];
    if (text == _lastQuery && _matches != null && _watch.elapsedMilliseconds - _queriedAt < 15000) {
      return _matches!;
    }
    _lastQuery = text;
    _queriedAt = _watch.elapsedMilliseconds;
    final current = _matches = _search.search(text);
    try {
      final rows = await current;
      return current == _matches && songSearch ? rows : const [];
    } catch (_) {
      if (current == _matches) _matches = null;
      rethrow;
    }
  }

  void _forgetSearch() {
    _matches = null;
    _lastQuery = '';
    _search.cancel();
  }

  Future<List<LibrarySong>> sourceSongs(String query, {required bool ordinary, MusicSourceInfo? from,
      bool refresh=false}) async {
    final source = from ?? primaryMusic;
    final text = query.trim();
    if (source == null || !sources.contains(source) || !source.eligible(text,ordinary) ||
        _closed || !_foreground) return const [];
    final cached = _sourceLookups[source.id];
    final now = _watch.elapsedMilliseconds;
    if (!refresh && cached != null && cached.query == text && cached.ordinary == ordinary && now-cached.started<15000) {
      return cached.task;
    }
    final task = _sourceRequest(source,text,ordinary);
    _sourceLookups[source.id] = (query:text, ordinary:ordinary,started:now,task:task);
    try {
      return await task;
    } catch (_) {
      // A failed old request may complete after the user has started a retry.
      if (identical(_sourceLookups[source.id]?.task,task)) _sourceLookups.remove(source.id);
      rethrow;
    }
  }

  Future<List<LibrarySong>> _sourceRequest(MusicSourceInfo source, String text, bool ordinary) async {
    final epoch = sourceGeneration;
    bool current() => !_closed && _foreground && epoch == sourceGeneration && sources.contains(source);
    try {
      final rows = await _channel.invokeMethod<Object?>('providerSearch',{
        'session':id, 'id':source.id,'query':text,'ordinary':ordinary,
        if (audioSources.length > 1 || source.audius || source.lx) 'details':true,
      }).timeout(const Duration(seconds: 18),
        onTimeout: () => throw PlatformException(code:'searchTimeout'));
      if (!current() || rows is! List) return const [];
      final songs = [
        for (final row in rows.whereType<Map>())
          if (row['title'] is String && row['artist'] is String && row['ref'] is String)
            LibrarySong(-2,'',row['title'],row['artist'],source:source.name,sourceId:source.id,
              ref:row['ref'],seconds:(row['seconds'] as num?)?.toInt() ?? 0,
              releaseKey:source.lx ? (row['releaseKey'] as String? ?? '') : '',
              album:row['album'] as String? ?? '',identity:row['identity'] as String? ?? '',
              isrc:row['isrc'] as String? ?? ''),
      ];
      // Full-text catalogue search can also match a description or another
      // artist mentioned in it. Keep only hits with the actual query terms.
      if ((!source.audius && !source.lxOnline) || text.isEmpty) return songs;
      return songs.where((song) => MusicNames.matchesLocal(text,song.name,song.artist,song.album)).toList();
    } on PlatformException {
      // Never replace the fast results from other sources with a global
      // error. The search widget can label just the failed source.
      if (!current()) return const [];
      rethrow;
    } on MissingPluginException {
      return const [];
    }
  }

  Future<bool> _askMediaSite(Map args) async {
    final sourceId = args['source'];
    final site = args['host'];
    final source = sources.where((s) => s.id == sourceId).firstOrNull;
    if (_closed || !_visible || args['session'] != id || site is! String || source == null ||
        source.server || source.bundled || _asking || confirmSite == null) return false;
    _asking = true;
    try {
      final accepted = await confirmSite!(source,site);
      return accepted && !_closed && _visible && sources.contains(source);
    } finally {
      _asking = false;
    }
  }

  Future<bool> playSource(LibrarySong song) async {
    if (_closed || song.ref.isEmpty || provider == null || resolving == song.ref) return false;
    final attempt = ++_playAttempt;
    resolving = song.ref;
    notifyListeners();
    try {
      final ok = await call('providerPlay', {'ref':song.ref,
        if (song.routes.isNotEmpty) 'routes':song.routes,
        if (song.alternatives.isNotEmpty) 'alternatives':song.alternatives}) == true;
      if (_closed || attempt != _playAttempt || resolving != song.ref) return false;
      if (!ok && _foreground && message.isEmpty) inform('歌曲未能开始播放，请检查来源或网络');
      return ok;
    } finally {
      if (!_closed && attempt == _playAttempt && resolving == song.ref) {
        resolving = '';
        notifyListeners();
      }
    }
  }

  void cancelPreparation() {
    if (_closed || resolving.isEmpty) return;
    _playAttempt++;
    resolving = '';
    unawaited(call('pause'));
    notifyListeners();
  }

  Future<bool> playOpen(LibrarySong song) async {
    final selected = collection[song.openId];
    if (_closed || selected == null || (song.network && !networkApproved)) return false;
    // A selected row carries its visible queue. Even the current recording
    // must be re-bound when the user switches to offline-only playback.
    if (song.order.isEmpty && key == song.openId && !error && !busy) {
      if (!playing) return await call('play') == true;
      return true;
    }
    return await call('chooseOpen',{'key':song.openId,'queue':song.order,'network':song.network}) == true;
  }

  void _stopQuery() {
    _request++;
    _resolveTimer?.cancel();
    _catalog.cancel();
    if (looking) _attempt = null;
    _resolveTimer = null;
    looking = false;
  }

  void _resolve() {
    if (!_visible || !online || !hasTrack || !_bindingLoaded || !_tagged || hasBound ||
        _instrumental || currentOpen?.vocal == false || _embedded.cues.isNotEmpty || artist.isEmpty ||
        title.isEmpty || _lyricSeconds < 1 ||
        looking || _matched.cues.isNotEmpty || _attempt != null || (_resolveTimer?.isActive ?? false)) return;
    // Allow the embedded tags to arrive before considering an online match.
    _resolveTimer?.cancel();
    _resolveTimer = Timer(const Duration(milliseconds: 350), () => lookup(title, artist, album));
  }

  Future<void> lookup(String name, String singer, [String record = '']) async {
    if (_closed || !hasTrack || !online || hasBound || name.trim().isEmpty ||
        singer.trim().isEmpty || _lyricSeconds < 1) return;
    _stopQuery();
    final request = _request;
    final credits=MusicNames.credits(name,singer,public:_publicTrack && name == title && singer == artist);
    final query = (title: credits.name, artist: credits.singer, album: record, seconds: _lyricSeconds);
    _attempt = query;
    looking = true;
    failedSearch = false;
    notifyListeners();
    try {
      var data = _lyricsCache.remove(query);
      final providerId = _privateLyrics ? lyricProvider?.id : null;
      if (data == null && providerId != null) {
        final line = await call('providerLyrics', {'id':providerId, 'key':key,
          'title':query.title,'artist':query.artist,'seconds':query.seconds});
        if (_closed || request != _request) return;
        final match = TimedLyrics.read(line is String ? line : '');
        if (match.hasText) data = match;
      }
      if (data == null || data.cues.isEmpty) {
        try {
          final synced = await _catalog.find(query);
          if (data == null || synced.cues.isNotEmpty) data = synced;
        } on Exception {
          if (data == null) rethrow;
        }
      }
      if (_closed || request != _request) return;
      _matched = data;
      if (_matched.hasText) {
        if (_lyricsCache.length == 12) _lyricsCache.remove(_lyricsCache.keys.first);
        _lyricsCache[query] = _matched;
      }
    } catch (_) {
      if (request == _request) failedSearch = true;
    } finally {
      if (!_closed && request == _request) {
        looking = false;
        notifyListeners();
      }
    }
  }

  Future<void> playOnPhone(String query) async {
    if (_closed || !_foreground || !phonePlayer || query.trim().isEmpty || query.length>120) return;
    final dispatched=await call('playOnPhone',{'query':query.trim()});
    if (!_closed && dispatched==false) inform('没有可用的手机音乐应用');
  }

  Future<void> playOnLx(String query) async {
    if (_closed || !_foreground || !lxPlayer || query.trim().isEmpty || query.length>120) return;
    final dispatched=await call('playOnLx',{'query':query.trim()});
    if (!_closed && dispatched==false) inform('手机上未找到支持点播的洛雪音乐');
  }

  Future<bool> pick({bool lrc = false, bool pairs = false, bool folder = false,
      String folderQuery = ''}) async {
    if (!ready || picking || (lrc && !hasTrack)) return false;
    final query = folderQuery.trim();
    if (query.isNotEmpty && (!folder || lrc || pairs || query.length > 120)) return false;
    picking = true;
    notifyListeners();
    final selected = key;
    try {
      final answer = await call(lrc ? 'pickLyrics' : folder ? 'pickFolder' : pairs ? 'pickPairs' : 'pick',
          {if (query.isNotEmpty) 'query': query});
      if (_closed || answer == null) return false;
      if (!lrc) {
        if (answer == false) inform('所选音频未能加入播放列表');
        return answer == true;
      }
      if (selected != key || answer is! String) return false;
      final parsed = TimedLyrics.read(answer);
      if (!parsed.hasText) {
        inform('请选择可读的 LRC 或纯文字歌词文件');
        return false;
      }
      _stopQuery();
      _manual = parsed;
      _bindingLoaded = true;
      _corrections.remove(selected);
      await call('bind', {'key': selected, 'lrc': answer});
      return true;
    } finally {
      picking = false;
      if (!_closed) notifyListeners();
    }
  }

  void unbind() {
    if (_closed || !hasBound) return;
    unawaited(call('bind', {'key': key, 'lrc': null}));
    _manual = TimedLyrics.empty;
    _attempt = null;
    _corrections.remove(key);
    _resolve();
    notifyListeners();
  }

  void correct(int delay) {
    if (!hasTrack) return;
    if (_corrections.length >= 100) _corrections.remove(_corrections.keys.first);
    _corrections[key] = delay.clamp(-10000, 10000);
    notifyListeners();
  }

  Future<void> seek(int positionMs) async {
    if (!seekable || duration <= 0) return;
    await call('seek', {'position': positionMs.clamp(0, duration)});
  }

  @override
  void dispose() {
    if (_closed) return;
    _closed = true;
    sources = const [];
    confirmSite = null;
    collection = const {};
    collectionLiked = const {};
    _cached.clear();
    _sourceLookups.clear();
    _forgetSearch();
    _stopQuery();
    _messageTimer?.cancel();
    WidgetsBinding.instance.removeObserver(this);
    if (_owner == this) {
      _owner = null;
      _channel.setMethodCallHandler(null);
    }
    if (_started) {
      unawaited(_channel.invokeMethod<void>('close', {'session': id}).catchError((_) {}));
    }
    closed.value = true;
    closed.dispose();
    cover = null;
    _lyricsCache.clear();
    super.dispose();
  }
}
