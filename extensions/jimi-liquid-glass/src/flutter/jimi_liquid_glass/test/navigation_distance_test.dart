// These tests exercise the production controller and render geometry even when
// the host's test renderer cannot execute ImageFilter.shader. Optical rendering
// remains covered separately by navigation_tap_hold_test.dart on Impeller.
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart';
import 'package:jimi_liquid_glass/src/liquid_tabs.dart';

Future<void> _mount(
  WidgetTester tester,
  GlobalKey key,
  List<int> changes,
  int count,
) async {
  await tester.pumpWidget(
    MaterialApp(
      home: Stack(
        children: [
          Positioned(
            left: 0,
            top: 160,
            width: 300,
            height: 64,
            child: NativeLiquidTabs(
              key: key,
              labels: count == 5
                  ? const ['生活', '搜索', '首页', '聊天', '我的']
                  : const ['聊天', '搜索', '我的'],
              onChange: changes.add,
            ),
          ),
        ],
      ),
    ),
  );
  await tester.pumpAndSettle();
}

double _press(WidgetTester tester) => tester
    .widget<LiquidSurface>(find.byKey(const ValueKey('liquid-tabs-lens')))
    .paintSettings!()
    .press;

void _expectIdle(WidgetTester tester, dynamic state) {
  expect(state.debugHasActiveMotion, isFalse);
  expect(state.debugHasPendingDragFrame, isFalse);
  expect(tester.binding.transientCallbackCount, 0);
  expect(SchedulerBinding.instance.debugGetRequestedPerformanceMode(), isNull);
  expect(tester.takeException(), isNull);
}

void main() {
  for (final hz in [60, 90, 120]) {
    testWidgets('near and far taps keep the small pulse at $hz Hz', (
      tester,
    ) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(340, 260);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      final step = Duration(microseconds: (1000000 / hz).round());

      for (final count in [3, 5]) {
        for (final target in [1, count - 1]) {
          final key = GlobalKey(), changes = <int>[];
          await _mount(tester, key, changes, count);
          final dynamic state = key.currentState;
          final x = 4 + (300 - 8) / count * (target + .5);
          await tester.tapAt(Offset(x, 192));
          await tester.pump();
          final builds = state.debugMotionBuildCount;
          final layouts = state.debugTrackLayoutCount;
          var maxPress = 0.0, maxHeight = 0.0;
          var advanced = false;
          for (var frame = 0; frame < (hz * .6).round(); frame++) {
            await tester.pump(step);
            final pressure = _press(tester);
            final height = (state.debugLensBounds as Rect).height;
            if (pressure > maxPress) maxPress = pressure;
            if (height > maxHeight) maxHeight = height;
            advanced |= state.debugPosition > target / 2;
            expect(state.debugMotionBuildCount, builds);
            expect(state.debugTrackLayoutCount, layouts);
            final clip = state.debugBlueMapClipBounds as Rect;
            final lens = state.debugLensBounds as Rect;
            expect(clip.left, closeTo(lens.left, .000001));
            expect(clip.top, closeTo(lens.top, .000001));
            expect(clip.right, closeTo(lens.right, .000001));
            expect(clip.bottom, closeTo(lens.bottom, .000001));
          }
          expect(changes, [target]);
          expect(advanced, isTrue);
          expect(maxPress, greaterThan(.1));
          expect(maxPress, lessThan(.35));
          expect(maxHeight, greaterThan(56));
          expect(maxHeight, lessThan(64));
          expect(_press(tester), 0);
          await tester.pumpAndSettle();
          expect(state.debugPosition, closeTo(target, .001));
          _expectIdle(tester, state);

          // A held contact retains the complete original enlarged lens. The
          // small-tap fix must not reduce long-press/drag material geometry.
          final gesture = await tester.startGesture(Offset(x, 192));
          await tester.pumpAndSettle();
          expect(_press(tester), closeTo(1, .001));
          expect((state.debugLensBounds as Rect).height, closeTo(78, .06));
          await gesture.moveBy(Offset(-((300 - 8) / count), 0));
          await tester.pump(step);
          expect(_press(tester), closeTo(1, .001));
          await gesture.up();
          await tester.pumpAndSettle();
          _expectIdle(tester, state);
          await tester.pumpWidget(const SizedBox.shrink());
        }
      }
    });
  }
}
