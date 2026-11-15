// 测试阅读说明：本文件覆盖“advanced_navigation_test”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:ui' as ui;
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:jimi_liquid_glass/src/advanced_motion.dart';

Future<void> prepare(WidgetTester tester) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(390, 650);
  addTearDown(tester.view.resetDevicePixelRatio);
  addTearDown(tester.view.resetPhysicalSize);
  await tester.runAsync(LiquidProgram.capabilities);
}

Future<void> mountTabs(
  WidgetTester tester,
  GlobalKey key,
  List<int> changes, {
  bool advanced = true,
  bool reduced = false,
  bool enabled = true,
  bool dark = false,
  bool contrast = false,
  double textScale = 1,
}) async {
  await tester.pumpWidget(
    MaterialApp(
      home: MediaQuery(
        data: MediaQueryData(
          disableAnimations: reduced,
          highContrast: contrast,
          textScaler: TextScaler.linear(textScale),
        ),
        child: Stack(
          children: [
            const Positioned.fill(child: ColoredBox(color: Color(0xff91c0e4))),
            Positioned(
              left: 0,
              top: 500,
              width: 360,
              height: 64,
              child: NativeLiquidTabs(
                key: key,
                onChange: changes.add,
                advancedMaterial: advanced,
                enabled: enabled,
                dark: dark,
              ),
            ),
          ],
        ),
      ),
    ),
  );
  await tester.pump();
}

Future<void> clean(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox.shrink());
  await tester.pumpAndSettle();
  expect(tester.takeException(), isNull);
  expect(tester.binding.transientCallbackCount, 0);
  expect(SchedulerBinding.instance.debugGetRequestedPerformanceMode(), isNull);
}

