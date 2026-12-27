import 'dart:async';

import 'package:engine_core/engine_core.dart';
import 'package:engine_media/engine_media.dart';
import 'package:test/test.dart';

MediaItem _item(int n, {String? id}) => MediaItem(
      id: id ?? 'item-$n',
      title: 'Local preview $n',
      source: Uri.parse('content://test.invalid/document/$n'),
    );

/// Separate replies from the backend lifetime so tests can complete a
/// selection even after logout, cancellation or a new engine generation.
final class _Picker<T> {
  final pending = <Completer<T?>>[];

  Future<T?> request() {
    final reply = Completer<T?>();
    pending.add(reply);
    return reply.future;
  }

  Future<Completer<T?>> next() async {
    await pumpEventQueue(times: 1);
    return pending.removeAt(0);
  }
}

final class _Backend implements MediaBackend, MediaFilePicker {
  final audio = _Picker<MediaItem>();
  final text = _Picker<String>();
  final bus = StreamController<MediaEvent>.broadcast(sync: true);
  final loads = <int>[];
  var disposals = 0;

  @override
  Stream<MediaEvent> get events => bus.stream;

  @override
  Future<MediaItem?> pickAudio() => audio.request();

  @override
  Future<String?> pickTimedText() => text.request();

  @override
  Future<void> load(MediaItem item, int token) async {
    loads.add(token);
    bus.add(MediaEvent(token, MediaEventKind.ready));
  }

  @override
  Future<void> play(int token) async {
    bus.add(MediaEvent(token, MediaEventKind.playing));
  }

  @override
  Future<void> pause(int token) async {
    bus.add(MediaEvent(token, MediaEventKind.paused));
  }

  @override
  Future<void> seek(int token, Duration position) async {
    bus.add(MediaEvent(token, MediaEventKind.progress, position: position));
  }

  @override
  Future<void> setVisible(bool visible) async {}

  @override
  Future<void> stop(int token) async {}

  @override
  Future<void> dispose() async {
    disposals++;
    await bus.close();
  }
}

