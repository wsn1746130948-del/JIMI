import 'dart:io';
import 'dart:math' as math;
import 'dart:ui' as ui;
import 'package:engine_3d/engine_3d.dart';
import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_acceptance/model_panel.dart';
import 'package:engine_acceptance/portrait_mesh.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'wait_for_portrait.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final output = Platform.environment['PORTRAIT_CAPTURES'];
  setUpAll(() async {
    if (output == null) return;
    await Directory(output).create(recursive: true);
    final text = FontLoader('Roboto')..addFont(
      File(
        Platform.environment['MOTION_CAPTURE_FONT']!,
      ).readAsBytes().then(ByteData.sublistView),
    );
    final icons = FontLoader('MaterialIcons')
      ..addFont(rootBundle.load('fonts/MaterialIcons-Regular.otf'));
    await Future.wait([text.load(), icons.load()]);
  });
  testWidgets('capture controls through the registered 3D renderer', (t) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(390, 820);
    t.view.viewPadding = const FakeViewPadding(top: 28, bottom: 20);
    t.view.padding = const FakeViewPadding(top: 28, bottom: 20);
    addTearDown(t.view.reset);
    Finder id(String s) => find.byKey(ValueKey(s));
    Future<void> tap(String name) async {
      await t.tap(id(name));
      await t.pumpAndSettle();
    }

    Future<void> capture(String name) async {
      await waitForPortrait(t);
      if (output == null) return;
      final boundary = t.renderObject<RenderRepaintBoundary>(
        id('acceptance-frame'),
      );
      await t.runAsync(() async {
        final img = await boundary.toImage(pixelRatio: 1);
        final data = (await img.toByteData(format: ui.ImageByteFormat.png))!;
        await File('$output/$name.png').writeAsBytes(data.buffer.asUint8List());
        img.dispose();
      });
    }

    await app.main();
    await t.pumpAndSettle();
    await t.runAsync(
      () => precacheImage(ModelPanel.texture, t.element(id('tab-model'))),
    );
    await t.runAsync(
      () => precacheImage(ModelPanel.coast, t.element(id('tab-model'))),
    );
    await tap('tab-model');
    final stage = id('portrait-view');
    ModelViewport view() => t.widget<ModelViewport>(stage);
    expect(view().mesh.texture, isNotNull);
    expect(view().mesh.vertices, orderedEquals(portraitMesh.vertices));
    expect(view().mesh.triangles, orderedEquals(portraitMesh.triangles));
    expect(view().mesh.texCoords!.any((v) => v.x >= 0), isTrue);
    expect(view().mesh.focus.y, closeTo(5.50, 1e-5));
    expect(portraitMesh.triangles.length, inInclusiveRange(3000, 18000));
    debugPrint(
      'portrait mesh ${portraitMesh.vertices.length} vertices, ${portraitMesh.triangles.length} faces',
    );

    for (int i = 0; i < 128; i++) {
      if (i == 62) await tap('portrait-crop');
      final camera = view().controller!;
      if (i < 62) {
        // Sweep from the natural three-quarter view through front and side.
        final x = i / 61;
        final yaw = .235 - 1.42 * math.sin(2 * math.pi * x);
        final zoom = 2.22 + .36 * math.pow(math.sin(math.pi * x), 2);
        camera.rotateBy(yaw - camera.yaw, 0);
        camera.zoomBy(zoom / camera.zoom);
      } else if (i < 124) {
        final x = (i - 62) / 61;
        final yaw = .20 - 2 * math.pi * (x * x * (3 - 2 * x));
        camera.rotateBy(yaw - camera.yaw, 0);
        if (i == 86 || i == 98) await tap('portrait-wire');
      } else if (i == 124) {
        await tap('portrait-reset');
      }
      await t.pump(const Duration(milliseconds: 40));
      await t.pump();
      await capture(i.toString().padLeft(3, '0'));
    }
    await t.pumpWidget(const SizedBox.shrink());
  });
}
