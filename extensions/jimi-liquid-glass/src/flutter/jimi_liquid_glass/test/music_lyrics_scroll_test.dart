import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/music/glass_lyrics.dart';
import 'package:jimi_liquid_glass/src/music/lyric_catalog.dart';
import 'package:jimi_liquid_glass/src/music/music_deck.dart';
import 'package:jimi_liquid_glass/src/music/music_session.dart';
import 'package:jimi_liquid_glass/src/music/timed_lyrics.dart';

/// Keep the audio position deterministic while real Flutter gestures, clocks,
/// painter bounds and the full-screen horizontal pager remain under test.
class _LocalTrack extends MusicSession {
  _LocalTrack() : super('fixture') {
    key = 'a';
    title = 'Fixture';
    seekable = true;
  }

  TimedLyrics content = TimedLyrics.parse([
    for (var i = 0; i < 40; i++) '[00:$i]row$i',
  ].join('\n'));
  final seeks = <int>[];
  int now = 4000;
  bool active = false;

  @override
  int get position => now;
  @override
  bool get playing => active;
  @override
  int get duration => 40000;
  @override
  TimedLyrics get lyrics => content;
  @override
  Future<void> seek(int positionMs) async => seeks.add(positionMs);

  void replace(String raw) {
    key += 'b';
    content = TimedLyrics.read(raw);
    now = 0;
    notifyListeners();
  }
}

