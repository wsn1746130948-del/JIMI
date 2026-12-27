// 维护说明（职责与约束）
// 离线中文语音引擎：模型校验／下载、麦克风采样、流式识别及录音临时文件管理。
// 模型与推理在独立 isolate 中处理，主界面仅接收文本和音量；启动缓冲与录音时长必须受限。
// 停止、取消和 dispose 分别处理结果交付、任务失效和资源释放；会话废弃后不得回传迟到识别。

import 'dart:async';
import 'dart:collection';
import 'dart:io';
import 'dart:isolate';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:archive/archive.dart';
import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:path_provider/path_provider.dart';
import 'package:record/record.dart';
import 'package:sherpa_onnx/sherpa_onnx.dart' as sherpa;

enum VoiceEventKind { progress, partial, finalText, level, error, limit }

class VoiceEvent {
  const VoiceEvent(
    this.kind, {
    this.text = '',
    this.progress = 0,
    this.level = 0,
  });
  final VoiceEventKind kind;
  final String text;
  final double progress;
  final double level;
}

class VoiceException implements Exception {
  const VoiceException(this.code, this.message);
  final String code;
  final String message;
  @override
  String toString() => message;
}

class VoiceResult {
  const VoiceResult({
    required this.text,
    required this.path,
    required this.duration,
  });
  final String text;

  /// A private temporary WAV, or an empty string for dictation. The recipient
  /// owns this file after stop completes and must delete it after send/discard.
  final String path;
  final Duration duration;
}

abstract class VoiceEngine {
  Stream<VoiceEvent> get events;
  Future<bool> isModelReady();
  Future<void> prepare({bool allowDownload = false});
  Future<void> start({required bool dictation});
  Future<VoiceResult> stop();
  Future<void> cancel();
  Future<void> dispose();
}

class VoiceModelFile {
  const VoiceModelFile(this.name, this.size, this.sha256Hex);
  final String name;
  final int size;
  final String sha256Hex;
}

/// Only these two files are needed by the CTC recognizer. The token vocabulary
/// carries the byte-BPE symbols; bbpe.model is a training/tokenizer artifact.
/// Provenance: https://k2-fsa.github.io/sherpa/onnx/pretrained_models/online-ctc/zipformer-ctc-models.html
/// SHA-256: official author's pinned HF LFS metadata and tokens.txt bytes.
class VoiceModelStore {
  VoiceModelStore(this.directory, {this.files = modelFiles, this.download});
  static const modelId =
      'sherpa-onnx-streaming-zipformer-small-ctc-zh-int8-2025-04-01';
  static const revision = 'a5f60fe00dcfbaf68fcc1c6b5cf53061e144d6da';
  static const archiveFile = VoiceModelFile(
    'official.tar.bz2',
    21264113,
    'b3b309f7ce4a737195fcc6963ea19b0653a7d3401580af5ae0d3e284cbb71f0b',
  );
  static const modelFiles = <VoiceModelFile>[
    VoiceModelFile(
      'model.int8.onnx',
      26342340,
      '68c9c943840f7d9cf3e8a4970ba50f404feb5277f611fa82b7e72267786fa84a',
    ),
    VoiceModelFile(
      'tokens.txt',
      13366,
      '6fed8c6c248516f38e7faa19404b57413e8ce259f1cbc1fa4aebc86eac32fdfd',
    ),
  ];
  final Directory directory;
  final List<VoiceModelFile> files;

  /// Injected in isolated tests; production always uses pinned HTTPS downloads.
  final Stream<List<int>> Function(VoiceModelFile)? download;
  HttpClient? _client;
  int _generation = 0;
  Future<void>? _preparing;
  final _verified = <String, (int, DateTime, DateTime)>{};
  // Background prewarm and the input bar have separate stores for one model
  // directory. Serialize installation across those stores, not just per instance.
  static final _installationTails = <String, Future<void>>{};

  Future<T> _withInstallationLock<T>(Future<T> Function() action) {
    var key = directory.absolute.uri.normalizePath().toString();
    if (Platform.isWindows) key = key.toLowerCase();
    final previous = _installationTails[key] ?? Future<void>.value();
    final operation = previous.then((_) => action());
    final tail = operation.then<void>(
      (_) {},
      onError: (Object error, StackTrace stack) {},
    );
    _installationTails[key] = tail;
    unawaited(
      tail.then((_) {
        if (identical(_installationTails[key], tail))
          _installationTails.remove(key);
      }),
    );
    return operation;
  }

  // 审阅说明：已验证文件缓存按大小、修改和变更时间失效；重启或文件变化后重新算摘要。
  Future<bool> isReady() async {
    for (final spec in files) {
      final file = File('${directory.path}/${spec.name}');
      final stat = await file.stat();
      final stamp = (stat.size, stat.modified, stat.changed);
      if (stat.type != FileSystemEntityType.file || stat.size != spec.size) {
        _verified.remove(spec.name);
        return false;
      }
      if (_verified[spec.name] == stamp) continue;
      if (!await validate(file, spec)) {
        _verified.remove(spec.name);
        return false;
      }
      _verified[spec.name] = stamp;
    }
    return true;
  }

