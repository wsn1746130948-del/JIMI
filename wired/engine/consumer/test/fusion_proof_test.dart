// This consumer imports the public glass library only. Verify the joined area's
// pixels, not just offsets of the foreground labels or the controller value.
import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:engine_motion/glass.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';

const _frame = ValueKey('fusion-frame');
const _size = Size(320, 160);
const _blue = Color(0xff17374a);
const _middle = 160;
const _row = 80;

class _Bands extends CustomPainter {
  _Bands(this.line) : super(repaint: line);
  final ValueNotifier<int?> line;

  @override
  void paint(Canvas canvas, Size size) {
    canvas.drawColor(_blue, BlendMode.src);
    if (line.value case final center?) {
      canvas.drawRect(
        Rect.fromLTWH(0, center - 1.0, size.width, 2),
        Paint()..color = const Color(0xffffd34a),
      );
    }
  }

  @override
  bool shouldRepaint(_Bands oldDelegate) => oldDelegate.line != line;
}

Future<Uint8List> _read(
  WidgetTester tester,
  String label, {
  bool settle = true,
}) async {
  if (settle) await tester.pumpAndSettle(const Duration(milliseconds: 40));
  final root = tester.renderObject<RenderRepaintBoundary>(find.byKey(_frame));
  return (await tester.runAsync(() async {
    final image = await root.toImage();
    try {
      final dir = Platform.environment['FUSION_EVIDENCE'];
      if (dir != null) {
        await Directory(dir).create(recursive: true);
        final png = (await image.toByteData(format: ui.ImageByteFormat.png))!;
        await File(
          '$dir/calibration-$label.png',
        ).writeAsBytes(Uint8List.sublistView(png));
      }
      final data =
          (await image.toByteData(format: ui.ImageByteFormat.rawRgba))!;
      return Uint8List.sublistView(data);
    } finally {
      image.dispose();
    }
  }))!;
}

int _red(Uint8List pixels, int x, int y) =>
    pixels[(y * _size.width.toInt() + x) * 4];

/// The background stripe is straight outside the connected shape. Subtract a
/// capture with the stripe off so the tint and specular rim cancel out.
double _stripeY(Uint8List flat, Uint8List striped, int x) {
  var sum = 0, weighted = 0;
  for (var y = _row - 34; y <= _row + 34; y++) {
    final delta = (_red(striped, x, y) - _red(flat, x, y)).abs();
    if (delta > 12) {
      sum += delta;
      weighted += y * delta;
    }
  }
  expect(
    sum,
    greaterThan(75),
    reason: 'The source stripe must be visible at x=$x',
  );
  return weighted / sum;
}

int _neckHeight(Uint8List image) => _columnHeight(image, _middle);

int _columnHeight(Uint8List image, int column) {
  final reference = _red(image, 6, _row);
  return List.generate(
    72,
    (i) => _red(image, column, _row - 36 + i),
  ).where((value) => value > reference + 12).length;
}

