import 'dart:async';
import 'dart:io';

import 'package:engine_adaptive/engine_adaptive.dart';
import 'package:engine_cache/engine_cache.dart';
import 'package:engine_core/engine_core.dart';
import 'package:engine_network/engine_network.dart';
import 'package:engine_resources/engine_resources.dart';
import 'package:engine_scheduler/engine_scheduler.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  late EngineCore engine;
  late ResourceLoader loader;
  late ResourceCache cache;
  late WorkScheduler jobs;
  late AdaptiveBudget budget;
  late HttpServer server;
  late Uri origin;
  setUp(() async {
    server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    origin = Uri.parse('http://127.0.0.1:${server.port}');
    engine =
        EngineCore()
          ..register(ResourceModule())
          ..register(CacheModule(memoryBytes: 1024))
          ..register(
            NetworkModule(allowedOrigins: [origin], allowLoopbackHttp: true),
          )
          ..register(SchedulerModule())
          ..register(AdaptiveModule(windowSize: 4));
    await engine.start();
    loader = engine.service<ResourceLoader>();
    cache = engine.service<ResourceCache>();
    jobs = engine.service<WorkScheduler>();
    budget = engine.service<AdaptiveBudget>();
  });
  tearDown(() async {
    await engine.stop();
    await server.close(force: true);
  });

  test(
    'local HTTP through the live modules is deduplicated within each scope',
    () async {
      var requests = 0;
      server.listen((r) async {
        requests++;
        r.response.add([requests]);
        await r.response.close();
      });
      final asset = origin.resolve('/asset');
      final batch = await Future.wait(
        List.generate(12, (_) => loader.download('A', asset)),
      );
      expect(requests, 1);
      batch.first[0] = 99;
      expect(batch.last, [1]);
      expect(await loader.download('B', asset), [2]);
      await loader.clearScope('A');
      expect(await loader.download('B', asset), [2]);
      expect(await loader.download('A', asset), [3]);
      expect(requests, 3);
      expect(cache.stats.memoryHits, greaterThan(0));
    },
  );

  test('revoked origin cannot use a cache hit', () async {
    server.listen((request) async {
      request.response.add([3]);
      await request.response.close();
    });
    await loader.download('site', origin);
    await engine.detach('engine_resources');
    await engine.detach('engine_network');
    await engine.attach(NetworkModule());
    await engine.attach(ResourceModule());
    final next = engine.service<ResourceLoader>();
    await expectLater(
      next.download('site', origin),
      throwsA(
        isA<NetworkException>().having(
          (e) => e.failure,
          'reason',
          NetworkFailure.notAllowed,
        ),
      ),
    );
  });

  test('stale load after account switch cannot write to the cache', () async {
    final file = Completer<List<int>>();
    final started = Completer<void>();
    final old = loader.load('A', 'photo', (token) {
      started.complete();
      return file.future;
    });
    await started.future;
    final cancellation = expectLater(old, throwsA(isA<WorkCancelled>()));
    await loader.clearScope('A');
    file.complete([1]);
    await cancellation;
    expect(await loader.load('A', 'photo', (_) async => [2]), [2]);
    expect(await loader.load('A', 'photo', (_) async => [9]), [2]);
  });

  test('real pending HTTP request is aborted on pressure', () async {
    final arrived = Completer<void>();
    server.listen((request) {
      arrived.complete();
    });
    final old = loader.download(
      'feed',
      origin,
      priority: WorkPriority.prefetch,
    );
    await arrived.future;
    final stopped = expectLater(old, throwsA(isA<WorkCancelled>()));
    budget.memoryPressure();
    await stopped;
    await pumpEventQueue(times: 20);
    expect(engine.service<NetworkClient>().activeCount, 0);
    expect(cache.stats.memoryEntries, 0);
    expect(jobs.running, 0);
  });

  test(
    'frame windows tune concurrency, retained bytes and speculative work',
    () async {
      await loader.load('lab', 'demo', (_) async => List.filled(700, 1));
      for (var i = 0; i < 4; i++) {
        budget.record(
          build: Duration.zero,
          raster: const Duration(milliseconds: 22),
        );
      }
      await pumpEventQueue();
      expect(jobs.concurrency, 3);
      expect(jobs.prefetchLimit, 1);
      expect(cache.memoryLimit, 512);
      expect(cache.stats.memoryBytes, 0);
      budget.memoryPressure();
      await pumpEventQueue();
      expect(jobs.prefetchLimit, 0);
      expect(cache.memoryLimit, 256);
      budget.setForeground(false);
      await pumpEventQueue();
      expect(cache.memoryLimit, 128);
      expect(jobs.foreground, isFalse);
      budget.setForeground(true);
      await pumpEventQueue();
      expect(jobs.foreground, isTrue);
      await expectLater(
        engine.detach('engine_cache'),
        throwsA(isA<EngineException>()),
      );
      await engine.detach('engine_resources');
      expect(cache.memoryLimit, 1024);
      expect(jobs.concurrency, 4);
      await expectLater(
        loader.load('A', 'entry', (_) async => [0]),
        throwsStateError,
      );
    },
  );

  test(
    'a tap can take over a cancelled prefetch without waiting for old IO',
    () async {
      final stale = Completer<List<int>>();
      final started = Completer<void>();
      final old = loader.load('feed', 'preview', (_) {
        started.complete();
        return stale.future;
      }, priority: WorkPriority.prefetch);
      await started.future;
      final tapped = loader.load(
        'feed',
        'preview',
        (_) async => [2],
        priority: WorkPriority.interactive,
      );
      await pumpEventQueue();
      final dropped = expectLater(old, throwsA(isA<WorkCancelled>()));
      budget.memoryPressure();
      try {
        await dropped;
        expect(await tapped.timeout(const Duration(seconds: 1)), [2]);
      } finally {
        stale.complete([1]);
      }
      await pumpEventQueue();
      expect(await loader.load('feed', 'preview', (_) async => [3]), [2]);
    },
  );

  test(
    'a policy change or hot reattach cannot reopen a manually paused queue',
    () async {
      jobs.setForeground(false);
      budget.memoryPressure();
      await pumpEventQueue();
      expect(jobs.foreground, isFalse);
      await engine.detach('engine_resources');
      expect(jobs.foreground, isFalse);
      await engine.attach(ResourceModule());
      expect(jobs.foreground, isFalse);
      jobs.setForeground(true);
    },
  );

  test(
    'a timed out page request never starts after returning to foreground',
    () async {
      budget.setForeground(false);
      await pumpEventQueue();
      var reads = 0;
      await expectLater(
        loader.load(
          'p',
          'slow',
          (_) async => [++reads],
          timeout: const Duration(milliseconds: 10),
        ),
        throwsA(
          isA<WorkCancelled>().having(
            (error) => error.reason,
            'reason',
            CancelReason.timeout,
          ),
        ),
      );
      budget.setForeground(true);
      await pumpEventQueue();
      expect(reads, 0);
      expect(cache.stats.pendingLoads, 0);
    },
  );

  test('unloading a policy cannot wake work while backgrounded', () async {
    budget.setForeground(false);
    await pumpEventQueue();
    var started = false;
    final unrelated = jobs.run('other', (_) => started = true);
    await engine.detach('engine_resources');
    await pumpEventQueue();
    expect(started, isFalse);
    jobs.setForeground(true);
    expect(await unrelated, isTrue);
  });

  test('could opt into the loader after the host starts', () async {
    final other = EngineCore();
    await other.start();
    try {
      await expectLater(
        other.attach(ResourceModule()),
        throwsA(isA<EngineException>()),
      );
      expect(other.moduleIds, isEmpty);
      await other.attach(SchedulerModule(concurrency: 2, prefetch: 0));
      await other.attach(CacheModule());
      await other.attach(AdaptiveModule());
      await other.attach(NetworkModule());
      await other.attach(ResourceModule());
      expect(other.service<WorkScheduler>().prefetchLimit, 0);
      expect(other.service<WorkScheduler>().concurrency, 2);
      expect(
        await other.service<ResourceLoader>().load(
          'id',
          'file',
          (_) async => [7],
        ),
        [7],
      );
    } finally {
      await other.stop();
    }
  });
}
