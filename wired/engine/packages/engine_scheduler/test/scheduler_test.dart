import 'dart:async';
import 'dart:isolate';

import 'package:engine_core/engine_core.dart';
import 'package:engine_scheduler/engine_scheduler.dart';
import 'package:fake_async/fake_async.dart';
import 'package:test/test.dart';

int worker() => Isolate.current.hashCode;
Matcher cancelled(CancelReason reason) =>
    throwsA(isA<WorkCancelled>().having((e) => e.reason, 'reason', reason));

void main() {
  test(
      'deadlines include queue time and abort live work without freeing its slot early',
      () {
    fakeAsync((time) {
      final standalone = EngineCore()
        ..register(SchedulerModule(concurrency: 1));
      standalone.start();
      time.flushMicrotasks();
      final pool = standalone.service<WorkScheduler>();
      final gate = Completer<int>();
      final reasons = <CancelReason>[];
      var aborted = 0;
      int failWithReason(Object error) {
        reasons.add((error as WorkCancelled).reason);
        return -1;
      }

      pool.run<int>('live', (token) {
        token.onCancel(() => aborted++);
        return gate.future;
      }, timeout: const Duration(seconds: 2)).catchError(failWithReason);
      pool
          .run<int>('wait', (_) => fail('queued job ran'),
              timeout: const Duration(seconds: 1))
          .catchError(failWithReason);
      time.elapse(const Duration(milliseconds: 1100));
      expect(pool.queued, 0);
      expect(aborted, 0);
      time.elapse(const Duration(seconds: 1));
      expect(aborted, 1);
      expect(reasons, [CancelReason.timeout, CancelReason.timeout]);
      expect(pool.running, 1);
      gate.complete(7);
      time.flushMicrotasks();
      expect(pool.running, 0);
      expect(time.nonPeriodicTimerCount, 0);
      standalone.stop();
      time.flushMicrotasks();
    });
  });
  late EngineCore core;
  late WorkScheduler jobs;
  setUp(() async {
    core = EngineCore()
      ..register(SchedulerModule(concurrency: 2, prefetch: 1, maxQueued: 3));
    await core.start();
    jobs = core.service<WorkScheduler>();
  });
  tearDown(() => core.stop());

  test('FIFO per priority, reserve capacity for a foreground tap', () async {
    final order = <int>[];
    final hold = Completer<void>();
    final a =
        jobs.run('tabs', (_) => hold.future, priority: WorkPriority.prefetch);
    final b =
        jobs.run('tabs', (_) => order.add(4), priority: WorkPriority.prefetch);
    final c = jobs.run('tabs', (_) => hold.future);
    final d = jobs.run('tabs', (_) => order.add(2));
    final e = jobs.run('tabs', (_) => order.add(1),
        priority: WorkPriority.interactive);
    expect(jobs.running, 2);
    expect(jobs.queued, 3);
    hold.complete();
    await Future.wait([a, b, c, d, e]);
    expect(order, [1, 2, 4]);
  });

  test('latest work wins but older IO still consumes a slot', () async {
    final slow = Completer<int>();
    final started = Completer<void>();
    jobs.setLimits(concurrency: 1, prefetch: 1);
    var aborts = 0;
    final old = jobs.run<int>('A', (token) {
      token.onCancel(() => throw StateError('aborting'));
      token.onCancel(() => aborts++);
      started.complete();
      return slow.future;
    }, key: 'query');
    await started.future;
    final obsolete = expectLater(old, cancelled(CancelReason.replaced));
    final now = jobs.run('A', (_) => 2, key: 'query');
    await obsolete;
    expect(aborts, 1);
    expect(jobs.queued, 1);
    slow.complete(1);
    expect(await now, 2);
  });

  test('account cancellation drops queued requests only for its scope',
      () async {
    jobs.setForeground(false);
    final old = jobs.run('old', (_) => fail('old'), key: 'cover');
    final fresh = jobs.run('new', (_) => 9, key: 'cover');
    final rejected = expectLater(old, cancelled(CancelReason.scope));
    jobs.cancelScope('old');
    await rejected;
    jobs.setForeground(true);
    expect(await fresh, 9);
  });

  test('cancel prefetch in background, never queue hidden work', () async {
    jobs.setInteracting(true);
    final before =
        jobs.run('preview', (_) => 4, priority: WorkPriority.prefetch);
    expect(await jobs.run('tap', (_) => 5), 5);
    final rejected = expectLater(before, cancelled(CancelReason.background));
    jobs.setForeground(false);
    await rejected;
    await expectLater(jobs.run('a', (_) => 2, priority: WorkPriority.prefetch),
        cancelled(CancelReason.background));
    jobs.setForeground(true);
    jobs.setInteracting(false);
    jobs.setLimits(concurrency: 1, prefetch: 0);
    await expectLater(jobs.run('a', (_) => 2, priority: WorkPriority.prefetch),
        cancelled(CancelReason.pressure));
  });

  test('interactive work evicts a queued speculative load on overflow',
      () async {
    jobs.setInteracting(true);
    final pending = List.generate(
        3, (i) => jobs.run('p', (_) => i, priority: WorkPriority.prefetch));
    final dropped = expectLater(pending.last, cancelled(CancelReason.overflow));
    await expectLater(jobs.run('p', (_) => 9, priority: WorkPriority.prefetch),
        cancelled(CancelReason.overflow));
    expect(await jobs.run('tap', (_) => 42, priority: WorkPriority.interactive),
        42);
    await dropped;
    jobs.setInteracting(false);
    expect(await Future.wait(pending.take(2)), [0, 1]);
  });

  test('exceptions release capacity and compute is off the caller isolate',
      () async {
    await expectLater(
        jobs.run('a', (_) => throw StateError('fail')), throwsStateError);
    expect(await jobs.compute('json', worker), isNot(Isolate.current.hashCode));
  });

  test('shutdown triggers cancellation and waits for running cleanup',
      () async {
    final started = Completer<void>();
    final release = Completer<void>();
    final operation = jobs.run('a', (ticket) {
      ticket.onCancel(release.complete);
      started.complete();
      return release.future;
    });
    await started.future;
    final cancelledTask =
        expectLater(operation, cancelled(CancelReason.shutdown));
    await core.stop();
    await cancelledTask;
    expect(jobs.running, 0);
    expect(() => jobs.run('no', (_) => 1), throwsStateError);
    await core.start();
    expect(core.service<WorkScheduler>(), isNot(same(jobs)));
  });

  test('cancellation reentry cannot start two replacements for the same key',
      () async {
    final ready = Completer<void>();
    final release = Completer<int>();
    late Future<int> newest;
    final old = jobs.run<int>('view', (t) {
      t.onCancel(() {
        newest = jobs.run('view', (_) => 3, key: 'q');
        release.complete(1);
      });
      ready.complete();
      return release.future;
    }, key: 'q');
    await ready.future;
    final oldDone = expectLater(old, cancelled(CancelReason.replaced));
    final middle = jobs.run<int>('view', (_) => fail('obsolete job'), key: 'q');
    await expectLater(middle, cancelled(CancelReason.replaced));
    await oldDone;
    expect(await newest, 3);
  });

  test('stuck adapters surface a bounded shutdown error', () {
    fakeAsync((time) {
      final other = EngineCore()..register(SchedulerModule());
      other.start();
      time.flushMicrotasks();
      final hung = Completer<void>();
      other.service<WorkScheduler>().run('one', (_) => hung.future).ignore();
      time.flushMicrotasks();
      Object? error;
      other.stop().catchError((Object e) {
        error = e;
      });
      time.elapse(const Duration(seconds: 6));
      expect(error, isA<EngineException>());
      expect(other.state, EngineState.idle);
      hung.complete();
      time.flushMicrotasks();
    });
  });
}
