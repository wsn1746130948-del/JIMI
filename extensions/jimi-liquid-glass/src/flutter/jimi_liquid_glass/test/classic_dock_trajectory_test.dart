// 测试阅读说明：本文件覆盖“classic_dock_trajectory_test”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:math' as math;

import 'package:flutter/animation.dart';
import 'package:flutter_test/flutter_test.dart';

// These are the two actual Flutter curves selected by the Python dock.
// Python regression tests separately bind these values to the real controls.
double positionAt(double seconds, int from, int to, double trackWidth) {
  final slot = trackWidth / 3;
  final start = 4 + slot * from;
  final end = 4 + slot * to;
  final startRecoil = from == 0 ? 4.0 : -4.0;
  final endRecoil = to == 0 ? 4.0 : -4.0;
  final travel = Curves.easeOutCubic.transform((seconds / .330).clamp(0, 1));
  final recoil = Curves.easeInOutCubic.transform((seconds / .450).clamp(0, 1));
  return (start - startRecoil) +
      ((end - endRecoil) - (start - startRecoil)) * travel +
      startRecoil +
      (endRecoil - startRecoil) * recoil;
}

void main() {
  test(
    'classic edge recoil keeps its bounce and comes to rest continuously',
    () {
      for (final trackWidth in [282.0, 352.0, 802.0]) {
        for (final from in [0, 2]) {
          final to = 2 - from;
          final direction = to > from ? 1.0 : -1.0;
          final width = trackWidth / 3 - 8;
          final start = 4 + trackWidth / 3 * from;
          final end = 4 + trackWidth / 3 * to;
          expect(positionAt(0, from, to, trackWidth), closeTo(start, 1e-9));
          expect(positionAt(.450, from, to, trackWidth), closeTo(end, 1e-9));
          expect(positionAt(.800, from, to, trackWidth), closeTo(end, 1e-9));

          var bounce = 0.0;
          // Check the entire path, not just final target values. The selector
          // must retain its small edge return without crossing the dock bounds.
          for (var sample = 0; sample <= 4500; sample++) {
            final position = positionAt(sample / 10000, from, to, trackWidth);
            bounce = math.max(bounce, (position - end) * direction);
            expect(position, greaterThanOrEqualTo(0));
            expect(position + width, lessThanOrEqualTo(trackWidth));
          }
          expect(bounce, greaterThan(.1));
          expect(bounce, lessThanOrEqualTo(4));

          // The last 120 Hz frame must already have almost stopped. This fails
          // the previous easeInCubic return: its final frame moved ~0.45 px.
          final finalStep =
              (positionAt(.450, from, to, trackWidth) -
                      positionAt(.450 - 1 / 120, from, to, trackWidth))
                  .abs();
          expect(finalStep, lessThan(.03));
        }
      }
    },
  );

  test('both transforms have zero ending velocity instead of a hard stop', () {
    double endpointSlope(Cubic curve) => (1 - curve.d) / (1 - curve.c);

    expect(endpointSlope(Curves.easeOutCubic), 0);
    expect(endpointSlope(Curves.easeInOutCubic), 0);
    // Document the old discontinuity using Flutter's installed curve values,
    // rather than a polynomial approximation of a differently named easing.
    final oldRecoilSpeed = 8 / .330 * endpointSlope(Curves.easeInCubic);
    expect(oldRecoilSpeed, closeTo(60.41958, .0001));
  });
}
