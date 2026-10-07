import 'dart:ui' as ui;
import 'package:flutter/scheduler.dart';

/// Same bounded low-latency scheduling hint used by Flutter route transitions.
/// It is released after motion settles; no synthetic frames or busy loops.
class LiquidMotionBudget {
  PerformanceModeRequestHandle? _handle;

  void setActive(bool active) {
    if (active) {
      _handle ??= SchedulerBinding.instance.requestPerformanceMode(
        ui.DartPerformanceMode.latency,
      );
    } else {
      dispose();
    }
  }

  void dispose() {
    _handle?.dispose();
    _handle = null;
  }
}
