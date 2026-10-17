import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart'
    show LiquidTransformClock, RenderLiquidSurface;

const _frame = Duration(microseconds: 8333);

List<RenderLiquidSurface> _navigationSurfaces(WidgetTester tester) {
  expect(
    tester.allRenderObjects.whereType<RenderLiquidSurface>().toSet(),
    hasLength(3),
    reason: 'The base, blue icon map, and capsule remain live glass layers',
  );
  return [
    for (final name in ['base', 'blue-map', 'lens'])
      tester.renderObject<RenderLiquidSurface>(
        find.byKey(ValueKey('liquid-tabs-$name')),
      ),
  ];
}

void _expectAligned(dynamic motion) {
  final Rect? clip = motion.debugBlueMapClipBounds;
  final Rect? lens = motion.debugLensBounds;
  expect(clip, isNotNull);
  expect(lens, isNotNull);
  for (final pair in [
    [clip!.left, lens!.left],
    [clip.top, lens.top],
    [clip.right, lens.right],
    [clip.bottom, lens.bottom],
  ]) {
    expect(
      pair.first,
      closeTo(pair.last, 0.000001),
      reason: 'The blue map and lens share track-local bounds on every frame',
    );
  }
}

void _expectOptics(List<RenderLiquidSurface> surfaces) {
  final settings = surfaces.map((surface) => surface.debugSettings).toList();
  final press = settings.last.press;
  for (final setting in settings) {
    expect(setting.highlight, inInclusiveRange(0, 0.12));
    expect(setting.highlightBlendMode, ui.BlendMode.srcOver);
    expect(setting.press, press);
  }
  expect(settings.first.highlight, 0.12);
  expect(settings.first.blurRadius, 8);
  expect(settings.first.saturation, 1.5);
  expect(settings.first.lensHeight, 24);
  expect(settings.first.lensAmount, 24);
  expect(surfaces.first.debugLensShaderActive, isTrue);
  expect(settings[1].blurRadius, 8);
  expect(settings[1].saturation, 1.5);
  expect(settings[1].highlight, closeTo(0.12 * press, 0.000001));
  expect(settings[1].lensHeight, closeTo(24 * press, 0.000001));
  expect(settings[1].lensAmount, closeTo(24 * press, 0.000001));
  expect(settings.last.blurRadius, 0);
  expect(settings.last.saturation, 1);
  expect(settings.last.highlight, closeTo(0.12 * press, 0.000001));
  expect(settings.last.lensHeight, closeTo(10 * press, 0.000001));
  expect(settings.last.lensAmount, closeTo(14 * press, 0.000001));
  expect(settings.last.dispersion, isTrue);
  expect(settings.last.innerShadow, isTrue);
  if (press > 0) {
    expect(settings[1].highlight, greaterThan(0));
    expect(settings.last.highlight, greaterThan(0));
    expect(surfaces.every((surface) => surface.debugLensShaderActive), isTrue);
  }
}

class _RetainedCounts {
  _RetainedCounts(dynamic motion, List<RenderLiquidSurface> surfaces)
    : builds = motion.debugMotionBuildCount as int,
      trackLayouts = motion.debugTrackLayoutCount as int,
      updates = surfaces
          .map((surface) => surface.debugWidgetUpdateCount)
          .toList(),
      layouts = surfaces.map((surface) => surface.debugLayoutCount).toList();

  final int builds, trackLayouts;
  final List<int> updates, layouts;

  void expectUnchanged(dynamic motion, List<RenderLiquidSurface> surfaces) {
    expect(motion.debugMotionBuildCount, builds);
    expect(motion.debugTrackLayoutCount, trackLayouts);
    expect(surfaces.map((surface) => surface.debugWidgetUpdateCount), updates);
    expect(surfaces.map((surface) => surface.debugLayoutCount), layouts);
  }
}

