import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart';
import 'package:jimi_liquid_glass/src/primary_motion_scope.dart';
import 'package:jimi_liquid_glass/src/primary_pages.dart';
import 'package:jimi_liquid_glass/src/scene_stack.dart';

class _LayoutCounter extends SingleChildRenderObjectWidget {
  const _LayoutCounter(this.samples, {required super.child});
  final List<Size> samples;

  @override
  RenderObject createRenderObject(BuildContext context) =>
      _CountLayouts(samples);
}

class _CountLayouts extends RenderProxyBox {
  _CountLayouts(this.samples);
  final List<Size> samples;

  @override
  void performLayout() {
    super.performLayout();
    samples.add(size);
  }
}

class _Wallpaper extends CustomPainter {
  int paints = 0;

  @override
  void paint(Canvas canvas, Size size) {
    paints++;
  }

  @override
  bool shouldRepaint(_Wallpaper oldDelegate) => false;
}

Future<List<int>> _pixels(WidgetTester tester, GlobalKey key) async =>
    (await tester.runAsync(() async {
      final boundary =
          key.currentContext!.findRenderObject() as RenderRepaintBoundary;
      final image = await boundary.toImage(pixelRatio: 1);
      try {
        final bytes = await image.toByteData(
          format: ui.ImageByteFormat.rawRgba,
        );
        return bytes!.buffer.asUint8List().toList();
      } finally {
        image.dispose();
      }
    }))!;

