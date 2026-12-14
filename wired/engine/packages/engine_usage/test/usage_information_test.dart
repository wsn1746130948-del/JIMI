import 'dart:async';

import 'package:engine_core/engine_core.dart';
import 'package:engine_usage/engine_usage.dart';
import 'package:fake_async/fake_async.dart';
import 'package:test/test.dart';

class TestSource implements UsagePlatformAdapter {
  bool granted = true;
  bool settingsAvailable = true;
  int probes = 0, reads = 0;
  Future<UsageSnapshot> Function()? query;

  @override
  Future<bool> hasAccess() async {
    probes++;
    return granted;
  }

  @override
  Future<bool> openSettings() async => settingsAvailable;

  @override
  Future<UsageSnapshot> readRecent() async {
    reads++;
    return query == null ? sample : await query!();
  }
}

// Synthetic data for this test adapter only. The Android provider never reads it.
UsageSnapshot get sample => UsageSnapshot(startMs: 1, endMs: 2, apps: [
      AppUsage(packageName: 'org.krita', label: 'Paint', foregroundMs: 35),
      AppUsage(packageName: 'org.krita', foregroundMs: 35),
      AppUsage(packageName: 'test.hidden.tool', foregroundMs: 12),
      AppUsage(packageName: 'com.android.systemui', foregroundMs: 99),
    ]);

Future<EngineCore> engineWith(UsagePlatformAdapter adapter) async {
  final core = EngineCore()..register(EngineUsageModule(adapter: adapter));
  await core.start();
  return core;
}

