// 维护说明（职责与约束）
// 高级材质动效的参数和数学响应集中定义，供控件共享一致的弹性节奏。
// 调整曲线时需同时检查快速连续操作和反向手势，避免只优化单次正向播放。

import 'dart:math' as math;

import 'package:flutter/physics.dart';

/// Project tuning for the opt-in advanced material. These are not Apple
/// platform constants. The ordinary material keeps its existing motion path.
abstract final class AdvancedMotion {
  static const quick = Duration(milliseconds: 90);
  static const compact = Duration(milliseconds: 240);
  static const panel = Duration(milliseconds: 340);
  static const sharedElement = Duration(milliseconds: 420);
  static const pressScale = 0.98;
  static const maxDeformation = 0.03;
  static const velocityLimit = 8.0; // logical slots / second
  static const projectionSeconds = 0.13;
  static const overscrollLimit = 0.16; // logical slots

  static final restrained = SpringDescription.withDampingRatio(
    mass: 1,
    stiffness: 480,
    ratio: 1,
  );
  static final standard = SpringDescription.withDampingRatio(
    mass: 1,
    stiffness: 620,
    ratio: 0.86,
  );
  static final lively = SpringDescription.withDampingRatio(
    mass: 1,
    stiffness: 700,
    ratio: 0.74,
  );

  /// Identity inside the range; C1 continuous with finite displacement outside.
  static double rubberBand(
    double value,
    double min,
    double max, {
    double limit = overscrollLimit,
  }) {
    // 区间内保持手指位移；越界后指数压缩并渐近到 limit，调用者提供有序边界与正上限。
    if (value >= min && value <= max) return value;
    final edge = value < min ? min : max;
    final distance = value - edge;
    return edge +
        distance.sign * limit * (1 - math.exp(-distance.abs() / limit));
  }

  static double boundedVelocity(double velocity) =>
      velocity.isFinite ? velocity.clamp(-velocityLimit, velocityLimit) : 0;

  // 用受限速度预测落点再夹到槽位范围；空集合仍返回 0，是否存在可选页由调用者判断。
  static int snap(double position, double velocity, int count) =>
      (position + boundedVelocity(velocity) * projectionSeconds).round().clamp(
        0,
        math.max(count - 1, 0),
      );
}