void main() {
  testWidgets('a five-page slide refreshes optics on every distinct pixel', (
    tester,
  ) async {
    expect((await tester.runAsync(LiquidProgram.capabilities))?['available'], isTrue);
    tester.view.devicePixelRatio = 2.5;
    addTearDown(tester.view.resetDevicePixelRatio);
    final pages = GlobalKey<NativePrimaryPagesState>();
    const glass = ValueKey('destination');
    Widget scene(int selected) => MaterialApp(
      home: Center(
        child: SizedBox(
          width: 244.25,
          height: 100,
          child: NativePrimaryPages(
            key: pages,
            selectedIndex: selected,
            onSettled: (_) {},
            children: const [
              SizedBox.expand(),
              SizedBox.expand(),
              SizedBox.expand(),
              SizedBox.expand(),
              NativePrimaryMotionScope(
                child: LiquidSurface(key: glass, child: SizedBox.expand()),
              ),
            ],
          ),
        ),
      ),
    );
    await tester.pumpWidget(scene(0));
    await tester.pumpAndSettle();
    await tester.pumpWidget(scene(4));
    await tester.pump();
    final card = tester.renderObject<RenderLiquidSurface>(find.byKey(glass));
    var moving = 0, duplicates = 0, repainted = 0;
    for (var i = 0; i < 120 && pages.currentState!.debugAnimating; i++) {
      final before = card.debugPaintCount;
      final x = card.localToGlobal(Offset.zero).dx;
      await tester.pump(const Duration(microseconds: 8333));
      if (!pages.currentState!.debugAnimating) break;
      final visibleX = card.localToGlobal(Offset.zero).dx;
      if (visibleX == x) {
        duplicates++;
        if (card.debugPaintCount > before) repainted++;
      } else {
        moving++;
        expect(card.debugPaintCount, greaterThan(before));
      }
    }
    debugPrint('OXYGEN_PAGE_MOTION distinct=$moving repeated=$duplicates '
        'redundant_paints=$repainted');
    expect(moving, greaterThan(10));
    expect(duplicates, greaterThan(0));
    expect(repainted, 0);
    await tester.pumpAndSettle();
    expect(pages.currentState!.debugVisiblePages, {4});
  });

  testWidgets(
    'keyboard resizes only exposed Oxygen pages and restores hidden pages before painting',
    (tester) async {
      final samples = List.generate(5, (_) => <Size>[]);
      final pages = [
        for (final s in samples)
          _LayoutCounter(s, child: const SizedBox.expand()),
      ];
      Widget shell(double height, int selected) => MaterialApp(
        home: Align(
          alignment: Alignment.topLeft,
          child: SizedBox(
            width: 320,
            height: height,
            child: NativePrimaryPages(
              selectedIndex: selected,
              onSettled: (_) {},
              children: pages,
            ),
          ),
        ),
      );
      await tester.pumpWidget(shell(540, 3));
      final before = [for (final s in samples) s.length];
      for (final height in [510.0, 460.0, 380.0, 330.0]) {
        await tester.pumpWidget(shell(height, 3));
        expect(samples[3].last.height, height);
      }
      for (final hidden in [0, 1, 2, 4]) {
        expect(samples[hidden].length, before[hidden]);
      }
      await tester.pumpWidget(shell(330, 4));
      await tester.pump(const Duration(milliseconds: 16));
      expect(samples[4].last, const Size(320, 330));
      expect(samples[4].length, before[4] + 1);
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'fully hidden routes keep geometry during keyboard resize and resume on return',
    (tester) async {
      final samples = List.generate(3, (_) => <Size>[]);
      final panes = [
        for (final s in samples)
          _LayoutCounter(s, child: const SizedBox.expand()),
      ];
      Widget shell(double height, int count) => MaterialApp(
        home: Align(
          alignment: Alignment.topLeft,
          child: SizedBox(
            width: 320,
            height: height,
            child: NativeSceneStack(
              ids: List.generate(count, (i) => i),
              children: panes.take(count).toList(),
            ),
          ),
        ),
      );
      await tester.pumpWidget(shell(540, 1));
      await tester.pumpWidget(shell(540, 3));
      final initial = samples[0].length;
      for (final height in [510.0, 460.0, 380.0, 330.0]) {
        await tester.pumpWidget(shell(height, 3));
        expect(samples[2].last.height, height);
      }
      expect(samples[0].length, initial);
      await tester.pumpWidget(shell(330, 1));
      expect(samples[0].last, const Size(320, 330));
      expect(samples[0].length, initial + 1);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('five Oxygen slots retarget without painting lazy blank pages', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(120, 80);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    final key = GlobalKey<NativePrimaryPagesState>();
    final capture = GlobalKey();
    final settled = <int>[];
    final wallpaper = _Wallpaper();
    // Search and chat deliberately match Oxygen's unbuilt lazy slots. A direct
    // home/life/mine transition must never scroll across either blank subtree.
    Widget scene(int selected) => MaterialApp(
      home: RepaintBoundary(
        key: capture,
        child: Stack(
          fit: StackFit.expand,
          children: [
            CustomPaint(painter: wallpaper),
            NativePrimaryPages(
              key: key,
              selectedIndex: selected,
              onSettled: settled.add,
              children: const [
                ColoredBox(color: Color(0xffff0000)), // life 0
                SizedBox.expand(), // search 1
                ColoredBox(color: Color(0xff0000ff)), // home 2
                SizedBox.expand(), // chat 3
                ColoredBox(color: Color(0xff00ff00)), // mine 4
              ],
            ),
          ],
        ),
      ),
    );
    await tester.pumpWidget(scene(2));
    final render = tester.allRenderObjects
        .whereType<RenderPrimaryTrack>()
        .toSet()
        .single;
    final layouts = render.debugLayoutCount;

    Future<void> checkFrame() async {
      expect(render.debugLayoutCount, layouts);
      expect(render.debugPaintedPages.length, inInclusiveRange(1, 2));
      expect(render.debugPaintedPages.every({0, 2, 4}.contains), isTrue);
      final rgba = await _pixels(tester, capture);
      for (var x = 0; x < 120; x++) {
        final at = (40 * 120 + x) * 4;
        expect(rgba[at + 3], 255);
        final total = rgba[at] + rgba[at + 1] + rgba[at + 2];
        expect(
          total,
          inInclusiveRange(200, 300),
          reason:
              'every pixel belongs to a colored page, never a blank slot or seam',
        );
      }
    }

    await tester.pumpWidget(scene(0));
    await tester.pump();
    final initialPaints = wallpaper.paints;
    for (var frame = 0; frame < 6; frame++) {
      await tester.pump(const Duration(microseconds: 8333));
      await checkFrame();
      expect(wallpaper.paints, initialPaints);
    }
    expect(key.currentState!.debugVisiblePages, {0, 2});
    final position = key.currentState!.debugPosition;
    final velocity = key.currentState!.debugVelocity;
    final before = await _pixels(tester, capture);
    await tester.pumpWidget(scene(4));
    expect(key.currentState!.debugPosition, closeTo(position, 1e-8));
    expect(key.currentState!.debugVelocity, closeTo(velocity, 1e-8));
    expect(await _pixels(tester, capture), before);
    for (var frame = 0; frame < 90; frame++) {
      await tester.pump(const Duration(microseconds: 8333));
      await checkFrame();
    }
    await tester.pumpAndSettle();
    expect(settled, [4]);
    expect(render.debugPaintedPages, [4]);
    expect(key.currentState!.debugAnimating, isFalse);
    expect(render.debugLayoutCount, layouts);
  });
}
