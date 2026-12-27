part of '../engine_network.dart';

typedef _Reader<T> = Future<T> Function(Stream<List<int>>, void Function());

/// Queued and active work share the same deadline. A cancellation removes the
/// slot immediately, even during DNS resolution or an asynchronous consumer.
final class _Job<T> {
  _Job(this.service, this.cancel, this.budget, this.snapshotBytes,
      this.execute) {
    cancel?._listeners.add(_cancel);
    _deadline = Timer(
        budget, () => fail(const NetworkException(NetworkFailure.timeout)));
  }

  final NetworkClient service;
  final NetworkCancel? cancel;
  final Duration budget;
  final int snapshotBytes;
  final Future<T> Function(_Job<T>) execute;
  final result = Completer<T>();
  final _elapsed = Stopwatch()..start();
  late final Timer _deadline;
  _Attempt? _attempt;

  void _cancel() => fail(const NetworkException(NetworkFailure.cancelled));

  void fail(NetworkException exception) {
    if (result.isCompleted) return;
    result.completeError(exception);
    _finish();
  }

  void _finish() {
    _deadline.cancel();
    cancel?._listeners.remove(_cancel);
    _attempt?.abort();
    if (!service._running.remove(this) && service._queue.remove(this)) {
      service._queuedBytes -= snapshotBytes;
    }
    service._dispatch();
  }

  Future<void> run() async {
    try {
      if (cancel?.isCancelled == true) return _cancel();
      final value = await execute(this);
      if (result.isCompleted) return;
      result.complete(value);
      _finish();
    } on NetworkException catch (error) {
      fail(error);
    } catch (_) {
      fail(const NetworkException(NetworkFailure.unavailable));
    }
  }

  Future<T> transfer(
      Uri uri, Map<String, String> headers, _Payload? body, _Reader<T> read,
      {required bool retry,
      required Uri? fallback,
      required bool events}) async {
    for (var i = 0;; i++) {
      if (result.isCompleted)
        throw const NetworkException(NetworkFailure.cancelled);
      final remaining = budget - _elapsed.elapsed;
      if (remaining <= Duration.zero)
        throw const NetworkException(NetworkFailure.timeout);
      final first = retry && i == 0;
      final target = i == 0 ? uri : fallback ?? uri;
      final split = first && fallback != null;
      final allowance = split
          ? Duration(microseconds: remaining.inMicroseconds * 2 ~/ 3)
          : remaining;
      final attempt = _attempt = _Attempt(
          service,
          headers.isEmpty && body == null,
          first,
          _elapsed,
          budget - remaining + allowance);
      try {
        final work = attempt.open(target, headers, body, read, events);
        // Reserve part of the total deadline for an explicitly selected
        // alternate route. A timed-out connection can never serve a retry.
        final value = split ? await work.timeout(allowance) : await work;
        attempt._check();
        attempt.release();
        return value;
      } catch (error) {
        final issue = switch (error) {
          NetworkException e => e,
          TlsException() => const NetworkException(NetworkFailure.tls),
          SocketException() ||
          HttpException() =>
            const NetworkException(NetworkFailure.unavailable),
          TimeoutException() => const NetworkException(NetworkFailure.timeout),
          _ => const NetworkException(NetworkFailure.invalidData),
        };
        final transient = issue.failure == NetworkFailure.unavailable ||
            issue.failure == NetworkFailure.timeout ||
            const {502, 503, 504}.contains(issue.httpStatus);
        if (!first || !transient || result.isCompleted) throw issue;
      } finally {
        attempt.abort();
        _attempt = null;
      }
      await Future<void>.delayed(const Duration(milliseconds: 50));
    }
  }
}

/// An HTTP client is leased exclusively to one transfer. A request with any
/// caller headers or a body never shares its connection with another request.
final class _Attempt {
  _Attempt(
      this.owner, this.reusable, this.retryable, this.elapsed, this.deadline)
      : client = reusable && owner._idle.isNotEmpty
            ? owner._idle.removeLast()
            : (HttpClient()..idleTimeout = const Duration(seconds: 12));

  final NetworkClient owner;
  final bool reusable;
  final bool retryable;
  final Stopwatch elapsed;
  final Duration deadline;
  final HttpClient client;
  bool retired = false;
  bool _disposed = false;
  StreamIterator<List<int>>? _input;

  void _check() {
    if (_disposed) {
      throw NetworkException(
          retired ? NetworkFailure.unavailable : NetworkFailure.cancelled);
    }
    // A slow synchronous consumer can delay delivery of the timer. Do
    // not emit another buffered event or accept a result after its budget.
    if (elapsed.elapsed >= deadline) {
      throw const NetworkException(NetworkFailure.timeout);
    }
  }

  void retire() {
    retired = true;
    if (retryable) abort();
  }

  void abort() {
    if (_disposed) return;
    _disposed = true;
    _input?.cancel().ignore();
    client.close(force: true);
  }

  void release() {
    if (_disposed) return;
    if (!reusable ||
        retired ||
        owner._stopped ||
        owner._idle.length >= owner.maxConcurrent) {
      abort();
    } else {
      _disposed = true;
      owner._idle.add(client);
    }
  }

  Future<T> open<T>(Uri uri, Map<String, String> headers, _Payload? body,
      _Reader<T> read, bool events) async {
    final request = await client.openUrl(body == null ? 'GET' : 'POST', uri);
    // An error can precede request.close() while a file is being streamed.
    request.done.ignore();
    _check();
    request.followRedirects = false;
    request.headers.set('accept', events ? 'text/event-stream' : '*/*');
    headers.forEach(request.headers.set);
    if (body != null) {
      request.headers.set('content-type', body.type);
      request.contentLength = body.length;
      request.add(body.prefix);
      if (body.open != null) await _upload(request, body);
      _check();
    }
    final response = await request.close();
    _check();
    final code = response.statusCode;
    if (code < 200 || code >= 300) {
      throw NetworkException(NetworkFailure.status, httpStatus: code);
    }
    if (events &&
        response.headers.contentType?.mimeType != 'text/event-stream') {
      throw const NetworkException(NetworkFailure.invalidData);
    }
    final limit = owner._config.maxResponseBytes;
    if (response.contentLength > limit)
      throw const NetworkException(NetworkFailure.tooLarge);
    var total = 0;
    final bounded = response.map<List<int>>((chunk) {
      _check();
      total += chunk.length;
      if (total > limit) throw const NetworkException(NetworkFailure.tooLarge);
      return chunk;
    });
    return read(bounded, _check);
  }

  Future<void> _upload(HttpClientRequest request, _Payload payload) async {
    final source = payload.open!();
    // Opening is user code. It can synchronously cancel or close the host.
    _check();
    final input = _input = StreamIterator(source);
    var remaining =
        payload.length - payload.prefix.length - payload.suffix.length;
    try {
      while (await input.moveNext()) {
        _check();
        remaining -= input.current.length;
        if (remaining < 0)
          throw const NetworkException(NetworkFailure.invalidRequest);
        request.add(input.current);
        await request.flush();
      }
      _check();
      if (remaining != 0)
        throw const NetworkException(NetworkFailure.invalidRequest);
      request.add(payload.suffix);
    } finally {
      _input = null;
      await input.cancel();
    }
  }
}
