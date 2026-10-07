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
    await tester.runAsync(() => LiquidProgram.capabilities());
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
    await tester.runAsync(() => LiquidProgram.capabilities());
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
}
