// 维护说明（职责与约束）
// 收集帧构建／光栅耗时并生成有界统计，供定位实际掉帧而非凭设备型号猜测。
// 统计订阅应随诊断生命周期解除；保存样本需有上限，避免诊断本身变成长时间内存增长源。

import 'dart:collection';
import 'dart:ui';

import 'package:flutter/foundation.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter/widgets.dart';

/// Opt-in diagnostics for frames produced by the native Flutter client.
/// Build and raster costs are separate pipeline stages, not measured FPS.
class LiquidFrameMetrics with WidgetsBindingObserver {
  static const int maximumSamples = 600;
  final Queue<FrameTiming> _samples = Queue<FrameTiming>();
  bool _active = false;
  bool _disposed = false;
  int _capacity = 240;
  int _totalSamples = 0;
  int _startFrameTimestamp = 0;
  double _targetHz = 120;
  double? _displayHz;
  String? _stopReason;

  Map<String, dynamic> start({double targetHz = 120, int maxSamples = 240}) {
    // 诊断显式启动且限定前台；上限限制样本内存，显示器刷新率与目标预算分别报告。
    if (_disposed) throw StateError('Frame metrics have been disposed');
    if (!targetHz.isFinite || targetHz <= 0 || targetHz > 240) {
      throw ArgumentError.value(targetHz, 'target_hz', 'must be in (0, 240]');
    }
    if (maxSamples < 1 || maxSamples > maximumSamples) {
      throw ArgumentError.value(maxSamples, 'max_samples', 'must be 1..600');
    }
    final lifecycle = SchedulerBinding.instance.lifecycleState;
    if (lifecycle != null && lifecycle != AppLifecycleState.resumed) {
      throw StateError('Frame metrics require a resumed client');
    }
    stop(reason: 'reset');
    _samples.clear();
    _totalSamples = 0;
    _capacity = maxSamples;
    _targetHz = targetHz;
    _stopReason = null;
    // Timings can be delivered in delayed batches. Exclude frames already
    // started before this explicitly requested recording session.
    _startFrameTimestamp =
        SchedulerBinding.instance.currentSystemFrameTimeStamp.inMicroseconds;
    final views = PlatformDispatcher.instance.views;
    final refresh = views.isEmpty ? null : views.first.display.refreshRate;
    _displayHz = refresh != null && refresh.isFinite && refresh > 0
        ? refresh
        : null;
    _active = true;
    WidgetsBinding.instance.addObserver(this);
    SchedulerBinding.instance.addTimingsCallback(_onTimings);
    debugPrint(
      'JIMI frame metrics started: target=$_targetHz Hz, '
      'budget=${1000 / _targetHz} ms, max_samples=$_capacity, samples=0',
    );
    return summary();
  }

  void _onTimings(List<FrameTiming> timings) {
    // 引擎批量晚送的旧帧按开始时间过滤；只保存最近 capacity 条，不将记录总数当作当前样本数。
    if (!_active) return;
    for (final timing in timings) {
      if (timing.timestampInMicroseconds(FramePhase.vsyncStart) <=
          _startFrameTimestamp) {
        continue;
      }
      _samples.addLast(timing);
      _totalSamples++;
      if (_samples.length > _capacity) _samples.removeFirst();
    }
  }

  /// Accept synthetic timings only in tests; production samples use Flutter.
  @visibleForTesting
  void addTimingsForTest(List<FrameTiming> timings) => _onTimings(timings);

  Map<String, dynamic> summary({bool stopRecording = false}) {
    if (stopRecording) stop();
    final budget = 1000 / _targetHz;
    return <String, dynamic>{
      'source': 'flutter_frame_timing',
      'active': _active,
      'target_hz': _targetHz,
      'frame_budget_ms': budget,
      'display_refresh_hz': _displayHz,
      'sample_count': _samples.length,
      'total_sample_count': _totalSamples,
      'max_samples': _capacity,
      'stop_reason': _stopReason,
      'percentile_method': 'nearest_rank',
      'ui': _stage(_samples.map((t) => t.buildDuration), budget),
      'raster': _stage(_samples.map((t) => t.rasterDuration), budget),
    };
  }

  static Map<String, dynamic> _stage(
    Iterable<Duration> durations,
    double budget,
  ) {
    // build/raster 分别计算最近邻秩分位数和超预算比例；这些是耗时统计，不是实测显示 FPS。
    final values = durations.map((d) => d.inMicroseconds / 1000).toList()
      ..sort();
    double? percentile(double p) =>
        values.isEmpty ? null : values[(values.length * p).ceil() - 1];
    final over = values.where((value) => value > budget).length;
    return <String, dynamic>{
      'p50_ms': percentile(.50),
      'p90_ms': percentile(.90),
      'p95_ms': percentile(.95),
      'p99_ms': percentile(.99),
      'max_ms': values.isEmpty ? null : values.last,
      'over_budget_count': over,
      'over_budget_percent': values.isEmpty ? 0.0 : 100 * over / values.length,
    };
  }

  void stop({String reason = 'requested'}) {
    if (!_active) return;
    SchedulerBinding.instance.removeTimingsCallback(_onTimings);
    WidgetsBinding.instance.removeObserver(this);
    _active = false;
    _stopReason = reason;
    debugPrint(
      'JIMI frame metrics stopped: reason=$reason, '
      'samples=${_samples.length}, total_samples=$_totalSamples',
    );
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed)
      stop(reason: 'lifecycle_${state.name}');
  }

  void dispose() {
    stop(reason: 'disposed');
    _samples.clear();
    _totalSamples = 0;
    _disposed = true;
  }
}
