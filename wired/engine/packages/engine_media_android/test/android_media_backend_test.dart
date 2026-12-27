import 'dart:async';

import 'package:engine_media/engine_media.dart';
import 'package:engine_media_android/engine_media_android.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  const channel = MethodChannel('dev.wired.media/local');
  final calls = <MethodCall>[];
  late AndroidMediaBackend backend;
  final selected = {
    'id': 'test-1',
    'title': '本地音频',
    'uri': 'content://documents/audio/1',
  };
  int owner() => (calls.first.arguments as Map)['owner'] as int;

  Future<void> event(int session, int token, String kind) async {
    final encoded = channel.codec.encodeMethodCall(
      MethodCall('event', {
        'owner': session,
        'token': token,
        'kind': kind,
        'position': 318,
        'duration': 1024,
      }),
    );
    await messenger.handlePlatformMessage(channel.name, encoded, (_) {});
  }

  setUp(() {
    calls.clear();
    backend = AndroidMediaBackend();
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      if (call.method == 'pickAudio') return selected;
      if (call.method == 'pickTimedText') return '[00:00.5]测试';
      return null;
    });
  });

  tearDown(() async {
    await backend.dispose();
    messenger.setMockMethodCallHandler(channel, null);
  });

  test(
    'registration, hidden UI and disposal alone never open a native session',
    () async {
      await backend.setVisible(false);
      await backend.dispose();
      expect(calls, isEmpty);
    },
  );

  test(
    'visibility survives lazy start and the channel carries only a selection id',
    () async {
      await backend.setVisible(false);
      final item = (await backend.pickAudio())!;
      expect(item.source.scheme, 'content');
      expect(item.title, '本地音频');
      await backend.load(item, 4);
      await backend.play(4);
      await backend.setVisible(true);
      await backend.setVisible(true);
      await backend.seek(4, const Duration(milliseconds: -50));
      await backend.pause(4);
      expect(await backend.pickTimedText(), '[00:00.5]测试');
      await backend.stop(4);
      await backend.stop(4);
      await backend.dispose();
      expect(calls.map((c) => c.method), [
        'open',
        'pickAudio',
        'load',
        'play',
        'visible',
        'seek',
        'pause',
        'pickTimedText',
        'stop',
        'close',
      ]);
      expect(calls.first.arguments['visible'], isFalse);
      expect(calls[2].arguments, {'owner': owner(), 'id': item.id, 'token': 4});
      expect(calls[5].arguments['position'], 0);
    },
  );

  test(
    'old loads, other owners and unknown event types never reach a newer load',
    () async {
      final observed = <MediaEvent>[];
      backend.events.listen(observed.add);
      final item = (await backend.pickAudio())!;
      await backend.load(item, 1);
      await backend.stop(1);
      await backend.load(item, 2);
      await backend.stop(1);
      await event(owner(), 1, 'completed');
      await event(owner() + 1, 2, 'failed');
      await event(owner(), 2, 'invalid');
      for (final kind in MediaEventKind.values) {
        await event(owner(), 2, kind.name);
      }
      await backend.stop(2);
      await event(owner(), 2, 'playing');
      await backend.dispose();
      expect(observed.map((e) => e.kind), MediaEventKind.values);
      expect(observed.first.token, 2);
      expect(observed.first.position?.inMilliseconds, 318);
      expect(observed.first.duration?.inMilliseconds, 1024);
    },
  );

  test(
    'no network or raw file URI can be selected or sent to the decoder',
    () async {
      for (final path in [
        'https://example.invalid/audio',
        'file:///private/a',
        'content:only',
        'content://documents/unselected',
      ]) {
        await expectLater(
          backend.load(
            MediaItem(id: 'x', title: 'test', source: Uri.parse(path)),
            3,
          ),
          throwsArgumentError,
        );
      }
      expect(calls, isEmpty);
      messenger.setMockMethodCallHandler(channel, (call) async {
        if (call.method == 'pickAudio')
          return {...selected, 'uri': 'file:///a'};
        return null;
      });
      await expectLater(backend.pickAudio(), throwsFormatException);
      expect(await backend.pickTimedText(), isNull);
    },
  );

  test(
    'closing with a picker pending drops a late result, preserving the next session',
    () async {
      final gate = Completer<Object?>();
      final started = Completer<void>();
      messenger.setMockMethodCallHandler(channel, (call) async {
        if (call.method == 'pickAudio') {
          started.complete();
          return gate.future;
        }
        return null;
      });
      final pending = backend.pickAudio();
      await started.future;
      await backend.dispose();
      backend = AndroidMediaBackend();
      expect(await backend.pickTimedText(), isNull);
      gate.complete(selected);
      expect(await pending, isNull);
    },
  );

  test('competing adapters cannot replace a live event handler', () async {
    final other = AndroidMediaBackend();
    final item = (await backend.pickAudio())!;
    await backend.load(item, 3);
    await expectLater(other.pickAudio(), throwsStateError);
    final ready = backend.events.first;
    await event(owner(), 3, 'ready');
    expect((await ready).kind, MediaEventKind.ready);
    await backend.dispose();
    try {
      expect(await other.pickAudio(), isNotNull);
    } finally {
      await other.dispose();
    }
  });
}