void main() {
  test(
    'rubber band is continuous finite and release prediction is bounded',
    () {
      expect(AdvancedMotion.rubberBand(1, 0, 2), 1);
      expect(AdvancedMotion.rubberBand(-1e-5, 0, 2), closeTo(-1e-5, 1e-8));
      expect(
        AdvancedMotion.rubberBand(2 + 1e-5, 0, 2),
        closeTo(2 + 1e-5, 1e-8),
      );
      expect(AdvancedMotion.rubberBand(-10000, 0, 2), -.16);
      expect(AdvancedMotion.rubberBand(10000, 0, 2), 2.16);
      expect(AdvancedMotion.snap(.35, 2, 3), 1);
      expect(AdvancedMotion.snap(.35, 0, 3), 0);
      expect(AdvancedMotion.snap(1, double.infinity, 3), 1);
    },
  );

  for (final advanced in [false, true]) {
    testWidgets(
      '0.5.8 taps retain current position and velocity advanced=$advanced',
      (tester) async {
        await prepare(tester);
        final key = GlobalKey(), changes = <int>[];
        await mountTabs(tester, key, changes, advanced: advanced);
        final dynamic state = key.currentState;
        for (var i = 0; i < 20; i++) {
          final target = [2, 0, 1][i % 3];
          final before = state.debugPosition as double;
          final velocity = state.debugPositionVelocity as double;
          await tester.tapAt(Offset(60 + target * 120, 532));
          expect(state.debugSelectedIndex, target);
          expect(state.debugPosition, closeTo(before, 1e-6));
          expect(state.debugPositionVelocity, closeTo(velocity, 1e-5));
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 30));
        }
        await tester.pumpAndSettle();
        expect(state.debugSelectedIndex, 0);
        expect(state.debugPosition, closeTo(0, .001));
        expect(changes.length, 20);
        expect(state.debugHasActiveMotion, isFalse);
        await clean(tester);
      },
    );

    testWidgets(
      '0.5.8 drag spring catches a stationary target advanced=$advanced',
      (tester) async {
        await prepare(tester);
        final key = GlobalKey(), changes = <int>[];
        await mountTabs(tester, key, changes, advanced: advanced);
        final dynamic state = key.currentState;
        final gesture = await tester.startGesture(const Offset(60, 532));
        await gesture.moveBy(const Offset(25, 0));
        await tester.pump();
        final start = state.debugPosition as double;
        await gesture.moveBy(const Offset(80, 0));
        final target = start + 80 / (352 / 3);
        expect(state.debugPosition, closeTo(start, .001));
        expect(state.debugHasPendingDragFrame, isTrue);
        await tester.pump();
        expect(state.debugDragRetargetCount, 1);
        expect(state.debugHasPendingDragFrame, isFalse);
        await tester.pump(const Duration(milliseconds: 80));
        final chasing = state.debugPosition as double;
        expect(chasing, greaterThan(start));
        expect(chasing, lessThan(target));
        final velocity = state.debugPositionVelocity as double;
        await mountTabs(tester, key, changes, advanced: !advanced);
        expect(key.currentState, same(state));
        expect(state.debugPosition, closeTo(chasing, 1e-6));
        expect(state.debugPositionVelocity, closeTo(velocity, 1e-5));
        expect(state.debugHasActiveMotion, isTrue);
        await tester.pump(const Duration(milliseconds: 180));
        expect(state.debugPosition, greaterThan(chasing));
        expect(state.debugPosition, closeTo(target, .01));
        expect(state.debugSelectedIndex, 0);
        expect(changes, isEmpty);
        await gesture.up();
        await tester.pumpAndSettle();
        expect(state.debugSelectedIndex, 1);
        expect(state.debugPosition, closeTo(1, .001));
        expect(changes, [1]);
        await clean(tester);
      },
    );

    testWidgets('0.5.8 regrab keeps its spring position advanced=$advanced', (
      tester,
    ) async {
      await prepare(tester);
      final key = GlobalKey(), changes = <int>[];
      await mountTabs(tester, key, changes, advanced: advanced);
      final dynamic state = key.currentState;
      await tester.tapAt(const Offset(300, 532));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 60));
      final before = state.debugPosition as double;
      final gesture = await tester.startGesture(const Offset(160, 532));
      await gesture.moveBy(const Offset(-25, 0));
      expect(state.debugPosition, closeTo(before, .001));
      await gesture.moveBy(const Offset(-20, 0));
      expect(state.debugPosition, closeTo(before, .001));
      expect(state.debugHasPendingDragFrame, isTrue);
      await tester.pump();
      expect(state.debugDragRetargetCount, 1);
      expect(state.debugHasPendingDragFrame, isFalse);
      await gesture.up();
      await tester.pumpAndSettle();
      await clean(tester);
    });
  }

  testWidgets('both material settings retain the 0.5.8 hold height', (
    tester,
  ) async {
    await prepare(tester);
    for (final advanced in [false, true]) {
      final key = GlobalKey();
      await mountTabs(tester, key, [], advanced: advanced);
      final dynamic state = key.currentState;
      final gesture = await tester.startGesture(const Offset(60, 532));
      await tester.pump(const Duration(milliseconds: 100));
      await tester.pumpAndSettle();
      final height = (state.debugLensBounds as Rect).height;
      expect(height, closeTo(78, .06));
      await gesture.cancel();
      await clean(tester);
    }
  });

  testWidgets(
    '0.5.8 spring and selected semantics survive accessibility settings',
    (tester) async {
      await prepare(tester);
      final semantics = tester.ensureSemantics();
      final key = GlobalKey();
      await mountTabs(
        tester,
        key,
        [],
        reduced: true,
        dark: true,
        contrast: true,
        textScale: 1.4,
      );
      await tester.tapAt(const Offset(300, 532));
      final dynamic state = key.currentState;
      expect(state.debugPosition, 0);
      expect(state.debugHasActiveMotion, isTrue);
      await tester.pump();
      expect(
        tester
            .getSemantics(find.bySemanticsLabel('我的'))
            .flagsCollection
            .isSelected,
        ui.Tristate.isTrue,
      );
      await tester.pumpAndSettle();
      expect(state.debugPosition, closeTo(2, .001));
      expect(state.debugHasActiveMotion, isFalse);
      expect(tester.takeException(), isNull);
      semantics.dispose();
      await clean(tester);
    },
  );

  testWidgets('disabling navigation mid gesture releases every ticker', (
    tester,
  ) async {
    await prepare(tester);
    final key = GlobalKey();
    await mountTabs(tester, key, []);
    final gesture = await tester.startGesture(const Offset(60, 532));
    await gesture.moveBy(const Offset(25, 0));
    await gesture.moveBy(const Offset(50, 0));
    await tester.pump();
    await mountTabs(tester, key, [], enabled: false);
    await gesture.cancel();
    await tester.pumpAndSettle();
    expect((key.currentState as dynamic).debugHasActiveMotion, isFalse);
    await clean(tester);
  });

  testWidgets(
    'advanced contact tabs spring retarget, direct drag and cancel without late commit',
    (tester) async {
      await prepare(tester);
      final changes = <int>[];
      await tester.pumpWidget(
        MaterialApp(
          home: NativeLiquidContacts(
            advancedMaterial: true,
            onChange: changes.add,
            friend: const Text('friends'),
            group: const Text('groups'),
          ),
        ),
      );
      await tester.pump();
      final bar = tester.getRect(find.byType(NativeLiquidContactSegment));
      final pages = tester.widget<PageView>(find.byType(PageView)).controller!;
      final slot = (bar.width - 6) / 2;
      for (var i = 0; i < 20; i++) {
        await tester.tapAt(
          Offset(bar.left + bar.width * (i.isEven ? .75 : .25), bar.center.dy),
        );
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 25));
      }
      await tester.pumpAndSettle();
      expect(pages.page, closeTo(0, .001));
      expect(changes, isEmpty);
      final gesture = await tester.startGesture(
        Offset(bar.left + bar.width / 4, bar.center.dy),
      );
      await tester.pump(const Duration(milliseconds: 600));
      await gesture.moveBy(Offset(slot * .72, 0));
      await tester.pump();
      expect(pages.page, closeTo(.72, .002));
      await tester.pump(const Duration(milliseconds: 160));
      expect(pages.page, closeTo(.72, .002));
      await gesture.cancel();
      await tester.pumpAndSettle();
      expect(pages.page, closeTo(0, .001));
      expect(changes, isEmpty);
      await clean(tester);
    },
  );
}
