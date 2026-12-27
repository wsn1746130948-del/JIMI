// From example/: flutter test tool/verify_tabs_test.dart
// Optional GIF: set TABS_EVIDENCE to a directory and MOTION_CAPTURE_FONT to a
// local CJK font. ffmpeg must be on PATH only when recording is enabled.
// Set TABS_STILLS_ONLY=1 for named PNG frames without ffmpeg.
import 'dart:io';
import 'dart:ui' as ui;

import 'package:engine_acceptance/gallery.dart';
import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_motion/gestures.dart';
import 'package:engine_motion/glass.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

Finder _key(String value) => find.byKey(ValueKey(value));

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final path = Platform.environment['TABS_EVIDENCE'];
  final stillsOnly = Platform.environment['TABS_STILLS_ONLY'] == '1';
  Directory? frames;
  setUpAll(() async {
    if (path == null) return;
    final font = Platform.environment['MOTION_CAPTURE_FONT'];
    if (font == null) throw StateError('Set MOTION_CAPTURE_FONT.');
    final type = FontLoader('Roboto')
      ..addFont(File(font).readAsBytes().then(ByteData.sublistView));
    final icons = FontLoader('MaterialIcons')
      ..addFont(rootBundle.load('fonts/MaterialIcons-Regular.otf'));
    await Future.wait([type.load(), icons.load()]);
    await Directory(path).create(recursive: true);
    if (!stillsOnly)
      frames = await Directory.systemTemp.createTemp('glass-tabs-');
  });
  tearDownAll(() async => frames?.delete(recursive: true));

  testWidgets('real app previews, selects, cancels and retargets a glass tab', (
    t,
  ) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(390, 820);
    t.view.padding = const FakeViewPadding(top: 28, bottom: 20);
    t.view.viewPadding = const FakeViewPadding(top: 28, bottom: 20);
    addTearDown(t.view.reset);
    await app.main();
    await t.pumpAndSettle();
    final bar = find.byType(GlassBottomTabs);
    final lens = find.byKey(GlassBottomTabs.lensKey);
    final panel = find.byKey(GlassBottomTabs.panelKey);
    int selected() => t.widget<GlassBottomTabs>(bar).selectedIndex;
    final home = _key('tab-home'), gallery = _key('tab-gallery');
    final model = _key('tab-model'), playground = _key('tab-playground');
    for (final tab in [home, gallery, model, playground, _key('tab-manual')]) {
      expect(tab, findsOneWidget);
    }
    expect(selected(), 0);
    final context = t.element(bar);
    // Resolve actual bundled album thumbnails before sampling the movement.
    // This isolates the gesture from asset decoding on the test machine.
    final loaded = await t.runAsync(() async {
      await Future.wait([
        for (final photo in galleryPhotos)
          precacheImage(
            ResizeImage(AssetImage(photo.asset), width: 540),
            context,
          ),
      ]);
      return true;
    });
    expect(loaded, isTrue);
    await t.pumpAndSettle();

    var frame = 0;
    Future<void> save({String? label, int hold = 1}) async {
      if (path == null || (stillsOnly && label == null)) return;
      final root = t.renderObject<RenderRepaintBoundary>(
        _key('acceptance-frame'),
      );
      await t.runAsync(() async {
        final image = await (root.debugLayer! as OffsetLayer).toImage(
          Offset.zero & root.size,
        );
        try {
          final bytes =
              (await image.toByteData(format: ui.ImageByteFormat.png))!;
          final png = Uint8List.sublistView(bytes);
          if (label != null) await File('$path/$label.png').writeAsBytes(png);
          for (var i = 0; !stillsOnly && i < hold; i++) {
            await File('${frames!.path}/${frame++}.png').writeAsBytes(png);
          }
        } finally {
          image.dispose();
        }
      });
    }

    Future<void> step([int count = 1]) async {
      for (var i = 0; i < count; i++) {
        await t.pump(const Duration(milliseconds: 50));
        await save();
      }
    }

    final start = t.getRect(lens);
    final panelStart = t.getRect(panel);
    final a = t.getCenter(home), b = t.getCenter(gallery);
    expect(start.center.dx, closeTo(a.dx, .1));
    await save(label: 'home', hold: 8);
    final finger = await t.startGesture(a);
    await t.pump();
    await step(4);
    if (stillsOnly) await save(label: 'pressed');
    expect(t.getSize(lens).height, greaterThan(start.height + 5));
    expect(t.getSize(panel).width, greaterThan(panelStart.width));
    double error = 0;
    for (var i = 1; i <= 10; i++) {
      final point = Offset.lerp(a, b, i / 10)!;
      await finger.moveTo(point);
      await step();
      final dx = t.getCenter(panel).dx - panelStart.center.dx;
      final drift = (t.getCenter(lens).dx - point.dx - dx).abs();
      if (drift > error) error = drift;
      expect(drift, lessThan(.2));
      expect(selected(), 0, reason: 'The route only commits on pointer up.');
      if (i == 5) await save(label: 'drag', hold: 0);
    }
    await finger.up();
    await t.pump();
    await step(8);
    await t.pumpAndSettle();
    expect(selected(), 1);
    expect(t.getCenter(lens).dx, closeTo(b.dx, .1));
    expect(find.byKey(const PageStorageKey('gallery-grid')), findsOneWidget);
    await save(label: 'gallery', hold: 7);

    final cancel = await t.startGesture(b);
    await t.pump();
    await step(3);
    for (var i = 1; i <= 7; i++) {
      await cancel.moveTo(Offset.lerp(b, t.getCenter(model), i / 9)!);
      await step();
      expect(selected(), 1);
    }
    expect(t.getCenter(lens).dx - b.dx, greaterThan((b.dx - a.dx) * .65));
    await save(label: 'preview', hold: 2);
    await cancel.cancel();
    await t.pump();
    await step(7);
    await t.pumpAndSettle();
    expect(selected(), 1);
    expect(t.getCenter(lens).dx, closeTo(b.dx, .1));
    expect(t.getRect(panel), panelStart);
    await save(label: 'cancelled', hold: 3);
    await t.tap(playground);
    await t.pump();
    await step(8);
    await t.pumpAndSettle();
    expect(selected(), 3);
    expect(_key('play-deck').hitTestable(), findsOneWidget);
    expect(t.getCenter(lens).dx, closeTo(t.getCenter(playground).dx, .1));
    expect(t.takeException(), isNull);
    await save(label: 'playground', hold: 4);
    final throwTicket = await t.startGesture(t.getCenter(_key('ticket-0')));
    for (final dx in [-19.0, -24.0, -32.0, -39.0, -41.0]) {
      await throwTicket.moveBy(Offset(dx, 0));
      await step();
    }
    await throwTicket.up();
    await t.pump();
    await step(5);
    await t.pumpAndSettle();
    expect(_key('ticket-1').hitTestable(), findsOneWidget);
    final loupe = find.byKey(GlassLoupe.lensKey);
    final origin = t.getCenter(loupe);
    final pull = await t.startGesture(origin);
    for (var i = 1; i <= 8; i++) {
      await pull.moveTo(origin + Offset(-12.0 * i, 3.0 * i));
      await step();
    }
    await pull.up();
    await t.pump();
    await step(4);
    await t.pumpAndSettle();
    expect(
      (t.getCenter(loupe) - origin - const Offset(-96, 24)).distance,
      lessThan(.1),
    );
    expect(t.takeException(), isNull);
    await save(label: 'moved', hold: 7);
    debugPrint(
      'Home → gallery via 10 drag samples. Lens drift after panel shift: '
      '${error.toStringAsFixed(3)} logical pixels. Cancelled at 78% toward 3D. '
      'Playground selected on tap, ticket advanced, lens moved (-96, 24).',
    );
    if (path != null && !stillsOnly) {
      final result = await t.runAsync(
        () => Process.run('ffmpeg', [
          '-y',
          '-loglevel',
          'error',
          '-framerate',
          '20',
          '-i',
          '${frames!.path}/%d.png',
          '-filter_complex_threads',
          '1',
          '-filter_complex',
          '[0:v]split[x][y];[x]palettegen=max_colors=256[p];'
              '[y][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle',
          '-loop',
          '0',
          '$path/tabs-live.gif',
        ]),
      );
      expect(result?.exitCode, 0, reason: result?.stderr.toString());
    }
    await t.pumpWidget(const SizedBox.shrink());
    await t.pumpAndSettle();
  });
}
