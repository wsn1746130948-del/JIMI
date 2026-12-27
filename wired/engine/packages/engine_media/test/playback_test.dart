import 'dart:async';

import 'package:engine_core/engine_core.dart';
import 'package:engine_media/engine_media.dart';
import 'package:fake_async/fake_async.dart';
import 'package:test/test.dart';

const length = Duration(minutes: 2);
final tracks = [
  for (final id in ['first', 'second'])
    MediaItem(id: id, title: id, source: Uri.parse('content://test/$id')),
];

class _Player implements MediaBackend {
  final stream = StreamController<MediaEvent>.broadcast(sync: true);
  final calls = <String>[];
  bool confirmPlay = true, rejectPause = false;
  Completer<void>? pendingLoad;
  int token = -1;

  void send(MediaEventKind kind, {Duration? at, int? load}) => stream
      .add(MediaEvent(load ?? token, kind, position: at, duration: length));

  @override
  Stream<MediaEvent> get events => stream.stream;
  @override
  Future<void> load(MediaItem item, int token) async {
    this.token = token;
    calls.add('load ${item.id}');
    await pendingLoad?.future;
  }

  @override
  Future<void> setVisible(bool visible) async => calls.add('visible $visible');
  @override
  Future<void> play(int token) async {
    calls.add('play');
    if (confirmPlay) send(MediaEventKind.playing);
  }

  @override
  Future<void> pause(int token) async {
    calls.add('pause');
    if (rejectPause) throw StateError('pause rejected');
    send(MediaEventKind.paused);
  }

  @override
  Future<void> seek(int token, Duration position) async =>
      calls.add('seek ${position.inMilliseconds}');
  @override
  Future<void> stop(int token) async => calls.add('stop $token');
  @override
  Future<void> dispose() async => stream.close();
}

Future<void> flush() => Future<void>.delayed(Duration.zero);