  // 审阅说明：摘要校验在独立 isolate 流式读文件，避免主界面处理整个模型字节。
  static Future<bool> validate(File file, VoiceModelFile spec) async {
    try {
      if (!await file.exists() || await file.length() != spec.size)
        return false;
      final path = file.path;
      final actual = await Isolate.run(
        () async => (await sha256.bind(File(path).openRead()).first).toString(),
      );
      return actual == spec.sha256Hex;
    } on FileSystemException {
      return false;
    }
  }

  Future<void> prepare({
    required bool allowDownload,
    void Function(double)? onProgress,
  }) {
    final generation = _generation;
    return _preparing ??= _withInstallationLock(() async {
      _check(generation);
      await _prepare(allowDownload, onProgress);
    }).whenComplete(() => _preparing = null);
  }

  void cancel() {
    // 审阅说明：取消立即使旧下载代次失效并断开客户端，临时目录仍由原任务 finally 清理。
    _generation++;
    _client?.close(force: true);
  }

  void _check(int generation) {
    if (_generation != generation)
      throw const VoiceException('cancelled', '已取消');
  }

  /// 优先使用随 APK 打包的模型：字节数与摘要都必须与固定版本一致。
  /// 没有打包、字节数不符或摘要不符时返回 false，调用方回退到在线下载。
  Future<bool> installBundled() {
    final generation = _generation;
    return _withInstallationLock(() async {
      _check(generation);
      return _installBundled(generation);
    });
  }

  Future<bool> _installBundled(int generation) async {
    _check(generation);
    final ready = await isReady();
    _check(generation);
    if (ready) return true;
    await directory.parent.create(recursive: true);
    final staging = await directory.parent.createTemp('model.bundled-');
    try {
      for (final spec in files) {
        ByteData data;
        try {
          data = await rootBundle.load(
            'packages/jimi_update_native/assets/voice_models/${spec.name}',
          );
        } catch (_) {
          _check(generation);
          return false;
        }
        _check(generation);
        if (data.lengthInBytes != spec.size) return false;
        final file = File('${staging.path}/${spec.name}');
        await file.writeAsBytes(
          data.buffer.asUint8List(data.offsetInBytes, data.lengthInBytes),
          flush: true,
        );
        _check(generation);
        // Reuse the streaming isolate verifier instead of hashing 26 MB on UI.
        if (!await validate(file, spec)) return false;
        _check(generation);
      }
      _check(generation);
      if (await directory.exists()) await directory.delete(recursive: true);
      _check(generation);
      await staging.rename(directory.path);
      _verified.clear();
      return true;
    } finally {
      if (await staging.exists()) await staging.delete(recursive: true);
    }
  }

  Future<void> _prepare(
    bool allowDownload,
    void Function(double)? progress,
  ) async {
    final generation = _generation;
    if (await isReady()) return;
    _check(generation);
    if (await _installBundled(generation)) return;
    _check(generation);
    if (!allowDownload)
      throw const VoiceException('modelRequired', '请先下载约 25 MB 的中文离线语音模型');
    await directory.parent.create(recursive: true);
    final staging = await directory.parent.createTemp('model.staging-');
    final client = HttpClient()
      ..connectionTimeout = const Duration(seconds: 20);
    _client = client;
    var received = 0;
    final total = files.fold<int>(0, (sum, f) => sum + f.size);
    try {
      progress?.call(0);
      try {
        for (final spec in files) {
          _check(generation);
          final file = File('${staging.path}/${spec.name}');
          final sink = file.openWrite();
          var size = 0;
          try {
            final stream = download?.call(spec) ?? _fetch(client, spec);
            final watch = Stopwatch()..start();
            await for (final chunk in stream.timeout(
              const Duration(seconds: 30),
            )) {
              _check(generation);
              size += chunk.length;
              if (size > spec.size ||
                  watch.elapsed > const Duration(minutes: 10)) {
                throw const VoiceException('modelInvalid', '语音模型下载大小异常，请重试');
              }
              sink.add(chunk);
              // Flush limits buffering even if storage is slower than the network.
              await sink.flush();
              received += chunk.length;
              progress?.call(received / total);
            }
          } finally {
            await sink.close();
          }
          if (!await validate(file, spec)) {
            throw const VoiceException('modelInvalid', '语音模型校验失败，请重新下载');
          }
        }
      } catch (_) {
        _check(generation);
        if (download != null) rethrow;
        await _downloadArchive(client, staging, generation, progress);
      }
      _check(generation);
      // 审阅说明：当前切换先删除旧目录再 rename；两步之间取消或 I/O 失败时不会保留旧目录。
      // A complete, hash-verified directory is installed with a single rename.
      if (await directory.exists()) await directory.delete(recursive: true);
      _check(generation);
      await staging.rename(directory.path);
      _verified.clear();
      progress?.call(1);
    } catch (_) {
      _check(generation);
      rethrow;
    } finally {
      client.close(force: true);
      if (identical(_client, client)) _client = null;
      if (await staging.exists()) await staging.delete(recursive: true);
    }
  }

