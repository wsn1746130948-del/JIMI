import 'dart:io';
import 'dart:ui' as ui;

import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_motion/photos.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

Finder _key(String id) => find.byKey(ValueKey(id));

void main() {
  for (final width in [320.0, 390.0]) {
    testWidgets('album independently swaps UI and reversible motion at $width', (
      t,
    ) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = Size(width, width == 320 ? 604 : 820);
      t.view.viewPadding = const FakeViewPadding(top: 28, bottom: 20);
      t.view.padding = const FakeViewPadding(top: 28, bottom: 20);
      addTearDown(t.view.reset);
      final output =
          width == 390 ? Platform.environment['DESIGN_CAPTURES'] : null;
      if (output != null) {
        await t.runAsync(() async {
          await Directory(output).create(recursive: true);
          final font = FontLoader('Roboto')..addFont(
            File(
              Platform.environment['MOTION_CAPTURE_FONT']!,
            ).readAsBytes().then(ByteData.sublistView),
          );
          final icons = FontLoader('MaterialIcons')
            ..addFont(rootBundle.load('fonts/MaterialIcons-Regular.otf'));
          await Future.wait([font.load(), icons.load()]);
        });
      }
      Future<void> capture(String name) async {
        if (output == null) return;
        final frame = t.renderObject<RenderRepaintBoundary>(
          _key('acceptance-frame'),
        );
        await t.runAsync(() async {
          final image = await frame.toImage(pixelRatio: 2);
          final bytes =
              (await image.toByteData(format: ui.ImageByteFormat.png))!;
          await File(
            '$output/$name.png',
          ).writeAsBytes(bytes.buffer.asUint8List());
          image.dispose();
        });
      }

      await app.main();
      await t.pumpAndSettle();
      await t.tap(_key('tab-gallery'));
      await t.pumpAndSettle();
      final stage = find.byType(PhotoViewerStage);
      final state = t.state(stage);
      final uiSwitch = _key('gallery-ui');
      final motion = _key('gallery-motion');
      if (output != null) {
        final context = t.element(stage);
        final viewer = t.widget<PhotoViewerStage>(stage);
        await t.runAsync(() async {
          for (final photo in viewer.photos) {
            await precacheImage(photo.preview ?? photo.image, context);
          }
          await precacheImage(viewer.photos.first.image, context);
        });
        await t.pumpAndSettle();
      }
      Future<void> tap(Finder finder) async {
        expect(finder.hitTestable(), findsOneWidget);
        await t.tap(finder);
        await t.pumpAndSettle();
      }

      for (final (customUI, customMotion) in [
        (false, false),
        (false, true),
        (true, true),
        (true, false),
      ]) {
        final id =
            '${customUI ? 'print' : 'glass'}-${customMotion ? 'turn' : 'expand'}';
        final current = t.widget<PhotoViewerStage>(stage);
        if (customUI != (current.controlsBuilder != null)) await tap(uiSwitch);
        if (customMotion != (current.transitionBuilder != null))
          await tap(motion);
        expect(t.state(stage), same(state));
        final viewer = t.widget<PhotoViewerStage>(stage);
        expect(viewer.controlsBuilder != null, customUI);
        expect(viewer.transitionBuilder != null, customMotion);
        final source = _key(
          customUI ? 'journal-thumbnail-0' : 'gallery-thumbnail-0',
        );
        final start = t.getRect(source);
        final frame = _key(
          customMotion ? 'journal-frame' : 'photo-viewer-frame',
        );
        final close = _key(customUI ? 'journal-close' : 'photo-viewer-close');
        await capture('$id-grid');
        await t.tap(source);
        await t.pump();
        expect(t.getRect(frame), start);
        await t.pump(const Duration(milliseconds: 155));
        if (customMotion) {
          expect(_key('photo-viewer-frame'), findsNothing);
          final matrix = t.widget<Transform>(_key('journal-flight')).transform;
          expect(matrix.entry(0, 2).abs(), greaterThan(.05));
        } else {
          expect(_key('journal-flight'), findsNothing);
        }
        final mid = t.getRect(frame);
        expect(mid, isNot(start));
        await capture('$id-mid');
        await t.binding.handlePopRoute();
        await t.pump();
        expect(t.getRect(frame), mid);
        await t.pumpAndSettle();
        expect(frame, findsNothing);
        expect(t.getRect(source), start);
        await tap(customUI ? _key('journal-caption-0') : source);
        expect(
          t.getRect(frame),
          Rect.fromLTWH(0, 0, width, t.view.physicalSize.height),
        );
        expect(close.hitTestable(), findsOneWidget);
        await capture('$id-open');
        if (customUI) {
          await tap(_key('journal-fit'));
          await tap(_key('journal-fit'));
          await tap(_key('journal-next'));
          expect(_key('photo-viewer-item-1'), findsOneWidget);
          await tap(_key('journal-prev'));
        }
        final drag = await t.startGesture(
          t.getCenter(_key('photo-viewer-surface')),
        );
        await drag.moveBy(const Offset(0, 34));
        await t.pump();
        await drag.moveBy(const Offset(0, 65));
        await t.pump();
        expect(t.getSize(frame).height, lessThan(t.view.physicalSize.height));
        await drag.cancel();
        await t.pumpAndSettle();
        expect(t.getSize(frame).height, t.view.physicalSize.height);
        await tap(close);
        expect(t.getRect(source), start);
        expect(t.takeException(), isNull);
      }
      expect(t.binding.transientCallbackCount, 0);
      await t.pumpWidget(const SizedBox.shrink());
    });
  }
}
