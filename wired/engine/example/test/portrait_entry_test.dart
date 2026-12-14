import 'dart:io';
import 'dart:ui' as ui;
import 'package:engine_3d/engine_3d.dart';
import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_acceptance/model_panel.dart';
import 'package:engine_acceptance/portrait_mesh.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import '../tool/wait_for_portrait.dart';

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
  Finder id(String s) => find.byKey(ValueKey(s));
  Future<void> enter(WidgetTester t) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(390, 820);
    t.view.viewPadding = const FakeViewPadding(top: 28, bottom: 20);
    t.view.padding = const FakeViewPadding(top: 28, bottom: 20);
    addTearDown(t.view.reset);
    await app.main();
    await t.pumpAndSettle();
    await t.runAsync(
      () => precacheImage(ModelPanel.texture, t.element(id('tab-model'))),
    );
    await t.runAsync(
      () => precacheImage(ModelPanel.coast, t.element(id('tab-model'))),
    );
    await t.tap(id('tab-model'));
    await t.pumpAndSettle();
  }

  Future<void> capture(WidgetTester t, String name) async {
    await waitForPortrait(t);
    if (output == null) return;
    final boundary = t.renderObject<RenderRepaintBoundary>(
      id('acceptance-frame'),
    );
    await t.runAsync(() async {
      final img = await boundary.toImage(pixelRatio: 2);
      final data = (await img.toByteData(format: ui.ImageByteFormat.png))!;
      await File('$output/$name.png').writeAsBytes(data.buffer.asUint8List());
      img.dispose();
    });
  }

  testWidgets(
    'real 3D tab orbits a full mesh, zooms, swaps framing, resets and returns',
    (t) async {
      Future<void> tap(String name) async {
        await t.tap(id(name));
        await t.pumpAndSettle();
      }

      await enter(t);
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
      final camera = view().controller!, yaw = camera.yaw, zoom = camera.zoom;
      final bust = view().mesh;
      final atlas = bust.texture!;
      expect(atlas.debugDisposed, isFalse);
      expect(camera.maxZoom, greaterThan(2.8));
      await capture(t, 'bust');
      if (output != null) {
        camera.rotateBy(-yaw, 0);
        await t.pumpAndSettle();
        await capture(t, 'front');
        camera.reset();
        await t.pumpAndSettle();
      }

      await t.timedDrag(
        stage,
        const Offset(116, 3),
        const Duration(milliseconds: 740),
      );
      await t.pumpAndSettle();
      expect(camera.yaw, greaterThan(yaw + .3));
      await capture(t, 'side');
      await tap('portrait-in');
      expect(camera.zoom, greaterThan(zoom));
      await tap('portrait-out');
      expect(camera.zoom, closeTo(zoom, 1e-6));
      await tap('portrait-wire');
      expect(view().wireframe, isTrue);
      await capture(t, 'wire');
      await tap('portrait-wire');
      await tap('portrait-crop');
      expect(view().mesh.focus, same(portraitMesh.focus));
      expect(view().mesh.texture, same(atlas));
      expect(view().mesh.texCoords, orderedEquals(bust.texCoords!));
      expect(view().mesh.triangles, orderedEquals(bust.triangles));
      expect(view().mesh.vertices, orderedEquals(bust.vertices));
      await capture(t, 'full');
      if (output != null) {
        final whole = view().controller!;
        whole.rotateBy(3.25 - whole.yaw, -whole.pitch);
        await t.pumpAndSettle();
        await capture(t, 'back');
      }
      await tap('portrait-reset');
      expect(camera.yaw, yaw);
      expect(view().mesh, same(bust));
      final center = t.getCenter(stage);
      final a = await t.startGesture(center - const Offset(30, 0), pointer: 20);
      final b = await t.startGesture(center + const Offset(30, 0), pointer: 21);
      for (int i = 0; i < 6; i++) {
        await a.moveBy(const Offset(-6, 0));
        await b.moveBy(const Offset(6, 0));
        await t.pump(const Duration(milliseconds: 16));
      }
      await a.up();
      await b.up();
      await t.pumpAndSettle();
      expect(camera.zoom, greaterThan(zoom * 1.1));
      await t.tap(stage);
      await t.pump(const Duration(milliseconds: 90));
      await t.tap(stage);
      await t.pumpAndSettle();
      expect(camera.zoom, zoom);
      for (final sz in const [Size(320, 640), Size(820, 390)]) {
        t.view.physicalSize = sz;
        await t.pumpAndSettle();
        expect(t.takeException(), isNull);
        await capture(t, 'screen-${sz.width.toInt()}');
      }
      await t.binding.handlePopRoute();
      await t.pumpAndSettle();
      expect(stage, findsNothing);
      expect(atlas.debugDisposed, isTrue);
      await t.runAsync(
        () => precacheImage(ModelPanel.coast, t.element(id('tab-model'))),
      );
      await tap('tab-model');
      expect(view().mesh.texture!.debugDisposed, isFalse);
      expect(view().mesh.texture, isNot(same(atlas)));
      await t.pumpWidget(const SizedBox.shrink());
      await t.pumpAndSettle();
    },
  );

  testWidgets(
    '3D expressions share an atlas and keep the active camera, framing and semantics',
    (t) async {
      await enter(t);
      final stage = id('portrait-view');
      ModelViewport view() => t.widget<ModelViewport>(stage);
      final bust = view().mesh;
      final atlas = bust.texture!;
      final close = view().controller!;
      (double, double, double) angles() {
        final c = view().controller!;
        return (c.yaw, c.pitch, c.zoom);
      }

      Future<void> tap(String name) async {
        await t.tap(id(name));
        await t.pumpAndSettle();
      }

      void check(bool serious) {
        final source = serious ? seriousPortraitMesh : portraitMesh;
        expect(view().mesh.vertices, orderedEquals(source.vertices));
        expect(view().mesh.texCoords, orderedEquals(source.texCoords!));
        expect(view().mesh.triangles, orderedEquals(source.triangles));
        for (final (key, label, selected) in [
          ('portrait-smile', '笑脸', !serious),
          ('portrait-serious', '严肃', serious),
        ]) {
          final control = id(key);
          expect(control.hitTestable(), findsOneWidget);
          expect(t.getSize(control).shortestSide, greaterThanOrEqualTo(48));
          final button = t.getSemantics(control).getSemanticsData();
          expect(button.label, label);
          expect(button.flagsCollection.isButton, isTrue);
          expect(
            button.flagsCollection.isSelected == ui.Tristate.isTrue,
            selected,
          );
          if (selected) expect(view().semanticLabel, contains(label));
        }
      }

      Future<void> choose(bool serious) async {
        final before = angles();
        final controller = view().controller!;
        final wire = view().wireframe;
        final radius = view().mesh.radius;
        await t.tap(id(serious ? 'portrait-serious' : 'portrait-smile'));
        await t.pump();
        check(serious);
        expect(view().controller, same(controller));
        expect(angles(), before);
        expect(view().wireframe, wire);
        expect(view().mesh.radius, radius);
        expect(view().mesh.texture, same(atlas));
        expect(atlas.debugDisposed, isFalse);
      }

      check(false);
      final initial = angles();
      await capture(t, 'smile');
      await choose(true);
      final seriousBust = view().mesh;
      expect(seriousBust, isNot(same(bust)));
      // The upper right of the shared atlas is reserved for the new head.
      bool usesSeriousTile(Mesh mesh) =>
          mesh.texCoords!.any((uv) => uv.x > .51 && uv.y < .4);
      expect(usesSeriousTile(bust), isFalse);
      expect(usesSeriousTile(seriousBust), isTrue);
      debugPrint(
        'serious mesh ${seriousBust.vertices.length} vertices, ${seriousBust.triangles.length} faces',
      );
      await t.pumpAndSettle();
      await capture(t, 'serious');
      if (output != null) {
        for (final (name, yaw) in [
          ('front', 0.0),
          ('left', -1.57),
          ('right', 1.57),
          ('back', 3.14),
        ]) {
          close.rotateBy(yaw - close.yaw, -close.pitch);
          await t.pumpAndSettle();
          await capture(t, 'serious-$name');
        }
        close.reset();
        await t.pumpAndSettle();
      }
      await choose(false);
      expect(view().mesh, same(bust));
      await t.pumpAndSettle();
      await capture(t, 'smile-return');

      await t.timedDrag(
        stage,
        const Offset(53, 12),
        const Duration(milliseconds: 420),
      );
      await t.pumpAndSettle();
      await tap('portrait-in');
      expect(angles(), isNot(initial));
      final adjusted = angles();
      for (final serious in [true, true, false, true]) {
        await choose(serious);
      }
      expect(view().mesh, same(seriousBust));
      await tap('portrait-crop');
      final full = view().controller!;
      expect(full, isNot(same(close)));
      final seriousFull = view().mesh;
      expect(seriousFull.focus, same(seriousPortraitMesh.focus));
      await capture(t, 'serious-full');
      await tap('portrait-wire');
      expect(view().wireframe, isTrue);
      await tap('portrait-in');
      await choose(false);
      expect(view().mesh.focus, same(portraitMesh.focus));
      await choose(true);
      expect(view().mesh, same(seriousFull));
      await tap('portrait-crop');
      expect(view().controller, same(close));
      expect(angles(), adjusted);
      await tap('portrait-reset');
      check(true);
      expect(view().wireframe, isFalse);
      expect(angles(), initial);
      for (final sz in const [Size(320, 640), Size(820, 390)]) {
        t.view.physicalSize = sz;
        await t.pumpAndSettle();
        await choose(false);
        await choose(true);
        await t.pumpAndSettle();
        expect(t.takeException(), isNull);
        await capture(t, 'serious-screen-${sz.width.toInt()}');
      }
      await tap('tab-home');
      expect(atlas.debugDisposed, isTrue);
      await tap('tab-model');
      check(true);
      expect(view().mesh.texture, isNot(same(atlas)));
      final returned = view().mesh.texture!;
      await tap('portrait-smile');
      check(false);
      expect(view().mesh.texture, same(returned));
      await t.pumpWidget(const SizedBox.shrink());
      await t.pumpAndSettle();
      expect(returned.debugDisposed, isTrue);
    },
  );
}
