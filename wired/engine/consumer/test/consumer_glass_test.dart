import 'dart:io';
import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:engine_motion/glass.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:glass_consumer/main.dart' as app;

const _width = 390;
const _height = 660;
final _button = find.byKey(const ValueKey('consumer-step'));
final _choice = find.byKey(const ValueKey('consumer-lines'));
final _reset = find.byKey(const ValueKey('consumer-reset'));

void _viewport(WidgetTester t) {
  t.view.devicePixelRatio = 1;
  t.view.physicalSize = const Size(_width * 1.0, _height * 1.0);
  addTearDown(t.view.resetDevicePixelRatio);
  addTearDown(t.view.resetPhysicalSize);
}

// GPU readback and fragment-program loading run outside the fake frame clock.
Future<void> _frame(WidgetTester t, [int ms = 20]) async {
  await t.pump(Duration(milliseconds: ms));
  await t.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 9)));
}

Future<void> _quiet(WidgetTester t) async {
  for (var i = 0; i < 60; i++) {
    await _frame(t);
    if (t.binding.hasScheduledFrame || t.binding.transientCallbackCount != 0) {
      continue;
    }
    await _frame(t);
    if (!t.binding.hasScheduledFrame && t.binding.transientCallbackCount == 0) {
      return;
    }
  }
  fail('The idle consumer still schedules frames.');
}

Future<Uint8List> _raster(WidgetTester t, {String? name}) async {
  final box = t.renderObject<RenderRepaintBoundary>(
    find.byKey(const ValueKey('consumer-frame')),
  );
  return (await t.runAsync(() async {
    // Snapshot the frame actually submitted. During motion the scene may
    // already have dirtied the next frame after publishing its source image.
    final layer = box.debugLayer! as OffsetLayer;
    final image = await layer.toImage(box.paintBounds, pixelRatio: 1);
    try {
      expect(image.width, _width);
      expect(image.height, _height);
      final data =
          (await image.toByteData(format: ui.ImageByteFormat.rawRgba))!;
      final dir = Platform.environment['GLASS_CONSUMER_EVIDENCE'];
      if (name != null && dir != null) {
        final png = (await image.toByteData(format: ui.ImageByteFormat.png))!;
        await Directory(dir).create(recursive: true);
        await File(
          '$dir/consumer-$name.png',
        ).writeAsBytes(Uint8List.sublistView(png));
      }
      return Uint8List.sublistView(data);
    } finally {
      image.dispose();
    }
  }))!;
}

typedef _Pair = ({Uint8List lines, Uint8List plain});

Future<_Pair> _onOff(WidgetTester t, String name) async {
  await _quiet(t);
  final lines = await _raster(t, name: name);
  await t.tap(_choice, pointer: 18);
  await _quiet(t);
  final plain = await _raster(t);
  await t.tap(_choice, pointer: 19);
  await _quiet(t);
  return (lines: lines, plain: plain);
}

double? _lineX(_Pair p, int x0, int y) {
  double weight = 0, xWeight = 0;
  for (var x = x0 - 13; x <= x0 + 13; x++) {
    if (x < 0 || x >= _width) continue;
    final i = (y * _width + x) * 4;
    final diff =
        (p.lines[i] - p.plain[i]).abs() +
        (p.lines[i + 1] - p.plain[i + 1]).abs() +
        (p.lines[i + 2] - p.plain[i + 2]).abs();
    if (diff < 16) continue;
    weight += diff;
    xWeight += diff * x;
  }
  return weight > 75 ? xWeight / weight : null;
}

typedef _Line = ({int x, int y});

/// The row immediately outside the control sees the same straight source lines.
/// Subtracting line-off from line-on rejects text, surface tint and highlights.
Map<_Line, double> _deflection(_Pair p, Rect control, int phase) {
  final map = <_Line, double>{};
  final top = control.top.ceil();
  final bottom = control.bottom.floor();
  for (var x = 9 + phase; x < _width; x += 28) {
    if (x < control.left + 8 || x > control.right - 8) continue;
    final direct = _lineX(p, x, top - 9);
    if (direct == null) continue;
    for (var y = top + 5; y <= bottom - 5; y += 2) {
      // Work above/below opaque labels and icon glyphs.
      if ((y - control.center.dy).abs() < 14) continue;
      final through = _lineX(p, x, y);
      if (through != null) map[(x: x, y: y)] = through - direct;
    }
  }
  return map;
}

double _maxAbs(Iterable<double> values) =>
    values.map((x) => x.abs()).reduce(math.max);

