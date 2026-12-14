import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:engine_motion/glass.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';

const _shot = ValueKey('optical-frame');

class _Stripe extends CustomPainter {
  _Stripe(this.position) : super(repaint: position);
  final ValueNotifier<int> position;
  @override
  void paint(Canvas canvas, Size size) {
    canvas.drawColor(const Color(0xff122648), BlendMode.src);
    canvas.drawRect(Rect.fromLTWH(0, position.value - 3.0, size.width, 6),
        Paint()..color = const Color(0xfff9f175));
  }

  @override
  bool shouldRepaint(_Stripe oldDelegate) => oldDelegate.position != position;
}

Future<Uint8List> _read(WidgetTester t) async {
  final box = t.renderObject<RenderRepaintBoundary>(find.byKey(_shot));
  return (await t.runAsync(() async {
    final image = await box.toImage();
    try {
      final data = await image.toByteData(format: ui.ImageByteFormat.rawRgba);
      return Uint8List.sublistView(data!);
    } finally {
      image.dispose();
    }
  }))!;
}

// Compare with the same frame without the stripe. Foreground icons, tint,
// and specular contributions cannot be mistaken for the moving background.
double _row(Uint8List plain, Uint8List image, int x) {
  double total = 0, moment = 0;
  for (var y = 134; y < 186; y++) {
    final index = (360 * y + x) * 4;
    final delta = image[index] - plain[index];
    if (delta > 3) {
      total += delta;
      moment += delta * (y + .5);
    }
  }
  expect(total, greaterThan(36), reason: 'stripe visible at x=$x');
  return moment / total;
}