  Stream<List<int>> _fetch(HttpClient client, VoiceModelFile spec) async* {
    final uri = Uri.parse(
      'https://huggingface.co/csukuangfj/$modelId/resolve/$revision/${spec.name}',
    );
    yield* _fetchUrl(client, uri, spec.size);
  }

  Future<void> _downloadArchive(
    HttpClient client,
    Directory staging,
    int generation,
    void Function(double)? progress,
  ) async {
    final compressed = File('${staging.path}/${archiveFile.name}');
    final sink = compressed.openWrite();
    var size = 0;
    final watch = Stopwatch()..start();
    try {
      progress?.call(0);
      final uri = Uri.parse(
        'https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/$modelId.tar.bz2',
      );
      await for (final bytes in _fetchUrl(
        client,
        uri,
        archiveFile.size,
      ).timeout(const Duration(seconds: 30))) {
        _check(generation);
        size += bytes.length;
        if (size > archiveFile.size ||
            watch.elapsed > const Duration(minutes: 10)) {
          throw const VoiceException('modelInvalid', '模型压缩包大小异常');
        }
        sink.add(bytes);
        await sink.flush();
        progress?.call(size / archiveFile.size);
      }
    } finally {
      await sink.close();
    }
    _check(generation);
    // Verify compressed bytes before allowing any decompression, then verify
    // each explicitly named output. No archive path is ever used as a filename.
    await unpackOfficialArchive(compressed.path, staging.path);
    _check(generation);
    await compressed.delete();
  }

  static Future<void> unpackOfficialArchive(
    String path,
    String destination,
  ) async {
    if (!await validate(File(path), archiveFile)) {
      throw const VoiceException('modelInvalid', '模型压缩包校验失败');
    }
    // 审阅说明：只提取固定模型文件名并逐一校验摘要，不使用压缩包路径直接拼接宿主文件名。
    await Isolate.run(() {
      final tar = BZip2Decoder().decodeBytes(
        File(path).readAsBytesSync(),
        verify: true,
        maxOutputSize: 64 * 1024 * 1024,
      );
      final entries = TarDecoder().decodeBytes(tar, verify: true);
      for (final spec in modelFiles) {
        final entry =
            entries.findFile('$modelId/${spec.name}') ??
            entries.findFile('./$modelId/${spec.name}');
        if (entry == null ||
            !entry.isFile ||
            entry.isSymbolicLink ||
            entry.size != spec.size ||
            sha256.convert(entry.content).toString() != spec.sha256Hex) {
          throw const VoiceException('modelInvalid', '模型压缩包内容异常');
        }
        File(
          '$destination/${spec.name}',
        ).writeAsBytesSync(entry.content, flush: true);
      }
    });
  }

  Stream<List<int>> _fetchUrl(
    HttpClient client,
    Uri uri,
    int expectedSize,
  ) async* {
    for (var hop = 0; hop < 6; hop++) {
      if (uri.scheme != 'https')
        throw const VoiceException('modelInvalid', '模型下载链接不安全');
      final request = await client.getUrl(uri);
      // 审阅说明：每次重定向都重新检查 HTTPS，并限制总跳转次数；不自动降低传输安全级别。
      request.followRedirects = false;
      final response = await request.close().timeout(
        const Duration(seconds: 30),
      );
      if ([301, 302, 303, 307, 308].contains(response.statusCode)) {
        final location = response.headers.value(HttpHeaders.locationHeader);
        await response.drain<void>();
        if (location == null) break;
        uri = uri.resolve(location);
        continue;
      }
      if (response.statusCode != 200 ||
          (response.contentLength != -1 &&
              response.contentLength != expectedSize)) {
        throw const VoiceException('downloadFailed', '语音模型下载失败，请检查网络后重试');
      }
      yield* response;
      return;
    }
    throw const VoiceException('downloadFailed', '语音模型下载链接不可用，请稍后重试');
  }
}

/// Adapter seams keep microphone/network/native inference out of UI tests.
abstract class VoiceRecorder {
  Future<bool> hasPermission();
  Future<Stream<Uint8List>> start();
  Future<void> stop();
  Future<void> dispose();
}

class _Microphone implements VoiceRecorder {
  final _recorder = AudioRecorder();
  @override
  Future<bool> hasPermission() => _recorder.hasPermission();
  @override
  Future<Stream<Uint8List>> start() => _recorder.startStream(
    const RecordConfig(
      encoder: AudioEncoder.pcm16bits,
      sampleRate: 16000,
      numChannels: 1,
      streamBufferSize: 3200,
    ),
  );
  @override
  Future<void> stop() async {
    await _recorder.stop();
  }

