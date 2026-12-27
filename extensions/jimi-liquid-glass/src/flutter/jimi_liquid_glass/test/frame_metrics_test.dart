// 测试阅读说明：本文件覆盖“frame_metrics_test”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:ui';

import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';

FrameTiming timing(int buildMs, int rasterMs, {int start = 1000000}) {
  return FrameTiming(
    vsyncStart: start,
    buildStart: start,
    buildFinish: start + buildMs * 1000,
    rasterStart: start + buildMs * 1000,
    rasterFinish: start + (buildMs + rasterMs) * 1000,
    rasterFinishWallTime: start + (buildMs + rasterMs) * 1000,
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('synthetic timings verify separate stage costs and bounded counts', () {
    final metrics = LiquidFrameMetrics();
    addTearDown(metrics.dispose);
    final initial = metrics.start(targetHz: 120, maxSamples: 3);
    expect(initial['sample_count'], 0);
    expect((initial['ui'] as Map)['p95_ms'], isNull);
    metrics.addTimingsForTest([
      timing(100, 100),
      timing(2, 10),
      timing(8, 3),
      timing(12, 9),
    ]);
    final summary = metrics.summary(stopRecording: true);
    expect(summary['active'], false);
    expect(summary['sample_count'], 3);
    expect(summary['total_sample_count'], 4);
    expect(summary['frame_budget_ms'], closeTo(8.333333, .000001));
    expect(summary['ui'], {
      'p50_ms': 8.0,
      'p90_ms': 12.0,
      'p95_ms': 12.0,
      'p99_ms': 12.0,
      'max_ms': 12.0,
      'over_budget_count': 1,
      'over_budget_percent': 100 / 3,
    });
    expect((summary['raster'] as Map)['p50_ms'], 9.0);
    expect((summary['raster'] as Map)['over_budget_count'], 2);
    metrics.addTimingsForTest([timing(99, 99)]);
    expect(metrics.summary()['total_sample_count'], 4);
    expect(metrics.start()['sample_count'], 0);
  });

  test('invalid arguments and lifecycle cleanup are explicit', () {
    final metrics = LiquidFrameMetrics();
    addTearDown(metrics.dispose);
    for (final target in [0.0, -1.0, double.nan, double.infinity, 241.0]) {
      expect(() => metrics.start(targetHz: target), throwsArgumentError);
    }
    expect(() => metrics.start(maxSamples: 0), throwsArgumentError);
    expect(() => metrics.start(maxSamples: 601), throwsArgumentError);
    metrics.start();
    metrics.didChangeAppLifecycleState(AppLifecycleState.paused);
    expect(metrics.summary()['active'], false);
    expect(metrics.summary()['stop_reason'], 'lifecycle_paused');
    metrics.dispose();
    expect(() => metrics.start(), throwsStateError);
  });

  test('budget boundary is strict and pre-start batches are excluded', () {
    final metrics = LiquidFrameMetrics();
    addTearDown(metrics.dispose);
    metrics.start(targetHz: 100);
    metrics.addTimingsForTest([
      timing(99, 99, start: 0),
      timing(10, 10),
      timing(11, 9),
    ]);
    final result = metrics.summary(stopRecording: true);
    expect(result['frame_budget_ms'], 10.0);
    expect(result['sample_count'], 2);
    expect((result['ui'] as Map)['over_budget_count'], 1);
    expect((result['ui'] as Map)['over_budget_percent'], 50.0);
    expect((result['raster'] as Map)['over_budget_count'], 0);
  });
}
