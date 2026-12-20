// 测试阅读说明：本文件覆盖“导航点击与长按区分”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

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
  bool enabled = true,
  List<String> labels = const ['聊天', '搜索', '我的'],
  int selectedIndex = 0,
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
              enabled: enabled,
              labels: labels,
              selectedIndex: selectedIndex,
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

void _expectIdle(WidgetTester tester, dynamic motion) {
  expect(motion.debugHasActiveMotion, isFalse);
  expect(motion.debugHasPendingDragFrame, isFalse);
  expect(tester.binding.transientCallbackCount, 0);
  expect(SchedulerBinding.instance.debugGetRequestedPerformanceMode(), isNull);
  expect(LiquidTransformClock.debugActive, isFalse);
  expect(tester.takeException(), isNull);
}

void main() {
  testWidgets('far taps release the small pulse while the live lens travels', (
    tester,
  ) async {
    await _prepare(tester);
    final key = GlobalKey(), changes = <int>[];
    await _mount(
      tester,
      key,
      changes,
      labels: const ['生活', '搜索', '首页', '聊天', '我的'],
    );
    await tester.pumpAndSettle();
    final dynamic motion = key.currentState;
    final surfaces = _surfaces(tester);
    await tester.tapAt(const Offset(268, 192));
    await tester.pump();
    final builds = motion.debugMotionBuildCount;
    final layouts = motion.debugTrackLayoutCount;
    var maxPress = 0.0, maxHeight = 0.0, liveLensFrames = 0;
    var travelledPastMiddle = false;
    for (var frame = 0; frame < 72; frame++) {
      await tester.pump(const Duration(microseconds: 8333));
      final press = surfaces.last.debugSettings.press;
      final height = (motion.debugLensBounds as Rect).height;
      if (press > maxPress) maxPress = press;
      if (height > maxHeight) maxHeight = height;
      if (surfaces.last.debugLensShaderActive) liveLensFrames++;
      travelledPastMiddle |= motion.debugPosition > 2;
      expect(motion.debugMotionBuildCount, builds);
      expect(motion.debugTrackLayoutCount, layouts);
    }
    expect(changes, [4]);
    expect(travelledPastMiddle, isTrue);
    expect(maxPress, greaterThan(0.1));
    expect(maxPress, lessThan(0.35));
    expect(maxHeight, greaterThan(56));
    expect(maxHeight, lessThan(64));
    expect(liveLensFrames, greaterThan(5));
    expect(surfaces.last.debugSettings.press, 0);
    await tester.pumpAndSettle();
    _expectIdle(tester, motion);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  for (final hz in [60, 90, 120]) {
    testWidgets('0.5.8 press grows immediately and releases at $hz Hz', (
      tester,
    ) async {
      await _prepare(tester);
      final key = GlobalKey(), changes = <int>[];
      await _mount(tester, key, changes);
      final dynamic motion = key.currentState;
      final surfaces = _surfaces(tester);
      final step = Duration(microseconds: (1000000 / hz).round());
      final gesture = await tester.startGesture(const Offset(50, 192));
      // Gesture recognition starts the original press spring immediately;
      // no additional 280 ms hold delay belongs to the 0.5.8 behavior.
      await tester.pump(const Duration(milliseconds: 100));
      await tester.pump();
      final builds = motion.debugMotionBuildCount;
      final layouts = motion.debugTrackLayoutCount;
      for (var frame = 0; frame < (hz * .10).round(); frame++) {
        await tester.pump(step);
      }
      expect((motion.debugLensBounds as Rect).height, greaterThan(60));
      expect(surfaces.last.debugSettings.press, greaterThan(.5));
      expect(
        surfaces.every((surface) => surface.debugLensShaderActive),
        isTrue,
      );
      expect(motion.debugMotionBuildCount, builds);
      expect(motion.debugTrackLayoutCount, layouts);
      await tester.pumpAndSettle();
      expect((motion.debugLensBounds as Rect).height, closeTo(78, .06));
      expect(surfaces.last.debugSettings.press, closeTo(1, .001));
      expect(motion.debugBlueMapClipBounds, motion.debugLensBounds);
      await gesture.up();
      await tester.pumpAndSettle();
      expect((motion.debugLensBounds as Rect).height, closeTo(56, .06));
      expect(surfaces.last.debugSettings.press, 0);
      expect(changes, isEmpty);
      _expectIdle(tester, motion);
      await tester.pumpWidget(const SizedBox.shrink());
    });

    testWidgets('0.5.8 repeated taps retain the moving selection at $hz Hz', (
      tester,
    ) async {
      await _prepare(tester);
      final key = GlobalKey(), changes = <int>[];
      await _mount(tester, key, changes);
      final dynamic motion = key.currentState;
      for (var index = 0; index < 12; index++) {
        final selected = [2, 0, 1][index % 3];
        final position = motion.debugPosition;
        final velocity = motion.debugPositionVelocity;
        await tester.tapAt(Offset(50 + selected * 98, 192));
        expect(motion.debugSelectedIndex, selected);
        expect(motion.debugPosition, closeTo(position, .000001));
        expect(motion.debugPositionVelocity, closeTo(velocity, .000001));
        await tester.pump();
        await tester.pump(Duration(microseconds: (2000000 / hz).round()));
      }
      await tester.pumpAndSettle();
      expect(changes.length, 12);
      expect(motion.debugPosition, closeTo(1, .001));
      _expectIdle(tester, motion);
      await tester.pumpWidget(const SizedBox.shrink());
    });
  }

  testWidgets('disabled and transition copies cannot start navigation motion', (
    tester,
  ) async {
    await _prepare(tester);
    for (final disabled in [true, false]) {
      final key = GlobalKey(), changes = <int>[];
      await _mount(
        tester,
        key,
        changes,
        enabled: !disabled,
        transitionCopy: !disabled,
      );
      await tester.tapAt(const Offset(248, 192));
      await tester.dragFrom(const Offset(50, 192), const Offset(190, 0));
      await tester.pumpAndSettle();
      expect(changes, isEmpty);
      _expectIdle(tester, key.currentState);
      await tester.pumpWidget(const SizedBox.shrink());
    }
  });

  testWidgets('disabling mid drag cancels queued frames and motion budget', (
    tester,
  ) async {
    await _prepare(tester);
    final key = GlobalKey(), changes = <int>[];
    await _mount(tester, key, changes);
    final dynamic motion = key.currentState;
    final gesture = await tester.startGesture(const Offset(50, 192));
    await gesture.moveBy(const Offset(25, 0));
    await gesture.moveBy(const Offset(70, 0));
    expect(motion.debugHasPendingDragFrame, isTrue);
    await _mount(tester, key, changes, enabled: false);
    await gesture.cancel();
    await tester.pumpAndSettle();
    expect(changes, isEmpty);
    expect((motion.debugLensBounds as Rect).height, closeTo(56, .06));
    _expectIdle(tester, motion);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('a frozen transition copy resumes to its configured selection', (
    tester,
  ) async {
    await _prepare(tester);
    final key = GlobalKey(), changes = <int>[];
    await _mount(tester, key, changes);
    final dynamic motion = key.currentState;
    await tester.tapAt(const Offset(248, 192));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 40));
    expect(motion.debugHasActiveMotion, isTrue);
    await _mount(tester, key, changes, transitionCopy: true, selectedIndex: 2);
    _expectIdle(tester, motion);
    final Rect frozen = motion.debugLensBounds;
    await tester.pump(const Duration(milliseconds: 400));
    expect(motion.debugLensBounds, frozen);
    await _mount(tester, key, changes, selectedIndex: 2);
    await tester.pumpAndSettle();
    expect(motion.debugPosition, closeTo(2, .001));
    expect((motion.debugLensBounds as Rect).height, closeTo(56, .06));
    _expectIdle(tester, motion);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('unmount during press or drag releases native callbacks', (
    tester,
  ) async {
    await _prepare(tester);
    for (final drag in [false, true]) {
      final key = GlobalKey();
      await _mount(tester, key, []);
      final gesture = await tester.startGesture(const Offset(50, 192));
      await tester.pump(const Duration(milliseconds: 100));
      await tester.pump(const Duration(milliseconds: 60));
      if (drag) {
        await gesture.moveBy(const Offset(25, 0));
        await gesture.moveBy(const Offset(60, 0));
      }
      await tester.pumpWidget(const SizedBox.shrink());
      await gesture.cancel();
      await tester.pumpAndSettle();
      expect(tester.binding.transientCallbackCount, 0);
      expect(
        SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
        isNull,
      );
      expect(LiquidTransformClock.debugActive, isFalse);
      expect(tester.takeException(), isNull);
    }
  });
}
