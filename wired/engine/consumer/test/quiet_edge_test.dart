// Run on a uniform background: real stripes in a refracting scene would also
// create a contrast peak. See consumer_glass_test.dart for moving-line tests.
import 'dart:io';
import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:engine_motion/glass.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

const _size = Size(400, 220);
const _frame = ValueKey('edge-frame');
const _button = ValueKey('edge-control');

Widget _scene(
  bool dark,
  ValueChanged<bool> control,
  ValueChanged<bool> tabs, {
  bool optics = true,
  bool selected = false,
  bool ruler = false,
}) {
  final ink = dark ? const Color(0xfff6f9ff) : const Color(0xff171e2a);
  return MaterialApp(
    theme: ThemeData(
      brightness: dark ? Brightness.dark : Brightness.light,
      fontFamily: 'EdgeTest',
    ),
    home: RepaintBoundary(
      key: _frame,
      child: GlassScene(
        theme: GlassControlTheme(enableRefraction: optics),
        backdrop:
            ruler
                ? const _PrintSample()
                : ColoredBox(
                  color:
                      dark ? const Color(0xff21354b) : const Color(0xffd7e7f6),
                ),
        child: Stack(
          children: [
            Positioned(
              top: 26,
              left: 112,
              width: 176,
              height: 56,
              child: GlassControl(
                key: _button,
                selected: selected,
                onPressed: () {},
                radius: 28,
                onRefractionChanged: control,
                foregroundColor: ink,
                tint: dark ? const Color(0x4d94b7d3) : const Color(0x80ffffff),
                child: Center(
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      const Icon(Icons.favorite_border_rounded, size: 20),
                      const SizedBox(width: 7),
                      Text(
                        '收藏',
                        style: TextStyle(
                          inherit: false,
                          color: ink,
                          fontFamily: 'EdgeTest',
                          fontSize: 16,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ),
            Positioned(
              top: 130,
              left: 24,
              right: 24,
              child: GlassBottomTabs(
                selectedIndex: 1,
                onSelected: (_) {},
                onRefractionChanged: tabs,
                items: const [
                  GlassTabItem(label: '首页', icon: Icons.home_outlined),
                  GlassTabItem(label: '相册', icon: Icons.photo_library_rounded),
                  GlassTabItem(label: '手册', icon: Icons.menu_book_rounded),
                ],
              ),
            ),
          ],
        ),
      ),
    ),
  );
}

Future<Uint8List> _pixels(WidgetTester t, String name) async {
  final layer = t.renderObject<RenderRepaintBoundary>(find.byKey(_frame));
  return (await t.runAsync(() async {
    final image = await layer.toImage(pixelRatio: 2);
    try {
      final path = Platform.environment['EDGE_EVIDENCE'];
      if (path != null) {
        await Directory(path).create(recursive: true);
        final png = await image.toByteData(format: ui.ImageByteFormat.png);
        await File('$path/$name.png').writeAsBytes(Uint8List.sublistView(png!));
      }
      final data = await image.toByteData(format: ui.ImageByteFormat.rawRgba);
      return Uint8List.sublistView(data!);
    } finally {
      image.dispose();
    }
  }))!;
}

// Walk from the backdrop into the glass at half-dp intervals. Removing the
// end-to-end tint change leaves the luminance excursions caused by a bright
// rim, a dark inset band or a drop shadow. A smooth monotone tint scores zero.
double _excess(Uint8List data, Offset start, Offset inward) {
  double sample(double d) {
    final point = start + inward * d;
    final i =
        ((point.dy * 2).floor() * (_size.width * 2).toInt() +
            (point.dx * 2).floor()) *
        4;
    return .2126 * data[i] + .7152 * data[i + 1] + .0722 * data[i + 2];
  }

  final outer = sample(-10);
  var last = outer;
  var variation = 0.0;
  for (int i = -19; i <= 24; i++) {
    final current = sample(i / 2);
    variation += (current - last).abs();
    last = current;
  }
  return (variation - (last - outer).abs()) / 2;
}

Map<String, double> _measure(WidgetTester t, Uint8List data) {
  final button = t.getRect(
    find.descendant(
      of: find.byKey(_button),
      matching: find.byType(GlassControlSurface),
    ),
  );
  final panel = t.getRect(find.byKey(GlassBottomTabs.panelKey));
  final lens = t.getRect(find.byKey(GlassBottomTabs.lensKey));
  double median(List<double> values) => (values..sort())[values.length ~/ 2];
  // Sample flat portions on both sides, away from the label and selected tab.
  double horizontal(Rect r, int from, int end, bool top) => median([
    for (final sign in [-1, 1])
      for (var dx = from; dx <= end; ++dx)
        _excess(
          data,
          Offset(r.center.dx + sign * dx, top ? r.top : r.bottom),
          Offset(0, top ? 1 : -1),
        ),
  ]);
  double vertical(bool left) => median([
    for (var dy = -8; dy <= 8; ++dy)
      _excess(
        data,
        Offset(left ? lens.left : lens.right, lens.center.dy + dy),
        Offset(left ? 1 : -1, 0),
      ),
  ]);
  return {
    'buttonTop': horizontal(button, 35, 53, true),
    'buttonBottom': horizontal(button, 35, 53, false),
    'panelTop': horizontal(panel, 100, 125, true),
    'panelBottom': horizontal(panel, 100, 125, false),
    'lensLeft': vertical(true),
    'lensRight': vertical(false),
  };
}

void _check(String name, Map<String, double> readings, {bool held = false}) {
  if (Platform.environment.containsKey('EDGE_EVIDENCE')) {
    debugPrint(
      '$name ${readings.map((k, v) => MapEntry(k, v.toStringAsFixed(1)))}',
    );
  }
  // Limit broad lines to 1/8 of the luminance scale, or 1/6 under touch.
  // Local highlights along a short arc do not dominate a median.
  for (final entry in readings.entries) {
    expect(
      entry.value,
      lessThan(held ? 255 / 6 : 255 / 8),
      reason: '$name ${entry.key} has a broad contour line',
    );
  }
}

Future<void> _mount(
  WidgetTester t,
  bool dark, {
  bool ruler = false,
  bool optics = true,
}) async {
  final ratio = ruler ? 2.0 : 1.0;
  t.view.devicePixelRatio = ratio;
  t.view.physicalSize = _size * ratio;
  addTearDown(t.view.reset);
  bool? button, tabs;
  await t.pumpWidget(
    _scene(
      dark,
      (v) => button = v,
      (v) => tabs = v,
      ruler: ruler,
      optics: optics,
      selected: !optics,
    ),
  );
  // The fragment program is loaded outside the test frame clock.
  for (var i = 0; i < 100 && (button != optics || tabs != optics); ++i) {
    await t.runAsync(
      () => Future<void>.delayed(const Duration(milliseconds: 10)),
    );
    await t.pump(const Duration(milliseconds: 20));
  }
  await t.pumpAndSettle();
  expect(button, optics, reason: 'Unexpected rendering path on button');
  expect(tabs, optics, reason: 'Unexpected rendering path on bar or lens');
}

// Two physical pixels per dp. Each sample is in the interior, clear of the
// control glyphs. The unobstructed right-hand copy provides the reference.
const _targets = {
  'reference': Offset(346, 54),
  'button': Offset(248, 54),
  'panel': Offset(114, 162),
  'lens': Offset(229, 162),
};

class _PrintSample extends StatelessWidget {
  const _PrintSample();
  @override
  Widget build(BuildContext context) => ColoredBox(
    color: const Color(0xffebf1f7),
    child: Stack(
      children: [
        for (final point in _targets.values)
          Positioned.fromRect(
            rect: Rect.fromCenter(center: point, width: 20, height: 20),
            child: CustomPaint(painter: _Strokes()),
          ),
        for (final point in const [
          Offset(45, 54),
          Offset(150, 54),
          Offset(55, 162),
          Offset(168, 162),
        ])
          Positioned(
            left: point.dx - 10,
            top: point.dy - 11,
            child: const Text(
              '海',
              style: TextStyle(
                inherit: false,
                fontFamily: 'EdgeTest',
                fontSize: 19,
                height: 1.1,
                color: Color(0xff14324b),
              ),
            ),
          ),
      ],
    ),
  );
}

// Draw a font-independent 日 with 2-dp strokes and 9-dp centre spacing.
// Read the middle column away from both side strokes.
class _Strokes extends CustomPainter {
  @override
  void paint(Canvas c, Size size) {
    final ink = Paint()..color = const Color(0xff14324b);
    for (final i in const [0.0, 9.0, 18.0]) {
      if (i != 9) c.drawRect(Rect.fromLTWH(i, 0, 2, 20), ink);
      c.drawRect(Rect.fromLTWH(0, i, 20, 2), ink);
    }
  }

  @override
  bool shouldRepaint(_Strokes oldDelegate) => false;
}

typedef _Reading = ({double pitch, double contrast, double edgeWidth});

double _luma(Uint8List data, Offset target, int row, int column) {
  final x = (target.dx * 2).round() + column;
  final y = (target.dy * 2).round() + row;
  final i = (y * (_size.width * 2).round() + x) * 4;
  return .2126 * data[i] + .7152 * data[i + 1] + .0722 * data[i + 2];
}

_Reading _readPrint(Uint8List data, Offset target) {
  double sample(int row, [int column = 0]) => _luma(data, target, row, column);

  final paper = [for (int i = -10; i < 10; ++i) sample(i)].reduce(math.max);
  final centre = [for (int i = -3; i < 3; ++i) sample(i)].reduce(math.min);
  final contrast = paper - centre;
  expect(contrast, greaterThan(1), reason: 'The middle stroke disappeared.');
  // Normalized width separates actual softness from the effect of tint.
  double coverage(int i) => ((paper - sample(i)) / contrast).clamp(0.0, 1.0);
  // Scan into the centre of the upper white aperture from the inner edge
  // of the left upright. Local normalization ignores overall colour wash.
  double width() {
    final aperture = [for (int x = 0; x >= -33; --x) sample(-9, x)];
    final darkest = aperture.reduce(math.min);
    final peak = aperture.indexOf(darkest);
    if (peak < 2) throw StateError('Missing left stroke');
    final brightest = aperture.take(peak).reduce(math.max);
    double crossing(double level) {
      for (var i = peak; i > 0; --i) {
        final a = aperture[i], b = aperture[i - 1];
        final threshold = darkest + (brightest - darkest) * level;
        if (a < threshold && b >= threshold) {
          return .5 * (peak - i + (threshold - a) / (b - a));
        }
      }
      throw StateError('No stroke edge at level $level');
    }

    return crossing(.9) - crossing(.1);
  }

  double centroid(int from, int end) {
    double sum = 0, weight = 0;
    for (int i = from; i < end; ++i) {
      final w = math.max(0.0, coverage(i) - .05);
      weight += w;
      sum += w * (i + .5) * .5;
    }
    expect(weight, greaterThan(1), reason: 'The outer stroke disappeared.');
    return sum / weight;
  }

  return (
    pitch: (centroid(10, 30) - centroid(-30, -10)) / 2,
    contrast: contrast,
    edgeWidth: width(),
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(() async {
    if (Platform.environment['GLASS_CONSUMER_FONT'] case final String path) {
      await (FontLoader('EdgeTest')
        ..addFont(File(path).readAsBytes().then(ByteData.sublistView))).load();
    }
    await (FontLoader('MaterialIcons')
      ..addFont(rootBundle.load('fonts/MaterialIcons-Regular.otf'))).load();
  });
  testWidgets(
    'button preserves print while Hydrogen diffuses only its backdrop',
    (t) async {
      await _mount(t, false, ruler: true);
      final data = await _pixels(t, 'print');
      final readings = {
        for (final name in ['reference', 'button'])
          name: _readPrint(data, _targets[name]!),
      };
      final reference = readings['reference']!;
      expect(reference.pitch, closeTo(9, .1));
      // The same 2 dp ink strokes underneath the navigation should soften
      // into a visible patch. A transparent track fails the first check and
      // an opaque fill fails the second. Both samples avoid foreground glyphs.
      for (final name in ['panel', 'lens']) {
        final point = _targets[name]!;
        final patch = [
          for (var row = -9; row <= 9; row++) _luma(data, point, row, 0),
        ];
        final variation = patch.reduce(math.max) - patch.reduce(math.min);
        final paper = _luma(data, point, 0, 34);
        final darkening = paper - patch.reduce((a, b) => a + b) / patch.length;
        expect(
          variation,
          lessThan(reference.contrast * .08),
          reason: '$name should diffuse the lines behind its labels',
        );
        expect(
          darkening,
          inInclusiveRange(10, 65),
          reason: '$name should retain the low-frequency tone of the source',
        );
      }
      for (final entry in readings.entries) {
        final r = entry.value;
        final scale = r.pitch / reference.pitch;
        final ratio = r.contrast / reference.contrast;
        if (Platform.environment.containsKey('EDGE_EVIDENCE')) {
          debugPrint(
            'print ${entry.key} scale=${scale.toStringAsFixed(3)} contrast=${ratio.toStringAsFixed(3)} edge=${r.edgeWidth.toStringAsFixed(3)}dp',
          );
        }
        // At a nine-dp pitch, allow <1 dp of distortion. A two-dp stroke
        // needs a clear core after each of its two sides has been filtered.
        expect(
          scale,
          closeTo(1, .10),
          reason: '${entry.key} stretches the print',
        );
        expect(
          ratio,
          greaterThan(1 / 3),
          reason: '${entry.key} washes out the contrast',
        );
        expect(
          r.edgeWidth,
          lessThan(1),
          reason: '${entry.key} smears the fine stroke',
        );
      }
    },
  );
  for (final dark in [true, false]) {
    final tone = dark ? 'dark' : 'light';
    testWidgets(
      '$tone glass avoids a high-contrast outline at rest and under touch',
      (t) async {
        await _mount(t, dark);
        final idle = await _pixels(t, '$tone-idle');
        final resting = _measure(t, idle);
        final control = await t.startGesture(
          t.getCenter(find.byKey(_button)) + const Offset(32, 0),
          pointer: 1,
        );
        final lens = t.getRect(find.byKey(GlassBottomTabs.lensKey));
        final touch = await t.startGesture(lens.center, pointer: 2);
        await t.pumpAndSettle();
        final held = await _pixels(t, '$tone-held');
        expect(
          t.getRect(find.byKey(GlassBottomTabs.lensKey)).height,
          greaterThan(lens.height),
        );
        // Count changed red samples within the upper half (button only).
        final count = idle.length ~/ 2;
        var changed = 0;
        for (var i = 0; i < count; i += 4) {
          if ((idle[i] - held[i]).abs() > 5) ++changed;
        }
        expect(changed, greaterThan(100));
        final pressure = _measure(t, held);
        await control.cancel();
        await touch.cancel();
        await t.pumpAndSettle();
        expect(t.binding.hasScheduledFrame, isFalse);
        _check('$tone-idle', resting);
        _check('$tone-held', pressure, held: true);
      },
    );

    testWidgets('$tone selected control and bar stay quiet in the fallback', (
      t,
    ) async {
      await _mount(t, dark, optics: false);
      final name = '$tone-fallback';
      _check(name, _measure(t, await _pixels(t, name)));
    });
  }
}
