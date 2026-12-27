// From example/: flutter test tool/verify_fusion_test.dart
// Optional recording: set FUSION_EVIDENCE to an output directory,
// MOTION_CAPTURE_FONT to a local CJK font and place ffmpeg on PATH.
import 'dart:io';
import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:engine_acceptance/lab_art.dart';
import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

Finder _key(String key) => find.byKey(ValueKey(key));

/// All captures use the same crop from the app's submitted Flutter layer.
/// No painted touch cursor, simulated controls or interpolated video frames.
class _Recording {
  _Recording(this.output, this.work, this.region);
  final Directory output;
  final Directory work;
  final Rect region;
  final List<int> durations = [];

  Future<void> save(WidgetTester t, {String? label, int ms = 40}) async {
    final root = t.renderObject<RenderRepaintBoundary>(
      _key('acceptance-frame'),
    );
    final layer = root.debugLayer! as OffsetLayer;
    await t.runAsync(() async {
      final frame = await layer.toImage(region, pixelRatio: 2);
      try {
        final png = (await frame.toByteData(format: ui.ImageByteFormat.png))!;
        final bytes = Uint8List.sublistView(png);
        await File('${work.path}/${durations.length}.png').writeAsBytes(bytes);
        if (label != null) {
          await File('${output.path}/$label.png').writeAsBytes(bytes);
        }
      } finally {
        frame.dispose();
      }
    });
    durations.add(ms);
  }