void main() {
  late _Player backend;
  late EngineCore engine;
  late MediaPlayback playback;
  setUp(() async {
    backend = _Player();
    engine = EngineCore()..register(MediaModule(createBackend: () => backend));
    await engine.start();
    playback = engine.service<MediaPlayback>();
    await playback.setQueue(tracks);
  });
  tearDown(() => engine.stop());

  Future<void> ready() async {
    backend.send(MediaEventKind.ready);
    await flush();
    expect(playback.playing, isTrue);
  }

  test('a stalled provider times out and cannot publish a late ready', () {
    fakeAsync((async) {
      final source = _Player();
      final core = EngineCore()
        ..register(MediaModule(createBackend: () => source));
      core.start();
      async.flushMicrotasks();
      final session = core.service<MediaPlayback>();
      session.setQueue(tracks);
      async.flushMicrotasks();
      async.elapse(const Duration(seconds: 20));
      expect(session.phase, PlaybackPhase.failed);
      source.send(MediaEventKind.ready);
      async.flushMicrotasks();
      expect(source.calls.last, startsWith('stop'));
      expect(source.calls, isNot(contains('play')));
      core.stop();
      async.flushMicrotasks();
    });
  });

  test('load reply times out even if the backend never returns', () {
    fakeAsync((time) {
      final source = _Player()..pendingLoad = Completer<void>();
      final core = EngineCore()
        ..register(MediaModule(createBackend: () => source));
      core.start();
      time.flushMicrotasks();
      final session = core.service<MediaPlayback>();
      var settled = false;
      session.setQueue(tracks).then((_) => settled = true);
      time.elapse(const Duration(seconds: 20));
      expect(session.phase, PlaybackPhase.failed);
      expect(settled, isTrue);
      expect(source.calls, contains('stop ${source.token}'));
      source.pendingLoad!.complete();
      core.stop();
      time.flushMicrotasks();
      expect(time.nonPeriodicTimerCount, 0);
    });
  });

  for (final action in ['clear', 'select', 'ready', 'shutdown']) {
    test('a stalled load acknowledgement cannot block $action', () async {
      final pending = backend.pendingLoad = Completer<void>();
      final blocked = playback.select(1);
      await flush();
      expect(backend.calls.last, 'load second');
      backend.pendingLoad = null;
      final next = switch (action) {
        'clear' => playback.clear(),
        'select' => playback.select(0),
        'ready' => Future.sync(() => backend.send(MediaEventKind.ready)),
        _ => engine.stop(),
      };
      await Future.wait([blocked, next]).timeout(const Duration(seconds: 2));
      if (action == 'select') backend.send(MediaEventKind.ready);
      await flush();
      if (action == 'shutdown' || action == 'clear') {
        expect(backend.stream.isClosed, isTrue);
      } else {
        expect(playback.playing, isTrue);
      }
      final before = playback.phase;
      pending.completeError(StateError('stale backend acknowledgement'));
      await flush();
      expect(playback.phase, before);
    });
  }

  test('old interruptions cannot block or release a new session', () async {
    await ready();
    final old = playback.interrupt();
    await old.paused;
    await playback.clear();
    expect(playback.blocked, isFalse);
    final fresh = playback.interrupt();
    await fresh.paused;
    old.release();
    expect(playback.blocked, isTrue);
    fresh.release();
    expect(playback.blocked, isFalse);
  });

  test('A to B to A discards all late platform events', () async {
    final old = backend.token;
    final first = playback.select(1);
    final second = playback.select(0);
    await Future.wait([first, second]);
    for (final kind in MediaEventKind.values) {
      backend.send(kind, at: length, load: old);
    }
    expect(playback.phase, PlaybackPhase.preparing);
    expect(playback.position, Duration.zero);
    await ready();
    expect(playback.index, 0);
    expect(backend.calls.where((s) => s == 'play'), hasLength(1));
  });

  test('pause during preparation wins over a late ready', () async {
    await playback.pause();
    backend.send(MediaEventKind.ready);
    await flush();
    expect(playback.phase, PlaybackPhase.paused);
    expect(backend.calls, isNot(contains('play')));
  });

  test('tab hiding drops progress only, background requires manual restart',
      () async {
    await ready();
    final samples = <Duration>[];
    var structuralChanges = 0;
    playback.changes.listen((_) => structuralChanges++);
    playback.progress.listen(samples.add);
    backend.send(MediaEventKind.progress, at: const Duration(seconds: 4));
    await playback.setVisible(false);
    backend.send(MediaEventKind.progress, at: const Duration(seconds: 6));
    await flush();
    expect(backend.calls.last, 'visible false');
    expect(samples, [const Duration(seconds: 4)]);
    expect(playback.playing, isTrue);
    expect(structuralChanges, 0);
    await playback.setForeground(false);
    await playback.setForeground(true);
    expect(playback.playing, isFalse);
    expect(backend.calls.where((c) => c == 'play'), hasLength(1));
    await playback.setVisible(true);
    expect(backend.calls.last, 'visible true');
  });

  test('nested voice and video holds never resume audio by themselves',
      () async {
    await ready();
    final voice = playback.interrupt();
    final video = playback.interrupt();
    await Future.wait([voice.paused, video.paused]);
    voice.release();
    voice.release();
    await playback.play();
    expect(playback.blocked, isTrue);
    expect(playback.playing, isFalse);
    await playback.select(1);
    backend.send(MediaEventKind.ready);
    video.release();
    await flush();
    expect(playback.playing, isFalse);
    await playback.play();
    expect(playback.playing, isTrue);
  });

  test('a new play request survives an older pause acknowledgement', () async {
    await ready();
    final pause = playback.pause();
    final restart = playback.play();
    await Future.wait([pause, restart]);
    expect(playback.playing, isTrue);
    expect(backend.calls.sublist(backend.calls.length - 2), ['pause', 'play']);
  });

  test('completion advances once and a late repeat cannot override a hold',
      () async {
    await ready();
    final old = backend.token;
    backend.send(MediaEventKind.completed);
    backend.send(MediaEventKind.completed, load: old);
    await flush();
    expect(playback.index, 1);
    await ready();
    backend.send(MediaEventKind.completed);
    expect(playback.phase, PlaybackPhase.completed);
    backend.confirmPlay = false;
    await playback.play();
    expect(backend.calls, contains('seek 0'));
    final hold = playback.interrupt();
    await hold.paused;
    expect(backend.calls.last, 'pause');
    backend.send(MediaEventKind.playing);
    await flush();
    expect(playback.playing, isFalse);
    hold.release();
  });

  test('a failed interruption is reported to the recorder', () async {
    await ready();
    backend.rejectPause = true;
    final hold = playback.interrupt();
    await expectLater(hold.paused, throwsStateError);
    expect(backend.calls.last, 'stop ${backend.token}');
    expect(playback.phase, PlaybackPhase.failed);
    hold.release();
  });

  test('seeking clamps times and decoder errors allow a clean retry', () async {
    await ready();
    await playback.seek(const Duration(hours: 2));
    expect(playback.position, length);
    await playback.seek(const Duration(seconds: -2));
    expect(playback.position, Duration.zero);
    backend.send(MediaEventKind.failed);
    final previous = backend.token;
    await playback.play();
    expect(backend.token, greaterThan(previous));
    await ready();
    backend.send(MediaEventKind.paused);
    expect(playback.phase, PlaybackPhase.paused);
    expect(playback.estimatedPosition, playback.position);
  });

  test('unexpected end of events leaves preparation and releases backend',
      () async {
    await backend.stream.close();
    await flush();
    expect(playback.phase, PlaybackPhase.failed);
    expect(backend.calls.last, startsWith('stop'));
  });
}
