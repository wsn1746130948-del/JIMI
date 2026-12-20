// 维护说明（职责与约束）
// 协调运动期间的材质工作量；参数改变只影响渲染安排，不负责页面导航和网络状态。
// 修改预算时验证静止、拖动、页面切换三种状态，避免运动结束后的材质不能恢复。

import 'dart:ui' as ui;
import 'package:flutter/scheduler.dart';

/// Same bounded low-latency scheduling hint used by Flutter route transitions.
/// It is released after motion settles; no synthetic frames or busy loops.
class LiquidMotionBudget {
  PerformanceModeRequestHandle? _handle;
  bool _active = false;
  void Function(Object, bool)? _reportMotion;

  // Only scene transitions attach the speech hint. A static button press can
  // still use the Dart performance budget without affecting audio synthesis.
  void reportMotionTo(void Function(Object, bool)? reporter) {
    if (_reportMotion == reporter) return;
    if (_active) _reportMotion?.call(this, false);
    _reportMotion = reporter;
    if (_active) _reportMotion?.call(this, true);
  }

  void setActive(bool active) {
    // 租约仅影响 Dart 调度优先级，不自行创建 ticker；停止动画后必须释放，避免长期偏向交互工作。
    if (active) {
      _handle ??= SchedulerBinding.instance.requestPerformanceMode(
        ui.DartPerformanceMode.latency,
      );
      if (!_active) {
        _active = true;
        _reportMotion?.call(this, true);
      }
    } else {
      dispose();
    }
  }

  void dispose() {
    if (_active) _reportMotion?.call(this, false);
    _active = false;
    _handle?.dispose();
    _handle = null;
  }
}