void main() {
  testWidgets(
    'the optical bridge has one skin and bends a moving source; the split gap is transparent',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = _size;
      addTearDown(tester.view.reset);
      final line = ValueNotifier<int?>(null);
      final split = ValueNotifier(false);
      addTearDown(line.dispose);
      addTearDown(split.dispose);
      final captures = <int>[];
      final optics = <bool>[];
      final actions = [
        for (final side in [-1, 1])
          GlassFusionAction(
            id: side,
            label: side == -1 ? 'Left' : 'Right',
            compactRect: Rect.fromCenter(
              center: Offset(_middle + side * 34.0, _row.toDouble()),
              width: 64,
              height: 64,
            ),
            expandedRect: Rect.fromCenter(
              center: Offset(_middle + side * 76.0, _row.toDouble()),
              width: 64,
              height: 64,
            ),
            onPressed: () => split.value = !split.value,
            child: const SizedBox.shrink(),
          ),
      ];
      await tester.pumpWidget(
        MaterialApp(
          home: RepaintBoundary(
            key: _frame,
            child: GlassScene(
              onCapture: captures.add,
              backdrop: CustomPaint(painter: _Bands(line)),
              child: ValueListenableBuilder(
                valueListenable: split,
                builder:
                    (_, expanded, _) => GlassFusionGroup(
                      expanded: expanded,
                      onExpansionChanged: (value) => split.value = value,
                      actions: actions,
                      spacing: 24,
                      tint: const Color(0x706ac7e7),
                      onRefractionChanged: optics.add,
                    ),
              ),
            ),
          ),
        ),
      );
      // Runtime shader loading completes outside the fake frame clock.
      for (var i = 0; i < 80 && !optics.contains(true); i++) {
        await tester.runAsync(
          () => Future<void>.delayed(const Duration(milliseconds: 10)),
        );
        await tester.pump(const Duration(milliseconds: 40));
      }
      expect(
        optics.lastOrNull,
        isTrue,
        reason: 'Optical tests require the runtime shader.',
      );
      final joined = await _read(tester, 'joined');
      final neck = _neckHeight(joined);
      expect(
        neck,
        greaterThan(10),
        reason: 'Two disjoint 64-pixel disks have a 4-pixel gap here.',
      );
      // No two independent inside-edge highlights may survive at the old seam.
      // Only a localized arc faces the key light. The former centerline
      // peak is unwanted now and the whole capsule should have equal height.
      final rim = [
        for (var y = 50; y < 64; y++)
          for (var x = 96; x < 118; x++) _red(joined, x, y),
      ].reduce(math.max);
      expect(_columnHeight(joined, 126), closeTo(neck, 2));
      expect(_columnHeight(joined, 194), closeTo(neck, 2));
      expect(neck, closeTo(64, 2));
      final seam = [for (var x = 154; x < 166; x++) _red(joined, x, _row)];
      expect(seam.reduce(math.max) - seam.reduce(math.min), lessThan(25));
      expect(rim, greaterThan(seam.reduce(math.max) + 4));
      final offset = math.max(4, (neck * .26).round());
      line.value = _row - offset;
      final upper = await _read(tester, 'upper');
      line.value = _row + offset;
      final lower = await _read(tester, 'lower');
      final outsideA = _stripeY(joined, upper, 8);
      final outsideB = _stripeY(joined, lower, 8);
      final throughA = _stripeY(joined, upper, _middle);
      final throughB = _stripeY(joined, lower, _middle);
      expect(outsideB - outsideA, closeTo(offset * 2, .1));
      expect(throughB - throughA, greaterThan(offset.toDouble()));
      final bend = math.max(
        (throughA - outsideA).abs(),
        (throughB - outsideB).abs(),
      );
      expect(
        bend,
        greaterThan(.5),
        reason: 'A translucent bridge leaves the line in place.',
      );
      // Keep both button positions fixed. Pressure must alter the actual
      // refraction at the held action, not merely its overlay or tint.
      final contact = actions.last.compactRect.center;
      final probe = contact.dx.round();
      final restingStripe = _stripeY(joined, lower, probe);
      final held = await tester.startGesture(contact);
      final lit = await _read(tester, 'held-line');
      line.value = null;
      final plain = await _read(tester, 'held');
      final pressedStripe = _stripeY(plain, lit, probe);
      final pressureBend = (pressedStripe - restingStripe).abs();
      expect(pressureBend, greaterThan(.5));
      expect(_stripeY(plain, lit, 8), closeTo(outsideB, .1));
      await held.cancel();
      final released = await _read(tester, 'joined-again');
      expect(_neckHeight(released), neck);
      expect(split.value, isFalse);
      final beforeSplit = captures.length;
      await tester.tapAt(actions.last.compactRect.center);
      await tester.pump();
      final heights = <int>[];
      for (var step = 0; step < 16; step++) {
        await tester.pump(const Duration(milliseconds: 10));
        heights.add(
          _neckHeight(await _read(tester, 'part-$step', settle: false)),
        );
      }
      expect(
        heights
            .where((height) => height > 0 && height < neck - 2)
            .toSet()
            .length,
        greaterThanOrEqualTo(2),
        reason: 'The same neck must visibly narrow before the surfaces part.',
      );
      final separated = await _read(tester, 'split');
      expect(split.value, isTrue);
      expect(_neckHeight(separated), 0);
      expect(_red(separated, _middle, _row), _red(separated, 6, _row));
      expect(
        _red(separated, 84, _row),
        greaterThan(_red(separated, 6, _row) + 12),
      );
      expect(
        _red(separated, 236, _row),
        greaterThan(_red(separated, 6, _row) + 12),
      );
      expect(
        captures.length,
        beforeSplit,
        reason: 'Moving only the lenses reuses the scene.',
      );
      line.value = _row + offset;
      final separatedLine = await _read(tester, 'split-line');
      expect(
        _stripeY(separated, separatedLine, _middle),
        closeTo(outsideB, .1),
      );
      final atRest = captures.length;
      for (var i = 0; i < 6; i++) {
        await tester.pump(const Duration(milliseconds: 200));
      }
      expect(captures.length, atRest);
      expect(tester.binding.transientCallbackCount, 0);
      expect(tester.binding.hasScheduledFrame, isFalse);
      // A host that supplies its own geometry and gestures should obtain the
      // same contours and optical displacement as the action group above.
      final lowLevel = <bool>[];
      await tester.pumpWidget(
        MaterialApp(
          home: RepaintBoundary(
            key: _frame,
            child: GlassScene(
              backdrop: CustomPaint(painter: _Bands(line)),
              child: Builder(
                builder:
                    (context) => GlassFusionSurface.lobes(
                      rectangles: [
                        for (final action in actions) action.compactRect,
                      ],
                      spacing: 24,
                      theme: const GlassControlTheme(tint: Color(0x706ac7e7)),
                      source: GlassScene.sourceOf(context),
                      onRefractionChanged: lowLevel.add,
                      child: const SizedBox.expand(),
                    ),
              ),
            ),
          ),
        ),
      );
      final lobes = await _read(tester, 'lobes-line');
      expect(lowLevel.lastOrNull, isTrue);
      expect(_stripeY(joined, lobes, _middle), closeTo(throughB, .1));
      line.value = null;
      expect(_neckHeight(await _read(tester, 'lobes')), neck);
      debugPrint(
        'Optical group (logical pixels): joined height $neck, split height 0, '
        '10 ms profile $heights, seam red range ${seam.reduce(math.min)}–${seam.reduce(math.max)}, outer peak $rim, '
        'stripe outside ${(outsideB - outsideA).toStringAsFixed(2)}, '
        'through bridge ${(throughB - throughA).toStringAsFixed(2)}, '
        'maximum displacement ${bend.toStringAsFixed(2)}, '
        'pressure offset ${pressureBend.toStringAsFixed(2)}. '
        'New captures from splitting 0, idle captures 0.',
      );
      await tester.pumpWidget(const SizedBox.shrink());
      expect(tester.takeException(), isNull);
    },
  );
}