bool _focusWithin(Key key) {
  final focus = FocusManager.instance.primaryFocus?.context;
  if (focus == null) return false;
  var found = focus.widget.key == key;
  focus.visitAncestorElements((e) {
    if (e.widget.key == key) found = true;
    return !found;
  });
  return found;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(() async {
    final cjk = Platform.environment['GLASS_CONSUMER_FONT'];
    if (cjk != null) {
      final font = FontLoader('Roboto')
        ..addFont(File(cjk).readAsBytes().then(ByteData.sublistView));
      await font.load();
    }
    final icons = FontLoader('MaterialIcons')
      ..addFont(rootBundle.load('fonts/MaterialIcons-Regular.otf'));
    await icons.load();
  });

  testWidgets(
    'the independently imported app starts with three usable control types',
    (t) async {
      _viewport(t);
      app.main();
      await _quiet(t);
      expect(find.byType(GlassScene), findsOneWidget);
      expect(find.byType(GlassButton), findsOneWidget);
      expect(find.byType(GlassChoice), findsOneWidget);
      expect(t.widget<GlassControl>(_reset).child, isA<Icon>());
      await t.tap(_button);
      await _quiet(t);
      expect(find.text('光栅位移  7 px'), findsOneWidget);
      await t.tap(_reset);
      await _quiet(t);
      expect(find.text('光栅位移  0 px'), findsOneWidget);
      await t.pumpWidget(const SizedBox());
    },
  );

  testWidgets(
    'two independent controls sample the live scene; press warps a stationary stripe',
    (t) async {
      _viewport(t);
      final captures = <int>[];
      await t.pumpWidget(app.OpticsConsumerApp(onCapture: captures.add));
      for (var i = 0; i < 80 && captures.isEmpty; i++) {
        await _frame(t);
      }
      expect(captures, isNotEmpty);
      await _quiet(t);
      final buttonRect = t.getRect(_button);
      final iconRect = t.getRect(_reset);
      final start = await _onOff(t, 'rest');
      final buttonDisplacement = _deflection(start, buttonRect, 0);
      final iconDisplacement = _deflection(start, iconRect, 0);
      expect(buttonDisplacement.length, greaterThan(30));
      expect(iconDisplacement.length, greaterThan(5));
      expect(
        _maxAbs(buttonDisplacement.values),
        greaterThan(1.2),
        reason:
            'A translucent overlay leaves the differential stripe in place.',
      );
      expect(
        _maxAbs(iconDisplacement.values),
        greaterThan(0.8),
        reason: 'A second ordinary icon control shares the optical material.',
      );

      final beforeMotion = captures.length;
      await t.tap(_button);
      for (var i = 0; i < 28; i++) {
        await _frame(t);
      }
      await _quiet(t);
      expect(
        captures.length - beforeMotion,
        greaterThanOrEqualTo(2),
        reason: 'The real CustomPainter moved across more than one snapshot.',
      );
      expect(t.getRect(_button), buttonRect);
      final moved = await _onOff(t, 'moved');
      final outsideY = buttonRect.top.floor() - 9;
      final line = buttonDisplacement.keys.first.x;
      final directBefore = _lineX(start, line, outsideY)!;
      final directAfter = _lineX(moved, line + 7, outsideY)!;
      expect(directAfter - directBefore, closeTo(7, .15));
      final afterDisplacement = _deflection(moved, buttonRect, 7);
      final throughChanges = <double>[];
      for (final entry in buttonDisplacement.entries) {
        final movedLine =
            afterDisplacement[(x: entry.key.x + 7, y: entry.key.y)];
        if (movedLine != null) throughChanges.add(7 + movedLine - entry.value);
      }
      expect(
        throughChanges.where((v) => v > 2).length,
        greaterThan(12),
        reason: 'The stationary control must show the newly moved source.',
      );

      final pressAt = buttonRect.centerLeft + Offset(buttonRect.width * .23, 0);
      final captureBeforePress = captures.length;
      final finger = await t.startGesture(pressAt, pointer: 7);
      await _quiet(t);
      expect(
        captures.length,
        captureBeforePress,
        reason: 'Pressing foreground glass must reuse the stationary source.',
      );
      final held = await _onOff(t, 'pressed');
      final heldDisplacement = _deflection(held, buttonRect, 7);
      final inputDriven = <double>[];
      for (final entry in afterDisplacement.entries) {
        final active = heldDisplacement[entry.key];
        if (active != null) inputDriven.add(active - entry.value);
      }
      expect(
        _maxAbs(inputDriven),
        greaterThan(.65),
        reason:
            'Changing contact with the source stationary must bend the visible line.',
      );
      expect(_lineX(held, line + 7, outsideY), closeTo(directAfter, .15));
      await finger.cancel();
      await _quiet(t);
      // A different control now drives the painter from +7 back to 0. The
      // measured normal button stays in exactly the same layout and touch
      // state on every frame. Sample a label-free patch inside its body.
      await t.tap(_reset);
      var changedFrames = 0;
      Uint8List? previousFrame;
      final surface = find.descendant(
        of: _button,
        matching: find.byType(GlassControlSurface),
      );
      for (var i = 0; i < 25; i++) {
        await _frame(t, 24);
        expect(t.getRect(_button), buttonRect);
        final material = t.widget<GlassControlSurface>(surface);
        expect(material.pressure, 0);
        expect(material.strain, Offset.zero);
        final image = await _raster(
          t,
          name: 'sequence-${i.toString().padLeft(2, '0')}',
        );
        final last = previousFrame;
        if (last != null) {
          var changed = 0;
          for (
            var y = buttonRect.top.ceil() + 10;
            y < buttonRect.top + 24;
            y++
          ) {
            for (
              var x = buttonRect.left.ceil() + 24;
              x < buttonRect.right - 24;
              x++
            ) {
              final index = 4 * (y * _width + x);
              if ((image[index + 1] - last[index + 1]).abs() > 10) changed++;
            }
          }
          if (changed > 20) changedFrames++;
        }
        previousFrame = image;
      }
      expect(changedFrames, greaterThanOrEqualTo(3));
      await _quiet(t);
      final quietPixels = await _raster(t);
      final quietCaptures = captures.length;
      for (var i = 0; i < 7; i++) {
        await _frame(t, 150);
      }
      expect(captures.length, quietCaptures);
      expect(t.binding.transientCallbackCount, 0);
      expect(t.binding.hasScheduledFrame, isFalse);
      expect(await _raster(t), orderedEquals(quietPixels));
      debugPrint(
        'Independent consumer (logical pixels): button ${_maxAbs(buttonDisplacement.values).toStringAsFixed(2)}, '
        'icon ${_maxAbs(iconDisplacement.values).toStringAsFixed(2)}, '
        'outside motion ${(directAfter - directBefore).toStringAsFixed(2)}, '
        'input-driven delta ${_maxAbs(inputDriven).toStringAsFixed(2)}, '
        'untouched-button update frames $changedFrames, idle captures ${captures.length - quietCaptures}.',
      );
      await t.pumpWidget(const SizedBox());
    },
  );

  testWidgets(
    'fallback keeps icon semantics, Tab focus and keyboard activation',
    (t) async {
      _viewport(t);
      t
          .platformDispatcher
          .accessibilityFeaturesTestValue = const FakeAccessibilityFeatures(
        disableAnimations: true,
        highContrast: true,
      );
      addTearDown(t.platformDispatcher.clearAccessibilityFeaturesTestValue);
      final captures = <int>[];
      await t.pumpWidget(
        app.OpticsConsumerApp(
          controlTheme: const GlassControlTheme(enableRefraction: false),
          onCapture: captures.add,
        ),
      );
      await _quiet(t);
      await t.tap(_button);
      await _quiet(t);
      expect(find.text('光栅位移  7 px'), findsOneWidget);
      final node = t.getSemantics(_reset);
      expect(node.label, contains('复位光栅'));
      expect(node.flagsCollection.isButton, isTrue);
      expect(node.getSemanticsData().hasAction(ui.SemanticsAction.tap), isTrue);
      for (
        var i = 0;
        i < 8 && !_focusWithin(const ValueKey('consumer-reset'));
        i++
      ) {
        await t.sendKeyEvent(LogicalKeyboardKey.tab);
        await t.pump();
      }
      expect(_focusWithin(const ValueKey('consumer-reset')), isTrue);
      await t.sendKeyEvent(LogicalKeyboardKey.enter);
      await _quiet(t);
      expect(find.text('光栅位移  0 px'), findsOneWidget);
      final finger = await t.startGesture(t.getCenter(_button));
      await t.pump();
      expect(t.binding.transientCallbackCount, 0);
      await finger.cancel();
      await _quiet(t);
      expect(captures, isEmpty);
      await t.pumpWidget(const SizedBox());
      expect(t.takeException(), isNull);
    },
  );
}
