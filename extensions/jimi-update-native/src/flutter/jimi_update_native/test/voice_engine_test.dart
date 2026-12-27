// 测试阅读说明：本文件覆盖“离线语音模型、录音字节和取消释放”的回归场景。
// 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_update_native/src/voice_engine.dart';

class FakeRecorder implements VoiceRecorder {
  final audio = StreamController<Uint8List>(sync: true);
  bool disposed = false;
  bool stopped = false;
  bool permission = true;
  @override
  Future<bool> hasPermission() async => permission;
  @override
  Future<Stream<Uint8List>> start() async => audio.stream;
  @override
  Future<void> stop() async {
    stopped = true;
    if (!audio.isClosed) {
      if (audio.hasListener) {
        await audio.close();
      } else {
        unawaited(audio.close());
      }
    }
  }

  @override
  Future<void> dispose() async {
    disposed = true;
  }
}

class FakeSession implements VoiceRecognitionSession {
  int bytes = 0;
  bool disposed = false;
  @override
  void accept(Uint8List data) {
    bytes += data.length;
  }

  @override
  Future<String> finish() async => '本地识别结果';
  @override
  Future<void> dispose() async {
    disposed = true;
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory root;
  late VoiceModelStore store;
  final content = <int>[1, 2, 3, 4];
  final spec = VoiceModelFile(
    'model.bin',
    4,
    sha256.convert(content).toString(),
  );
  setUp(() async {
    final base = await Directory(
      '.dart_tool/voice_tests',
    ).create(recursive: true);
    root = await base.createTemp('case-');
    final model = await Directory('${root.path}/model').create();
    await File('${model.path}/model.bin').writeAsBytes(content);
    store = VoiceModelStore(model, files: [spec]);
  });
  tearDown(() async {
    rootBundle.evict(
      'packages/jimi_update_native/assets/voice_models/model.bin',
    );
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMessageHandler('flutter/assets', null);
    if (await root.exists()) await root.delete(recursive: true);
  });

  test(
    'bundled model installation is serialized across store instances',
    () async {
      final target = Directory('${root.path}/bundled');
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMessageHandler(
            'flutter/assets',
            (_) async => ByteData.sublistView(Uint8List.fromList(content)),
          );
      final first = VoiceModelStore(target, files: [spec]);
      final second = VoiceModelStore(target, files: [spec]);
      expect(
        await Future.wait([first.installBundled(), second.installBundled()]),
        [true, true],
      );
      expect(await first.isReady(), isTrue);
      expect(await second.isReady(), isTrue);
      expect(
        root.listSync().where((entry) => entry.path.contains('model.bundled-')),
        isEmpty,
      );
    },
  );

  test(
    'bad bundled model preserves the installed model and removes staging',
    () async {
      await File(
        '${store.directory.path}/model.bin',
      ).writeAsBytes([9, 9, 9, 9]);
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMessageHandler(
            'flutter/assets',
            (_) async => ByteData.sublistView(Uint8List.fromList([4, 3, 2, 1])),
          );
      expect(await store.installBundled(), isFalse);
      expect(await File('${store.directory.path}/model.bin').readAsBytes(), [
        9,
        9,
        9,
        9,
      ]);
      expect(
        root.listSync().where((entry) => entry.path.contains('model.bundled-')),
        isEmpty,
      );
    },
  );

  test('ready model is reused without loading bundled assets', () async {
    var assetLoads = 0;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMessageHandler('flutter/assets', (_) async {
          assetLoads++;
          return null;
        });
    expect(await store.installBundled(), isTrue);
    expect(assetLoads, 0);
    expect(await store.isReady(), isTrue);
  });

  test('cancelling a bundled model load does not install it', () async {
    final started = Completer<void>();
    final asset = Completer<ByteData?>();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMessageHandler('flutter/assets', (_) {
          if (!started.isCompleted) started.complete();
          return asset.future;
        });
    final target = Directory('${root.path}/cancelled-bundle');
    final installer = VoiceModelStore(target, files: [spec]);
    final installing = installer.installBundled();
    await started.future;
    installer.cancel();
    asset.complete(ByteData.sublistView(Uint8List.fromList(content)));
    await expectLater(
      installing,
      throwsA(
        isA<VoiceException>().having(
          (error) => error.code,
          'code',
          'cancelled',
        ),
      ),
    );
    expect(await target.exists(), isFalse);
    expect(
      root.listSync().where((entry) => entry.path.contains('model.bundled-')),
      isEmpty,
    );
    final retry = VoiceModelStore(target, files: [spec]);
    expect(await retry.installBundled(), isTrue);
    expect(await retry.isReady(), isTrue);
  });

  test('existing model requires matching size and SHA256', () async {
    expect(await store.isReady(), isTrue);
    await File('${store.directory.path}/model.bin').writeAsBytes([4, 3, 2, 1]);
    await File(
      '${store.directory.path}/model.bin',
    ).setLastModified(DateTime.now().add(const Duration(seconds: 2)));
    expect(await store.isReady(), isFalse);
    await expectLater(
      store.prepare(allowDownload: false),
      throwsA(
        isA<VoiceException>().having((e) => e.code, 'code', 'modelRequired'),
      ),
    );
  });

  test(
    'untrusted archive is rejected before decoding or writing files',
    () async {
      final archive = File('${root.path}/bad.tar.bz2');
      await archive.writeAsBytes([66, 90, 104, 57]);
      await expectLater(
        VoiceModelStore.unpackOfficialArchive(archive.path, root.path),
        throwsA(
          isA<VoiceException>().having((e) => e.code, 'code', 'modelInvalid'),
        ),
      );
      expect(await File('${root.path}/model.int8.onnx').exists(), isFalse);
    },
  );

  test(
    'verified files atomically replace invalid model after explicit consent',
    () async {
      await File('${store.directory.path}/model.bin').writeAsBytes([0]);
      final progress = <double>[];
      store = VoiceModelStore(
        store.directory,
        files: [spec],
        download: (_) => Stream.fromIterable([
          [1, 2],
          [3, 4],
        ]),
      );
      await store.prepare(allowDownload: true, onProgress: progress.add);
      expect(await store.isReady(), isTrue);
      expect(progress.last, 1);
      expect(
        root.listSync().where((p) => p.path.contains('.staging-')),
        isEmpty,
      );
    },
  );

  test(
    'oversized or corrupt downloads never become ready and remove staging',
    () async {
      for (final bytes in [
        [1, 2, 3, 4, 5],
        [1, 2, 3, 0],
      ]) {
        await File('${store.directory.path}/model.bin').writeAsBytes([0]);
        store = VoiceModelStore(
          store.directory,
          files: [spec],
          download: (_) => Stream.value(bytes),
        );
        await expectLater(
          store.prepare(allowDownload: true),
          throwsA(isA<VoiceException>()),
        );
        expect(await store.isReady(), isFalse);
        expect(
          root.listSync().where((p) => p.path.contains('.staging-')),
          isEmpty,
        );
      }
    },
  );

  test('cancelled download removes staging and cannot install model', () async {
    await File('${store.directory.path}/model.bin').delete();
    final started = Completer<void>();
    final chunks = StreamController<List<int>>();
    store = VoiceModelStore(
      store.directory,
      files: [spec],
      download: (_) => chunks.stream,
    );
    final preparing = store.prepare(
      allowDownload: true,
      onProgress: (p) {
        if (!started.isCompleted) started.complete();
      },
    );
    final assertion = expectLater(
      preparing,
      throwsA(isA<VoiceException>().having((e) => e.code, 'code', 'cancelled')),
    );
    await started.future;
    store.cancel();
    chunks.add(content);
    await chunks.close();
    await assertion;
    expect(await store.isReady(), isFalse);
    expect(root.listSync().where((p) => p.path.contains('.staging-')), isEmpty);
  });

  test(
    'cancel while recognizer loads frees late recognizer and microphone',
    () async {
      final recorder = FakeRecorder();
      final session = FakeSession();
      final loading = Completer<VoiceRecognitionSession>();
      final entered = Completer<void>();
      final engine = LocalVoiceEngine(
        modelStore: store,
        supported: true,
        recorderFactory: () => recorder,
        sessionFactory: (_, _, _) {
          entered.complete();
          return loading.future;
        },
      );
      await engine.start(dictation: false);
      await entered.future;
      recorder.audio.add(Uint8List(16000));
      final cancellation = engine.cancel();
      loading.complete(session);
      await cancellation;
      expect(recorder.stopped, isTrue);
      expect(recorder.disposed, isTrue);
      expect(session.disposed, isTrue);
      expect(session.bytes, 0);
      await engine.dispose();
    },
  );

  test(
    'microphone captures opening words while recognizer initializes',
    () async {
      final recorder = FakeRecorder();
      final session = FakeSession();
      final loading = Completer<VoiceRecognitionSession>();
      final engine = LocalVoiceEngine(
        modelStore: store,
        supported: true,
        recorderFactory: () => recorder,
        sessionFactory: (_, _, _) => loading.future,
        audioDirectory: () async => root,
      );
      await engine.start(dictation: false);
      recorder.audio.add(Uint8List(16000));
      expect(session.bytes, 0);
      final stopping = engine.stop();
      loading.complete(session);
      final result = await stopping;
      expect(session.bytes, 16000);
      expect(result.duration, const Duration(milliseconds: 500));
      expect(result.text, '本地识别结果');
      await engine.dispose();
    },
  );

  test('recording exports 16k mono PCM WAV and frees native session', () async {
    final recorder = FakeRecorder();
    final session = FakeSession();
    final engine = LocalVoiceEngine(
      modelStore: store,
      supported: true,
      recorderFactory: () => recorder,
      sessionFactory: (_, _, _) async => session,
      audioDirectory: () async => root,
    );
    await engine.start(dictation: false);
    // Odd plugin chunks must join into intact 16-bit samples.
    recorder.audio.add(Uint8List.fromList([1]));
    recorder.audio.add(Uint8List(15999));
    final result = await engine.stop();
    final bytes = await File(result.path).readAsBytes();
    final wav = ByteData.sublistView(bytes);
    expect(result.text, '本地识别结果');
    expect(result.duration, const Duration(milliseconds: 500));
    expect(bytes.length, 16044);
    expect(String.fromCharCodes(bytes.sublist(0, 4)), 'RIFF');
    expect(wav.getUint16(22, Endian.little), 1);
    expect(wav.getUint32(24, Endian.little), 16000);
    expect(wav.getUint16(34, Endian.little), 16);
    expect(wav.getUint32(40, Endian.little), 16000);
    expect(bytes[44], 1);
    expect(session.bytes, 16000);
    expect(session.disposed, isTrue);
    expect(recorder.disposed, isTrue);
    await engine.dispose();
  });

  test('dictation returns text without writing microphone audio', () async {
    final recorder = FakeRecorder();
    final engine = LocalVoiceEngine(
      modelStore: store,
      supported: true,
      recorderFactory: () => recorder,
      sessionFactory: (_, _, _) async => FakeSession(),
      audioDirectory: () =>
          throw StateError('dictation must not persist audio'),
    );
    await engine.start(dictation: true);
    recorder.audio.add(Uint8List(16000));
    final result = await engine.stop();
    expect(result.path, isEmpty);
    expect(result.text, '本地识别结果');
    await engine.dispose();
  });

  test(
    'cancel recording releases mic and ASR and creates no audio file',
    () async {
      final recorder = FakeRecorder();
      final session = FakeSession();
      final engine = LocalVoiceEngine(
        modelStore: store,
        supported: true,
        recorderFactory: () => recorder,
        sessionFactory: (_, _, _) async => session,
        audioDirectory: () async => root,
      );
      await engine.start(dictation: false);
      recorder.audio.add(Uint8List(16000));
      await engine.cancel();
      expect(recorder.disposed, isTrue);
      expect(session.disposed, isTrue);
      expect(await Directory('${root.path}/jimi_voice').exists(), isFalse);
      await engine.dispose();
    },
  );

  test('60 second cap stops mic and bounds WAV under two MB', () async {
    final recorder = FakeRecorder();
    final session = FakeSession();
    final engine = LocalVoiceEngine(
      modelStore: store,
      supported: true,
      recorderFactory: () => recorder,
      sessionFactory: (_, _, _) async => session,
      audioDirectory: () async => root,
    );
    final reached = engine.events.firstWhere(
      (e) => e.kind == VoiceEventKind.limit,
    );
    await engine.start(dictation: false);
    recorder.audio.add(Uint8List(LocalVoiceEngine.maxPcmBytes + 8000));
    await reached;
    expect(recorder.stopped, isTrue);
    final result = await engine.stop();
    expect(result.duration, const Duration(seconds: 60));
    expect(await File(result.path).length(), 1920044);
    expect(session.bytes, LocalVoiceEngine.maxPcmBytes);
    await engine.dispose();
  });
}
