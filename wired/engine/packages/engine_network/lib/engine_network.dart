/// Transport only. The host chooses trusted origins and supplies the identity
/// snapshot for each request. Registering an empty allowlist is offline.
library;

import 'dart:async';
import 'dart:collection';
import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import 'package:engine_core/engine_core.dart';

part 'src/transport.dart';
part 'src/bodies.dart';

enum NetworkFailure {
  notAllowed,
  invalidRequest,
  busy,
  cancelled,
  stopped,
  timeout,
  unavailable,
  tls,
  status,
  tooLarge,
  invalidData,
  consumer,
}

/// Do not place request URLs, headers, response bodies or transport exception
/// messages in logs. Only expose the category and optional HTTP status.
final class NetworkException implements Exception {
  const NetworkException(this.failure, {this.httpStatus});
  final NetworkFailure failure;
  final int? httpStatus;
  @override
  String toString() => 'NetworkException(${failure.name}, status: $httpStatus)';
}

/// Cancel a single transfer or pass the same token to all requests owned by
/// one page or account. A cancelled token cannot be reused.
final class NetworkCancel {
  final _listeners = <void Function()>{};
  bool _cancelled = false;
  bool get isCancelled => _cancelled;

  void cancel() {
    if (_cancelled) return;
    _cancelled = true;
    for (final notify in _listeners.toList()) {
      notify();
    }
    _listeners.clear();
  }
}

final class NetworkEvent {
  const NetworkEvent({required this.data, this.type = 'message', this.id = ''});
  final String data;
  final String type;
  final String id;
}

final class NetworkModule extends EngineModule {
  NetworkModule({
    Iterable<Uri> allowedOrigins = const [],
    bool allowLoopbackHttp = false,
    this.maxConcurrent = 4,
    this.maxQueued = 32,
    this.maxQueuedBytes = 8 * 1024 * 1024,
    this.timeout = const Duration(seconds: 18),
    this.maxResponseBytes = 4 * 1024 * 1024,
    this.maxUploadBytes = 16 * 1024 * 1024,
  }) : allowedOrigins = Set.unmodifiable(
            allowedOrigins.map((uri) => _origin(uri, allowLoopbackHttp))) {
    if (maxConcurrent < 1 ||
        maxQueued < 0 ||
        maxQueuedBytes < 0 ||
        timeout <= Duration.zero ||
        maxResponseBytes < 1 ||
        maxUploadBytes < 1) {
      throw ArgumentError('Invalid network limits.');
    }
  }

  static Uri _origin(Uri uri, bool localHttp) {
    final secure = uri.scheme == 'https';
    final loopback = localHttp &&
        uri.scheme == 'http' &&
        (uri.host == '127.0.0.1' || uri.host == '::1');
    if ((!secure && !loopback) ||
        !_validTarget(uri) ||
        uri.hasQuery ||
        (uri.path.isNotEmpty && uri.path != '/')) {
      throw ArgumentError(
          'Expected an HTTPS origin or explicit local test origin.');
    }
    return Uri.parse(uri.origin);
  }

  final Set<Uri> allowedOrigins;
  final int maxConcurrent,
      maxQueued,
      maxQueuedBytes,
      maxResponseBytes,
      maxUploadBytes;
  final Duration timeout;
  NetworkClient? _service;

  @override
  String get id => 'engine_network';
  @override
  Version get version => Version(0, 1, 0);
  @override
  VersionConstraint get supportedCore => VersionConstraint.parse('^0.1.0');
  @override
  void start(EngineContext context) {
    _service = NetworkClient._(this);
    context.provide<NetworkClient>(_service!);
  }

  @override
  void stop() {
    _service?._stop();
    _service = null;
  }
}

bool _validTarget(Uri uri) =>
    uri.hasAuthority &&
    uri.host.isNotEmpty &&
    uri.userInfo.isEmpty &&
    !uri.hasFragment &&
    (uri.scheme == 'http' || uri.scheme == 'https') &&
    uri.port > 0 &&
    uri.port <= 65535;

final class NetworkClient {
  NetworkClient._(this._config);
  final NetworkModule _config;
  final _queue = Queue<_Job<dynamic>>();
  final _running = <_Job<dynamic>>{};
  final _idle = <HttpClient>[];
  bool _stopped = false;
  int _queuedBytes = 0;

  int get activeCount => _running.length;
  int get queuedCount => _queue.length;
  int get queuedBytes => _queuedBytes;
  Set<Uri> get allowedOrigins => _config.allowedOrigins;
  int get maxConcurrent => _config.maxConcurrent;
  int get maxQueued => _config.maxQueued;
  int get maxQueuedBytes => _config.maxQueuedBytes;

  /// Called by the host after the active network actually changes. Retire
  /// the old pool. Only a buffered GET with its retry still available may
  /// move immediately. Streaming readers and writes are never replayed.
  void networkChanged() {
    if (_stopped) return;
    _clearIdle();
    for (final job in _running.toList()) {
      job._attempt?.retire();
    }
  }

  /// At most one retry, and only for buffered GETs. A distinct fallback
  /// origin is permitted only without custom headers.
  Future<Object?> getJson(
    Uri uri, {
    Map<String, String> headers = const {},
    Uri? fallback,
    NetworkCancel? cancel,
    Duration? timeout,
  }) =>
      _send(uri, headers, cancel, timeout, _readJson,
          retry: true, fallback: fallback);

  Future<Uint8List> getBytes(
    Uri uri, {
    Map<String, String> headers = const {},
    Uri? fallback,
    NetworkCancel? cancel,
    Duration? timeout,
  }) =>
      _send(uri, headers, cancel, timeout, _collect,
          retry: true, fallback: fallback);

