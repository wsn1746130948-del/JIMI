import 'dart:ui' show FrameTiming;

import 'package:flutter/widgets.dart';

import 'engine_adaptive.dart';

/// Optional Flutter adapter. Multi-view hosts should supply the refresh rate
/// of their own view or an explicit rendering target.
final class FlutterBudgetSource
    with WidgetsBindingObserver
    implements BudgetSource {
  FlutterBudgetSource({this.targetHz});
  final double Function()? targetHz;
  AdaptiveBudget? _budget;
  bool _listening = false;

  @override
  void attach(AdaptiveBudget budget) {
    if (_budget != null) throw StateError('Already attached');
    _budget = budget;
    final binding = WidgetsBinding.instance;
    binding.addObserver(this);
    didChangeMetrics();
    didChangeAppLifecycleState(
      binding.lifecycleState ?? AppLifecycleState.resumed,
    );
  }

  @override
  void didChangeMetrics() {
    final hz =
        targetHz?.call() ??
        WidgetsBinding
            .instance
            .platformDispatcher
            .implicitView
            ?.display
            .refreshRate;
    if (hz != null && hz.isFinite && hz > 0 && hz <= 1000) {
      _budget?.setRefreshRate(hz);
    }
  }

  void _listen(bool enabled) {
    if (_listening == enabled) return;
    _listening = enabled;
    if (enabled) {
      WidgetsBinding.instance.addTimingsCallback(_frames);
    } else {
      WidgetsBinding.instance.removeTimingsCallback(_frames);
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    // An engine first attached during a focus change can start inactive
    // and still be visible (for example a system dialog or split screen).
    if (_budget == null) return;
    final visible =
        state == AppLifecycleState.resumed ||
        state == AppLifecycleState.inactive;
    _budget!.setForeground(visible);
    _listen(visible);
  }

  @override
  void didHaveMemoryPressure() => _budget?.memoryPressure();

  void _frames(List<FrameTiming> timings) {
    final budget = _budget;
    if (!_listening || budget == null) return;
    didChangeMetrics();
    for (final frame in timings) {
      budget.record(build: frame.buildDuration, raster: frame.rasterDuration);
    }
  }

  @override
  void detach() {
    if (_budget == null) return;
    _listen(false);
    WidgetsBinding.instance.removeObserver(this);
    _budget = null;
  }
}
