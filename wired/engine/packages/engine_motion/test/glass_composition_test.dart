import 'dart:ui' as ui;

import 'package:engine_motion/glass.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  testWidgets('optics and label share the press pose without changing layout', (
    tester,
  ) async {
    var activations = 0;
    const ink = ValueKey('test-ink');
    await tester.pumpWidget(
      MaterialApp(
        home: Center(
          child: GlassControl(
            onPressed: () => activations++,
            child: const SizedBox(width: 160, height: 54, key: ink),
          ),
        ),
      ),
    );
    final surface = find.byType(GlassControlSurface);
    final caption = find.byKey(ink);
    final initial = tester.getRect(caption);
    final gesture = await tester.startGesture(initial.center);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 120));
    final pose = tester.getRect(caption);
    expect(pose, tester.getRect(surface));
    expect(pose.center.dy, greaterThan(initial.center.dy + 1));
    expect(pose.width, lessThan(initial.width));
    expect(tester.getSize(caption), initial.size);
    await gesture.up();
    await tester.pumpAndSettle();
    expect(tester.getRect(caption), initial);
    expect(activations, 1);
  });

  test('smooth glass silhouette bridges only nearby lobes', () {
    const anchor = Offset(44, 50);
    const near = Offset(104, 50);
    const remote = Offset(206, 50);
    final merged = const GlassFusionShape(anchor, near, 30, 26).outline();
    final split = const GlassFusionShape(anchor, remote, 30, 9).outline();
    expect(merged.contains(const Offset(74, 53)), isTrue);
    expect(split.contains(const Offset(125, 50)), isFalse);
    expect(split.contains(anchor), isTrue);
    expect(split.contains(remote), isTrue);
  });

  testWidgets('fusion shader covers the bridge, not the separated gap',
      (tester) async {
    const stage = ValueKey('fusion-frame');
    var sampled = false;
    final merged = ValueNotifier(false);
    addTearDown(merged.dispose);
    await tester.pumpWidget(MaterialApp(
      home: Center(
        child: RepaintBoundary(
          key: stage,
          child: SizedBox(
            width: 260,
            height: 100,
            child: GlassScene(
              theme: const GlassControlTheme(tint: Color(0x889C201A)),
              backdrop: const ColoredBox(color: Color(0xff132840)),
              child: ValueListenableBuilder(
                valueListenable: merged,
                builder: (context, together, child) => GlassControlSurface(
                  fusion: GlassFusionShape(
                    const Offset(60, 50),
                    together ? const Offset(120, 50) : const Offset(200, 50),
                    28,
                    24,
                  ),
                  onRefractionChanged: (value) => sampled = value,
                  child: const SizedBox.expand(),
                ),
              ),
            ),
          ),
        ),
      ),
    ));
    for (var i = 0; i < 25 && !sampled; i++) {
      await tester.runAsync(
          () => Future<void>.delayed(const Duration(milliseconds: 20)));
      await tester.pumpAndSettle();
    }
    expect(sampled, isTrue);
    Future<int> red(int x, int y) async {
      final target =
          tester.renderObject<RenderRepaintBoundary>(find.byKey(stage));
      return (await tester.runAsync(() async {
        final frame = await target.toImage();
        try {
          final data =
              (await frame.toByteData(format: ui.ImageByteFormat.rawRgba))!;
          return data.getUint8((y * frame.width + x) * 4);
        } finally {
          frame.dispose();
        }
      }))!;
    }

    expect(await red(90, 50), 0x13);
    merged.value = true;
    await tester.pumpAndSettle();
    expect(await red(90, 50), greaterThan(0x13 + 20));
    expect(await red(90, 8), 0x13);
  });

  testWidgets(
    'drag docks and separates, while cancellation restores the value',
    (tester) async {
      var docked = false;
      var changes = 0;
      await tester.pumpWidget(
        MaterialApp(
          home: Center(
            child: SizedBox(
              width: 340,
              child: StatefulBuilder(
                builder: (context, update) => GlassDock(
                  docked: docked,
                  onChanged: (value) => update(() {
                    docked = value;
                    changes++;
                  }),
                ),
              ),
            ),
          ),
        ),
      );
      final handle = find.byKey(const ValueKey('glass-dock-handle'));
      final separated = tester.getCenter(handle);
      final g = await tester.startGesture(separated);
      await g.moveBy(const Offset(-28, 0));
      await g.moveBy(const Offset(-217, 0));
      await tester.pump(const Duration(milliseconds: 280));
      await g.up();
      await tester.pumpAndSettle();
      expect(docked, true);
      expect(tester.getCenter(handle).dx, lessThan(separated.dx - 180));
      final joined = tester.getCenter(handle);
      final cancel = await tester.startGesture(joined);
      await cancel.moveBy(const Offset(24, 0));
      await cancel.moveBy(const Offset(213, 0));
      await tester.pump(const Duration(milliseconds: 230));
      await cancel.cancel();
      await tester.pumpAndSettle();
      expect(tester.getCenter(handle), joined);
      expect(changes, 1);
      final release = await tester.startGesture(joined);
      await release.moveBy(const Offset(22, 0));
      await release.moveBy(const Offset(215, 0));
      await tester.pump(const Duration(milliseconds: 230));
      await release.up();
      await tester.pumpAndSettle();
      expect(docked, false);
      expect(tester.getCenter(handle), separated);
      expect(changes, 2);
    },
  );
}
