import 'dart:async';

import 'package:engine_core/engine_core.dart';

/// Budgets are hints to the host. No renderer, cache, scheduler or system
/// setting is touched by this module.
enum BudgetLevel {
  full(1, 4, 2, 1),
  balanced(.78, 3, 1, .5),
  economy(.55, 2, 0, .25);

  const BudgetLevel(
    this.sampleScale,
    this.concurrency,
    this.prefetch,
    this.cacheFraction,
  );
  final double sampleScale, cacheFraction;
  final int concurrency, prefetch;
}

typedef BudgetState = ({BudgetLevel level, bool foreground, int pressureCount});

typedef FrameWindow =
    ({
      int samples,
      int missed,
      double refreshHz,
      Duration worstBuild,
      Duration worstRaster,
    });

/// A source must stop all registrations on detach, including partial startup.
abstract interface class BudgetSource {
  void attach(AdaptiveBudget budget);
  void detach();
}

final class AdaptiveModule extends EngineModule {
  AdaptiveModule({
    this.createSource,
    this.refreshHz = 60,
    this.windowSize = 30,
  });
  final BudgetSource Function()? createSource;
  final double refreshHz;
  final int windowSize;
  BudgetSource? _source;
  AdaptiveBudget? _budget;

  @override
  String get id => 'engine_adaptive';
  @override
  Version get version => Version(0, 1, 0);
  @override
  VersionConstraint get supportedCore => VersionConstraint.parse('^0.1.0');
  @override
  void start(EngineContext context) {
    final budget = _budget = AdaptiveBudget._(windowSize, refreshHz);
    context.provide<AdaptiveBudget>(budget);
    _source = createSource?.call();
    _source?.attach(budget);
  }

  @override
  void stop() {
    try {
      _source?.detach();
    } finally {
      _source = null;
      _budget?._dispose();
      _budget = null;
    }
  }
}

/// No polling. One aggregate per window and one notification per policy
/// change. Build and raster overlap, so each is compared separately.
final class AdaptiveBudget {
  AdaptiveBudget._(this.windowSize, double refreshHz) {
    if (windowSize < 1) throw ArgumentError.value(windowSize, 'windowSize');
    setRefreshRate(refreshHz);
  }
  final int windowSize;
  final _events = StreamController<BudgetState>.broadcast();
  bool _foreground = true, _closed = false, _lowPower = false;
  int _pressure = 0, _step = 0, _bad = 0, _good = 0;
  int _count = 0, _misses = 0, _maxBuild = 0, _maxRaster = 0;
  double _hz = 0, _windowHz = 0, _frameMicros = 0;
  FrameWindow? _last;

  Stream<BudgetState> get changes => _events.stream;
  BudgetLevel get level =>
      _lowPower ? BudgetLevel.economy : BudgetLevel.values[_step];
  BudgetState get state => (
    level: level,
    foreground: _foreground,
    pressureCount: _pressure,
  );
  FrameWindow? get lastWindow => _last;
  double get refreshHz => _hz;
  bool get lowPower => _lowPower;

  void setRefreshRate(double hz) {
    _checkOpen();
    if (!hz.isFinite || hz <= 0 || hz > 1000) {
      throw ArgumentError.value(hz, 'hz');
    }
    if (_hz == hz) return;
    _hz = hz;
    // Durations are reported as integer microseconds (16,667 at 60 Hz).
    _frameMicros = (1000000 / hz).ceilToDouble();
    // Drivers can alternate nominal and fractional rates in successive
    // batches. Compare to a fixed reference so a genuine drift still resets.
    if (_windowHz > 0 && (hz - _windowHz).abs() < _windowHz * .002) return;
    _windowHz = hz;
    _reset();
  }

  void setForeground(bool value) {
    _checkOpen();
    if (_foreground == value) return;
    _foreground = value;
    _reset();
    _events.add(state);
  }

  /// An application or platform adapter may request a conservative ceiling.
  void setLowPower(bool value) {
    _checkOpen();
    if (_lowPower == value) return;
    _lowPower = value;
    _reset();
    _events.add(state);
  }

  void memoryPressure() {
    _checkOpen();
    _pressure++;
    _step = BudgetLevel.economy.index;
    _reset();
    // Each signal must reach cache owners even at the smallest budget.
    _events.add(state);
  }

  void record({required Duration build, required Duration raster}) {
    _checkOpen();
    if (!_foreground || build.isNegative || raster.isNegative) return;
    final ui = build.inMicroseconds;
    final gpu = raster.inMicroseconds;
    if (ui > _maxBuild) _maxBuild = ui;
    if (gpu > _maxRaster) _maxRaster = gpu;
    if (ui > _frameMicros || gpu > _frameMicros) _misses++;
    if (++_count < windowSize) return;
    _last = (
      samples: _count,
      missed: _misses,
      refreshHz: _hz,
      worstBuild: Duration(microseconds: _maxBuild),
      worstRaster: Duration(microseconds: _maxRaster),
    );
    final fraction = _misses / _count;
    _count = _misses = _maxBuild = _maxRaster = 0;
    _bad = fraction >= .2 ? _bad + 1 : 0;
    _good = fraction <= .04 ? _good + 1 : 0;
    final before = level;
    if (fraction >= .5 || _bad >= 2) {
      if (_step < BudgetLevel.economy.index) _step++;
      _bad = 0;
    } else if (_good >= 4) {
      if (_step > 0) _step--;
      _good = 0;
    }
    if (level != before) _events.add(state);
  }

  void _reset() {
    _count = _misses = _maxBuild = _maxRaster = _good = _bad = 0;
    _last = null;
  }

  void _checkOpen() {
    if (_closed) throw StateError('Adaptive budget stopped');
  }

  void _dispose() {
    _closed = true;
    unawaited(_events.close());
  }
}