void main() {
  test(
      'registration supplies a capability; only a visible manual refresh reads',
      () async {
    final adapter = TestSource()..granted = false;
    final core = await engineWith(adapter);
    final session = core.service<UsageInformation>().openSession();
    expect(adapter.probes, 0);
    await session.refresh();
    await session.setForeground(true);
    expect(session.state.access, UsageAccess.denied);
    await session.refresh();
    expect(adapter.reads, 0);
    adapter.granted = true;
    await session.checkAccess();
    expect(session.state.access, UsageAccess.granted);
    expect(session.state.report, isNull);
    expect(adapter.reads, 0);
    final notified = session.changes.firstWhere((s) => s.report != null);
    await session.refresh();
    final report = (await notified).report!;
    expect(report.totalForegroundMs, 47);
    expect(report.categories.single.category, UsageCategory.drawing);
    expect(report.categories.single.apps.single.label, 'Paint');
    expect(report.unmatchedApps.single.foregroundMs, 12);
    expect(report.visibleApps.clear, throwsUnsupportedError);
    expect(adapter.reads, 1);
    await session.setForeground(false);
    expect(session.state.report, isNull);
    await session.refresh();
    expect(adapter.reads, 1);
    await core.stop();
  });

  test('paused observers never receive a report cleared before delivery',
      () async {
    final core = await engineWith(TestSource());
    final session = core.service<UsageInformation>().openSession();
    await session.setForeground(true);
    final updates = <UsageState>[];
    final sub = session.changes.listen(updates.add)..pause();
    await session.refresh();
    final revision = session.state.revision;
    session.clear();
    expect(session.state.notice, UsageNotice.cleared);
    expect(session.state.revision, greaterThan(revision));
    final cleared = Completer<void>();
    sub.onData((state) {
      updates.add(state);
      if (state.notice == UsageNotice.cleared && !cleared.isCompleted) {
        cleared.complete();
      }
    });
    sub.resume();
    await cleared.future;
    expect(updates.where((s) => s.report != null), isEmpty);
    await sub.cancel();
    await core.stop();
  });

  test('hiding then reopening a session discards an outstanding manual read',
      () async {
    final started = Completer<void>();
    final reply = Completer<UsageSnapshot>();
    final adapter = TestSource()
      ..query = () {
        started.complete();
        return reply.future;
      };
    final core = await engineWith(adapter);
    final session = core.service<UsageInformation>().openSession();
    await session.setForeground(true);
    final pending = session.refresh();
    await started.future;
    await session.refresh();
    expect(adapter.reads, 1);
    await session.setForeground(false);
    await session.setForeground(true);
    reply.complete(sample);
    await pending;
    expect(session.state.report, isNull);
    expect(session.state.reading, isFalse);
    expect(session.state.access, UsageAccess.granted);
    await core.stop();
  });

  test('denial observed by any session clears every active consumer', () async {
    final source = TestSource();
    final core = await engineWith(source);
    final information = core.service<UsageInformation>();
    final first = information.openSession();
    final second = information.openSession();
    await first.setForeground(true);
    await first.refresh();
    expect(first.state.report, isNotNull);
    await second.setForeground(true);
    source.query = () async => throw const UsageAccessDenied();
    await second.refresh();
    expect(first.state.access, UsageAccess.denied);
    expect(first.state.report, isNull);
    expect(second.state.access, UsageAccess.denied);
    await core.stop();
  });

  test('recheck after query discards snapshot if grant changed during query',
      () async {
    final source = TestSource();
    source.query = () async {
      source.granted = false;
      return sample;
    };
    final core = await engineWith(source);
    final session = core.service<UsageInformation>().openSession();
    await session.setForeground(true);
    await session.refresh();
    expect(session.state.access, UsageAccess.denied);
    expect(session.state.report, isNull);
    expect(source.probes, 3);
    await core.stop();
  });

  test('visible result guard checks only authorization and stops on denial',
      () {
    fakeAsync((clock) {
      final source = TestSource();
      final core = EngineCore()..register(EngineUsageModule(adapter: source));
      core.start();
      clock.flushMicrotasks();
      final session = core.service<UsageInformation>().openSession();
      session.setForeground(true);
      clock.flushMicrotasks();
      clock.elapse(const Duration(minutes: 1));
      expect(source.probes, 1);
      expect(source.reads, 0);
      session.refresh();
      clock.flushMicrotasks();
      final probesAfterRead = source.probes;
      clock.elapse(const Duration(seconds: 3));
      expect(source.probes, probesAfterRead + 1);
      source.granted = false;
      clock.elapse(const Duration(seconds: 3));
      expect(session.state.access, UsageAccess.denied);
      expect(session.state.report, isNull);
      clock.elapse(const Duration(minutes: 1));
      expect(source.probes, probesAfterRead + 2);
      expect(source.reads, 1);
      core.stop();
      clock.flushMicrotasks();
    });
  });

  test('settings failure and unavailable adapter publish recoverable states',
      () async {
    final source = TestSource()..settingsAvailable = false;
    final core = await engineWith(source);
    final session = core.service<UsageInformation>().openSession();
    await session.setForeground(true);
    await session.openSettings();
    expect(session.state.access, UsageAccess.unavailable);
    expect(session.state.notice, UsageNotice.settingsUnavailable);
    await session.checkAccess();
    expect(session.state.access, UsageAccess.granted);
    source.query = () async => throw StateError('Missing service');
    await session.refresh();
    expect(session.state.access, UsageAccess.unavailable);
    expect(session.state.report, isNull);
    await core.stop();
    final other = EngineCore()..register(EngineUsageModule());
    await other.start();
    final noPlatform = other.service<UsageInformation>().openSession();
    await noPlatform.setForeground(true);
    expect(noPlatform.state.access, UsageAccess.unavailable);
    await other.stop();
  });

  test(
      'stopping retires capability, clears reports, cancels late reads and restarts',
      () async {
    final source = TestSource();
    final core = await engineWith(source);
    final firstProvider = core.service<UsageInformation>();
    final old = firstProvider.openSession();
    final started = Completer<void>();
    final reply = Completer<UsageSnapshot>();
    await old.setForeground(true);
    await old.refresh();
    expect(old.state.report, isNotNull);
    source.query = () {
      started.complete();
      return reply.future;
    };
    final pending = old.refresh();
    await started.future;
    final streamDone = old.changes.drain<void>();
    await core.stop();
    expect(old.state.report, isNull);
    expect(firstProvider.openSession, throwsStateError);
    reply.complete(sample);
    await pending;
    await streamDone;
    expect(old.state.report, isNull);
    await core.start();
    final newSession = core.service<UsageInformation>().openSession();
    await newSession.setForeground(true);
    expect(newSession.state.report, isNull);
    expect(source.reads, 2);
    await core.stop();
  });
}