  Future<void> finish() async {
    final list = File('${work.path}/frames.txt');
    await list.writeAsString(
      [
        'ffconcat version 1.0',
        for (var i = 0; i < durations.length; i++) ...[
          "file '$i.png'",
          'option framerate 100',
          'duration ${(durations[i] / 1000).toStringAsFixed(2)}',
        ],
      ].join('\n'),
    );
    final result = await Process.run('ffmpeg', [
      '-y',
      '-loglevel',
      'error',
      '-f',
      'concat',
      '-safe',
      '0',
      '-i',
      list.path,
      '-filter_complex_threads',
      '1',
      '-filter_complex',
      '[0:v]split[x][y];[x]palettegen=max_colors=256[p];'
          '[y][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle',
      '-fps_mode',
      'vfr',
      '-loop',
      '0',
      '-final_delay',
      '24',
      '${output.path}/fusion-live.gif',
    ]);
    expect(result.exitCode, 0, reason: result.stderr.toString());
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final path = Platform.environment['FUSION_EVIDENCE'];
  late Directory output;
  late Directory work;
  setUpAll(() async {
    if (path == null) return;
    final font = Platform.environment['MOTION_CAPTURE_FONT'];
    if (font == null)
      throw StateError('Set MOTION_CAPTURE_FONT to a CJK font.');
    final type = FontLoader('Roboto')
      ..addFont(File(font).readAsBytes().then(ByteData.sublistView));
    final icons = FontLoader('MaterialIcons')
      ..addFont(rootBundle.load('fonts/MaterialIcons-Regular.otf'));
    await Future.wait([type.load(), icons.load()]);
    output = await Directory(path).create(recursive: true);
    work = await Directory.systemTemp.createTemp('jimi-fusion-raster-');
  });
  tearDownAll(() async {
    if (path != null) await work.delete(recursive: true);
  });

  testWidgets(
    'real app splits and rejoins the same actions, accepts a reverse intent and cancels a drag',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 820);
      t.view.padding = const FakeViewPadding(top: 28, bottom: 20);
      t.view.viewPadding = const FakeViewPadding(top: 28, bottom: 20);
      addTearDown(t.view.reset);
      await app.main();
      await t.pumpAndSettle();
      await t.tap(_key('open-optics'));
      await t.pumpAndSettle();
      final group = _key('optics-fusion');
      final toggle = _key('fusion-toggle');
      final right = _key('fusion-next');
      final left = _key('fusion-previous');
      expect(group, findsOneWidget);
      final sensor = find.descendant(
        of: group,
        matching: find.byType(GlassFusionSurface),
      );
      expect(sensor, findsOneWidget);
      GlassFusionSurface surface() => t.widget<GlassFusionSurface>(sensor);
      final original = t.element(right);
      GlassFusionGroup config() => t.widget<GlassFusionGroup>(group);
      if (config().expanded) {
        await t.tap(toggle);
        await t.pumpAndSettle();
      }
      if (path != null) {
        await t.runAsync(
          () => Future<void>.delayed(const Duration(milliseconds: 100)),
        );
        await t.pumpAndSettle();
      }
      final art = t.getRect(_key('fusion-art'));
      final recording = path == null ? null : _Recording(output, work, art);
      final start = t.getRect(right);
      final center = t.getRect(toggle);
      final artwork = find.descendant(
        of: _key('fusion-art'),
        matching: find.byType(TideRibbons),
      );
      int background() => t.widget<TideRibbons>(artwork).index;
      final originalBackground = background();
      expect(config().compactActionId, 'toggle');
      expect(center.width, greaterThan(center.height));
      expect((start.center - center.center).distance, lessThan(.01));
      expect((t.getCenter(left) - center.center).distance, lessThan(.01));

      // A merged button exposes one action to touch and assistive technology.
      // The arrow elements stay mounted for reversible animation.
      void checkActions({required bool split}) {
        expect(toggle.hitTestable(), findsOneWidget);
        expect(find.semantics.byLabel(split ? '合并按钮' : '分开按钮'), findsOneWidget);
        final count = split ? findsOneWidget : findsNothing;
        expect(left.hitTestable(), count);
        expect(right.hitTestable(), count);
        expect(find.semantics.byLabel('上一个背景'), count);
        expect(find.semantics.byLabel('下一个背景'), count);
      }

      checkActions(split: false);
      final targets = [left, toggle, right];
      final foreground = [
        find.descendant(of: left, matching: find.byType(Icon)),
        find.descendant(of: toggle, matching: find.byType(Text)),
        find.descendant(of: right, matching: find.byType(Icon)),
      ];
      double width(Finder item) =>
          (t.getTopRight(item) - t.getTopLeft(item)).dx;
      final originalWidths = foreground.map(width).toList();
      // Hit rectangles should ignore pressure. The visible icon or text moves
      // and scales with its own lens, independently of the other two actions.
      double checkPose({int? held}) {
        final frame = surface();
        final origin = t.getTopLeft(sensor);
        var shift = 0.0;
        for (var i = 0; i < targets.length; i++) {
          final hit = frame.rectangles[i].shift(origin);
          final lens = frame.lensRectangles[i].shift(origin);
          expect(
            (t.getCenter(targets[i]) - hit.center).distance,
            lessThan(.01),
          );
          expect(
            (t.getCenter(foreground[i]) - lens.center).distance,
            lessThan(.01),
          );
          expect(
            width(foreground[i]) / originalWidths[i],
            closeTo(lens.width / hit.width, .001),
          );
          if (held == i) {
            shift = lens.center.dy - hit.center.dy;
            expect(shift, greaterThan(.5));
            expect(lens.width, lessThan(hit.width));
          } else {
            expect(lens, hit);
          }
        }
        return shift;
      }

      checkPose();
      final textPress = await t.startGesture(center.center);
      await t.pumpAndSettle(const Duration(milliseconds: 40));
      final textDisplacement = checkPose(held: 1);
      await textPress.cancel();
      await t.pumpAndSettle();
      checkPose();
      expect(config().expanded, isFalse);
      final travel =
          config().actions.last.expandedRect.center.dx -
          config().actions.last.compactRect.center.dx;
      expect(travel, greaterThan(20));
      double progress() => (t.getCenter(right).dx - start.center.dx) / travel;
      Future<void> advance({String? label, int ms = 40}) async {
        await t.pump(const Duration(milliseconds: 40));
        await recording?.save(t, label: label, ms: ms);
        expect(t.element(right), same(original));
      }

      final gap = start.left - center.right;
      final expandedGap =
          config().actions.last.expandedRect.left -
          config().actions[1].expandedRect.right;
      expect(expandedGap, greaterThan(config().spacing));
      final pinch = travel * (config().spacing - gap) / (expandedGap - gap);
      // Draw the arrows out of the central button. Sample the full journey,
      // increasing density as each glass bridge becomes narrow.
      // The narrow-neck frame is a real pointer sample one logical pixel
      // before the nominal separation, ignoring local pressure deformation.
      final distances = <double>[
        for (var d = 6.0; d < pinch - 15; d += 6) d,
        for (final d in [
          -15,
          -12,
          -9,
          -7,
          -5,
          -4,
          -3,
          -2,
          -1,
          0,
          1,
          2,
          3,
          5,
          8,
          12,
          16,
        ])
          if (pinch + d > 4 && pinch + d < travel - 4) pinch + d,
        travel,
      ];
      Future<List<double>> drag({required bool opening}) async {
        final from = opening ? 0.0 : travel;
        final held = opening ? 1 : 2;
        final contact = t.getCenter(targets[held]) + const Offset(-12, -8);
        final finger = await t.startGesture(contact);
        await t.pump();
        for (var i = 0; i < 3; i++) {
          await advance(label: opening && i == 2 ? 'press' : null);
        }
        expect(surface().pressure, greaterThan(.5));
        checkPose(held: held);
        final steps =
            opening ? distances : [...distances.reversed.skip(1), 0.0];
        final positions = <double>[];
        for (final d in steps) {
          await finger.moveTo(contact + Offset(d - from, 0));
          final label =
              d == pinch - 1
                  ? opening
                      ? 'neck'
                      : 'rejoining-neck'
                  : d == pinch - 5
                  ? opening
                      ? 'opening'
                      : 'joining'
                  : null;
          await advance(label: label);
          positions.add(progress());
          expect(progress() * travel, closeTo(d, .05));
          expect(surface().progress, closeTo(progress(), .001));
          expect(surface().pressure, greaterThan(.5));
          checkPose(held: held);
        }
        await finger.up();
        for (var i = 0; i < 9; i++) {
          await advance();
        }
        await t.pumpAndSettle();
        expect(surface().pressure, 0);
        checkPose();
        expect(config().expanded, opening);
        checkActions(split: opening);
        expect(background(), originalBackground);
        expect(
          positions.where((n) => n > .01 && n < .95).toSet().length,
          greaterThanOrEqualTo(8),
        );
        return positions;
      }

      await recording?.save(t, label: 'joined', ms: 440);
      expect(gap, lessThan(config().spacing));
      final positions = await drag(opening: true);
      expect(progress(), closeTo(1, .01));
      expect(
        t.getRect(right).left - t.getRect(toggle).right,
        greaterThan(config().spacing),
      );
      await recording?.save(t, label: 'split', ms: 320);
      final formerArrows = [t.getCenter(left), t.getCenter(right)];
      final inward = await drag(opening: false);
      expect(t.getRect(right), start);
      await recording?.save(t, label: 'rejoined', ms: 240);
      if (recording != null) await t.runAsync(recording.finish);

      for (final at in formerArrows) {
        await t.tapAt(at);
        await t.pumpAndSettle();
        checkActions(split: false);
        expect(background(), originalBackground);
      }
      final cancelled = await t.startGesture(t.getCenter(toggle));
      await cancelled.moveBy(Offset(-math.max(24.0, travel * .65), 0));
      await t.pump(const Duration(milliseconds: 70));
      expect(progress(), greaterThan(.05));
      await cancelled.cancel();
      await t.pumpAndSettle();
      expect(t.getRect(right), start);
      checkActions(split: false);
      await t.tap(toggle);
      await t.pump();
      await t.pump(const Duration(milliseconds: 70));
      final interim = progress();
      expect(interim, inExclusiveRange(0, 1));
      await t.tap(toggle);
      await t.pump();
      expect(progress(), closeTo(interim, .02));
      await t.pumpAndSettle();
      expect(t.getRect(right), start);
      expect(t.element(right), same(original));
      checkActions(split: false);
      expect(background(), originalBackground);
      // Both ends of the merged face must open the same control. Once
      // detached, the two arrows must regain their individual callbacks.
      for (final sign in [-1, 1]) {
        await t.tapAt(center.center + Offset(sign * center.width * .36, 0));
        await t.pumpAndSettle();
        checkActions(split: true);
        expect(background(), originalBackground);
        await t.tap(right);
        await t.pumpAndSettle();
        expect(background(), isNot(originalBackground));
        await t.tap(left);
        await t.pumpAndSettle();
        expect(background(), originalBackground);
        await t.tap(toggle);
        await t.pumpAndSettle();
        checkActions(split: false);
        expect(t.element(right), same(original));
      }
      await t.tap(_key('optics-close'));
      await t.pumpAndSettle();
      expect(_key('open-optics').hitTestable(), findsOneWidget);
      expect(t.takeException(), isNull);
      debugPrint(
        'Actual app: ${positions.length} outward, ${inward.length} inward drag frames; '
        'travel ${travel.toStringAsFixed(1)} logical pixels, reversed at '
        '${(interim * 100).toStringAsFixed(1)}%, identity retained. '
        'Text press ${textDisplacement.toStringAsFixed(2)} logical pixels, '
        'foreground follows each lens within .01 px.',
      );
      await t.pumpWidget(const SizedBox.shrink());
      await t.pumpAndSettle();
    },
  );
}
