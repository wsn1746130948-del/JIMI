import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart'
    show LiquidTransformClock, RenderLiquidSurface;

Future<void> _mount(
  WidgetTester tester,
  GlobalKey key,
  List<int> changes, {
  bool transitionCopy = false,
}) async {
  await tester.pumpWidget(
    MaterialApp(
      home: Stack(
        children: [
          const Positioned.fill(child: ColoredBox(color: Color(0xffe8eaed))),
          Positioned(
            left: 0,
            top: 160,
            width: 300,
            height: 64,
            child: NativeLiquidTabs(
              key: key,
              transitionCopy: transitionCopy,
              onChange: changes.add,
            ),
          ),
        ],
      ),
    ),
  );
  await tester.pump();
}

Future<void> _prepare(WidgetTester tester) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(340, 260);
  addTearDown(tester.view.resetDevicePixelRatio);
  addTearDown(tester.view.resetPhysicalSize);
  expect(
    (await tester.runAsync(LiquidProgram.capabilities))?['shader_ready'],
    isTrue,
  );
}

List<RenderLiquidSurface> _surfaces(WidgetTester tester) => [
  for (final name in ['base', 'blue-map', 'lens'])
    tester.renderObject<RenderLiquidSurface>(
      find.byKey(ValueKey('liquid-tabs-$name')),
    ),
];

void _expectLightTap(dynamic motion, List<RenderLiquidSurface> surfaces) {
  expect(motion.debugStrongPress, isFalse);
  expect(
    (motion.debugLensBounds as Rect).height,
    inInclusiveRange(55.9, 58.24),
  );
  expect(surfaces.every((surface) => surface.debugSettings.press == 0), isTrue);
  expect(surfaces.first.debugLensShaderActive, isTrue);
  expect(surfaces[1].debugLensShaderActive, isFalse);
  expect(surfaces.last.debugLensShaderActive, isFalse);
  expect(surfaces.last.debugInnerShadowPath, isNull);
}

void _expectIdle(WidgetTester tester, dynamic motion) {
  expect(motion.debugHasPendingHold, isFalse);
  expect(motion.debugStrongPress, isFalse);
  expect(motion.debugHasPendingDragFrame, isFalse);
  expect(tester.binding.transientCallbackCount, 0);
  expect(SchedulerBinding.instance.debugGetRequestedPerformanceMode(), isNull);
  expect(LiquidTransformClock.debugActive, isFalse);
  expect(tester.takeException(), isNull);
}