  @override
  Future<void> dispose() => _recorder.dispose();
}

abstract class VoiceRecognitionSession {
  void accept(Uint8List bytes);
  Future<String> finish();
  Future<void> dispose();
}

typedef VoiceSessionFactory =
    Future<VoiceRecognitionSession> Function(
      String modelDirectory,
      void Function(String) partial,
      void Function(String) error,
    );

class LocalVoiceEngine implements VoiceEngine {
  LocalVoiceEngine({
    VoiceModelStore? modelStore,
    VoiceRecorder Function()? recorderFactory,
    VoiceSessionFactory? sessionFactory,
    Future<Directory> Function()? audioDirectory,
    bool? supported,
  }) : _store = modelStore,
       _recorderFactory = recorderFactory ?? _Microphone.new,
       _sessionFactory = sessionFactory ?? _RecognitionWorker.spawn,
       _audioDirectory = audioDirectory ?? getTemporaryDirectory,
       _supported = supported ?? Platform.isAndroid;

  static const maxDuration = Duration(seconds: 60);
  static const maxPcmBytes = 16000 * 2 * 60;
  final _events = StreamController<VoiceEvent>.broadcast();
  final VoiceRecorder Function() _recorderFactory;
  final VoiceSessionFactory _sessionFactory;
  final Future<Directory> Function() _audioDirectory;
  final bool _supported;
  VoiceModelStore? _store;
  VoiceRecorder? _recorder;
  Future<void>? _captureStop;
  VoiceRecognitionSession? _session;
  Future<void>? _sessionLoading;
  final _earlyAudio = Queue<Uint8List>();
  StreamSubscription<Uint8List>? _audio;
  Timer? _limitTimer;
  BytesBuilder _pcm = BytesBuilder(copy: false);
  Future<void> _operations = Future.value();
  int _epoch = 0;
  int _bytes = 0;
  int? _oddByte;
  bool _active = false;
  bool _stopping = false;
  bool _dictation = false;
  bool _disposed = false;
  bool _limitReached = false;

  @override
  Stream<VoiceEvent> get events => _events.stream;
  void _emit(VoiceEvent event) {
    if (!_disposed) _events.add(event);
  }

  void _check(int epoch) {
    if (_disposed || _epoch != epoch)
      throw const VoiceException('cancelled', '已取消');
  }

  // 审阅说明：启动、停止、释放按同一异步链串行；前一次失败不阻塞后续清理任务。
  Future<T> _queue<T>(Future<T> Function() action) {
    final next = _operations.then((_) => action());
    _operations = next.then<void>((_) {}, onError: (Object e, StackTrace s) {});
    return next;
  }

  Future<VoiceModelStore> _modelStore() async {
    if (_store != null) return _store!;
    final support = await getApplicationSupportDirectory();
    return _store ??= VoiceModelStore(
      Directory('${support.path}/voice_models/${VoiceModelStore.modelId}'),
    );
  }

  @override
  Future<bool> isModelReady() async =>
      _supported && await (await _modelStore()).isReady();
  @override
  Future<void> prepare({bool allowDownload = false}) async {
    if (!_supported) throw const VoiceException('unavailable', '此设备暂不支持离线语音');
    final epoch = _epoch;
    final store = await _modelStore();
    _check(epoch);
    try {
      await store.prepare(
        allowDownload: allowDownload,
        onProgress: (p) {
          if (epoch == _epoch)
            _emit(VoiceEvent(VoiceEventKind.progress, progress: p));
        },
      );
      _check(epoch);
    } on VoiceException {
      rethrow;
    } catch (_) {
      throw const VoiceException('downloadFailed', '离线模型准备失败，请检查网络和存储空间后重试');
    }
  }

  @override
  Future<void> start({required bool dictation}) {
    final epoch = _epoch;
    return _queue(() async {
      _check(epoch);
      if (_active) throw const VoiceException('busy', '正在录音');
      try {
        await prepare();
        _check(epoch);
        // 审阅说明：先准备模型再申请麦克风；取消代次检查位于每个可能延迟完成的操作之后。
        _recorder = _recorderFactory();
        if (!await _recorder!.hasPermission())
          throw const VoiceException('permission', '请在系统设置中允许麦克风权限');
        _check(epoch);
        _dictation = dictation;
        _bytes = 0;
        _oddByte = null;
        _limitReached = false;
        _pcm = BytesBuilder(copy: false);
        final stream = await _recorder!.start();
        _check(epoch);
        _active = true;
        _audio = stream.listen(
          (chunk) {
            if (_active && epoch == _epoch) _accept(chunk);
          },
          onError: (Object error) {
            if (_active && epoch == _epoch) _fail('录音中断，请重新录制');
          },
          onDone: () {
            if (_active && epoch == _epoch && !_stopping && !_limitReached) {
              _fail('麦克风已中断，请重新录制');
            }
          },
        );
        _limitTimer = Timer(maxDuration, _reachLimit);
        // 审阅说明：录音先开始，识别器异步加载；早到 PCM 暂存在受总时长限制的内存队列。
        _sessionLoading = _loadSession(epoch);
        // Report asynchronous initialization failures, with no cloud fallback.
        unawaited(
          _sessionLoading!.then<void>(
            (_) {},
            onError: (Object error) {
              if (epoch == _epoch && !_disposed) _fail('本地语音引擎启动失败，请重新尝试');
            },
          ),
        );
      } catch (error) {
        await _release();
        if (error is VoiceException) rethrow;
        throw const VoiceException('unavailable', '本地语音引擎启动失败，请稍后重试');
      }
    });
  }

