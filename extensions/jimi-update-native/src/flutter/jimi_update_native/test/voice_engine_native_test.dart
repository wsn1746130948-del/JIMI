// 测试阅读说明：本文件覆盖“本地识别模型真实解码”的回归场景。
// 临时文件只属于本次用例，结束后应清理；不要把真实账号、密钥或聊天数据库带进夹具。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:async';
import 'dart:ffi';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_update_native/src/voice_engine.dart';

/// Opt-in smoke test using only the upstream public test_wavs/0.wav fixture.
/// Never opens a microphone, downloads data, or contacts an inference service.
/// Set JIMI_VOICE_MODEL_TEST_DIR to a previously verified model directory, and
/// put the platform's sherpa native libraries on PATH before running this test.
class _FixtureRecorder implements VoiceRecorder {
  final controller = StreamController<Uint8List>(sync: true);
  @override
  Future<bool> hasPermission() async => true;
  @override
  Future<Stream<Uint8List>> start() async => controller.stream;
  @override
  Future<void> stop() async {
    if (!controller.isClosed) await controller.close();
  }

  @override
  Future<void> dispose() async {}
}

void main() {
  final modelPath = Platform.environment['JIMI_VOICE_MODEL_TEST_DIR'];
  test(
    'official fallback archive extracts only hash-verified model files',
    () async {
      final output = await Directory(modelPath!).createTemp('archive-unpack-');
      try {
        await VoiceModelStore.unpackOfficialArchive(
          '$modelPath/official.tar.bz2',
          output.path,
        );
        expect(await VoiceModelStore(output).isReady(), isTrue);
        expect(output.listSync().length, 2);
      } finally {
        await output.delete(recursive: true);
      }
    },
    skip: modelPath == null,
    timeout: const Timeout(Duration(minutes: 2)),
  );
  test(
    'official Chinese fixture decodes through the real worker and frees it',
    () async {
      // Windows searches System32 before PATH for dependent DLLs. Explicitly
      // preload the matching runtime for this desktop-only smoke test.
      final nativePath = Platform.environment['JIMI_VOICE_NATIVE_TEST_DIR'];
      if (Platform.isWindows && nativePath != null) {
        DynamicLibrary.open('$nativePath/onnxruntime.dll');
        DynamicLibrary.open('$nativePath/sherpa-onnx-c-api.dll');
      }
      final file = await File('$modelPath/0.wav').readAsBytes();
      final header = ByteData.sublistView(file);
      Uint8List? pcm;
      for (var offset = 12; offset + 8 <= file.length;) {
        final tag = String.fromCharCodes(file.sublist(offset, offset + 4));
        final size = header.getUint32(offset + 4, Endian.little);
        if (tag == 'fmt ') {
          expect(header.getUint16(offset + 8, Endian.little), 1);
          expect(header.getUint16(offset + 10, Endian.little), 1);
          expect(header.getUint32(offset + 12, Endian.little), 16000);
          expect(header.getUint16(offset + 22, Endian.little), 16);
        }
        if (tag == 'data')
          pcm = Uint8List.sublistView(file, offset + 8, offset + 8 + size);
        offset += 8 + size + (size % 2);
      }
      expect(pcm, isNotNull);
      final recorder = _FixtureRecorder();
      final engine = LocalVoiceEngine(
        modelStore: VoiceModelStore(Directory(modelPath!)),
        supported: true,
        recorderFactory: () => recorder,
      );
      final partials = <String>[];
      final events = engine.events.listen((e) {
        if (e.kind == VoiceEventKind.partial) partials.add(e.text);
      });
      try {
        await engine.start(dictation: true);
        for (var offset = 0; offset < pcm!.length; offset += 3200) {
          final end = (offset + 3200).clamp(0, pcm.length);
          recorder.controller.add(Uint8List.sublistView(pcm, offset, end));
        }
        final result = await engine.stop();
        expect(result.text, matches(RegExp(r'[\u4e00-\u9fff]{3,}')));
        expect(result.path, isEmpty);
        expect(partials, isNotEmpty);
        // Public upstream fixture only; useful evidence for manual smoke runs.
        // ignore: avoid_print
        print('Offline Chinese fixture: ${result.text}');
      } finally {
        await engine.dispose();
        await events.cancel();
      }
    },
    skip: modelPath == null,
    timeout: const Timeout(Duration(minutes: 2)),
  );
}