void main() {
  for (final hz in [60, 90, 120]) {
    testWidgets('quick repeated taps stay subtle at $hz Hz', (tester) async {
      await _prepare(tester);
      final semantics = tester.ensureSemantics();
      try {
        final key = GlobalKey();
        final changes = <int>[];
        await _mount(tester, key, changes);
        await tester.pumpAndSettle();
        final dynamic motion = key.currentState;
        final surfaces = _surfaces(tester);
        final frame = Duration(microseconds: (1000000 / hz).round());
        final semanticMotions = motion.debugSemanticMotionCount as int;

        // Lift before the delayed strong press. Test a real down/up interval,
        // rather than only tester.tap's down/up pair in the same display frame.
        final gesture = await tester.startGesture(const Offset(250, 192));
        await tester.pump(const Duration(milliseconds: 120));
        expect(motion.debugHasPendingHold, isTrue);
        for (var n = 0; n < (hz / 10).round(); n++) {
          await tester.pump(frame);
          _expectLightTap(motion, surfaces);
        }
        expect((motion.debugLensBounds as Rect).height, greaterThan(56));
        await gesture.up();
        expect(motion.debugHasPendingHold, isFalse);
        await tester.pump(frame);

        // Reverse before the selected-position spring has settled. Neither the
        // old movement nor successive pointer-up events may promote a long hold.
        for (final x in [50.0, 250.0, 50.0, 250.0]) {
          await tester.tapAt(Offset(x, 192));
          for (var n = 0; n < (hz / 20).round(); n++) {
            await tester.pump(frame);
            _expectLightTap(motion, surfaces);
          }
        }
        for (var n = 0; n < hz; n++) {
          await tester.pump(frame);
          _expectLightTap(motion, surfaces);
        }
        await tester.pumpAndSettle();
        expect(changes, [2, 0, 2, 0, 2]);
        expect((motion.debugLensBounds as Rect).height, closeTo(56, 0.06));
        expect(
          motion.debugSemanticMotionCount,
          semanticMotions,
          reason:
              'Painting a sliding selection must not invalidate semantics each frame',
        );
        expect(
          tester
              .getSemantics(find.bySemanticsLabel('我的'))
              .flagsCollection
              .isSelected,
          ui.Tristate.isTrue,
        );
        expect(
          tester
              .getSemantics(find.bySemanticsLabel('聊天'))
              .flagsCollection
              .isSelected,
          ui.Tristate.isFalse,
        );
        _expectIdle(tester, motion);
      } finally {
        semantics.dispose();
      }
    });
  }

  testWidgets('long hold keeps the original large glass feedback', (
    tester,
  ) async {
    await _prepare(tester);
    final key = GlobalKey();
    final changes = <int>[];
    await _mount(tester, key, changes);
    await tester.pumpAndSettle();
    final dynamic motion = key.currentState;
    final surfaces = _surfaces(tester);
    final semanticMotions = motion.debugSemanticMotionCount as int;
    final gesture = await tester.startGesture(const Offset(50, 192));
    await tester.pump(const Duration(milliseconds: 120));
    expect(motion.debugHasPendingHold, isTrue);
    _expectLightTap(motion, surfaces);
    await tester.pump(const Duration(milliseconds: 300));
    expect(motion.debugHasPendingHold, isFalse);
    expect(motion.debugStrongPress, isTrue);
    await tester.pumpAndSettle();
    expect((motion.debugLensBounds as Rect).height, closeTo(78, 0.06));
    expect(surfaces.last.debugSettings.press, closeTo(1, 0.001));
    expect(surfaces.every((surface) => surface.debugLensShaderActive), isTrue);
    expect(motion.debugSemanticMotionCount, greaterThan(semanticMotions));
    expect(changes, isEmpty);
    await gesture.up();
    await tester.pumpAndSettle();
    expect((motion.debugLensBounds as Rect).height, closeTo(56, 0.06));
    _expectIdle(tester, motion);
  });

  testWidgets('drag promotes immediately without waiting for the hold timer', (
    tester,
  ) async {
    await _prepare(tester);
    final key = GlobalKey();
    final changes = <int>[];
    await _mount(tester, key, changes);
    await tester.pumpAndSettle();
    final dynamic motion = key.currentState;
    final semanticMotions = motion.debugSemanticMotionCount as int;
    final gesture = await tester.startGesture(const Offset(50, 192));
    await gesture.moveBy(const Offset(25, 0));
    expect(motion.debugStrongPress, isTrue);
    expect(motion.debugHasPendingHold, isFalse);
    final initialRetargets = motion.debugDragRetargetCount as int;
    for (var n = 0; n < 8; n++) {
      await gesture.moveBy(const Offset(20, 0));
    }
    expect(motion.debugHasPendingDragFrame, isTrue);
    expect(motion.debugDragRetargetCount, initialRetargets);
    await tester.pump(const Duration(microseconds: 8333));
    expect(motion.debugDragRetargetCount, initialRetargets + 1);
    expect(changes, isEmpty);
    await gesture.up();
    await tester.pumpAndSettle();
    expect(changes, [2]);
    expect(motion.debugSemanticMotionCount, greaterThan(semanticMotions));
    _expectIdle(tester, motion);
  });

  testWidgets(
    'a quick tap interrupts the previous hold release without relatching',
    (tester) async {
      await _prepare(tester);
      final key = GlobalKey();
      final changes = <int>[];
      await _mount(tester, key, changes);
      await tester.pumpAndSettle();
      final dynamic motion = key.currentState;
      final surfaces = _surfaces(tester);
      final hold = await tester.startGesture(const Offset(250, 192));
      await tester.pump(const Duration(milliseconds: 120));
      await tester.pump(const Duration(milliseconds: 300));
      await tester.pumpAndSettle();
      expect(motion.debugStrongPress, isTrue);
      await hold.up();
      // Interrupt the old strong lens while its release is still animating.
      expect(surfaces.last.debugSettings.press, greaterThan(0.9));
      final tap = await tester.startGesture(const Offset(50, 192));
      await tester.pump(const Duration(milliseconds: 120));
      expect(motion.debugStrongPress, isFalse);
      expect(motion.debugHasPendingHold, isTrue);
      await tester.pump(const Duration(milliseconds: 60));
      await tap.up();
      expect(motion.debugHasPendingHold, isFalse);
      var previousPress = surfaces.last.debugSettings.press;
      for (var n = 0; n < 120; n++) {
        await tester.pump(const Duration(microseconds: 8333));
        final press = surfaces.last.debugSettings.press;
        expect(press, lessThanOrEqualTo(previousPress + 0.000001));
        expect(motion.debugStrongPress, isFalse);
        expect((motion.debugLensBounds as Rect).height, lessThan(78.1));
        previousPress = press;
      }
      await tester.pumpAndSettle();
      expect(changes, [2, 0]);
      expect(surfaces.last.debugSettings.press, 0);
      expect((motion.debugLensBounds as Rect).height, closeTo(56, 0.06));
      _expectIdle(tester, motion);
    },
  );

  testWidgets('cancel removes a pending hold without a delayed jump', (
    tester,
  ) async {
    await _prepare(tester);
    final key = GlobalKey();
    final changes = <int>[];
    await _mount(tester, key, changes);
    await tester.pumpAndSettle();
    final dynamic motion = key.currentState;
    final gesture = await tester.startGesture(const Offset(50, 192));
    await tester.pump(const Duration(milliseconds: 120));
    expect(motion.debugHasPendingHold, isTrue);
    await gesture.cancel();
    expect(motion.debugHasPendingHold, isFalse);
    await tester.pump(const Duration(milliseconds: 600));
    await tester.pumpAndSettle();
    _expectLightTap(motion, _surfaces(tester));
    expect(changes, isEmpty);
    _expectIdle(tester, motion);
  });

  testWidgets('a transition copy cancels pending pointer promotion', (
    tester,
  ) async {
    await _prepare(tester);
    final key = GlobalKey();
    final changes = <int>[];
    await _mount(tester, key, changes);
    await tester.pumpAndSettle();
    final dynamic motion = key.currentState;
    final gesture = await tester.startGesture(const Offset(50, 192));
    await tester.pump(const Duration(milliseconds: 120));
    expect(motion.debugHasPendingHold, isTrue);
    await _mount(tester, key, changes, transitionCopy: true);
    expect(motion.debugHasPendingHold, isFalse);
    await tester.pump(const Duration(milliseconds: 600));
    expect(motion.debugStrongPress, isFalse);
    expect(_surfaces(tester).last.debugSettings.press, 0);
    await tester.pumpWidget(const SizedBox.shrink());
    await gesture.cancel();
    await tester.pumpAndSettle();
    expect(changes, isEmpty);
    _expectIdle(tester, motion);
  });

  testWidgets('unmount cancels the hold timer before disposing controllers', (
    tester,
  ) async {
    await _prepare(tester);
    final key = GlobalKey();
    final changes = <int>[];
    await _mount(tester, key, changes);
    await tester.pumpAndSettle();
    final dynamic motion = key.currentState;
    final gesture = await tester.startGesture(const Offset(50, 192));
    await tester.pump(const Duration(milliseconds: 120));
    expect(motion.debugHasPendingHold, isTrue);
    await tester.pumpWidget(const SizedBox.shrink());
    await gesture.cancel();
    await tester.pump(const Duration(milliseconds: 600));
    expect(changes, isEmpty);
    _expectIdle(tester, motion);
  });
}