void main() {
  late EngineCore core;
  late MediaPlayback service;
  final backends = <_Backend>[];

  setUp(() async {
    backends.clear();
    core = EngineCore()
      ..register(MediaModule(createBackend: () {
        final backend = _Backend();
        backends.add(backend);
        return backend;
      }));
    addTearDown(core.stop);
    await core.start();
    service = core.service<MediaPlayback>();
  });

  test('one registered service, no decoder or picker until first use',
      () async {
    expect(core.service<MediaPlayback>(), same(service));
    expect(await service.pickTimedText(), isFalse);
    await service.clear();
    expect(backends, isEmpty);

    final cancelled = service.pickAudio();
    await pumpEventQueue(times: 1);
    final backend = backends.single;
    expect(backend.bus.hasListener, isTrue);
    backend.audio.pending.single.complete(null);
    expect(await cancelled, isFalse);
    expect(service.current, isNull);
    expect(backend.loads, isEmpty);
    await service.setQueue([_item(1)], autoplay: false);
    expect(backends.single, same(backend));
    expect(backend.loads, hasLength(1));
  });

  test('cancelling either picker or rejecting invalid text preserves state',
      () async {
    final file = _item(1);
    await service.setQueue([file], autoplay: false);
    final original = TimedText.parseLrc('[00:00]opening label');
    service.attachText(original);
    final backend = backends.single;
    final audio = service.pickAudio();
    (await backend.audio.next()).complete(null);
    expect(await audio, isFalse);
    final text = service.pickTimedText();
    (await backend.text.next()).complete(null);
    expect(await text, isFalse);
    final bad = service.pickTimedText();
    (await backend.text.next()).complete('no timestamps here');
    await expectLater(bad, throwsFormatException);
    expect(service.text, same(original));
    expect(service.current, same(file));
    expect(backend.loads, hasLength(1));
  });

  test('IDs and sources deduplicate picks and a repeated load has a new token',
      () async {
    final file = _item(1);
    await service.setQueue([file, _item(2)], start: 1, autoplay: false);
    final backend = backends.single;
    for (final duplicate in [_item(1, id: 'alias'), _item(3, id: file.id)]) {
      final choice = service.pickAudio();
      (await backend.audio.next()).complete(duplicate);
      expect(await choice, isTrue);
      expect(service.current, same(file));
      expect(service.queue, hasLength(2));
    }
    expect(backend.loads.toSet(), hasLength(3));
    final append = service.pickAudio();
    (await backend.audio.next()).complete(_item(4));
    expect(await append, isTrue);
    expect(service.queue, hasLength(3));
    expect(service.index, 2);
  });

  test('invalid queues are atomic and the 80-item limit also applies to picks',
      () async {
    final list = List.generate(80, (i) => _item(i));
    await service.setQueue(list, autoplay: false);
    list.clear();
    expect(service.queue, hasLength(80));
    expect(() => service.queue.removeLast(), throwsUnsupportedError);
    expect(() => service.setQueue([_item(1, id: '   ')]), throwsArgumentError);
    expect(() => service.setQueue([_item(1), _item(1)]), throwsArgumentError);
    expect(() => service.setQueue([_item(1)], start: 1), throwsRangeError);
    expect(() => service.select(-1), throwsRangeError);
    var produced = 0;
    final oversized = Iterable.generate(200, (_) => _item(produced++));
    expect(() => service.setQueue(oversized), throwsArgumentError);
    expect(produced, lessThanOrEqualTo(81));
    final backend = backends.single;
    final full = service.pickAudio();
    (await backend.audio.next()).complete(_item(80));
    await expectLater(full, throwsStateError);
    expect(service.index, 0);
    expect(backend.loads, hasLength(1));
    final existing = service.pickAudio();
    (await backend.audio.next()).complete(_item(79));
    expect(await existing, isTrue);
    expect(service.index, 79);
    expect(service.queue, hasLength(80));
  });

  test('only the newest text request may publish, even after A to B to A',
      () async {
    await service.setQueue([_item(1), _item(2)], autoplay: false);
    final picker = backends.single.text;
    final old = service.pickTimedText();
    final oldReply = await picker.next();
    await service.select(1, autoplay: false);
    await service.select(0, autoplay: false);
    oldReply.complete('[00:00]old preview');
    expect(await old, isFalse);
    expect(service.text.cues, isEmpty);
    final first = service.pickTimedText();
    final firstReply = await picker.next();
    final second = service.pickTimedText();
    (await picker.next())
        .complete('1\n00:00:00,300 --> 00:00:01,000\nframe two');
    expect(await second, isTrue);
    firstReply.complete('[00:00]frame one');
    expect(await first, isFalse);
    expect(service.text.cues.single.text, 'frame two');
  });

  test('large text is parsed outside the UI turn and discarded after a switch',
      () async {
    await service.setQueue([_item(1), _item(2)], autoplay: false);
    final source = List.generate(1800, (i) {
      final second = (i % 60).toString().padLeft(2, '0');
      return '[${i ~/ 60}:$second]Section $i';
    }).join('\n');
    final picker = backends.single.text;
    final first = service.pickTimedText();
    (await picker.next()).complete(source);
    expect(await first, isTrue);
    expect(service.text.cues.length, 1800);
    await service.select(1);
    final second = service.pickTimedText();
    (await picker.next()).complete(source);
    // Run the parsing request and switch before the worker can publish.
    for (var i = 0; i < 8; i++) {
      await Future<void>.value();
    }
    await service.select(0);
    expect(await second, isFalse);
    await service.select(1);
    expect(service.text.cues, isEmpty);
  });

  test('a literal arrow in an LRC label is not a subtitle time range',
      () async {
    await service.setQueue([_item(1)], autoplay: false);
    final result = service.pickTimedText();
    (await backends.single.text.next()).complete('[00:01.00]A --> B');
    expect(await result, isTrue);
    expect(service.text.cues.single.text, 'A --> B');
  });

  test(
      'current picker errors are observable, stale failures cannot cross logout',
      () async {
    await service.setQueue([_item(1)], autoplay: false);
    final backend = backends.single;
    final current = service.pickTimedText();
    (await backend.text.next()).completeError(StateError('invalid document'));
    await expectLater(current, throwsStateError);
    final audio = service.pickAudio();
    final audioReply = await backend.audio.next();
    final text = service.pickTimedText();
    final textReply = await backend.text.next();
    await service.clear();
    await service.setQueue([_item(1)], autoplay: false);
    final done = Future.wait([audio, text]);
    audioReply.completeError(StateError('old document'));
    textReply.completeError(StateError('old preview'));
    expect(await done, [false, false]);
    expect(service.text.cues, isEmpty);
    expect(service.queue, hasLength(1));
  });

  test('logout clears synchronously and invalidates delayed picker results',
      () async {
    await service.setQueue([_item(1)], autoplay: false);
    final previous = backends.single;
    service.attachText(TimedText.parseLrc('[00:00]private label'));
    final old = service.pickTimedText();
    final oldReply = await previous.text.next();
    final clear = service.clear();
    expect(service.text.cues, isEmpty);
    expect(service.current, isNull);
    expect(service.index, -1);
    expect(service.phase, PlaybackPhase.idle);
    final next = service.setQueue([_item(1)], autoplay: false);
    await clear;
    await next;
    expect(previous.disposals, 1);
    expect(previous.bus.hasListener, isFalse);
    expect(backends, hasLength(2));
    oldReply.complete('[00:00]previous scope');
    expect(await old, isFalse);
    expect(service.text.cues, isEmpty);
    await service.setQueue([]);
    expect(backends.last.disposals, 1);
    expect(service.queue, isEmpty);
  });

  test('only four attached timelines survive and removed sources are evicted',
      () async {
    final items = List.generate(5, (i) => _item(i));
    await service.setQueue(items, autoplay: false);
    for (var i = 0; i < items.length; i++) {
      await service.select(i, autoplay: false);
      service.attachText(TimedText.parseLrc('[00:00]frame $i'));
    }
    await service.select(0, autoplay: false);
    expect(service.text.cues, isEmpty);
    await service.select(1, autoplay: false);
    expect(service.text.cues.single.text, 'frame 1');
    await service.setQueue([items.last], autoplay: false);
    expect(service.text.cues.single.text, 'frame 4');
    await service.setQueue(items, start: 1, autoplay: false);
    expect(service.text.cues, isEmpty);
  });

  test('stop and restart isolate services even when the old picker returns',
      () async {
    await service.setQueue([_item(1)], autoplay: false);
    final backend = backends.single;
    final choice = service.pickAudio();
    final reply = await backend.audio.next();
    final changesDone = service.changes.drain<void>();
    final progressDone = service.progress.drain<void>();
    await core.stop();
    await Future.wait([changesDone, progressDone]);
    expect(backend.disposals, 1);
    expect(service.current, isNull);
    expect(() => service.setQueue([_item(2)]), throwsStateError);
    expect(
        () => core.service<MediaPlayback>(), throwsA(isA<EngineException>()));
    await core.start();
    final restarted = core.service<MediaPlayback>();
    expect(restarted, isNot(same(service)));
    expect(backends, hasLength(1));
    reply.complete(_item(2));
    expect(await choice, isFalse);
    expect(restarted.queue, isEmpty);
    await restarted.setQueue([_item(3)], autoplay: false);
    expect(backends, hasLength(2));
    expect(restarted.current?.id, 'item-3');
  });
}
