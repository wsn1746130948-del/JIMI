// Run from example/ with flutter test --no-pub tool/verify_scroll_test.dart.
// Set SCROLL_EVIDENCE and MOTION_CAPTURE_FONT to record the manual in motion.
import 'dart:io';
import 'dart:ui' as ui;
import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_motion/glass.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final dest = Platform.environment['SCROLL_EVIDENCE'];
  setUpAll(() async {
    if (dest == null) return;
    final font = Platform.environment['MOTION_CAPTURE_FONT']!;
    final type = FontLoader('Roboto')
      ..addFont(File(font).readAsBytes().then(ByteData.sublistView));
    final icons = FontLoader('MaterialIcons')
      ..addFont(rootBundle.load('fonts/MaterialIcons-Regular.otf'));
    await Future.wait([type.load(), icons.load()]);
    await Directory(dest).create(recursive: true);
  });

  testWidgets(
    'manual text below the actual bar follows a scroll without a trailing frame',
    (t) async {
      t.view.devicePixelRatio = 2;
      t.view.physicalSize = const Size(780, 1504);
      t.view.padding = const FakeViewPadding(top: 48, bottom: 40);
      t.view.viewPadding = t.view.padding;
      addTearDown(t.view.reset);
      await app.main();
      await t.pumpAndSettle();
      await t.tap(find.byKey(const ValueKey('tab-manual')));
      await t.pumpAndSettle();
      final scroll =
          t
              .widget<SingleChildScrollView>(
                find.byKey(const ValueKey('manual-scroll')),
              )
              .controller!;
      final bar = find.byType(GlassBottomTabs);
      final box = t.renderObject<RenderRepaintBoundary>(
        find.byKey(const ValueKey('acceptance-frame')),
      );
      final source = GlassScene.sourceOf(t.element(bar))!;
      final region = t
          .getRect(bar)
          .deflate(3)
          .shift(-t.getTopLeft(find.byKey(const ValueKey('acceptance-frame'))));
      for (var i = 0; i < 30 && !source.hasImage; i++) {
        await t.runAsync(
          () => Future<void>.delayed(const Duration(milliseconds: 10)),
        );
        await t.pump(const Duration(milliseconds: 16));
      }
      await t.pumpAndSettle();
      expect(source.hasImage, isTrue);
      expect(source.logicalSize.height, lessThan(200));
      Future<Uint8List> capture({int? save}) async {
        return (await t.runAsync(() async {
          final layer = box.debugLayer! as OffsetLayer;
          final img = await layer.toImage(region);
          try {
            final data =
                (await img.toByteData(format: ui.ImageByteFormat.rawRgba))!;
            if (dest != null && save != null) {
              final shot = await layer.toImage(
                const Rect.fromLTWH(0, 516, 390, 220),
                pixelRatio: 2,
              );
              try {
                final png =
                    (await shot.toByteData(format: ui.ImageByteFormat.png))!;
                await File(
                  '$dest/$save.png',
                ).writeAsBytes(Uint8List.sublistView(png));
              } finally {
                shot.dispose();
              }
            }
            return Uint8List.sublistView(data);
          } finally {
            img.dispose();
          }
        }))!;
      }

      final targets = [for (var i = 1; i <= 12; i++) i * 11.0];
      expect(scroll.position.maxScrollExtent, greaterThan(targets.last));
      final refs = <Uint8List>[];
      for (final target in targets) {
        scroll.jumpTo(target);
        await t.pumpAndSettle();
        refs.add(await capture());
      }
      var worst = 0;
      var minChange = refs.first.length;
      for (var i = 0; i < refs.length; i++) {
        final previous = source.revision;
        scroll.jumpTo(targets[i]);
        await t.pump(const Duration(milliseconds: 16));
        expect(source.revision, previous + 1);
        final live = await capture(save: i);
        final last = refs[(i + refs.length - 1) % refs.length];
        var bad = 0, changed = 0;
        for (int j = 0; j < live.length; j += 4) {
          if ((live[j] - refs[i][j]).abs() > 2) bad++;
          if ((last[j] - refs[i][j]).abs() > 6) changed++;
        }
        if (bad > worst) worst = bad;
        if (changed < minChange) minChange = changed;
        expect(changed, greaterThan(80));
        expect(bad, lessThan(changed * .05), reason: 'frame $i');
      }
      debugPrint(
        'Manual under tabs: 12 consecutive 16 ms pumps. Min changed pixels $minChange, maximum differing from same-position settled rendering (>2 red levels) $worst.',
      );
      await t.pumpAndSettle();
      await t.pumpWidget(const SizedBox.shrink());
      expect(t.takeException(), isNull);
    },
  );
}