void main() {
  test('Chinese alternate credits recheck version, artists and duration before loading lyrics', () async {
    final requests = <Uri>[];
    final row = {
      'trackName': '测试合成样本', 'artistName': 'JJ Lin',
      'duration': 120, 'id': 5, 'hasPlainLyrics': true,
    };
    final catalog = LyricCatalog(request: (uri) async {
      requests.add(uri);
      if (uri.path == '/api/get/5') {
        return {...row, 'plainLyrics': '[00:01.2]<0,100>标<100,90>记'};
      }
      if (uri.queryParameters['artist_name'] != 'JJ Lin') return [];
      return [
        {...row, 'artistName': '另一歌手', 'id': 1},
        {...row, 'trackName': '测试合成样本 (Live)', 'id': 2},
        {...row, 'artistName': 'JJ Lin / 其他', 'id': 3},
        {...row, 'duration': 123, 'id': 4},
        row,
      ];
    });
    final lyrics = await catalog.find((title: '测试合成样本', artist: '林俊杰', album: '', seconds: 120));
    expect(lyrics.cues.single.text, '标记');
    expect(lyrics.cues.single.atMs, 1200);
    expect(requests.every((u) => u.host == 'lrclib.net'), isTrue);
    expect(requests.toSet().length, requests.length);
    expect(requests.where((u) => u.path.startsWith('/api/get/')).single.path, '/api/get/5');
  });

  test('Latin credit fallback finds Chinese metadata but rejects changed detail credits', () async {
    final row = {
      'trackName': '合成试音', 'artistName': '王菲',
      'duration': 74, 'id': 7, 'hasSyncedLyrics': true,
    };
    var details = 0;
    final catalog = LyricCatalog(request: (uri) async {
      if (uri.path == '/api/get/7') {
        details++;
        return {...row, 'artistName': '另一人', 'syncedLyrics': '[00:01]测试'};
      }
      return uri.queryParameters['artist_name'] == '王菲' ? [row] : [];
    });
    final lyrics = await catalog.find((title: '合成试音', artist: 'Faye Wong', album: '', seconds: 74));
    expect(lyrics.hasText, isFalse);
    expect(details, 1);
  });

  test('channel delay counts once at playback speed, never while paused', () {
    final clock = MusicClock();
    void sample(int? sent, {bool running = true}) => clock.sample(
        positionMs: 400, durationMs: 2000, running: running, nowMs: 50,
        speed: 1.5, sampledAtMs: sent, receivedAtMs: 10000);
    sample(9900);
    expect(clock.at(50), 550);
    expect(clock.at(150), 700);
    sample(9500);
    expect(clock.at(50), 1150);
    for (final value in [null, 10020, 9499, -1]) {
      sample(value);
      expect(clock.at(50), 400);
    }
    sample(9900, running: false);
    expect(clock.at(250), 400);
  });

  test('native progress honors sampling time without advancing a buffered song', () {
    final music = MusicSession('progress-test');
    addTearDown(music.dispose);
    void update(Object? sample, {bool busy = false}) => music.receive({
      'session': music.id, 'kind': 'progress', 'position': 1100, 'duration': 6000,
      'playing': true, 'busy': busy, 'sampledAtMs': sample,
    });
    update(DateTime.now().millisecondsSinceEpoch - 150);
    expect(music.position, inInclusiveRange(1250, 1399));
    update(DateTime.now().millisecondsSinceEpoch - 150, busy: true);
    expect(music.position, 1100);
    update('invalid');
    expect(music.position, inInclusiveRange(1100, 1199));
  });

  test('pre-roll lands at the corrected timestamp without moving the cue index', () {
    final data = TimedLyrics.parse('[00:01]a\n[00:03]b\n[00:03.040]c');
    expect(data.rollAt(-1, 999), 0);
    expect(data.rollAt(0, 2800), 0);
    expect(data.rollAt(0, 3010, delayMs: 100), closeTo(.5, .001));
    expect(data.indexAt(3010, delayMs: 100), 0);
    expect(data.rollAt(0, 3100, delayMs: 100), 1);
    expect(data.indexAt(3100, delayMs: 100), 1);
    expect(data.rollAt(1, 3010), 0);
    expect(data.rollAt(1, 3035), greaterThan(.5));
    expect(data.rollAt(2, 4500), 0);
  });

  Future<_LocalTrack> open(WidgetTester tester, {bool full = true}) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(390, 800);
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final song = _LocalTrack();
    addTearDown(song.dispose);
    await tester.pumpWidget(MaterialApp(home: Scaffold(body: MusicDeck(
      music: song, fullscreen: full, startLyrics: true,
      library: () {}, settings: () {}, expand: (_) {}, search: () {},
      favorites: () {}, sources: () {},
    ))));
    await tester.pump(const Duration(milliseconds: 48));
    return song;
  }

  final lyrics = find.byType(GlassLyrics);
  Offset focal(WidgetTester tester) {
    final area = tester.getRect(lyrics);
    return area.topLeft + Offset(area.width * .5, area.height * .36 + 8);
  }

  testWidgets('vertical drag only browses, tap seeks the displayed row', (tester) async {
    final song = await open(tester);
    final target = focal(tester);
    await tester.dragFrom(target + const Offset(0, 150), const Offset(0, -140));
    await tester.pump(const Duration(milliseconds: 100));
    expect(song.seeks, isEmpty);
    await tester.tapAt(target);
    await tester.pump();
    expect(song.seeks.single, greaterThan(4000));
  });

  testWidgets('finger holds focus across a cue and release resumes live follow', (tester) async {
    final song = await open(tester);
    final target = focal(tester);
    final gesture = await tester.startGesture(target + const Offset(0, 120));
    await gesture.moveBy(const Offset(0, -30));
    await gesture.moveBy(const Offset(0, -185));
    song.now = 19000;
    await tester.pump(const Duration(seconds: 4));
    await gesture.up();
    await tester.pump(const Duration(seconds: 3));
    await tester.pump(const Duration(milliseconds: 400));
    expect(song.seeks, isEmpty);
    await tester.tapAt(target);
    await tester.pump();
    expect(song.seeks.single, 19000);
  });

  testWidgets('fast fling is clamped and track changes discard old targets', (tester) async {
    final song = await open(tester);
    final target = focal(tester);
    await tester.fling(lyrics, const Offset(0, 245), 4800);
    await tester.pump(const Duration(milliseconds: 16));
    await tester.pump(const Duration(milliseconds: 500));
    await tester.tapAt(target);
    await tester.pump();
    expect(song.seeks, [0]);
    await tester.fling(lyrics, const Offset(0, -215), 4000);
    await tester.pump(const Duration(milliseconds: 24));
    song.replace('[00:00]x\n[00:02]y');
    await tester.pump();
    await tester.tapAt(target);
    await tester.pump();
    expect(song.seeks, [0, 0]);
  });

  testWidgets('same-frame boundary, seek and reverse do not finish a stale move', (tester) async {
    final song = await open(tester);
    final target = focal(tester);
    song.active = true;
    song.now = 4900;
    await tester.pump(const Duration(milliseconds: 48));
    song.now = 5000;
    await tester.pump(const Duration(milliseconds: 16));
    await tester.tapAt(target);
    await tester.pump();
    expect(song.seeks, [5000]);
    song.now = 2000;
    await tester.pump(const Duration(milliseconds: 42));
    await tester.tapAt(target);
    await tester.pump();
    expect(song.seeks, [5000, 2000]);
  });

  testWidgets('lyrics keep the horizontal album gesture and cancel delayed return on exit', (tester) async {
    final song = await open(tester);
    await tester.drag(lyrics, const Offset(0, -150));
    await tester.pump();
    await tester.drag(lyrics, const Offset(260, 0));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 480));
    expect(lyrics, findsNothing);
    expect(song.seeks, isEmpty);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('plain text uses a scrollable faded viewport without timed targets', (tester) async {
    final song = await open(tester);
    song.replace(List.generate(40, (i) => 'text$i').join('\n'));
    await tester.pump();
    expect(find.descendant(of: lyrics, matching: find.byType(ShaderMask)), findsOneWidget);
    final list = find.descendant(of: lyrics, matching: find.byType(ListView));
    final scroll = tester.state<ScrollableState>(
        find.descendant(of: list, matching: find.byType(Scrollable)));
    await tester.drag(list, const Offset(0, -120));
    await tester.pump();
    expect(scroll.position.pixels, greaterThan(0));
    expect(song.seeks, isEmpty);
  });
}
