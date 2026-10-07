import 'dart:ui' as ui;
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart'
    show RenderLiquidSurface;

Future<List<int>> sample(
  WidgetTester tester,
  GlobalKey key,
  int x,
  int y,
) async => (await tester.runAsync(() async {
  final render =
      key.currentContext!.findRenderObject() as RenderRepaintBoundary;
  final image = await render.toImage(pixelRatio: 1);
  final data = (await image.toByteData(format: ui.ImageByteFormat.rawRgba))!;
  final width = image.width;
  image.dispose();
  return List.generate(4, (i) => data.getUint8((y * width + x) * 4 + i));
}))!;

void main() {
  testWidgets('retained optical filters still sample new backdrop pixels', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(300, 240);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    final capabilities = await tester.runAsync(
      () => LiquidProgram.capabilities(),
    );
    expect(capabilities?['available'], isTrue);
    expect(capabilities?['shader_ready'], isTrue);
    final key = GlobalKey();
    Future<void> render(
      Color background,
      LiquidSettings settings, {
      double x = 40,
    }) async {
      await tester.pumpWidget(
        MaterialApp(
          home: RepaintBoundary(
            key: key,
            child: Stack(
              children: [
                Positioned.fill(child: ColoredBox(color: background)),
                Positioned(
                  left: x,
                  top: 40,
                  width: 160,
                  height: 80,
                  child: LiquidSurface(
                    settings: settings,
                    child: const SizedBox.expand(),
                  ),
                ),
              ],
            ),
          ),
        ),
      );
      await tester.pump();
    }

    const initial = LiquidSettings(highlight: 0);
    await render(const Color(0xffed374b), initial);
    final surface = tester.allRenderObjects
        .whereType<RenderLiquidSurface>()
        .toSet()
        .single;
    final input = surface.debugInputFilter;
    final lens = surface.debugLensFilter;
    final red = await sample(tester, key, 120, 80);
    await render(const Color(0xff35becf), initial);
    expect(identical(surface.debugInputFilter, input), isTrue);
    expect(identical(surface.debugLensFilter, lens), isTrue);
    expect(
      await sample(tester, key, 120, 80),
      isNot(red),
      reason: 'Cache objects, not a frozen screenshot of the background',
    );
    await render(
      const Color(0xff35becf),
      const LiquidSettings(highlight: 0, press: 0.5, pointer: Offset(60, 30)),
    );
    expect(identical(surface.debugInputFilter, input), isTrue);
    expect(
      identical(surface.debugLensFilter, lens),
      isTrue,
      reason:
          'Pointer lighting must not reallocate unchanged lens/blur filters',
    );
    await render(const Color(0xff35becf), initial, x: 70);
    expect(identical(surface.debugInputFilter, input), isTrue);
    expect(
      identical(surface.debugLensFilter, lens),
      isFalse,
      reason: 'Changed global geometry requires a fresh uniform snapshot',
    );
    final movedLens = surface.debugLensFilter;
    await render(
      const Color(0xff35becf),
      const LiquidSettings(blurRadius: 12, highlight: 0),
      x: 70,
    );
    expect(identical(surface.debugInputFilter, input), isFalse);
    expect(identical(surface.debugLensFilter, movedLens), isFalse);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
  });

  testWidgets('drag frames retain glyph widgets and release all motion work', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(300, 240);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    final capabilities = await tester.runAsync(
      () => LiquidProgram.capabilities(),
    );
    expect(capabilities?['available'], isTrue);
    expect(capabilities?['shader_ready'], isTrue);
    final changes = <int>[];
    await tester.pumpWidget(
      MaterialApp(
        home: Stack(
          children: [
            const Positioned.fill(child: ColoredBox(color: Color(0xff64bad5))),
            Positioned(
              left: 0,
              top: 160,
              width: 300,
              height: 64,
              child: NativeLiquidTabs(onChange: changes.add),
            ),
          ],
        ),
      ),
    );
    await tester.pump();
    final glyphs = tester.widgetList<Text>(find.byType(Text)).toList();
    expect(glyphs.length, 6);
    final lens = find.byKey(const ValueKey('liquid-tabs-lens'));
    final initialCenter = tester.getCenter(lens).dx;
    final gesture = await tester.startGesture(const Offset(45, 190));
    for (int frame = 0; frame < 12; frame++) {
      await gesture.moveTo(Offset(45 + 17.0 * frame, 190));
      await tester.pump(const Duration(microseconds: 8333));
      final now = tester.widgetList<Text>(find.byType(Text)).toList();
      for (int i = 0; i < now.length; i++) {
        expect(
          identical(now[i], glyphs[i]),
          isTrue,
          reason:
              'The 120Hz drag must not rebuild Text/Icon glyphs every frame',
        );
      }
      expect(changes, isEmpty);
    }
    expect(
      tester.getCenter(lens).dx,
      greaterThan(initialCenter + 30),
      reason:
          'The spring must advance while input arrives every frame, not only after the finger stops',
    );
    await gesture.up();
    await tester.pumpAndSettle();
    expect(changes, [2]);
    expect(tester.binding.transientCallbackCount, 0);
    expect(
      SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
      isNull,
    );
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
  });

  testWidgets(
    'pointer bursts retarget once per frame and keep the final sample',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(300, 240);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      final capabilities = await tester.runAsync(
        () => LiquidProgram.capabilities(),
      );
      expect(capabilities?['available'], isTrue);
      final changes = <int>[];
      await tester.pumpWidget(
        MaterialApp(
          home: Stack(
            children: [
              const Positioned.fill(
                child: ColoredBox(color: Color(0xff64bad5)),
              ),
              Positioned(
                left: 0,
                top: 160,
                width: 300,
                height: 64,
                child: NativeLiquidTabs(onChange: changes.add),
              ),
            ],
          ),
        ),
      );
      await tester.pump();
      final dynamic motion = tester.state(find.byType(NativeLiquidTabs));
      final gesture = await tester.startGesture(const Offset(45, 190));
      await tester.pump(const Duration(milliseconds: 600));
      await gesture.moveBy(const Offset(20, 0));
      await tester.pump(const Duration(microseconds: 8333));
      final int previous = motion.debugDragRetargetCount;
      for (int event = 0; event < 8; event++) {
        await gesture.moveBy(const Offset(12, 0));
      }
      expect(motion.debugHasPendingDragFrame, isTrue);
      expect(motion.debugDragRetargetCount, previous);
      await tester.pump(const Duration(microseconds: 8333));
      expect(motion.debugDragRetargetCount, previous + 1);
      expect(motion.debugHasPendingDragFrame, isFalse);
      expect(changes, isEmpty);
      // Release before the next frame: this unrendered displacement must still
      // determine the final selected tab and must leave no scheduled callback.
      await gesture.moveBy(const Offset(90, 0));
      expect(motion.debugHasPendingDragFrame, isTrue);
      await gesture.up();
      expect(motion.debugHasPendingDragFrame, isFalse);
      await tester.pumpAndSettle();
      expect(changes, [2]);
      expect(tester.binding.transientCallbackCount, 0);
      expect(
        SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
        isNull,
      );
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump();
    },
  );

  testWidgets('unmount cancels a queued drag frame', (tester) async {
    final capabilities = await tester.runAsync(
      () => LiquidProgram.capabilities(),
    );
    expect(capabilities?['available'], isTrue);
    await tester.pumpWidget(
      MaterialApp(
        home: Align(
          alignment: Alignment.bottomCenter,
          child: SizedBox(
            width: 300,
            height: 64,
            child: NativeLiquidTabs(onChange: (_) {}),
          ),
        ),
      ),
    );
    await tester.pump();
    final dynamic motion = tester.state(find.byType(NativeLiquidTabs));
    final center = tester.getCenter(find.byType(NativeLiquidTabs));
    final gesture = await tester.startGesture(center - const Offset(100, 0));
    await gesture.moveBy(const Offset(20, 0));
    await gesture.moveBy(const Offset(20, 0));
    expect(motion.debugHasPendingDragFrame, isTrue);
    await tester.pumpWidget(const SizedBox.shrink());
    expect(motion.debugHasPendingDragFrame, isFalse);
    await gesture.cancel();
    await tester.pump();
    expect(tester.binding.transientCallbackCount, 0);
    expect(
      SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
      isNull,
    );
    expect(tester.takeException(), isNull);
  });

  testWidgets('overscroll reverses immediately and keeps the existing chase', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(300, 240);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    final capabilities = await tester.runAsync(
      () => LiquidProgram.capabilities(),
    );
    expect(capabilities?['shader_ready'], isTrue);
    final changes = <int>[];
    await tester.pumpWidget(
      MaterialApp(
        home: Align(
          alignment: Alignment.bottomCenter,
          child: SizedBox(
            width: 300,
            height: 64,
            child: NativeLiquidTabs(onChange: changes.add),
          ),
        ),
      ),
    );
    await tester.pump();
    final dynamic motion = tester.state(find.byType(NativeLiquidTabs));
    final start =
        tester.getCenter(find.byType(NativeLiquidTabs)) - const Offset(100, 0);
    final gesture = await tester.startGesture(start);
    await gesture.moveBy(const Offset(20, 0));
    await gesture.moveBy(const Offset(3000, 0));
    await tester.pump(const Duration(microseconds: 8333));
    expect(motion.debugPanelDisplacement, 300);
    final int retargets = motion.debugDragRetargetCount;
    expect(retargets, 1);
    await gesture.moveBy(const Offset(3000, 0));
    await tester.pump(const Duration(microseconds: 8333));
    expect(motion.debugPanelDisplacement, 300);
    expect(
      motion.debugDragRetargetCount,
      retargets,
      reason:
          'Repeated input against the same clamped target retains its spring',
    );
    await gesture.moveBy(const Offset(-30, 0));
    await tester.pump(const Duration(microseconds: 8333));
    expect(
      motion.debugPanelDisplacement,
      270,
      reason: 'Reverse movement must not first repay invisible overscroll',
    );
    expect(motion.debugDragRetargetCount, retargets + 1);
    // The last overscroll sample is flushed on release without a frame, and
    // must stay bounded while preserving the final target/callback.
    await gesture.moveBy(const Offset(6000, 0));
    await gesture.up();
    expect(motion.debugPanelDisplacement, 300);
    expect(motion.debugHasPendingDragFrame, isFalse);
    await tester.pumpAndSettle();
    expect(changes, [2]);
    expect(tester.binding.transientCallbackCount, 0);
    expect(
      SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
      isNull,
    );
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
  });

  testWidgets('held inner shadow retains local path across drag transforms', (
    tester,
  ) async {
    final capabilities = await tester.runAsync(
      () => LiquidProgram.capabilities(),
    );
    expect(capabilities?['available'], isTrue);
    Future<void> render({
      double x = 40,
      double scale = 1,
      double width = 160,
      double press = 1,
      BorderRadius radii = const BorderRadius.all(Radius.circular(28)),
    }) async {
      await tester.pumpWidget(
        MaterialApp(
          home: Stack(
            children: [
              const Positioned.fill(
                child: ColoredBox(color: Color(0xff64bad5)),
              ),
              Positioned(
                left: x,
                top: 40,
                width: width,
                height: 80,
                child: Transform.scale(
                  scale: scale,
                  child: LiquidSurface(
                    borderRadius: radii,
                    settings: LiquidSettings(
                      press: press,
                      pointer: Offset(x, 40),
                      innerShadow: true,
                      highlight: 0,
                    ),
                    child: const SizedBox.expand(),
                  ),
                ),
              ),
            ],
          ),
        ),
      );
      await tester.pump();
    }

    await render();
    final surface = tester.allRenderObjects
        .whereType<RenderLiquidSurface>()
        .toSet()
        .single;
    final path = surface.debugInnerShadowPath;
    expect(path, isNotNull);
    await render(x: 80, scale: 1.3);
    expect(identical(surface.debugInnerShadowPath, path), isTrue);
    await render(press: .6);
    final pressed = surface.debugInnerShadowPath;
    expect(identical(pressed, path), isFalse);
    await render(press: .6, width: 180);
    final resized = surface.debugInnerShadowPath;
    expect(identical(resized, pressed), isFalse);
    await render(
      press: .6,
      width: 180,
      radii: const BorderRadius.all(Radius.circular(16)),
    );
    expect(identical(surface.debugInnerShadowPath, resized), isFalse);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
  });
}
