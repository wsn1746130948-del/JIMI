// Start in example/ with MOTION_CAPTURE_FONT pointing to a local CJK font.
// Captures the complete real Flutter window, with simulated system insets.
import 'dart:io';
import 'dart:ui' as ui;

import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final output = Directory(
    Platform.environment['TRIAL_CAPTURE_DIR'] ?? '../evidence/v0.4/flutter',
  );
  late Directory working;
  setUpAll(() async {
    final font = Platform.environment['MOTION_CAPTURE_FONT'];
    if (font == null)
      throw StateError('Set MOTION_CAPTURE_FONT to a CJK font.');
    final text = FontLoader('Roboto')
      ..addFont(File(font).readAsBytes().then(ByteData.sublistView));
    final icons = FontLoader('MaterialIcons')
      ..addFont(rootBundle.load('fonts/MaterialIcons-Regular.otf'));
    await Future.wait([text.load(), icons.load()]);
    await output.create(recursive: true);
    working = await Directory.systemTemp.createTemp('jimi-trial-animation-');
  });
  tearDownAll(() => working.delete(recursive: true));

  testWidgets(
    'record mini player, full player and full lyrics at window bounds',
    (tester) async {
      const size = Size(390, 820);
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = size;
      tester.view.viewPadding = const FakeViewPadding(top: 28, bottom: 20);
      tester.view.padding = const FakeViewPadding(top: 28, bottom: 20);
      addTearDown(tester.view.reset);
      await app.main();
      await tester.pumpAndSettle();
      final photo = find.byKey(const ValueKey('photo-media'));
      final image = tester.widget<Image>(photo);
      await tester.runAsync(
        () => precacheImage(image.image, tester.element(photo)),
      );
      await tester.pumpAndSettle();
      final frames = <int>[];
      Future<void> save({int ms = 40, String? name}) async {
        final stage = find.byKey(const ValueKey('acceptance-frame'));
        expect(tester.getRect(stage), Offset.zero & size);
        final root = tester.renderObject<RenderRepaintBoundary>(stage);
        await tester.runAsync(() async {
          final img = await root.toImage();
          try {
            final data =
                (await img.toByteData(format: ui.ImageByteFormat.png))!;
            final bytes = data.buffer.asUint8List(
              data.offsetInBytes,
              data.lengthInBytes,
            );
            await File(
              '${working.path}/${frames.length}.png',
            ).writeAsBytes(bytes);
            if (name != null)
              await File('${output.path}/$name.png').writeAsBytes(bytes);
          } finally {
            img.dispose();
          }
        });
        frames.add(ms);
      }

      Future<void> collectMotion() async {
        await tester.pump();
        for (var i = 0; i < 12; i++) {
          await tester.pump(const Duration(milliseconds: 40));
          await save();
        }
        await tester.pumpAndSettle();
      }

      final cover = find.byKey(PlayerMotionStage.coverKey);
      final identity = tester.element(cover);
      final origin = tester.getRect(cover);
      await save(name: 'home', ms: 720);
      await tester.tap(find.byKey(PlayerMotionStage.miniKey));
      await collectMotion();
      final player = tester.getRect(cover);
      expect(tester.element(cover), same(identity));
      expect(player.width, greaterThan(origin.width));
      await save(name: 'player', ms: 620);
      await tester.tap(find.byKey(PlayerMotionStage.lyricsKey));
      await collectMotion();
      expect(tester.element(cover), same(identity));
      expect(tester.getRect(cover).center.dy, lessThan(player.center.dy));
      expect(tester.getRect(cover).width, lessThan(player.width));
      await save(name: 'lyrics', ms: 700);
      await tester.tap(find.byKey(PlayerMotionStage.backKey));
      await collectMotion();
      expect(tester.getRect(cover), player);
      final drag = await tester.startGesture(
        tester.getCenter(find.byKey(PlayerMotionStage.handleKey)),
      );
      for (var i = 0; i < 8; i++) {
        await drag.moveBy(const Offset(0, 42));
        await tester.pump(const Duration(milliseconds: 40));
        await save();
      }
      await drag.up();
      await collectMotion();
      expect(tester.element(cover), same(identity));
      expect(tester.getRect(cover), origin);
      frames[frames.length - 1] = 420;
      await tester.runAsync(() => renderGif(working, output, frames));
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
    },
  );
}

Future<void> renderGif(
  Directory frames,
  Directory output,
  List<int> durations,
) async {
  final timeline = File('${frames.path}/sequence.txt');
  await timeline.writeAsString(
    [
      'ffconcat version 1.0',
      for (var i = 0; i < durations.length; i++) ...[
        "file '$i.png'",
        'option framerate 100',
        'duration ${(durations[i] / 1000).toStringAsFixed(2)}',
      ],
    ].join('\n'),
  );
  final gif = File('${output.path}/player-and-lyrics.gif').absolute;
  final result = await Process.run('ffmpeg', [
    '-y',
    '-loglevel',
    'error',
    '-f',
    'concat',
    '-safe',
    '0',
    '-i',
    timeline.path,
    '-filter_complex_threads',
    '1',
    '-filter_complex',
    '[0:v]split[x][y];[x]palettegen=max_colors=192[p];[y][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle',
    '-fps_mode',
    'vfr',
    '-loop',
    '0',
    '-final_delay',
    '42',
    gif.path,
  ]);
  if (result.exitCode != 0) throw StateError('${result.stderr}');
}