void main() {
  testWidgets(
      'a retained scrolling layer reaches both tab surfaces in the submitted frame',
      (t) async {
    final y = ValueNotifier(-10);
    addTearDown(y.dispose);
    late GlassSceneSource source;
    final captures = <int>[];
    final modes = <bool>[];
    await t.pumpWidget(MaterialApp(
      home: Center(
        child: RepaintBoundary(
          key: _shot,
          child: SizedBox(
            width: 360,
            height: 220,
            child: GlassScene(
              captureRegion: const Rect.fromLTWH(10, 102, 340, 114),
              onCapture: captures.add,
              backdrop:
                  RepaintBoundary(child: CustomPaint(painter: _Stripe(y))),
              child: Builder(builder: (context) {
                source = GlassScene.sourceOf(context)!;
                return Stack(children: [
                  Positioned(
                    left: 24,
                    right: 24,
                    top: 128,
                    child: RepaintBoundary(
                      child: GlassBottomTabs(
                        selectedIndex: 1,
                        onSelected: (_) {},
                        onRefractionChanged: modes.add,
                        items: const [
                          GlassTabItem(label: 'Home', icon: Icons.home),
                          GlassTabItem(label: 'Info', icon: Icons.info),
                          GlassTabItem(label: 'Help', icon: Icons.help),
                        ],
                      ),
                    ),
                  ),
                ]);
              }),
            ),
          ),
        ),
      ),
    ));
    for (int n = 0; n < 50 && !modes.contains(true); n++) {
      await t.runAsync(
          () => Future<void>.delayed(const Duration(milliseconds: 10)));
      await t.pump(const Duration(milliseconds: 16));
    }
    await t.pumpAndSettle();
    expect(modes.lastOrNull, isTrue);
    expect(source.logicalSize, const Size(340, 114));
    final flat = await _read(t);
    final reports = <String>[];
    // Use optically correct, stationary reference samples for each position.
    // A deliberately bent stripe should differ from the unobstructed one.
    const positions = [144, 173, 150, 165, 146, 171, 155, 168];
    final reference = <int, (double, double)>{};
    for (final position in positions) {
      y.value = position;
      await t.pumpAndSettle();
      final still = await _read(t);
      reference[position] = (_row(flat, still, 111), _row(flat, still, 151));
    }
    for (final position in positions) {
      final previous = source.revision;
      y.value = position;
      await t.pump(const Duration(milliseconds: 16));
      // No additional frame and no capture induced by the test's screenshot.
      expect(source.revision, previous + 1);
      expect(captures.last, source.revision);
      final frame = await _read(t);
      expect(source.revision, previous + 1);
      final outside = _row(flat, frame, 6);
      final panel = _row(flat, frame, 111);
      final lens = _row(flat, frame, 151);
      reports.add(
          '$position / ${panel.toStringAsFixed(1)} / ${lens.toStringAsFixed(1)}');
      expect(outside, closeTo(position, .01));
      expect(panel, closeTo(reference[position]!.$1, .01));
      expect(lens, closeTo(reference[position]!.$2, .01));
    }
    debugPrint(
        'Submitted stripe, panel, selected lens (dp) after one 16ms pump per step: ${reports.join("; ")}.');
    final end = source.revision;
    await t.pumpAndSettle();
    await t.pump(const Duration(milliseconds: 500));
    expect(source.revision, end);
    expect(t.binding.hasScheduledFrame, isFalse);
    await t.pumpWidget(const SizedBox());
    await t.pumpAndSettle();
    expect(source.hasImage, isFalse);
    expect(t.takeException(), isNull);
  });

  testWidgets(
      'small scenes opt in, full pages stay capped, recycled layers release the crop',
      (t) async {
    final position = ValueNotifier(28);
    addTearDown(position.dispose);
    late GlassSceneSource small, full;
    final modes = <bool>[];
    Widget scene(
        {bool contrast = false, bool enabled = true, bool visible = true}) {
      return MaterialApp(
          home: MediaQuery(
        data:
            MediaQueryData(size: const Size(800, 600), highContrast: contrast),
        child: GlassScene(
          theme: GlassControlTheme(enableRefraction: enabled),
          backdrop: Stack(fit: StackFit.expand, children: [
            const ColoredBox(color: Colors.white),
            if (visible)
              Positioned(
                  left: 15,
                  top: 65,
                  width: 200,
                  height: 100,
                  child: GlassScene(
                    backdrop: RepaintBoundary(
                        child: CustomPaint(painter: _Stripe(position))),
                    child: Builder(builder: (context) {
                      small = GlassScene.sourceOf(context)!;
                      return RepaintBoundary(
                          child: Center(
                              child: GlassControlSurface(
                        onRefractionChanged: modes.add,
                        child: const SizedBox(width: 130, height: 48),
                      )));
                    }),
                  )),
          ]),
          child: Builder(builder: (context) {
            full = GlassScene.sourceOf(context)!;
            return const Align(
                alignment: Alignment.bottomRight,
                child: GlassControlSurface(
                  child: SizedBox(width: 50, height: 48),
                ));
          }),
        ),
      ));
    }

    await t.pumpWidget(scene());
    for (var n = 0; n < 50 && !modes.contains(true); n++) {
      await t.runAsync(
          () => Future<void>.delayed(const Duration(milliseconds: 10)));
      await t.pump(const Duration(milliseconds: 16));
    }
    await t.pumpAndSettle();
    expect(modes.lastOrNull, isTrue);
    expect(small.isCropped, isTrue);
    expect(full.isCropped, isFalse);
    final beforeSmall = small.revision, beforeFull = full.revision;
    for (int n = 0; n < 8; n++) {
      position.value = 36 + n * 3;
      await t.pump(const Duration(milliseconds: 16));
      expect(small.revision, beforeSmall + n + 1);
    }
    expect(full.revision - beforeFull, lessThanOrEqualTo(3));
    await t.pumpAndSettle();
    final endSmall = small.revision, endFull = full.revision;
    for (int i = 0; i < 4; i++) {
      t.binding.scheduleFrame();
      await t.pump(const Duration(milliseconds: 16));
    }
    expect(small.revision, endSmall);
    expect(full.revision, endFull);
    expect(t.binding.hasScheduledFrame, isFalse);
    await t.pumpWidget(scene(contrast: true));
    await t.pumpAndSettle();
    expect(small.hasImage, isFalse);
    expect(full.hasImage, isFalse);
    expect(modes.last, isFalse);
    await t.pumpWidget(scene(enabled: false));
    await t.pumpAndSettle();
    expect(small.hasImage, isFalse);
    expect(full.hasImage, isFalse);
    await t.pumpWidget(scene());
    await t.pumpAndSettle();
    expect(small.hasImage, isTrue);
    expect(modes.last, isTrue);
    final old = small;
    position.value = 45;
    await t.pumpWidget(scene(visible: false));
    await t.pumpAndSettle();
    expect(old.hasImage, isFalse);
    await t.pumpWidget(scene());
    await t.pumpAndSettle();
    expect(identical(old, small), isFalse);
    expect(small.hasImage, isTrue);
    await t.pumpWidget(const SizedBox());
    await t.pumpAndSettle();
    expect(small.hasImage, isFalse);
    expect(full.hasImage, isFalse);
    expect(t.takeException(), isNull);
  });
}
