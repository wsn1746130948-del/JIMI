import 'dart:async';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';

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
    final mode = NativePerformanceMode(warmGlass: () async => shaderCalls++);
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
}
