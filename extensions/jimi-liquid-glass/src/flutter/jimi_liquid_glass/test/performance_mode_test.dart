// 测试阅读说明：本文件覆盖“性能模式状态和预热边界”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:async';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:jimi_liquid_glass/src/performance_mode.dart'
    show warmLiquidMaterialPipelines;

void main() {
  const channel = MethodChannel('jimi/liquid_glass/performance');

  testWidgets('all-theme foreground preference is idle and lifecycle bounded', (
    tester,
  ) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    final requests = <bool>[];
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, (
      call,
    ) async {
      requests.add((call.arguments as Map)['active'] as bool);
      return null;
    });
    addTearDown(
      () => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
        channel,
        null,
      ),
    );
    var shaderCalls = 0;
    final mode = NativePerformanceMode(
      warmGlass: () async => shaderCalls++,
      warmMaterials: (_) async {},
    );
    addTearDown(mode.dispose);
    mode.didChangeAppLifecycleState(AppLifecycleState.resumed);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pumpAndSettle();
    final result = mode.setEnabled(true);
    expect(result['active'], true);
    expect(shaderCalls, 0); // Classic/minimal themes need no glass shader work.
    expect(
      SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
      ui.DartPerformanceMode.latency,
    );
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    expect(requests, [true]);
    for (var i = 0; i < 5; i++) {
      mode.setEnabled(true);
    }
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    expect(requests, [true]);
    expect(tester.binding.transientCallbackCount, 0);
    expect(tester.binding.hasScheduledFrame, false);

    mode.didChangeAppLifecycleState(AppLifecycleState.inactive);
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    expect(requests, [true, false]);
    expect(
      SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
      isNull,
    );
    mode.didChangeAppLifecycleState(AppLifecycleState.paused);
    mode.didChangeAppLifecycleState(AppLifecycleState.hidden);
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    expect(requests, [true, false]);
    mode.didChangeAppLifecycleState(AppLifecycleState.resumed);
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    expect(requests, [true, false, true]);
    mode.setEnabled(false);
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    expect(requests, [true, false, true, false]);
    mode.didChangeAppLifecycleState(AppLifecycleState.paused);
    mode.didChangeAppLifecycleState(AppLifecycleState.resumed);
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    expect(requests, [true, false, true, false]);
    expect(tester.binding.transientCallbackCount, 0);
    expect(tester.binding.hasScheduledFrame, false);
    mode.dispose();
    expect(() => mode.setEnabled(true), throwsStateError);

    // Keep Android-channel cases in one FakeAsync zone: the static window
    // queue intentionally lives across service/route changes in the real app.
    requests.clear();
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, (
      call,
    ) async {
      requests.add((call.arguments as Map)['active'] as bool);
      throw MissingPluginException('optional refresh preference');
    });
    final first = NativePerformanceMode();
    final second = NativePerformanceMode();
    addTearDown(first.dispose);
    addTearDown(second.dispose);
    first.didChangeAppLifecycleState(AppLifecycleState.resumed);
    second.didChangeAppLifecycleState(AppLifecycleState.resumed);
    first.setEnabled(true);
    second.setEnabled(true);
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    expect(requests, [true]);
    first.dispose();
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    expect(requests, [true]);
    expect(
      SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
      ui.DartPerformanceMode.latency,
    );
    second.dispose();
    await tester.runAsync(() => Future<void>.delayed(Duration.zero));
    expect(requests, [true, false]);
    expect(
      SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
      isNull,
    );
    expect(tester.binding.transientCallbackCount, 0);
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('optional warm-up runs once and never delays the toggle', (
    tester,
  ) async {
    var shaderCalls = 0;
    final shader = Completer<void>();
    final mode = NativePerformanceMode(
      warmGlass: () {
        shaderCalls++;
        return shader.future;
      },
      warmMaterials: (_) async {},
    );
    addTearDown(mode.dispose);
    mode.didChangeAppLifecycleState(AppLifecycleState.paused);
    expect(mode.setEnabled(true, warmGlass: true)['active'], false);
    expect(shaderCalls, 0);
    mode.didChangeAppLifecycleState(AppLifecycleState.resumed);
    expect(shaderCalls, 1);
    expect(shader.isCompleted, false);
    expect(mode.setEnabled(true, warmGlass: true)['warm_started'], true);
    mode.setEnabled(false);
    mode.setEnabled(true, warmGlass: true);
    expect(shaderCalls, 1);
    shader.completeError(UnsupportedError('old renderer'));
    await tester.pump();
    expect(mode.setEnabled(true)['active'], true);
    mode.dispose();
    expect(
      SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
      isNull,
    );
    expect(tester.binding.transientCallbackCount, 0);
  });

  testWidgets(
    'pending material work is cancelled on background and latest foreground resumes',
    (tester) async {
      final capability = Completer<dynamic>();
      var probes = 0;
      final continuations = <bool Function()>[];
      final jobs = <Completer<void>>[];
      final mode = NativePerformanceMode(
        warmGlass: () {
          probes++;
          return capability.future;
        },
        warmMaterials: (current) {
          continuations.add(current);
          final job = Completer<void>();
          jobs.add(job);
          return job.future;
        },
      );
      addTearDown(mode.dispose);
      mode.didChangeAppLifecycleState(AppLifecycleState.resumed);
      mode.setEnabled(true, warmGlass: true);
      mode.didChangeAppLifecycleState(AppLifecycleState.paused);
      capability.complete({'available': true});
      await tester.pump();
      expect(
        jobs,
        isEmpty,
      ); // No raster submission after suspended capability I/O.
      mode.didChangeAppLifecycleState(AppLifecycleState.resumed);
      expect(jobs, hasLength(1));
      expect(continuations.single(), true);
      mode.setEnabled(false);
      expect(continuations.single(), false);
      jobs.single.complete();
      await tester.pump();
      expect(mode.setEnabled(true, warmGlass: true)['warm_complete'], false);
      expect(jobs, hasLength(2));
      expect(probes, 1); // Successfully loaded programs are not reloaded.
      jobs.last.complete();
      await tester.pump();
      expect(mode.setEnabled(true, warmGlass: true)['warm_complete'], true);
      mode.didChangeAppLifecycleState(AppLifecycleState.paused);
      mode.didChangeAppLifecycleState(AppLifecycleState.resumed);
      expect(jobs, hasLength(2));
      expect(tester.binding.transientCallbackCount, 0);
      mode.dispose();
      expect(continuations.last(), false);
    },
  );

  testWidgets(
    'failed capability never retries continuously or renders unsupported glass',
    (tester) async {
      var probes = 0;
      var draws = 0;
      final mode = NativePerformanceMode(
        warmGlass: () async {
          probes++;
          return {'available': false};
        },
        warmMaterials: (_) async {
          draws++;
        },
      );
      addTearDown(mode.dispose);
      mode.didChangeAppLifecycleState(AppLifecycleState.resumed);
      mode.setEnabled(true, warmGlass: true);
      await tester.pump();
      for (var i = 0; i < 8; i++) {
        mode.setEnabled(true, warmGlass: true);
      }
      await tester.pump();
      expect(probes, 1);
      expect(draws, 0);
      mode.setEnabled(false);
      mode.setEnabled(true, warmGlass: true);
      await tester.pump();
      expect(probes, 2); // A new explicit activation may recover a renderer.
      expect(draws, 0);
      expect(tester.binding.transientCallbackCount, 0);
      mode.dispose();
    },
  );

  testWidgets(
    'bounded material pipeline submits real GPU draws without an idle animation',
    (tester) async {
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pumpAndSettle();
      final capabilities = await tester.runAsync(
        () => LiquidProgram.capabilities(),
      );
      expect(capabilities?['available'], true);
      await tester.runAsync(() => warmLiquidMaterialPipelines(() => true));
      await tester.pumpAndSettle();
      expect(tester.binding.transientCallbackCount, 0);
      expect(tester.binding.hasScheduledFrame, false);
      expect(tester.takeException(), isNull);
    },
  );
}
