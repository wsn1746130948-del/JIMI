import 'dart:io';
import 'dart:ui' as ui;
import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_acceptance/model_panel.dart';
import 'package:engine_character/engine_character.dart';
import 'package:engine_3d/avatar.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import '../tool/wait_for_portrait.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final out = Platform.environment['CHARACTER_EVIDENCE'];
  Finder id(String name) => find.byKey(ValueKey(name));
  setUpAll(() async {
    if (out == null) return;
    await Directory(out).create(recursive: true);
    final font = FontLoader('Roboto')..addFont(
      File(
        Platform.environment['MOTION_CAPTURE_FONT']!,
      ).readAsBytes().then(ByteData.sublistView),
    );
    final icons = FontLoader('MaterialIcons')
      ..addFont(rootBundle.load('fonts/MaterialIcons-Regular.otf'));
    await Future.wait([font.load(), icons.load()]);
  });
  testWidgets('3D tab → live stage → touch, interrupt, control, resize, back', (
    t,
  ) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(390, 820);
    t.view.padding = const FakeViewPadding(top: 28, bottom: 16);
    addTearDown(t.view.reset);
    Future<void> save(String name) async {
      if (out == null) return;
      final frame = t.renderObject<RenderRepaintBoundary>(
        id('acceptance-frame'),
      );
      await t.runAsync(() async {
        final image = await frame.toImage(pixelRatio: 1.5);
        final data = await image.toByteData(format: ui.ImageByteFormat.png);
        await File('$out/$name.png').writeAsBytes(Uint8List.sublistView(data!));
        image.dispose();
      });
    }

    Future<void> tick(int n) async {
      for (int i = 0; i < n; i++) {
        await t.pump(const Duration(milliseconds: 50));
      }
    }

    await app.main();
    await t.pumpAndSettle();
    for (final image in <ImageProvider>[ModelPanel.coast, ModelPanel.texture]) {
      await t.runAsync(() => precacheImage(image, t.element(id('tab-model'))));
    }
    await t.tap(id('tab-model'));
    await t.pumpAndSettle();
    await waitForPortrait(t);
    await save('entry');
    await t.tap(id('portrait-live'));
    await tick(10);
    for (int i = 0; i < 120 && find.text('兼容渲染').evaluate().isEmpty; i++) {
      await t.runAsync(
        () => Future<void>.delayed(const Duration(milliseconds: 20)),
      );
      await t.pump();
    }
    await tick(5);
    expect(find.text('兼容渲染'), findsOneWidget);
    final view = id('live-stage');
    final actor = t.widget<CharacterStage>(view).controller;
    final rect = t.getRect(view);
    expect(actor.rig.joints.length, greaterThanOrEqualTo(9));
    expect(actor.pose.breath, greaterThan(0));
    await save('idle');
    if (out != null && Platform.environment['CHARACTER_VIDEO'] == '1') {
      await t.tap(id('live-reset'));
      for (int i = 0; i < 142; i++) {
        if (i == 7) await t.tap(id('live-smile'));
        if (i == 15) await t.tap(id('live-wave'));
        if (i == 49) await t.tap(id('live-tilt'));
        if (i == 77) await t.tap(id('live-smile'));
        if (i == 82) await t.tap(id('live-nod'));
        if (i == 103) await t.tap(id('live-shake'));
        await tick(1);
        await save('frame-${i.toString().padLeft(3, '0')}');
      }
      await t.tap(id('live-reset'));
      await tick(3);
    }
    await t.tapAt(rect.center);
    await tick(6);
    expect(find.textContaining('轻点身体'), findsOneWidget);
    expect(actor.pose.pitch, greaterThan(.14));
    await t.tap(id('live-wave'));
    await tick(13);
    expect(actor.pose.wave, greaterThan(.91));
    await save('wave');
    await t.tap(id('live-shake'));
    await tick(1);
    expect(actor.pose.wave, greaterThan(.7));
    await tick(4);
    expect(actor.pose.yaw.abs(), greaterThan(.15));
    await tick(10);
    expect(actor.pose.wave, lessThan(.1));
    await t.tap(id('live-smile'));
    await tick(9);
    expect(actor.pose.smile, greaterThan(.97));
    await save('smile');
    await t.tap(id('live-tilt'));
    await tick(9);
    expect(actor.pose.roll, lessThan(-.12));
    await t.tap(id('live-blink'));
    await tick(2);
    expect(actor.pose.blink, greaterThan(.85));
    await t.tap(id('live-reset'));
    await tick(2);
    final drag = await t.startGesture(rect.center);
    await drag.moveBy(const Offset(25, 2));
    await tick(1);
    await drag.moveTo(rect.centerRight - const Offset(8, 90));
    await tick(8);
    expect(actor.pose.yaw, greaterThan(.3));
    await save('look');
    await drag.up();
    await tick(8);
    expect(actor.pose.yaw.abs(), lessThan(.17));
    await t.tap(id('live-toon'));
    await t.tap(id('live-crop'));
    await tick(3);
    expect(actor.toon, isTrue);
    expect(actor.framing.height, greaterThan(6));
    await save('full');
    await t.tap(id('live-pause'));
    await tick(3);
    final held = actor.pose;
    await tick(5);
    expect(actor.pose, same(held));
    t.view.physicalSize = const Size(760, 344);
    await tick(4);
    expect(t.takeException(), isNull);
    t.view.physicalSize = const Size(320, 604);
    await tick(4);
    expect(t.takeException(), isNull);
    expect(
      find.byWidgetPredicate(
        (w) => w is CustomPaint && w.painter is PortableAvatarPainter,
      ),
      findsOneWidget,
    );
    await t.binding.handlePopRoute();
    await t.pumpAndSettle();
    expect(id('portrait-live'), findsOneWidget);
    expect(actor.isClosed, isTrue);
    await t.pumpWidget(const SizedBox.shrink());
    expect(t.takeException(), isNull);
  });
}
