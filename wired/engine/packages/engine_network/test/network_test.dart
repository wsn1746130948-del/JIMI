import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:engine_core/engine_core.dart';
import 'package:engine_network/engine_network.dart';
import 'package:test/test.dart';

Matcher failure(NetworkFailure code) =>
    throwsA(isA<NetworkException>().having((e) => e.failure, 'failure', code));

void main() {
  late HttpServer server;
  late Uri origin;
  late EngineCore core;
  late NetworkClient network;
  late List<HttpRequest> seen;
  late Future<void> Function(HttpRequest) serve;
  late Completer<void> release;
  late Completer<void> arrived;

  Uri url(String path) => origin.resolve(path);
  Future<void> json(HttpRequest req, Object? body, {int status = 200}) async {
    req.response
      ..statusCode = status
      ..headers.contentType = ContentType.json
      ..add(utf8.encode(jsonEncode(body)));
    await req.response.close();
  }

  Future<void> hold(HttpRequest req) async {
    if (!arrived.isCompleted) arrived.complete();
    await release.future;
    await json(req, true);
  }

  setUp(() async {
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    origin = Uri.parse('http://127.0.0.1:${server.port}');
    seen = [];
    arrived = Completer<void>();
    release = Completer<void>();
    serve = (req) => json(req, true);
    server.listen((request) async {
      seen.add(request);
      try {
        await serve(request);
      } on SocketException {
        // A cancelled client closed its transport.
      } on HttpException {
        // A deliberately truncated or cancelled request.
      }
    });
    core = EngineCore()
      ..register(NetworkModule(
          allowedOrigins: [origin],
          allowLoopbackHttp: true,
          maxConcurrent: 1,
          maxQueued: 1,
          timeout: const Duration(seconds: 4),
          maxResponseBytes: 1024,
          maxUploadBytes: 1024));
    await core.start();
    network = core.service<NetworkClient>();
  });

  tearDown(() async {
    if (!release.isCompleted) release.complete();
    await core.stop();
    await server.close(force: true);
  });

  test('policy lookup before a cache read never opens a network connection',
      () async {
    expect(network.permits(url('/images/42?size=small')), isTrue);
    expect(network.permits(origin.replace(port: 1)), isFalse);
    expect(network.permits(origin.replace(userInfo: 'account')), isFalse);
    expect(network.permits(origin.replace(fragment: 'local')), isFalse);
    expect(network.permits(Uri.parse('/relative')), isFalse);
    expect(network.activeCount, 0);
    expect(network.queuedCount, 0);
    expect(seen, isEmpty);
    await core.stop();
    expect(network.permits(origin), isFalse);
  });

  test('empty policy opens no socket and only explicit loopback can use HTTP',
      () async {
    final offline = EngineCore()..register(NetworkModule());
    await offline.start();
    final client = offline.service<NetworkClient>();
    await expectLater(
        client.getJson(origin), failure(NetworkFailure.notAllowed));
    expect(() => NetworkModule(allowedOrigins: [origin]), throwsArgumentError);
    for (final target in [
      'http://localhost:8080',
      'https://user@invalid.example',
      'https://invalid.example/path',
      'https://invalid.example?a=1'
    ]) {
      expect(
          () => NetworkModule(
              allowedOrigins: [Uri.parse(target)], allowLoopbackHttp: true),
          throwsArgumentError);
    }
    expect(
        NetworkModule(allowedOrigins: [Uri.parse('https://example.invalid/')])
            .allowedOrigins
            .single
            .toString(),
        'https://example.invalid');
    expect(seen, isEmpty);
    await offline.stop();
  });

  test(
      'URL userinfo, wrong port, fragments, alternate Host and injected headers rejected',
      () async {
    for (final uri in [
      origin.replace(userInfo: 'account'),
      origin.replace(port: 1),
      origin.replace(fragment: 'frag')
    ]) {
      await expectLater(
          network.getJson(uri), failure(NetworkFailure.notAllowed));
    }
    for (final headers in [
      {'Host': 'other.invalid'},
      {'X-User': 'a\r\nHeader: value'},
      {'Content-Length': '100'},
      {'x-A': '1', 'x-a': '2'}
    ]) {
      await expectLater(network.getJson(origin, headers: headers),
          failure(NetworkFailure.invalidRequest));
    }
    expect(seen, isEmpty);
  });

  test('JSON echo, query and headers never carry into the next request',
      () async {
    serve = (req) async {
      final raw = await utf8.decoder.bind(req).join();
      await json(req, {
        'who': req.headers.value('x-owner'),
        'q': req.uri.queryParameters['q'],
        'body': raw.isEmpty ? null : jsonDecode(raw)
      });
    };
    final response = await network.postJson(url('/echo?q=2'), {'片段': 3},
        headers: {'X-Owner': 'session-1'});
    expect(response, {
      'who': 'session-1',
      'q': '2',
      'body': {'片段': 3}
    });
    expect(await network.getJson(url('/next')),
        {'who': null, 'q': null, 'body': null});
  });

  test('request identity and JSON body are frozen before entering the queue',
      () async {
    serve = (req) async {
      if (req.uri.path == '/block') return hold(req);
      await json(req, [
        req.headers.value('x-account'),
        await utf8.decoder.bind(req).join()
      ]);
    };
    final first = network.getJson(url('/block'));
    await arrived.future;
    final headers = {'X-Account': 'initial'};
    final body = {'q': 1};
    final waiting = network.postJson(url('/next'), body, headers: headers);
    headers['X-Account'] = 'other';
    body['q'] = 2;
    expect(network.activeCount, 1);
    expect(network.queuedCount, 1);
    await expectLater(
        network.getJson(url('/third')), failure(NetworkFailure.busy));
    release.complete();
    await first;
    expect(await waiting, ['initial', '{"q":1}']);
    expect(network.activeCount, 0);
    expect(network.queuedCount, 0);
  });

  test('no redirects, no credentials or server-controlled body in errors',
      () async {
    serve = (req) async {
      req.response.headers.set('Location', url('/unexpected').toString());
      await json(req, 'sensitive response', status: 302);
    };
    await expectLater(
        network.getJson(url('/?client=private'),
            headers: {'Authorization': 'Bearer test'}),
        throwsA(isA<NetworkException>()
            .having((e) => e.httpStatus, 'status', 302)
            .having((e) => e.toString(), 'message', isNot(contains('private')))
            .having(
                (e) => e.toString(), 'message', isNot(contains('sensitive')))));
    expect(seen, hasLength(1));
  });

  test('one buffered GET retry, never duplicate a POST or streaming read',
      () async {
    serve = (req) => json(req, false, status: 503);
    await expectLater(network.getJson(origin), failure(NetworkFailure.status));
    expect(seen, hasLength(2));
    await expectLater(
        network.postJson(origin, {}), failure(NetworkFailure.status));
    await expectLater(
        network.getStream(origin, (_) {}), failure(NetworkFailure.status));
    expect(seen.map((e) => e.method), ['GET', 'GET', 'POST', 'GET']);
  });

  test(
      'fallback must be trusted and does not inherit identity headers or query',
      () async {
    final second = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    final other = origin.replace(port: second.port);
    String? query;
    second.listen((request) async {
      query = request.uri.query;
      await json(request, 'backup');
    });
    final dual = EngineCore()
      ..register(NetworkModule(
          allowedOrigins: [origin, other], allowLoopbackHttp: true));
    await dual.start();
    try {
      final client = dual.service<NetworkClient>();
      serve = (req) => json(req, 0, status: 502);
      await expectLater(
          client.getJson(origin, headers: {'x-account': '1'}, fallback: other),
          failure(NetworkFailure.notAllowed));
      await expectLater(network.getJson(origin, fallback: other),
          failure(NetworkFailure.notAllowed));
      expect(seen, isEmpty);
      expect(await client.getJson(url('/?marker=original'), fallback: other),
          'backup');
      expect(query, isEmpty);
      expect(seen, hasLength(1));
    } finally {
      await dual.stop();
      await second.close(force: true);
    }
  });

  test('queued timeout and cancellation enforce an end-to-end budget',
      () async {
    serve = hold;
    final first = network.getJson(origin);
    await arrived.future;
    await expectLater(
        network.getJson(origin, timeout: const Duration(milliseconds: 45)),
        failure(NetworkFailure.timeout));
    final token = NetworkCancel();
    final pending = expectLater(network.getJson(origin, cancel: token),
        failure(NetworkFailure.cancelled));
    token.cancel();
    token.cancel();
    await pending;
    expect(network.queuedCount, 0);
    release.complete();
    await first;
    expect(seen, hasLength(1));
  });

  test('active timeout releases capacity before server returns', () async {
    serve = hold;
    await expectLater(
        network.getJson(origin, timeout: const Duration(milliseconds: 75)),
        failure(NetworkFailure.timeout));
    expect(network.activeCount, 0);
    serve = (req) => json(req, 42);
    expect(await network.getJson(origin), 42);
  });

  test('byte budget rejects retained payloads and is refunded on cancellation',
      () async {
    final limited = EngineCore()
      ..register(NetworkModule(
          allowedOrigins: [origin],
          allowLoopbackHttp: true,
          maxConcurrent: 1,
          maxQueuedBytes: 96));
    await limited.start();
    try {
      final client = limited.service<NetworkClient>();
      serve = hold;
      final running = client.getJson(origin);
      await arrived.future;
      final cancel = NetworkCancel();
      final pending = expectLater(
          client.postJson(origin, 'a' * 50, cancel: cancel),
          failure(NetworkFailure.cancelled));
      expect(client.queuedBytes, greaterThan(50));
      await expectLater(
          client.postJson(origin, 'b' * 50), failure(NetworkFailure.busy));
      cancel.cancel();
      await pending;
      expect(client.queuedBytes, 0);
      release.complete();
      await running;
    } finally {
      await limited.stop();
    }
  });

  test(
      'a stalled primary leaves time for the chosen backup, never a new budget',
      () async {
    serve = (req) async {
      if (req.uri.path == '/slow') return hold(req);
      await json(req, 'served');
    };
    final result = await network.getJson(url('/slow'),
        fallback: url('/second'), timeout: const Duration(milliseconds: 1050));
    expect(result, 'served');
    expect(seen.map((e) => e.uri.path), ['/slow', '/second']);
  });

  test('cancelling while streaming an attachment releases the source',
      () async {
    serve = (req) async {
      await req.drain<void>();
      await json(req, 'unexpected');
    };
    final opened = Completer<void>();
    final closed = Completer<void>();
    final input = StreamController<List<int>>(
        onListen: () => opened.complete(), onCancel: () => closed.complete());
    final token = NetworkCancel();
    final sent = expectLater(
        network.upload(origin,
            filename: 'attachment',
            length: 1,
            openRead: () => input.stream,
            cancel: token),
        failure(NetworkFailure.cancelled));
    await opened.future;
    token.cancel();
    await sent;
    await closed.future.timeout(const Duration(seconds: 1));
    await input.close();
    expect(network.activeCount, 0);
  });

  test(
      'stopping rejects queue, aborts active work and restart creates a new client',
      () async {
    serve = hold;
    final active =
        expectLater(network.getJson(origin), failure(NetworkFailure.stopped));
    await arrived.future;
    final queued =
        expectLater(network.getJson(origin), failure(NetworkFailure.stopped));
    await core.stop();
    await Future.wait([active, queued]);
    await expectLater(network.getJson(origin), failure(NetworkFailure.stopped));
    expect(network.activeCount, 0);
    expect(network.queuedCount, 0);
    serve = (req) => json(req, 5);
    await core.start();
    final fresh = core.service<NetworkClient>();
    expect(fresh, isNot(same(network)));
    expect(await fresh.getJson(origin), 5);
    expect(seen, hasLength(2));
  });

  test(
      'errors include malformed JSON, oversized decoded response and oversized upload',
      () async {
    serve = (req) async {
      req.response.write('not JSON');
      await req.response.close();
    };
    await expectLater(
        network.getJson(origin), failure(NetworkFailure.invalidData));
    serve = (req) async {
      req.response.headers.set('content-encoding', 'gzip');
      req.response.add(gzip.encode(List.filled(2500, 65)));
      await req.response.close();
    };
    await expectLater(
        network.getBytes(origin), failure(NetworkFailure.tooLarge));
    await expectLater(
        network.postJson(origin, 'a' * 1025), failure(NetworkFailure.tooLarge));
    expect(seen, hasLength(2));
  });

  test('incremental download delivers bytes before the response completes',
      () async {
    serve = (req) async {
      req.response.bufferOutput = false;
      req.response.add([1, 2]);
      await req.response.flush();
      await release.future;
      req.response.add([3, 4]);
      await req.response.close();
    };
    final seenBytes = <int>[];
    final download = network.getStream(origin, (bytes) {
      seenBytes.addAll(bytes);
      if (!arrived.isCompleted) arrived.complete();
    });
    await arrived.future.timeout(const Duration(seconds: 2));
    expect(seenBytes, [1, 2]);
    release.complete();
    await download;
    expect(seenBytes, [1, 2, 3, 4]);
  });

  test('SSE handles split UTF-8, comments, repeated data and incomplete tail',
      () async {
    serve = (req) async {
      await req.drain<void>();
      req.response.headers
          .set('content-type', 'text/event-stream; charset=utf-8');
      final bytes = utf8.encode(
          ': ping\r\nid: 7\nevent: result\ndata: 你\ndata: 好\n\ndata: two\n\ndata: unfinished');
      final split = bytes.indexOf(0xe4) + 1;
      req.response.add(bytes.sublist(0, split));
      await req.response.flush();
      req.response.add(bytes.sublist(split));
      await req.response.close();
    };
    final events = <NetworkEvent>[];
    await network.postEvents(origin, {'q': 'test'}, events.add);
    expect(events.map((e) => e.data), ['你\n好', 'two']);
    expect(events.map((e) => e.type), ['result', 'message']);
    expect(events.map((e) => e.id), ['7', '7']);
  });

  test('cancellation from an SSE callback ignores even already buffered events',
      () async {
    serve = (req) async {
      await req.drain<void>();
      req.response.headers.set('content-type', 'text/event-stream');
      req.response.write('data: a\n\ndata: b\n\n');
      await req.response.close();
    };
    final token = NetworkCancel();
    final events = <String>[];
    await expectLater(
        network.postEvents(origin, {}, (e) {
          events.add(e.data);
          token.cancel();
        }, cancel: token),
        failure(NetworkFailure.cancelled));
    await Future<void>.delayed(Duration.zero);
    expect(events, ['a']);
    expect(network.activeCount, 0);
  });

  test('multipart uploads stream with a fixed length and sanitized filename',
      () async {
    String? data;
    int? length;
    serve = (req) async {
      length = req.contentLength;
      data = await utf8.decoder.bind(req).join();
      await json(req, 'ok');
    };
    final value = await network.upload(origin,
        filename: 'private/sub/document\r\n".txt',
        length: 4,
        fields: {'group': 'alpha'},
        openRead: () => Stream.fromIterable([
              [97],
              [98, 99, 100]
            ]));
    expect(value, 'ok');
    expect(data, contains('filename="document___.txt"'));
    expect(data, contains('abcd'));
    expect(data, contains('name="group"\r\n\r\nalpha'));
    expect(data, isNot(contains('private')));
    expect(data!.length, length);
    expect(seen, hasLength(1));
  });

  test('size limit and invalid fields reject before attachment is opened',
      () async {
    var opens = 0;
    Stream<List<int>> open() {
      opens++;
      return const Stream.empty();
    }

    await expectLater(
        network.upload(origin, filename: 'test', length: 2000, openRead: open),
        failure(NetworkFailure.tooLarge));
    await expectLater(
        network.upload(origin,
            filename: 'test',
            length: 0,
            fieldName: 'invalid\r\nheader',
            openRead: open),
        failure(NetworkFailure.invalidRequest));
    expect(opens, 0);
    expect(seen, isEmpty);
  });

  test('cancellation inside openRead must not subscribe a stale file stream',
      () async {
    serve = (req) async {
      await req.drain<void>();
      await json(req, true);
    };
    final source = StreamController<List<int>>();
    final token = NetworkCancel();
    try {
      await expectLater(
          network.upload(origin, filename: 'sample', length: 1, cancel: token,
              openRead: () {
            token.cancel();
            return source.stream;
          }),
          failure(NetworkFailure.cancelled));
      expect(source.hasListener, isFalse);
      expect(network.activeCount, 0);
    } finally {
      unawaited(source.close());
    }
  });

  test('SSE deadline is checked before another buffered event', () async {
    serve = (req) async {
      await req.drain<void>();
      req.response.headers.set('content-type', 'text/event-stream');
      req.response.write('data: first\n\ndata: second\n\n');
      await req.response.close();
    };
    final events = <String>[];
    await expectLater(
        network.postEvents(origin, {}, (e) {
          events.add(e.data);
          // A long synchronous host operation delays Timer delivery.
          if (events.length == 1) sleep(const Duration(milliseconds: 360));
        }, timeout: const Duration(milliseconds: 300)),
        failure(NetworkFailure.timeout));
    expect(events, ['first']);
    expect(network.activeCount, 0);
  });

  test('consumer deadline includes a slow final download callback', () async {
    await expectLater(
        network.getStream(origin, (_) {
          sleep(const Duration(milliseconds: 360));
        }, timeout: const Duration(milliseconds: 300)),
        failure(NetworkFailure.timeout));
    expect(network.activeCount, 0);
  });

  test(
      'network change retires pooled connections and reuses the existing GET retry',
      () async {
    final ports = <int>[];
    serve = (req) async {
      ports.add(req.connectionInfo!.remotePort);
      if (req.uri.path == '/stalled') return hold(req);
      await json(req, true);
    };
    await network.getJson(url('/first'));
    final moved = network.getJson(url('/stalled'), fallback: url('/backup'));
    await arrived.future;
    network.networkChanged();
    expect(await moved.timeout(const Duration(seconds: 1)), isTrue);
    expect(seen.map((r) => r.uri.path), ['/first', '/stalled', '/backup']);
    expect(ports[1], isNot(ports[2]));
    network.networkChanged();
    await network.getJson(url('/fresh'));
    expect(ports[2], isNot(ports[3]));
  });

  test('network change never replays an active write or response stream',
      () async {
    final reading = Completer<void>();
    final finished = Completer<void>();
    serve = (req) async {
      if (req.method == 'POST') {
        await req.drain<void>();
        return hold(req);
      }
      req.response.bufferOutput = false;
      req.response.add([1]);
      await req.response.flush();
      await finished.future;
      req.response.add([2]);
      await req.response.close();
    };
    final posted = network.postJson(url('/post'), {});
    await arrived.future;
    network.networkChanged();
    release.complete();
    expect(await posted, isTrue);
    final result = <int>[];
    final stream = network.getStream(url('/file'), (bytes) {
      result.addAll(bytes);
      if (!reading.isCompleted) reading.complete();
    });
    await reading.future;
    network.networkChanged();
    finished.complete();
    await stream;
    expect(result, [1, 2]);
    expect(seen.map((r) => r.uri.path), ['/post', '/file']);
    await core.stop();
    network.networkChanged();
    expect(network.activeCount, 0);
  });

  test('dropping an upload while its source is paused releases the source',
      () async {
    final cancelled = Completer<void>();
    final source =
        StreamController<List<int>>(onCancel: () => cancelled.complete());
    serve = (req) async {
      final socket = await req.response.detachSocket(writeHeaders: false);
      socket.destroy();
    };
    try {
      source.add([1]);
      final send = network.upload(origin,
          filename: 'sample',
          length: 2,
          openRead: () => source.stream,
          timeout: const Duration(milliseconds: 400));
      // The socket can report the error on the next write, which may never
      // happen. In that case the total deadline must abort the source.
      await expectLater(
          send,
          throwsA(isA<NetworkException>().having((e) => e.failure, 'failure',
              anyOf(NetworkFailure.unavailable, NetworkFailure.timeout))));
      await cancelled.future.timeout(const Duration(seconds: 1));
      expect(network.activeCount, 0);
      expect(seen, hasLength(1));
    } finally {
      unawaited(source.close());
    }
  });

  test('a path change skips idle connections returned by an older transfer',
      () async {
    final firstPort = Completer<int>();
    final nextPort = Completer<int>();
    serve = (request) async {
      if (request.uri.path == '/active') {
        firstPort.complete(request.connectionInfo!.remotePort);
        return hold(request);
      }
      nextPort.complete(request.connectionInfo!.remotePort);
      await json(request, 1);
    };
    final active = network.getStream(url('/active'), (_) {});
    await arrived.future;
    network.networkChanged();
    release.complete();
    await active;
    await network.getJson(url('/next'));
    expect(await nextPort.future, isNot(await firstPort.future));
    expect(seen, hasLength(2));
  });

  test('truncated file does not pass content validation or retry', () async {
    serve = (req) async {
      await req.drain<void>();
      await json(req, 'unexpected');
    };
    await expectLater(
        network.upload(origin,
            filename: 'test', length: 3, openRead: () => Stream.value([1, 2])),
        failure(NetworkFailure.invalidRequest));
    expect(seen.length, lessThanOrEqualTo(1));
  });
}