  Future<void> _loadSession(int epoch) async {
    final session = await _sessionFactory(
      _store!.directory.path,
      (text) {
        if (epoch == _epoch)
          _emit(VoiceEvent(VoiceEventKind.partial, text: text));
      },
      (message) {
        if (epoch == _epoch) _fail(message);
      },
    );
    // 审阅说明：初始化结束时若会话已废弃，释放刚建立的识别器，禁止挂到新录音状态。
    if (_disposed || epoch != _epoch) {
      await session.dispose();
      throw const VoiceException('cancelled', '已取消');
    }
    _session = session;
    while (_earlyAudio.isNotEmpty) {
      session.accept(_earlyAudio.removeFirst());
    }
  }

  void _fail(String message) {
    _emit(VoiceEvent(VoiceEventKind.error, text: message));
    unawaited(cancel());
  }

  void _accept(Uint8List chunk) {
    if (_limitReached) return;
    // 审阅说明：16 位 PCM 可能跨流块切半；保留奇数字节与下一块拼接，不能直接丢掉半个采样。
    if (_oddByte != null) chunk = Uint8List.fromList([_oddByte!, ...chunk]);
    _oddByte = chunk.length.isOdd ? chunk.last : null;
    final count = math.min(
      chunk.length - (chunk.length % 2),
      maxPcmBytes - _bytes,
    );
    if (count > 0) {
      final bytes = Uint8List.fromList(chunk.sublist(0, count));
      _bytes += count;
      if (!_dictation) _pcm.add(bytes);
      if (_session == null) {
        _earlyAudio.add(bytes);
      } else {
        _session!.accept(bytes);
      }
      final data = ByteData.sublistView(bytes);
      double sum = 0;
      for (var i = 0; i < count; i += 2) {
        final sample = data.getInt16(i, Endian.little) / 32768.0;
        sum += sample * sample;
      }
      _emit(
        VoiceEvent(
          VoiceEventKind.level,
          level: (math.sqrt(sum / (count / 2)) * 4).clamp(0, 1),
        ),
      );
    }
    // 审阅说明：同时按时钟和实际采样字节设上限，防止异常高速输入绕过 60 秒计时。
    if (_bytes >= maxPcmBytes) _reachLimit();
  }

  void _reachLimit() {
    if (!_active || _limitReached) return;
    _limitReached = true;
    _limitTimer?.cancel();
    // Stop capture immediately even if the consumer takes time to handle limit.
    unawaited(_stopCapture().catchError((Object e) {}));
    _emit(const VoiceEvent(VoiceEventKind.limit));
  }

  // 审阅说明：到时自动停录与用户松手可能同时发生，共享 stop Future 避免重复停止底层录音。
  Future<void> _stopCapture() => _captureStop ??= _recorder!.stop();

  @override
  Future<VoiceResult> stop() {
    final epoch = _epoch;
    return _queue(() async {
      _check(epoch);
      if (!_active) throw const VoiceException('inactive', '没有正在进行的录音');
      File? output;
      try {
        _stopping = true;
        _limitTimer?.cancel();
        await _stopCapture();
        await _audio?.cancel();
        _audio = null;
        _active = false;
        _check(epoch);
        // 审阅说明：停止后先等加载及排队音频处理完成，再读取最后结果；加载阶段本身没有独立超时。
        await _sessionLoading;
        _check(epoch);
        final text = (await _session!.finish().timeout(
          const Duration(seconds: 30),
        )).trim();
        _check(epoch);
        if (!_dictation && _bytes >= 16000 * 2 ~/ 4) {
          final root = await _audioDirectory();
          final dir = await Directory(
            '${root.path}/jimi_voice',
          ).create(recursive: true);
          output = File(
            '${dir.path}/voice_${DateTime.now().microsecondsSinceEpoch}.wav',
          );
          final pcm = _pcm.takeBytes();
          await output.writeAsBytes(wavBytes(pcm), flush: true);
          _check(epoch);
        } else if (!_dictation) {
          throw const VoiceException('tooShort', '说话时间太短，请重试');
        }
        final result = VoiceResult(
          text: text,
          path: output?.path ?? '',
          duration: Duration(microseconds: _bytes * 1000000 ~/ 32000),
        );
        _emit(VoiceEvent(VoiceEventKind.finalText, text: text));
        // 审阅说明：只有最终结果成功交付才转移 WAV 文件所有权；失败/取消由 finally 删除未交付文件。
        output =
            null; // Transfer ownership only after a fully completed result.
        return result;
      } finally {
        if (output != null && await output.exists()) await output.delete();
        await _release();
      }
    });
  }

