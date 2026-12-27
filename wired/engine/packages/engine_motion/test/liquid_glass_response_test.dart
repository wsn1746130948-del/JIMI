import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';

const _size = Size(320, 180);
const _boundaryKey = ValueKey<String>('calibration-field');

Widget _scene(Widget child, {bool reduced = false}) => Directionality(
      textDirection: TextDirection.ltr,
      child: MediaQuery(
        data: MediaQueryData(disableAnimations: reduced),
        child: Center(
          child: RepaintBoundary(
            key: _boundaryKey,
            child: SizedBox.fromSize(size: _size, child: child),
          ),
        ),
      ),
    );

// Both images are identical except for three-pixel-wide vertical source lines.
// These colored lines are the only signal remaining when we subtract the two
// images after passing them through the same lens and illumination.
Future<ui.Image> _texture({required bool withLines}) async {
  final recorder = ui.PictureRecorder();
  final canvas = Canvas(recorder);
  final ink = Paint()..isAntiAlias = false;
  canvas.drawColor(const Color(0xff182638), BlendMode.src);
  for (var y = 6; y < _size.height; y += 20) {
    ink.color = const Color(0xff40536b);
    canvas.drawRect(Rect.fromLTWH(0, y.toDouble(), _size.width, 1), ink);
  }
  if (withLines) {
    for (var x = 10; x < _size.width; x += 24) {
      ink.color = const Color(0xff54ffe1);
      canvas.drawRect(Rect.fromLTWH(x.toDouble(), 0, 3, 90), ink);
      ink.color = const Color(0xffff7564);
      canvas.drawRect(Rect.fromLTWH(x.toDouble(), 90, 3, 90), ink);
    }
  }
  final picture = recorder.endRecording();
  try {
    return await picture.toImage(_size.width.toInt(), _size.height.toInt());
  } finally {
    picture.dispose();
  }
}

Future<Uint8List> _frame(WidgetTester tester, {String? name}) async {
  final boundary = tester.renderObject<RenderRepaintBoundary>(
    find.byKey(_boundaryKey),
  );
  return (await tester.runAsync(() async {
    final image = await boundary.toImage(pixelRatio: 1);
    try {
      final bytes =
          (await image.toByteData(format: ui.ImageByteFormat.rawRgba))!;
      final dir = Platform.environment['LIQUID_GLASS_EVIDENCE_DIR'];
      if (dir != null && name != null) {
        await Directory(dir).create(recursive: true);
        final png = (await image.toByteData(format: ui.ImageByteFormat.png))!;
        await File('$dir/$name.png').writeAsBytes(Uint8List.sublistView(png));
      }
      return Uint8List.sublistView(bytes);
    } finally {
      image.dispose();
    }
  }))!;
}

int _difference(Uint8List a, Uint8List b, int x, int y) {
  final i = (y * _size.width.toInt() + x) * 4;
  return (a[i] - b[i]).abs() +
      (a[i + 1] - b[i + 1]).abs() +
      (a[i + 2] - b[i + 2]).abs();
}

typedef _ImagePair = ({Uint8List lines, Uint8List plain});

double? _lineCenter(_ImagePair pair, int sourceX, int y) {
  double sum = 0;
  double weightedX = 0;
  for (var x = sourceX - 11; x <= sourceX + 11; x++) {
    final signal = _difference(pair.lines, pair.plain, x, y);
    if (signal < 18) continue;
    sum += signal;
    weightedX += x * signal;
  }
  return sum > 90 ? weightedX / sum : null;
}

Future<void> _waitForPaint(WidgetTester tester, bool Function() ready) async {
  for (var i = 0; i < 80 && !ready(); i++) {
    await tester
        .runAsync(() => Future<void>.delayed(const Duration(milliseconds: 8)));
    await tester.pump(const Duration(milliseconds: 16));
  }
  expect(ready(), isTrue,
      reason: 'The texture-sampling fragment program must actually paint.');
}

Future<void> _ticks(WidgetTester tester, int count) async {
  for (var i = 0; i < count; i++) {
    await tester.pump(const Duration(milliseconds: 16));
  }
}

