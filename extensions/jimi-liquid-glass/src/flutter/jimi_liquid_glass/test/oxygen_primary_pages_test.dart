import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/primary_pages.dart';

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
    // Search and chat deliberately match Oxygen's unbuilt lazy slots. A direct
    // home/life/mine transition must never scroll across either blank subtree.
    Widget scene(int selected) => MaterialApp(
      home: RepaintBoundary(
        key: capture,
        child: NativePrimaryPages(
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
    for (var frame = 0; frame < 6; frame++) {
      await tester.pump(const Duration(microseconds: 8333));
      await checkFrame();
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
