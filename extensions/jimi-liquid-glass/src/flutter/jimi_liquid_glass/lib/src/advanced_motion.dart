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
    if (value >= min && value <= max) return value;
    final edge = value < min ? min : max;
    final distance = value - edge;
    return edge +
        distance.sign * limit * (1 - math.exp(-distance.abs() / limit));
  }

  static double boundedVelocity(double velocity) =>
      velocity.isFinite ? velocity.clamp(-velocityLimit, velocityLimit) : 0;

  static int snap(double position, double velocity, int count) =>
      (position + boundedVelocity(velocity) * projectionSeconds).round().clamp(
        0,
        math.max(count - 1, 0),
      );
}