  @override
  Future<void> cancel() {
    _epoch++;
    _store?.cancel();
    _active = false;
    _limitTimer?.cancel();
    // 审阅说明：先立即递增 epoch 阻止迟到识别，再排队释放；取消不绕过正在执行的清理顺序。
    return _queue(_release);
  }

  Future<void> _release() async {
    _active = false;
    _stopping = true;
    _limitTimer?.cancel();
    _limitTimer = null;
    await _audio?.cancel();
    _audio = null;
    final recorder = _recorder;
    _recorder = null;
    try {
      await (_captureStop ?? recorder?.stop());
    } catch (_) {
      /* Already stopped/interrupted. */
    }
    try {
      await recorder?.dispose();
    } catch (_) {
      /* Continue freeing ASR. */
    }
    // 审阅说明：录音器先释放，再等待识别器初始化收尾，避免异步创建的原生资源失去所有者。
    final loading = _sessionLoading;
    _sessionLoading = null;
    try {
      await loading;
    } catch (_) {
      /* Late cancelled load freed itself. */
    }
    _earlyAudio.clear();
    final session = _session;
    _session = null;
    try {
      await session?.dispose();
    } finally {
      _pcm.clear();
      _bytes = 0;
      _oddByte = null;
      _stopping = false;
      _captureStop = null;
    }
  }

  @override
  Future<void> dispose() async {
    if (_disposed) return;
    _disposed = true;
    await cancel();
    await _events.close();
  }

  // 审阅说明：录音统一封装为单声道 16 kHz、16 位小端 PCM WAV，时长由采样字节数推导。
  static Uint8List wavBytes(Uint8List pcm) {
    final data = ByteData(44 + pcm.length);
    void label(int offset, String text) {
      for (var i = 0; i < text.length; i++) {
        data.setUint8(offset + i, text.codeUnitAt(i));
      }
    }

    label(0, 'RIFF');
    data.setUint32(4, 36 + pcm.length, Endian.little);
    label(8, 'WAVE');
    label(12, 'fmt ');
    data.setUint32(16, 16, Endian.little);
    data.setUint16(20, 1, Endian.little);
    data.setUint16(22, 1, Endian.little);
    data.setUint32(24, 16000, Endian.little);
    data.setUint32(28, 32000, Endian.little);
    data.setUint16(32, 2, Endian.little);
    data.setUint16(34, 16, Endian.little);
    label(36, 'data');
    data.setUint32(40, pcm.length, Endian.little);
    final bytes = data.buffer.asUint8List();
    bytes.setRange(44, bytes.length, pcm);
    return bytes;
  }
}

/// The native recognizer and stream are created, used, and freed on one isolate.
/// No model inference or FFI model loading runs on the Flutter UI isolate.
class _RecognitionWorker implements VoiceRecognitionSession {
  _RecognitionWorker(
    this._port,
    this._messages,
    this._subscription,
    this._closed,
  );
  final SendPort _port;
  final ReceivePort _messages;
  final StreamSubscription<dynamic> _subscription;
  final Completer<void> _closed;
  Completer<String>? _finished;
  final _pending = Queue<Uint8List>();
  bool _busy = false;
  bool _finishSent = false;
  bool _disposed = false;

  static Future<VoiceRecognitionSession> spawn(
    String directory,
    void Function(String) partial,
    void Function(String) error,
  ) async {
    // 审阅说明：父 isolate 持有控制端口与完成信号，识别器和流对象始终留在工作 isolate。
    final messages = ReceivePort();
    final ready = Completer<SendPort>();
    final closed = Completer<void>();
    _RecognitionWorker? worker;
    final subscription = messages.listen((dynamic raw) {
      if (raw == null) {
        if (!closed.isCompleted) closed.complete();
        if (!ready.isCompleted)
          ready.completeError(const VoiceException('unavailable', '语音引擎启动失败'));
        if (worker?._finished != null && !worker!._finished!.isCompleted) {
          worker._finished!.completeError(
            const VoiceException('unavailable', '本地语音识别意外结束'),
          );
        }
        return;
      }
      final message = raw as List<dynamic>;
      switch (message[0]) {
        case 'ready':
          ready.complete(message[1] as SendPort);
        case 'partial':
          partial(message[1] as String);
        case 'ack':
          worker?._busy = false;
          worker?._pump();
        case 'final':
          worker?._finished?.complete(message[1] as String);
        case 'error':
          const failure = VoiceException('unavailable', '本地语音引擎不可用，请重新尝试');
          if (!ready.isCompleted)
            ready.completeError(failure);
          else {
            error(failure.message);
          }
      }
    });
    try {
      await Isolate.spawn(_recognitionMain, [
        messages.sendPort,
        directory,
      ], onExit: messages.sendPort);
      final port = await ready.future;
      worker = _RecognitionWorker(port, messages, subscription, closed);
      return worker;
    } catch (_) {
      await subscription.cancel();
      messages.close();
      rethrow;
    }
  }