void main() {
  testWidgets(
      'a stationary lens bends input grid lines locally as strain changes',
      (tester) async {
    final striped = (await tester.runAsync(() => _texture(withLines: true)))!;
    final plain = (await tester.runAsync(() => _texture(withLines: false)))!;
    addTearDown(striped.dispose);
    addTearDown(plain.dispose);
    var paintedShader = false;
    Future<_ImagePair> capture({
      required String label,
      bool visible = true,
      Offset strain = Offset.zero,
      Offset contact = Offset.zero,
      double pressure = 0,
    }) async {
      Future<Uint8List> one(ui.Image texture, {String? name}) async {
        await tester.pumpWidget(_scene(LiquidGlassLens(
          texture: texture,
          visible: visible,
          value: 0.5,
          pressure: pressure,
          strain: strain,
          contact: contact,
          onRefractionChanged: (enabled) => paintedShader = enabled,
        )));
        if (visible) await _waitForPaint(tester, () => paintedShader);
        await tester.pump();
        return _frame(tester, name: name);
      }

      final withLines = await one(striped, name: label);
      return (lines: withLines, plain: await one(plain));
    }

    final bare = await capture(label: '00-input', visible: false);
    final rest = await capture(label: '01-at-rest');
    final pulled = await capture(
      label: '02-pulled',
      strain: const Offset(0.85, -0.35),
      contact: const Offset(0.7, -0.4),
      pressure: 0.9,
    );

    // The upper/lower colors distinguish correct sampler Y registration from
    // a vertically mirrored texture on graphics APIs with a different origin.
    int bandSignal(int y, int channel) {
      var signal = 0;
      for (int x = 128; x < 187; x++) {
        final i = (y * _size.width.toInt() + x) * 4 + channel;
        signal += (rest.lines[i] - rest.plain[i]).abs();
      }
      return signal;
    }

    expect(bandSignal(73, 1), greaterThan(1.25 * bandSignal(73, 0)));
    expect(bandSignal(107, 0), greaterThan(1.25 * bandSignal(107, 1)));
    // Follow each source stripe at several heights. A moving tint, rim or
    // specular highlight alone cannot move the differential stripe centroid.
    double maxShift = 0;
    double maxBendAtRest = 0;
    double maxDrivenShift = 0;
    var tracked = 0;
    for (final x in [131, 155, 179]) {
      final restOffsets = <double>[];
      for (var y = 72; y <= 108; y += 2) {
        final input = _lineCenter(bare, x, y)!;
        final stationary = _lineCenter(rest, x, y);
        final held = _lineCenter(pulled, x, y);
        if (stationary == null || held == null) continue;
        tracked++;
        restOffsets.add(stationary - input);
        maxShift = math.max(maxShift, (stationary - input).abs());
        maxDrivenShift = math.max(maxDrivenShift, (stationary - held).abs());
      }
      if (restOffsets.length > 1) {
        maxBendAtRest = math.max(maxBendAtRest,
            restOffsets.reduce(math.max) - restOffsets.reduce(math.min));
      }
    }
    expect(tracked, greaterThan(40));
    expect(maxShift, greaterThan(1.0),
        reason: 'Light from another source coordinate must reach the output.');
    expect(maxBendAtRest, greaterThan(0.65),
        reason: 'One straight source line must bend across rows.');
    expect(maxDrivenShift, greaterThan(0.8),
        reason:
            'For a fixed lens position, strain must change the displacement.');
    var outsideDelta = 0;
    for (var y = 2; y < _size.height - 2; y += 4) {
      for (var x = 2; x < _size.width - 2; x += 4) {
        if (x >= 70 && x <= 250 && y >= 35 && y <= 145) continue;
        outsideDelta =
            math.max(outsideDelta, _difference(bare.lines, rest.lines, x, y));
        outsideDelta =
            math.max(outsideDelta, _difference(bare.lines, pulled.lines, x, y));
      }
    }
    expect(outsideDelta, 0,
        reason: 'Pixels outside the lens must retain the exact source.');
    debugPrint(
        'Grid probe: $tracked centers, max displacement ${maxShift.toStringAsFixed(2)} px, '
        'bend ${maxBendAtRest.toStringAsFixed(2)} px, input-driven displacement '
        '${maxDrivenShift.toStringAsFixed(2)} px, outer RGB delta $outsideDelta.');
    // Observe the plain-image result separately. Contact also deforms the
    // silhouette and redistributes the rim light when there are no source
    // stripes to produce the optical part of the signal.
    var changedMaterialPixels = 0;
    for (var y = 45; y <= 135; y++) {
      for (var x = 80; x <= 240; x++) {
        if (_difference(rest.plain, pulled.plain, x, y) > 80) {
          changedMaterialPixels++;
        }
      }
    }
    expect(changedMaterialPixels, greaterThan(100));
    bool? expensiveFilter;
    await tester.pumpWidget(_scene(LiquidGlassLens(
      texture: striped,
      enableRefraction: false,
      onRefractionChanged: (enabled) => expensiveFilter = enabled,
    )));
    await tester.pumpAndSettle();
    expect(expensiveFilter, isFalse);
    await tester.pumpWidget(const SizedBox());
  });

  for (final reduced in [false, true]) {
    testWidgets('slider drag, snap and idle respect reduced motion = $reduced',
        (tester) async {
      final texture = (await tester.runAsync(() => _texture(withLines: true)))!;
      addTearDown(texture.dispose);
      final changes = <double>[];
      final settled = <double>[];
      var refracting = false;
      await tester.pumpWidget(_scene(
          LiquidGlassSlider(
            texture: texture,
            initialValue: .5,
            divisions: 4,
            onChanged: changes.add,
            onChangeEnd: settled.add,
            onRefractionChanged: (enabled) => refracting = enabled,
          ),
          reduced: reduced));
      await _waitForPaint(tester, () => refracting);
      await tester.pumpAndSettle();
      final slider = find.byType(LiquidGlassSlider);
      LiquidGlassLens lens() =>
          tester.widget<LiquidGlassLens>(find.byType(LiquidGlassLens));
      final center = tester.getCenter(slider);
      final finger = await tester.startGesture(center);
      await _ticks(tester, 3);
      await finger.moveBy(const Offset(55, -12));
      await _ticks(tester, 5);
      final held = lens();
      expect(changes, isNotEmpty);
      expect(held.value, greaterThan(.5));
      if (!reduced) {
        expect(held.pressure, greaterThan(.03));
        expect(held.strain.distance, greaterThan(.03));
        await _frame(tester, name: '03-finger-drag');
      }
      await finger.up();
      await _ticks(tester, 2);
      if (!reduced) await _frame(tester, name: '04-release-32ms');
      await tester.pumpAndSettle();
      expect(settled, isNotEmpty);
      expect(lens().value, closeTo(settled.last, .005));
      expect(
          lens().value * 4, closeTo((lens().value * 4).roundToDouble(), .005));
      expect(lens().pressure, closeTo(0, .005));
      expect(lens().strain.distance, lessThan(.01));
      expect(tester.binding.transientCallbackCount, 0);
      final atRest =
          await _frame(tester, name: reduced ? null : '05-after-snap');
      await tester.pump(const Duration(seconds: 2));
      expect(tester.binding.hasScheduledFrame, isFalse);
      expect(await _frame(tester), orderedEquals(atRest));
      if (reduced) {
        expect(held.strain.distance, closeTo(0, .001));
      }
      await tester.pumpWidget(const SizedBox());
      expect(tester.takeException(), isNull);
    });
  }
  testWidgets('pointer cancel rebounds to the last committed snap',
      (tester) async {
    final texture = (await tester.runAsync(() => _texture(withLines: true)))!;
    addTearDown(texture.dispose);
    final commits = <double>[];
    var refracting = false;
    await tester.pumpWidget(_scene(LiquidGlassSlider(
      texture: texture,
      initialValue: .5,
      divisions: 4,
      onChangeEnd: commits.add,
      onRefractionChanged: (enabled) => refracting = enabled,
    )));
    await _waitForPaint(tester, () => refracting);
    await tester.pumpAndSettle();
    LiquidGlassLens lens() =>
        tester.widget<LiquidGlassLens>(find.byType(LiquidGlassLens));
    var frameIndex = 0;
    Future<void> frame() async {
      await tester.pump(const Duration(milliseconds: 20));
      if (Platform.environment.containsKey('LIQUID_GLASS_EVIDENCE_DIR')) {
        final index = (frameIndex++).toString().padLeft(3, '0');
        await _frame(tester, name: 'gesture-$index');
      }
    }

    await frame();
    final initialPixels = await _frame(tester);
    final center = tester.getCenter(find.byType(LiquidGlassSlider));
    final finger = await tester.startGesture(center);
    for (var i = 0; i < 6; i++) {
      await frame();
    }
    for (var i = 0; i < 12; i++) {
      await finger.moveBy(const Offset(6, -0.9));
      await frame();
    }
    expect(lens().value, greaterThan(.65));
    for (var i = 0; i < 8; i++) {
      await finger.moveBy(const Offset(-5, 1.3));
      await frame();
    }
    await finger.cancel();
    await frame();
    expect(lens().value, greaterThan(.5),
        reason: 'Cancel should continue from the current position.');
    for (var i = 0; i < 47; i++) {
      await frame();
    }
    await tester.pumpAndSettle();
    expect(lens().value, closeTo(.5, .005));
    expect(lens().strain.distance, lessThan(.01));
    expect(commits.where((v) => (v - .5).abs() > .005), isEmpty);
    expect(await _frame(tester), orderedEquals(initialPixels),
        reason:
            'After cancel the settled lens must return to its original pixels.');
    expect(tester.binding.transientCallbackCount, 0);
    await tester.pumpWidget(const SizedBox());
  });
}