  Future<Object?> postJson(
    Uri uri,
    Object? body, {
    Map<String, String> headers = const {},
    NetworkCancel? cancel,
    Duration? timeout,
  }) =>
      _send(uri, headers, cancel, timeout, _readJson,
          payload: () => _Payload.json(body));

  /// Each consumer may finish asynchronously. No automatic retry after the
  /// consumer has observed bytes. File ownership remains with the caller.
  Future<void> getStream(
          Uri uri, FutureOr<void> Function(Uint8List chunk) onChunk,
          {Map<String, String> headers = const {},
          NetworkCancel? cancel,
          Duration? timeout}) =>
      _send(uri, headers, cancel, timeout, (bytes, check) async {
        await for (final chunk in bytes) {
          check();
          await _deliver(onChunk, Uint8List.fromList(chunk));
        }
      });

  /// A POST with a JSON body and a UTF-8 text/event-stream response.
  Future<void> postEvents(Uri uri, Object? body,
          FutureOr<void> Function(NetworkEvent event) onEvent,
          {Map<String, String> headers = const {},
          NetworkCancel? cancel,
          Duration? timeout}) =>
      _send(uri, headers, cancel, timeout,
          (bytes, check) => _events(bytes, check, onEvent),
          payload: () => _Payload.json(body), events: true);

  /// Opens the attachment only after admission. The advertised length is
  /// checked while streaming, without building a multipart copy in memory.
  Future<Object?> upload(
    Uri uri, {
    required String filename,
    required int length,
    required Stream<List<int>> Function() openRead,
    String fieldName = 'file',
    String mime = 'application/octet-stream',
    Map<String, String> fields = const {},
    Map<String, String> headers = const {},
    NetworkCancel? cancel,
    Duration? timeout,
  }) =>
      _send(uri, headers, cancel, timeout, _readJson,
          payload: () => _Payload.multipart(filename, length, openRead,
              fieldName, mime, fields, _config.maxUploadBytes));

  /// Policy-only lookup for a cache or prefetcher. No I/O or queue admission.
  /// A stopped service never authorizes a read for a previous host.
  bool permits(Uri uri) =>
      !_stopped &&
      _validTarget(uri) &&
      allowedOrigins.contains(Uri.parse(uri.origin));

  void _allow(Uri target) {
    if (!permits(target)) {
      throw const NetworkException(NetworkFailure.notAllowed);
    }
  }

  Future<T> _send<T>(Uri uri, Map<String, String> headers,
      NetworkCancel? cancel, Duration? timeout, _Reader<T> read,
      {bool retry = false,
      Uri? fallback,
      _Payload Function()? payload,
      bool events = false}) async {
    if (_stopped) throw const NetworkException(NetworkFailure.stopped);
    if (cancel?.isCancelled == true)
      throw const NetworkException(NetworkFailure.cancelled);
    _allow(uri);
    if (fallback != null) {
      _allow(fallback);
      if (uri.origin != fallback.origin && headers.isNotEmpty) {
        throw const NetworkException(NetworkFailure.notAllowed);
      }
    }
    final budget = timeout ?? _config.timeout;
    if (budget <= Duration.zero)
      throw const NetworkException(NetworkFailure.invalidRequest);
    if (activeCount >= maxConcurrent && queuedCount >= maxQueued) {
      throw const NetworkException(NetworkFailure.busy);
    }
    final clock = Stopwatch()..start();
    final snapshot = _headers(headers);
    final body = payload?.call();
    if (body != null && body.length > _config.maxUploadBytes) {
      throw const NetworkException(NetworkFailure.tooLarge);
    }
    // JSON conversion can call a host's toJson. Re-check ownership and
    // capacity before queuing the returned snapshot. A streamed attachment
    // does not count here, only its retained multipart prefix and suffix.
    if (_stopped) throw const NetworkException(NetworkFailure.stopped);
    if (cancel?.isCancelled == true)
      throw const NetworkException(NetworkFailure.cancelled);
    final bytes = uri.toString().length +
        (fallback?.toString().length ?? 0) +
        snapshot.entries.fold<int>(
            0, (n, pair) => n + pair.key.length + pair.value.length) +
        (body?.prefix.length ?? 0) +
        (body?.suffix.length ?? 0);
    if (activeCount >= maxConcurrent &&
        (queuedCount >= maxQueued || _queuedBytes + bytes > maxQueuedBytes)) {
      throw const NetworkException(NetworkFailure.busy);
    }
    final remaining = budget - clock.elapsed;
    if (remaining <= Duration.zero) {
      throw const NetworkException(NetworkFailure.timeout);
    }
    final job = _Job<T>(
        this,
        cancel,
        remaining,
        bytes,
        (task) => task.transfer(uri, snapshot, body, read,
            retry: retry, fallback: fallback, events: events));
    _queuedBytes += bytes;
    _queue.addLast(job);
    _dispatch();
    return job.result.future;
  }

  void _dispatch() {
    while (!_stopped && _running.length < maxConcurrent && _queue.isNotEmpty) {
      final job = _queue.removeFirst();
      _queuedBytes -= job.snapshotBytes;
      _running.add(job);
      unawaited(job.run());
    }
  }

  void _stop() {
    _stopped = true;
    for (final job in [..._queue, ..._running]) {
      job.fail(const NetworkException(NetworkFailure.stopped));
    }
    _clearIdle();
  }

  void _clearIdle() {
    for (final client in _idle) {
      client.close(force: true);
    }
    _idle.clear();
  }
}