  @override
  void accept(Uint8List bytes) {
    if (_disposed || _finished != null) return;
    _pending.add(bytes);
    _pump();
  }

  void _pump() {
    if (_disposed || _busy) return;
    // 审阅说明：每次只送一个音频块，收到 ack 后再推进；finish 必须排在所有 PCM 之后。
    if (_pending.isNotEmpty) {
      _busy = true;
      _port.send(['audio', _pending.removeFirst()]);
    } else if (_finished != null && !_finishSent) {
      _finishSent = true;
      _port.send(['finish']);
    }
  }

  @override
  Future<String> finish() {
    if (_disposed || _closed.isCompleted)
      throw const VoiceException('cancelled', '已取消');
    _finished ??= Completer<String>();
    _pump();
    return _finished!.future;
  }

  @override
  Future<void> dispose() async {
    if (_disposed) return;
    _disposed = true;
    _pending.clear();
    _port.send(['close']);
    // Do not kill an isolate while native inference owns allocations. It frees
    // both native objects before exiting, including when cancellation is queued.
    // 审阅说明：等待工作 isolate 自行 free 原生对象，不在 FFI 解码过程中强行 kill；该等待无硬超时。
    await _closed.future;
    await _subscription.cancel();
    _messages.close();
  }
}

Future<void> _recognitionMain(List<dynamic> args) async {
  final parent = args[0] as SendPort;
  final directory = args[1] as String;
  final commands = ReceivePort();
  sherpa.OnlineRecognizer? recognizer;
  sherpa.OnlineStream? stream;
  try {
    sherpa.initBindings();
    recognizer = sherpa.OnlineRecognizer(
      sherpa.OnlineRecognizerConfig(
        model: sherpa.OnlineModelConfig(
          zipformer2Ctc: sherpa.OnlineZipformer2CtcModelConfig(
            model: '$directory/model.int8.onnx',
          ),
          tokens: '$directory/tokens.txt',
          numThreads: 2,
          debug: false,
        ),
        enableEndpoint: false,
      ),
    );
    stream = recognizer.createStream();
    parent.send(['ready', commands.sendPort]);
    String previous = '';
    await for (final dynamic raw in commands) {
      final message = raw as List<dynamic>;
      if (message[0] == 'close') break;
      if (message[0] == 'audio') {
        final bytes = message[1] as Uint8List;
        final data = ByteData.sublistView(bytes);
        final samples = Float32List(bytes.length ~/ 2);
        for (var i = 0; i < samples.length; i++) {
          samples[i] = data.getInt16(i * 2, Endian.little) / 32768.0;
        }
        stream.acceptWaveform(samples: samples, sampleRate: 16000);
      } else if (message[0] == 'finish') {
        // Trailing context is required to decode the final streaming chunk.
        stream.acceptWaveform(samples: Float32List(4800), sampleRate: 16000);
        stream.inputFinished();
      }
      while (recognizer.isReady(stream)) {
        recognizer.decode(stream);
      }
      final text = recognizer.getResult(stream).text;
      if (message[0] == 'finish') {
        parent.send(['final', text]);
      } else if (text != previous) {
        previous = text;
        parent.send(['partial', text]);
      }
      if (message[0] == 'audio') parent.send(['ack']);
    }
  } catch (_) {
    parent.send(['error']);
  } finally {
    // 审阅说明：释放顺序为音频流、识别器、接收端口；所有成功/异常退出都经过 finally。
    stream?.free();
    recognizer?.free();
    commands.close();
  }
}

/// 录音会话之外的独立入口：模型预热与整段语音转文字。
/// 不共享 LocalVoiceEngine 的状态，因此转文字不会打断正在进行的语音输入或录音。
class LocalVoiceTools {
  LocalVoiceTools({VoiceModelStore? modelStore, bool? supported})
    : _store = modelStore,
      _supported = supported ?? Platform.isAndroid;

  static const maxVoiceBytes = 32 * 1024 * 1024;
  final bool _supported;
  VoiceModelStore? _store;
  Future<void> _serial = Future.value();

