import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:engine_cache/engine_cache.dart';
import 'package:engine_core/engine_core.dart';
import 'package:test/test.dart';

Future<ResourceCache> memory(
    {int bytes = 8, int maxEntries = 2, DateTime Function()? now}) async {
  final core = EngineCore()
    ..register(
        CacheModule(memoryBytes: bytes, maxEntries: maxEntries, now: now));
  await core.start();
  addTearDown(core.stop);
  return core.service<ResourceCache>();
}

void main() {
  test('limits, ids and bytes are validated before replacement', () async {
    expect(() => CacheModule(memoryBytes: -1), throwsRangeError);
    expect(() => CacheModule(diskBytes: -1), throwsRangeError);
    expect(() => CacheModule(maxEntries: 0), throwsRangeError);
    final c = await memory();
    await c.put('A', 'cover', [1]);
    expect(() => c.get('  ', 'cover'), throwsArgumentError);
    expect(() => c.put('A', '', [1]), throwsArgumentError);
    expect(() => c.put('A', 'cover', [256]), throwsArgumentError);
    expect(() => c.put('A', 'cover', [1], ttl: Duration.zero),
        throwsArgumentError);
    expect(await c.get('A', 'cover'), [1]);
  });

  test('copies input and output and never crosses account boundaries',
      () async {
    final c = await memory();
    final input = Uint8List.fromList([1, 2]);
    final put = c.put('A', 'avatar', input);
    input[0] = 9;
    final read = c.get('A', 'avatar');
    await put;
    final first = await read;
    expect(first, [1, 2]);
    first![1] = 9;
    await c.put('B', 'avatar', [3]);
    expect(await c.get('A', 'avatar'), [1, 2]);
    expect(await c.get('B', 'avatar'), [3]);
    await c.clearScope('A');
    expect(await c.get('A', 'avatar'), isNull);
    expect(await c.get('B', 'avatar'), [3]);
  });

  test('memory LRU, entry count, oversize replacement and pressure', () async {
    final c = await memory(bytes: 4);
    await c.put('A', 'a', [1, 2]);
    await c.put('A', 'b', [3, 4]);
    expect(await c.get('A', 'a'), [1, 2]);
    await c.put('A', 'c', [5, 6]);
    expect(await c.get('A', 'b'), isNull);
    expect(c.stats.memoryBytes, 4);
    c.trimMemory(targetBytes: 2);
    expect(await c.get('A', 'a'), isNull);
    expect(await c.get('A', 'c'), [5, 6]);
    await c.put('A', 'c', [1, 2, 3, 4, 5]);
    expect(await c.get('A', 'c'), isNull);
    for (final k in ['x', 'y', 'z']) {
      await c.put('A', k, []);
    }
    expect(c.stats.memoryEntries, 2);
    expect(await c.get('A', 'x'), isNull);
    c.trimMemory();
    expect(c.stats.memoryEntries, 0);
    expect(c.stats.diskEntries, 0);
  });

  test('expiry is absolute and does not slide on a hit', () async {
    var now = DateTime.utc(2026);
    final c = await memory(now: () => now);
    await c.put('A', 'key', [1], ttl: const Duration(seconds: 5));
    now = now.add(const Duration(seconds: 4));
    expect(await c.get('A', 'key'), [1]);
    now = now.add(const Duration(seconds: 1));
    expect(await c.get('A', 'key'), isNull);
    expect(c.stats.memoryBytes, 0);
  });

  test('memory limit is persistent, reversible, bounded and immediate',
      () async {
    final c = await memory(bytes: 6);
    expect(c.memoryCapacity, 6);
    expect(c.memoryLimit, 6);
    await c.put('A', 'a', [1, 2, 3]);
    await c.put('A', 'b', [4, 5, 6]);
    c.setMemoryLimit(3);
    expect(c.stats.memoryBytes, 3);
    expect(await c.get('A', 'a'), isNull);
    expect(await c.get('A', 'b'), [4, 5, 6]);
    await c.put('A', 'c', [1, 2, 3, 4]);
    expect(await c.get('A', 'c'), isNull);
    expect(() => c.setMemoryLimit(-1), throwsRangeError);
    expect(() => c.setMemoryLimit(7), throwsRangeError);
    expect(c.memoryLimit, 3);
    c.setMemoryLimit(0);
    await c.put('A', 'key', [4]);
    expect(c.stats.memoryEntries, 0);
    c.setMemoryLimit(c.memoryCapacity);
    await c.put('A', 'c', [1, 2, 3, 4]);
    expect(await c.get('A', 'c'), [1, 2, 3, 4]);
  });

  test('queued replace and clear cannot repopulate stale bytes', () async {
    final c = await memory();
    await c.put('A', 'x', [0]);
    final old = c.put('A', 'x', [1]);
    final fresh = c.put('A', 'x', [2]);
    expect(await c.get('A', 'x'), [2]);
    await Future.wait([old, fresh]);
    final write = c.put('A', 'x', [3]);
    final clear = c.clearScope('A');
    expect(await c.get('A', 'x'), isNull);
    await Future.wait([write, clear]);
  });

  test('an expired recent entry does not evict a live older entry', () async {
    var now = DateTime.utc(2026);
    final c = await memory(now: () => now);
    await c.put('A', 'old', [1]);
    await c.put('A', 'expired', [2], ttl: const Duration(seconds: 1));
    now = now.add(const Duration(seconds: 1));
    await c.put('A', 'new', [3]);
    expect(await c.get('A', 'old'), [1]);
    expect(await c.get('A', 'expired'), isNull);
  });

  test('same-key loads share one operation, independent keys do not block',
      () async {
    final c = await memory();
    final done = Completer<List<int>>();
    var runs = 0;
    Future<List<int>> load() {
      runs++;
      return done.future;
    }

    final reads = List.generate(20, (_) => c.getOrLoad('A', 'image', load));
    expect(await c.getOrLoad('B', 'image', () async => [5]), [5]);
    expect(c.stats.pendingLoads, 1);
    expect(runs, 1);
    done.complete([7]);
    final result = await Future.wait(reads);
    result.first[0] = 9;
    expect(result.last, [7]);
    expect(await c.getOrLoad('A', 'image', load), [7]);
    expect(runs, 1);
    expect(c.stats.pendingLoads, 0);
  });

  test('failed loads are retryable, and pressure prevents late memory refill',
      () async {
    final c = await memory();
    await expectLater(c.getOrLoad('A', 'image', () => throw StateError('fail')),
        throwsStateError);
    expect(c.stats.pendingLoads, 0);
    final result = await c.getOrLoad('A', 'image', () async {
      c.trimMemory();
      return [4];
    });
    expect(result, [4]);
    expect(c.stats.memoryEntries, 0);
  });

  for (final mode in ['remove', 'replace', 'scope', 'all', 'stop']) {
    test('$mode invalidates stale loads and leaves new results alone',
        () async {
      final core = EngineCore()..register(CacheModule());
      await core.start();
      addTearDown(core.stop);
      final old = core.service<ResourceCache>();
      final started = Completer<void>();
      final done = Completer<List<int>>();
      final read = old.getOrLoad('A', 'image', () {
        started.complete();
        return done.future;
      });
      final rejected = expectLater(read, throwsA(isA<CacheInvalidated>()));
      await started.future;
      switch (mode) {
        case 'remove':
          await old.remove('A', 'image');
        case 'replace':
          await old.put('A', 'image', [8]);
        case 'scope':
          await old.clearScope('A');
        case 'all':
          await old.clear();
        case 'stop':
          await core.stop().timeout(const Duration(seconds: 1));
          expect(() => old.get('A', 'image'), throwsStateError);
          await core.start();
      }
      final fresh = core.service<ResourceCache>();
      if (mode != 'replace') await fresh.put('A', 'image', [8]);
      done.complete([1]);
      await rejected;
      expect(await fresh.get('A', 'image'), [8]);
      expect(fresh.stats.pendingLoads, 0);
    });
  }

  group('optional file tier', () {
    late Directory temp;
    late Directory root;
    late EngineCore core;
    late DateTime clock;
    late ResourceCache cache;
    Future<void> open(
        {int budget = 68, int maxEntries = 10, int memoryBytes = 0}) async {
      core = EngineCore()
        ..register(CacheModule(
            directory: temp,
            now: () => clock,
            memoryBytes: memoryBytes,
            diskBytes: budget,
            maxEntries: maxEntries));
      await core.start();
      cache = core.service<ResourceCache>();
    }

    setUp(() async {
      temp = await Directory.current.createTemp('.cache-test-');
      root = Directory.fromUri(temp.uri.resolve('wired-cache-v1'));
      clock = DateTime.utc(2026);
      await open();
    });

    tearDown(() async {
      await core.stop();
      if (await root.exists()) {
        await for (final item in root.list(followLinks: false)) {
          await item.delete();
        }
        await root.delete();
      }
      await for (final item in temp.list(followLinks: false)) {
        await item.delete();
      }
      await temp.delete();
    });

    test(
        'lazy file creation and single owner restart with isolated account clear',
        () async {
      expect(await root.exists(), isFalse);
      await cache.put('alice', '../avatar?a=b', [1, 2]);
      await cache.put('bob', '../avatar?a=b', [2, 3]);
      expect(cache.stats.diskBytes, 68);
      final names =
          await root.list().map((e) => e.uri.pathSegments.last).toList();
      expect(names.length, 2);
      expect(names.join(), isNot(contains('alice')));
      expect(names.join(), isNot(contains('avatar')));
      await core.stop();
      await open();
      await cache.clearScope('alice');
      expect(await cache.get('alice', '../avatar?a=b'), isNull);
      expect(await cache.get('bob', '../avatar?a=b'), [2, 3]);
      expect(cache.stats.diskHits, 1);
      expect(cache.stats.diskEntries, 1);
    });

    test('file LRU, byte and count budgets, and oversized replacement',
        () async {
      await cache.put('A', 'a', [1, 2]);
      await cache.put('A', 'b', [3, 4]);
      expect(await cache.get('A', 'a'), [1, 2]);
      await cache.put('A', 'c', [5, 6]);
      expect(await cache.get('A', 'b'), isNull);
      expect(await cache.get('A', 'a'), [1, 2]);
      await core.stop();
      await open(budget: 1024, maxEntries: 1);
      await cache.get('A', 'missing');
      expect(cache.stats.diskEntries, 1);
      expect(await root.list().length, 1);
      await cache.put('A', 'c', [1]);
      await cache.put('A', 'c', Uint8List(1200));
      expect(await cache.get('A', 'c'), isNull);
      expect(await root.list().length, 0);
    });

    test(
        'restart removes expired and temporary files without deleting foreign files',
        () async {
      await cache.put('A', 'k', [1], ttl: const Duration(milliseconds: 1));
      final item = await root.list().single;
      await File(item.path.replaceAll('.wc', '.part')).writeAsBytes([1]);
      final keep = File.fromUri(root.uri.resolve('keep.txt'));
      await keep.writeAsString('unchanged');
      clock = clock.add(const Duration(milliseconds: 1));
      await core.stop();
      await open();
      expect(await cache.get('A', 'k'), isNull);
      expect(await root.list().length, 1);
      await cache.clear();
      expect(await keep.readAsString(), 'unchanged');
    });

    test('corrupt payload cannot be served to another account', () async {
      await cache.put('A', 'k', [1, 2]);
      final a = (await root.list().single) as File;
      await cache.put('B', 'k', [3, 4]);
      final b =
          (await root.list().firstWhere((file) => file.path != a.path)) as File;
      await b.writeAsBytes(await a.readAsBytes());
      expect(await cache.get('B', 'k'), isNull);
      expect(cache.stats.diskErrors, 1);
      expect(await b.exists(), isFalse);
      expect(await cache.get('A', 'k'), [1, 2]);
    });

    test('large payload survives memory pressure and disk recovery', () async {
      await core.stop();
      await open(budget: 128 * 1024, memoryBytes: 128 * 1024);
      final bytes = Uint8List(72 * 1024)..last = 23;
      await cache.put('A', 'p', bytes);
      cache.trimMemory();
      final restored = await cache.get('A', 'p');
      expect(restored?.length, bytes.length);
      expect(restored?.last, 23);
      expect(cache.stats.diskEntries, 1);
      expect(cache.stats.memoryEntries, 1);
      await cache.clear();
      expect(await root.list().length, 0);
    });

    // Temporarily replace our private test directory with a plain file.
    // This also exercises failure recovery when running as administrator.
    Future<void> unavailable(Future<void> Function() run) async {
      final parked = await root.rename(temp.uri.resolve('parked').toFilePath());
      final blocker = File(root.path);
      try {
        await blocker.writeAsString('foreign');
        await run();
      } finally {
        await blocker.delete();
        await parked.rename(root.path);
      }
    }

    test('failed scope purge cannot revive a cached account after I/O recovery',
        () async {
      await cache.put('A', 'cover', [1]);
      await cache.put('B', 'cover', [2]);
      await unavailable(() async {
        await expectLater(
            cache.clearScope('A'), throwsA(isA<CacheCleanupException>()));
      });
      expect(await cache.get('A', 'cover'), isNull);
      expect(await cache.get('B', 'cover'), [2]);
      expect(cache.stats.diskEntries, 1);
      await cache.clearScope('A');
      await core.stop();
      await open();
      expect(await cache.get('A', 'cover'), isNull);
      expect(await cache.get('B', 'cover'), [2]);
    });

    test(
        'persistent outage bounds pending invalidations until an explicit reset',
        () async {
      await core.stop();
      await open(memoryBytes: 8, maxEntries: 1);
      await cache.put('A', 'cover', [1]);
      await unavailable(() async {
        await cache.put('A', 'cover', [2]);
        await cache.put('A', 'other', [3]);
      });
      expect(await cache.get('A', 'other'), [3]);
      expect(await cache.get('A', 'cover'), isNull);
      await cache.clear();
      await cache.put('A', 'cover', [4]);
      cache.trimMemory();
      expect(await cache.get('A', 'cover'), [4]);
    });

    test('memory fallback never returns a superseded file after eviction',
        () async {
      await core.stop();
      await open(memoryBytes: 8);
      await cache.put('A', 'cover', [1]);
      await cache.put('A', 'other', [3]);
      await unavailable(() async {
        await cache.put('A', 'cover', [2]);
        expect(await cache.get('A', 'cover'), [2]);
      });
      cache.trimMemory();
      expect(await cache.get('A', 'cover'), isNull);
      expect(await cache.get('A', 'other'), [3]);
      await cache.put('A', 'cover', [4]);
      cache.trimMemory();
      expect(await cache.get('A', 'cover'), [4]);
    });

    test(
        'unavailable directory degrades to memory and reports explicit cleanup failure',
        () async {
      await core.stop();
      await open(memoryBytes: 8);
      final blocker = File.fromUri(temp.uri.resolve('wired-cache-v1'));
      await blocker.writeAsString('foreign');
      await cache.put('A', 'k', [2]);
      expect(await cache.get('A', 'k'), [2]);
      expect(cache.stats.diskErrors, greaterThan(0));
      await expectLater(
          cache.clearScope('A'), throwsA(isA<CacheCleanupException>()));
      expect(await blocker.readAsString(), 'foreign');
    });
  });
}