void _expectIdle(WidgetTester tester, dynamic motion) {
  expect(motion.debugHasPendingDragFrame, isFalse);
  expect(tester.binding.transientCallbackCount, 0);
  expect(LiquidTransformClock.debugListenerCount, 0);
  expect(LiquidTransformClock.debugActive, isFalse);
  expect(SchedulerBinding.instance.debugGetRequestedPerformanceMode(), isNull);
  expect(tester.takeException(), isNull);
}

void main() {
  test('navigation compositing does not change ordinary glass defaults', () {
    const ordinary = LiquidSettings();
    const navigation = LiquidSettings(highlightBlendMode: ui.BlendMode.srcOver);
    expect(ordinary.highlight, 0.5);
    expect(ordinary.highlightBlendMode, ui.BlendMode.plus);
    expect(navigation, isNot(ordinary));
    expect(
      Set<LiquidSettings>.of([ordinary, navigation, const LiquidSettings()]),
      hasLength(2),
    );
    expect(
      LiquidSettings(highlightBlendMode: ui.BlendMode.srcOver).hashCode,
      navigation.hashCode,
    );
  });

  for (final rtl in [false, true]) {
    testWidgets(
      '${rtl ? 'RTL' : 'LTR'} navigation keeps soft edges aligned through tap hold drag and resize',
      (tester) async {
        tester.view.devicePixelRatio = 1;
        tester.view.physicalSize = const Size(420, 260);
        addTearDown(tester.view.resetDevicePixelRatio);
        addTearDown(tester.view.resetPhysicalSize);
        final capabilities = await tester.runAsync(LiquidProgram.capabilities);
        expect(capabilities?['available'], isTrue);
        expect(capabilities?['shader_ready'], isTrue);
        final key = GlobalKey();
        final changes = <int>[];

        Future<void> mount({
          double width = 300,
          int selected = 0,
          bool dark = false,
          List<String> labels = const ['聊天', '搜索', '我的'],
        }) async {
          await tester.pumpWidget(
            MaterialApp(
              home: Directionality(
                textDirection: rtl ? TextDirection.rtl : TextDirection.ltr,
                child: Stack(
                  children: [
                    const Positioned.fill(
                      child: ColoredBox(color: Color(0xffe8eaed)),
                    ),
                    Positioned(
                      left: 0,
                      top: 160,
                      width: width,
                      height: 64,
                      child: NativeLiquidTabs(
                        key: key,
                        selectedIndex: selected,
                        dark: dark,
                        labels: labels,
                        onChange: changes.add,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          );
          await tester.pump();
        }

        await mount();
        await tester.pumpAndSettle();
        final dynamic motion = tester.state(find.byType(NativeLiquidTabs));
        final surfaces = _navigationSurfaces(tester);
        _expectOptics(surfaces);
        _expectAligned(motion);
        final Rect initialBounds = motion.debugLensBounds as Rect;
        expect(initialBounds.top, closeTo(4, 0.000001));
        expect(
          initialBounds.center.dx,
          closeTo(rtl ? 247.333333 : 52.666667, 0.001),
        );
        final initial = _RetainedCounts(motion, surfaces);

        await tester.tapAt(Offset(rtl ? 50 : 250, 192));
        await tester.pump(_frame);
        final tapping = _RetainedCounts(motion, surfaces);
        expect(tapping.builds, initial.builds + 1);
        expect(tapping.trackLayouts, initial.trackLayouts);
        expect(tapping.layouts, initial.layouts);
        expect(tapping.updates, initial.updates.map((count) => count + 1));
        var sawPressedLens = false;
        for (var frame = 0; frame < 72; frame++) {
          await tester.pump(_frame);
          _expectOptics(surfaces);
          _expectAligned(motion);
          tapping.expectUnchanged(motion, surfaces);
          sawPressedLens |= surfaces.last.debugSettings.press > 0;
        }
        expect(
          sawPressedLens,
          isTrue,
          reason:
              'A quick tap must paint its bounded live-liquid pulse after lift',
        );
        await tester.pumpAndSettle();
        expect(changes, [2]);
        expect(surfaces.last.debugSettings.press, 0);
        expect(
          surfaces.where((surface) => surface.debugLensShaderActive),
          hasLength(1),
        );
        expect(
          (motion.debugLensBounds as Rect).center.dx,
          closeTo(rtl ? 52.666667 : 247.333333, 0.01),
        );
        _expectAligned(motion);
        _expectIdle(tester, motion);

        await mount(
          width: 390,
          selected: 2,
          dark: true,
          labels: const ['会话', '发现', '个人中心', '设置'],
        );
        await tester.pumpAndSettle();
        expect(
          identical(tester.state(find.byType(NativeLiquidTabs)), motion),
          isTrue,
        );
        expect(motion.debugTrackLayoutCount, greaterThan(initial.trackLayouts));
        expect(_navigationSurfaces(tester), surfaces);
        expect((motion.debugLensBounds as Rect).width, closeTo(95.5, 0.01));
        expect(
          (motion.debugLensBounds as Rect).center.dx,
          closeTo(rtl ? 147.25 : 242.75, 0.01),
        );
        expect(surfaces.every((surface) => surface.debugSettings.dark), isTrue);
        _expectOptics(surfaces);
        _expectAligned(motion);

        final held = _RetainedCounts(motion, surfaces);
        final Rect beforeHold = motion.debugLensBounds as Rect;
        final gesture = await tester.startGesture(
          beforeHold.center + const Offset(0, 160),
        );
        await tester.pump(const Duration(milliseconds: 120));
        for (var frame = 0; frame < 96; frame++) {
          await tester.pump(_frame);
          _expectOptics(surfaces);
          _expectAligned(motion);
          held.expectUnchanged(motion, surfaces);
        }
        await tester.pumpAndSettle();
        expect(surfaces.last.debugSettings.press, closeTo(1, 0.001));
        // The scale spring's .001 tolerance spans .056 logical pixels here.
        expect(
          (motion.debugLensBounds as Rect).height,
          closeTo(78, 56 * 0.001),
        );
        expect(changes, [2]);

        for (var frame = 0; frame < 5; frame++) {
          await gesture.moveBy(Offset(rtl ? 55 : -55, 0));
          await tester.pump(_frame);
          _expectOptics(surfaces);
          _expectAligned(motion);
          held.expectUnchanged(motion, surfaces);
        }
        for (var frame = 0; frame < 24; frame++) {
          await tester.pump(_frame);
          _expectOptics(surfaces);
          _expectAligned(motion);
          held.expectUnchanged(motion, surfaces);
        }
        expect(
          ((motion.debugLensBounds as Rect).center.dx - beforeHold.center.dx)
              .abs(),
          greaterThan(80),
        );
        expect(changes, [2]);
        await gesture.up();
        await tester.pump(_frame);
        final releasing = _RetainedCounts(motion, surfaces);
        expect(releasing.builds, held.builds + 1);
        expect(releasing.trackLayouts, held.trackLayouts);
        expect(releasing.layouts, held.layouts);
        for (var frame = 0; frame < 72; frame++) {
          await tester.pump(_frame);
          _expectOptics(surfaces);
          _expectAligned(motion);
          releasing.expectUnchanged(motion, surfaces);
        }
        await tester.pumpAndSettle();
        expect(changes, [2, 0]);
        expect(surfaces.last.debugSettings.press, 0);
        _expectAligned(motion);
        _expectIdle(tester, motion);

        // Removing the track must also cancel a drag sample queued before paint.
        final Rect atRest = motion.debugLensBounds as Rect;
        final queued = await tester.startGesture(
          atRest.center + const Offset(0, 160),
        );
        await queued.moveBy(Offset(rtl ? -25 : 25, 0));
        await queued.moveBy(Offset(rtl ? -25 : 25, 0));
        expect(motion.debugHasPendingDragFrame, isTrue);
        await tester.pumpWidget(const SizedBox.shrink());
        await queued.cancel();
        await tester.pump();
        _expectIdle(tester, motion);
      },
    );
  }
}