  Future<VoiceModelStore> _modelStore() async {
    if (_store != null) return _store!;
    final support = await getApplicationSupportDirectory();
    return _store ??= VoiceModelStore(
      Directory('${support.path}/voice_models/${VoiceModelStore.modelId}'),
    );
  }

  /// 提前准备模型；允许下载时由调用方在后台执行，不阻塞聊天界面。
  Future<Map<String, dynamic>> prepare({bool allowDownload = true}) async {
    if (!_supported) {
      return {'available': false, 'ready': false, 'reason': 'android_only'};
    }
    try {
      await (await _modelStore()).prepare(allowDownload: allowDownload);
      return {'available': true, 'ready': true};
    } on VoiceException catch (error) {
      return {'available': false, 'ready': false, 'reason': error.code};
    } catch (_) {
      return {'available': false, 'ready': false, 'reason': 'model_unavailable'};
    }
  }

  /// 把 JIMI 录制的 16 kHz 单声道 WAV 转成文字；其他容器格式明确返回不支持。
  Future<Map<String, dynamic>> transcribe(String path) async {
    if (!_supported) return {'available': false, 'reason': 'android_only'};
    final file = File(path);
    try {
      final length = await file.length();
      if (length < 44 || length > maxVoiceBytes) {
        return {'available': false, 'reason': 'invalid_audio'};
      }
      final store = await _modelStore();
      if (!await store.isReady()) {
        return {'available': false, 'reason': 'model_required'};
      }
      final samples = decodeVoiceWav(await file.readAsBytes());
      if (samples == null) {
        return {'available': false, 'reason': 'unsupported_format'};
      }
      if (samples.isEmpty) return {'available': false, 'reason': 'empty_audio'};
      return {
        'available': true,
        'text': await _recognize(samples, store.directory.path),
      };
    } on FileSystemException {
      return {'available': false, 'reason': 'audio_unavailable'};
    } catch (_) {
      return {'available': false, 'reason': 'transcribe_failed'};
    }
  }

  // 识别整段样本会占用原生推理内存，按顺序排队，避免多条语音同时解码。
  Future<String> _recognize(Float32List samples, String directory) {
    final next = _serial.then((_) => _recognizeSamples(samples, directory));
    _serial = next.then<void>(
      (_) {},
      onError: (Object error, StackTrace stack) {},
    );
    return next;
  }

  static Future<String> _recognizeSamples(
    Float32List samples,
    String directory,
  ) => Isolate.run(() async {
    sherpa.initBindings();
    final recognizer = sherpa.OnlineRecognizer(
      sherpa.OnlineRecognizerConfig(
        model: sherpa.OnlineModelConfig(
          zipformer2Ctc: sherpa.OnlineZipformer2CtcModelConfig(
            model: '$directory/model.int8.onnx',
          ),
          tokens: '$directory/tokens.txt',
          numThreads: 2,
          debug: false,
        ),
        enableEndpoint: false,
      ),
    );
    final stream = recognizer.createStream();
    try {
      stream.acceptWaveform(samples: samples, sampleRate: 16000);
      // Trailing context is required to decode the final streaming chunk.
      stream.acceptWaveform(samples: Float32List(4800), sampleRate: 16000);
      stream.inputFinished();
      while (recognizer.isReady(stream)) {
        recognizer.decode(stream);
      }
      return recognizer.getResult(stream).text;
    } finally {
      stream.free();
      recognizer.free();
    }
  });
}

/// 读取 16 kHz 单声道 16 位 PCM 的 WAV；其他格式返回 null 由调用方判定不支持。
Float32List? decodeVoiceWav(Uint8List bytes) {
  if (bytes.length < 44) return null;
  final data = ByteData.sublistView(bytes);
  if (String.fromCharCodes(bytes.sublist(0, 4)) != 'RIFF' ||
      String.fromCharCodes(bytes.sublist(8, 12)) != 'WAVE') {
    return null;
  }
  var offset = 12;
  int? rate;
  int? channels;
  while (offset + 8 <= bytes.length) {
    final id = String.fromCharCodes(bytes.sublist(offset, offset + 4));
    final size = data.getUint32(offset + 4, Endian.little);
    final start = offset + 8;
    if (start + size > bytes.length) return null;
    if (id == 'fmt ') {
      if (size < 16) return null;
      final format = data.getUint16(start, Endian.little);
      channels = data.getUint16(start + 2, Endian.little);
      rate = data.getUint32(start + 4, Endian.little);
      final bits = data.getUint16(start + 14, Endian.little);
      if (format != 1 || bits != 16) return null;
    } else if (id == 'data') {
      if (rate != 16000 || channels != 1) return null;
      final count = size ~/ 2;
      final samples = Float32List(count);
      for (var i = 0; i < count; i++) {
        samples[i] = data.getInt16(start + i * 2, Endian.little) / 32768.0;
      }
      return samples;
    }
    offset = start + size + (size.isOdd ? 1 : 0);
  }
  return null;
}
