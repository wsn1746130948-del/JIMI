import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/music/lyric_catalog.dart';
import 'package:jimi_liquid_glass/src/music/music_session.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('jimi/life_music');
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  final calls = <MethodCall>[];

  setUp(() {
    calls.clear();
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return true;
    });
  });
  tearDown(() => messenger.setMockMethodCallHandler(channel, null));

  void event(MusicSession s, String kind, Map<String, Object?> fields) =>
      s.receive({'session': s.id, 'kind': kind, ...fields});
  void library(MusicSession s, {bool online = false}) => event(s, 'library', {
    'index': 0, 'online': online, 'tracks': [
      {'label': '文件名_19', 'title': '小组的录音', 'artist': '成员甲'},
    ],
  });
  void track(MusicSession s, String key, {bool tagged = true}) {
    event(s, 'track', {'key': key, 'title': '站台$key', 'artist': '测试员',
      'album': '', 'tagged': tagged, 'index': 0});
    event(s, 'bound', {'key': key, 'lrc': null});
    event(s, 'progress', {'key': key, 'position': 2600, 'duration': 90000, 'seekable': true,
      'playing': false});
  }
  Map<String, Object?> entry(String key, {int duration = 90}) =>
    {'trackName': '站台$key', 'artistName': '测试员', 'duration': duration, 'id': 67, 'hasSyncedLyrics': true,
      'syncedLyrics': '[00:00.20]早班车$key\n[00:02.55]下一站'};

  test('metadata search encodes the full query and removes duplicates and malformed rows', () async {
    const text = '测试 & 早班车 第二季';
    var count = 0;
    final catalog = LyricCatalog(request: (uri) async {
      count++;
      expect(uri.scheme, 'https');
      expect(uri.host, 'lrclib.net');
      expect(uri.path, '/api/v2/search');
      expect(uri.queryParameters, {'q': text});
      return [null, entry('1'), entry('1'), {'trackName': false}, entry('2')];
    });
    expect((await catalog.search('  $text ')).map((e) => e.title), ['站台1', '站台2']);
    expect(await catalog.search(' '), isEmpty);
    expect(await catalog.search('a' * 121), isEmpty);
    expect(count, 1);
    expect(const LibrarySong(0, '文件名', '录音ABC', '李四').matches('李四 abc'), isTrue);
  });

  test('wrong version, duration or singer cannot bind a plausible-looking timeline', () async {
    final paths = <String>[];
    final catalog = LyricCatalog(request: (uri) async {
      paths.add(uri.path);
      if (uri.path == '/api/get') return entry('1', duration: 100);
      if (uri.path == '/api/get/67') return entry('1');
      return [entry('2'), {...entry('1'), 'artistName': '同名翻唱'},
        {...entry('1', duration: 91), 'id': 80, 'syncedLyrics': '[00:01]近似版'}, entry('1')];
    });
    final data = await catalog.find((title: '站台1', artist: '测试员', seconds: 90, album: '测试集'));
    expect(paths, ['/api/get', '/api/v2/search', '/api/get/67']);
    expect(data.cues.first.text, '早班车1');
    expect(data.indexAt(2549), 0);
    expect(data.indexAt(2550), 1);
  });

  testWidgets('manual LRC outranks embedded and no metadata leaves the phone without consent', (tester) async {
    final requests = <Uri>[];
    final s = MusicSession('test', catalog: LyricCatalog(request: (uri) async {requests.add(uri); return []; }));
    s.attach();
    await tester.pump();
    library(s);
    track(s, 'A');
    await tester.pump(const Duration(seconds: 1));
    expect(requests, isEmpty);
    event(s, 'embedded', {'key': 'A', 'lrc': '[00:00]内嵌一\n[00:02.5]内嵌二'});
    event(s, 'bound', {'key': 'A', 'lrc': '[00:00]本机一\n[00:02.5]本机二'});
    expect(s.cue, 1);
    expect(s.lyrics.cues[s.cue].text, '本机二');
    s.correct(200);
    expect(s.cue, 0);
    s.unbind();
    expect(s.lyrics.cues[s.cue].text, '内嵌二');
    library(s, online: true);
    await tester.pump(const Duration(milliseconds: 500));
    track(s, 'B', tagged: false);
    await tester.pump(const Duration(milliseconds: 500));
    expect(requests, isEmpty);
    expect(s.lyrics.cues, isEmpty);
    expect(s.delayMs, 0);
    await s.seek(110000);
    expect(calls.last.method, 'seek');
    expect(calls.last.arguments['position'], 90000);
    s.dispose();
  });

  testWidgets('old answers cannot replace a later song, manual lyrics, or a disabled lookup', (tester) async {
    final waits = <Completer<Object?>>[];
    final keys = <List<String>>[];
    final s = MusicSession('scope', catalog: LyricCatalog(request: (uri) {
      if (uri.path == '/api/get/67') return Future.value(entry('B'));
      keys.add(uri.queryParameters.keys.toList());
      final response = Completer<Object?>();
      waits.add(response);
      return response.future;
    }));
    s.attach();
    await tester.pump();
    library(s, online: true);
    track(s, 'A');
    expect(s.online, isTrue);
    expect(s.duration, 90000);
    await tester.pump(const Duration(milliseconds: 400));
    expect(s.looking, isTrue, reason: s.lyricStatus);
    track(s, 'B');
    await tester.pump(const Duration(milliseconds: 400));
    expect(waits.length, 2);
    expect(keys.first, ['track_name', 'artist_name']);
    waits.last.complete([entry('B')]);
    await tester.pump();
    waits.first.complete([entry('A')]);
    await tester.pump();
    expect(s.lyrics.cues.first.text, '早班车B');
    event(s, 'bound', {'key': 'A', 'lrc': '[00:01]迟到的本机歌词'});
    expect(s.lyrics.cues.first.text, '早班车B');
    track(s, 'C');
    await tester.pump(const Duration(milliseconds: 400));
    library(s);
    waits.last.complete([entry('C')]);
    await tester.pump();
    expect(s.lyrics.cues, isEmpty);
    expect(s.online, isFalse);
    s.dispose();
  });

  testWidgets('public stream matches before decoder duration, private files and opt-out stay private', (tester) async {
    final requests=<Uri>[];
    final session=MusicSession('release',catalog:LyricCatalog(request:(uri)async {
      requests.add(uri);
      final mock=entry('A');
      return uri.path.startsWith('/api/get/') ? mock : [mock];
    }))..attach();
    await tester.pump();
    library(session);
    void public(String key) {
      event(session,'track',{'key':key,'title':'测试员 - 站台A [Official Audio]','artist':'Test Records',
        'album':'','index':-1,'tagged':true,'publicTrack':true,'seconds':90});
      event(session,'bound',{'key':key,'lrc':null});
      event(session,'progress',{'key':key,'duration':0,'position':0,'playing':false,'seekable':false});
    }
    public('release-a');
    expect(session.online,isTrue);
    await tester.pump(const Duration(milliseconds:410));
    expect(requests.first.queryParameters,{'track_name':'站台A','artist_name':'测试员'});
    expect(session.lyrics.cues,hasLength(2));
    expect(session.duration,0);
    event(session,'progress',{'key':'release-a','duration':102000,'position':30,'playing':true,'seekable':true});
    expect(session.lyrics.cues,isEmpty);
    track(session,'local');
    expect(session.online,isFalse);
    await tester.pump(const Duration(seconds:1));
    expect(requests,hasLength(2));
    event(session,'library',{'index':0,'tracks':[],'publicLyrics':false,'online':false});
    public('release-b');
    expect(session.online,isFalse);
    await tester.pump(const Duration(seconds:1));
    expect(requests,hasLength(2));
    session.dispose();
  });

  testWidgets('a hidden primary tab drops ticks, a replaced owner drops every old callback', (tester) async {
    final a = MusicSession('a')..attach();
    await tester.pump();
    a.attach();
    a.detach();
    expect(calls.map((c) => c.method), ['open']);
    a.detach();
    await tester.pump();
    expect(calls.last.arguments['value'], isFalse);
    a.attach();
    await tester.pump();
    expect(calls.last.arguments['value'], isTrue);
    final b = MusicSession('b')..attach();
    await tester.pump();
    a.dispose();
    expect(calls.last.arguments['session'], a.id);
    b.receive({'kind': 'track', 'session': a.id, 'key': 'old'});
    expect(b.hasTrack, isFalse);
    track(b, 'B');
    expect(b.title, '站台B');
    b.dispose();
    await tester.pump();
    expect(calls.where((c) => c.method == 'close').length, 2);
  });

  testWidgets('loading and final search share a lookup and revoking drops it', (tester) async {
    final queries = <Uri>[];
    final s = MusicSession('alpha', searchCatalog: LyricCatalog(request: (uri) async {
      queries.add(uri);
      return [entry('a')];
    }))..attach(playback: false);
    await tester.pump();
    expect(calls.single.arguments['playback'], isFalse);
    expect(await s.findSongs('站台'), isEmpty);
    event(s, 'library', {'tracks': [], 'index': 0, 'songSearch': true});
    final first = s.findSongs('站台');
    final second = s.findSongs('站台');
    expect((await first).first.title, '站台a');
    expect((await second).first.title, '站台a');
    expect(queries, hasLength(1));
    library(s);
    expect(await s.findSongs('站台'), isEmpty);
    event(s, 'library', {'tracks': [], 'index': 0, 'songSearch': true});
    await s.findSongs('站台');
    expect(queries, hasLength(2));
    s.attach();
    await tester.pump();
    expect(calls.map((call) => call.method), ['open', 'activate']);
    s.dispose();
  });
}
