import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_acceptance/lab_art.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

const _size = Size(390, 760);
const _insets = FakeViewPadding(top: 30, bottom: 22);
Finder _key(String value) => find.byKey(ValueKey(value));

Future<void> _launch(WidgetTester tester) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = _size;
  tester.view.padding = _insets;
  tester.view.viewPadding = _insets;
  addTearDown(tester.view.resetDevicePixelRatio);
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetPadding);
  addTearDown(tester.view.resetViewPadding);
  await app.main();
  await tester.pumpAndSettle();
  expect(tester.getRect(_key('acceptance-frame')), Offset.zero & _size);
  expect(
    tester.getTopLeft(_key('open-usage')).dy,
    greaterThanOrEqualTo(_insets.top),
  );
  expect(_key('sample-title'), findsOneWidget);
  expect(_key('photo-title'), findsOneWidget);
  expect(_key('open-optics'), findsOneWidget);
  expect(find.byKey(PlayerMotionStage.miniKey), findsOneWidget);
}

Future<void> _finish(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox.shrink());
  await tester.pumpAndSettle();
  expect(tester.takeException(), isNull);
}

void main() {
  testWidgets(
    'pulling the header apart keeps both routes independent and the artwork still',
    (tester) async {
      await _launch(tester);
      final docs = _key('open-docs');
      final usage = _key('open-usage');
      final tide = tester.widget<TideArt>(find.byType(TideArt)).drift;
      final compact = tester.getRect(docs);
      final anchor = tester.getRect(usage);
      final group = _key('home-fusion');
      final spacing = tester.widget<GlassFusionGroup>(group).spacing;
      expect(anchor.left - compact.right, lessThan(spacing));
      await tester.timedDrag(
        docs,
        const Offset(-62, 0),
        const Duration(milliseconds: 390),
      );
      await tester.pumpAndSettle();
      expect(tester.widget<GlassFusionGroup>(group).expanded, isTrue);
      expect(tester.getRect(usage), anchor);
      expect(anchor.left - tester.getRect(docs).right, greaterThan(spacing));
      expect(tide.value, 0);
      expect(_key('manual-back'), findsNothing);
      expect(_key('usage-back'), findsNothing);
      await tester.tap(docs);
      await tester.pumpAndSettle();
      expect(_key('manual-back'), findsOneWidget);
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(tester.widget<GlassFusionGroup>(group).expanded, isTrue);
      await tester.timedDrag(
        docs,
        const Offset(62, 0),
        const Duration(milliseconds: 390),
      );
      await tester.pumpAndSettle();
      expect(tester.getRect(docs), compact);
      expect(tester.getRect(usage), anchor);
      expect(tide.value, 0);
      await tester.tap(usage);
      await tester.pumpAndSettle();
      expect(_key('usage-back'), findsOneWidget);
      expect(_key('manual-back'), findsNothing);
      await _finish(tester);
    },
  );

  testWidgets(
    'header artwork moves under a stationary, callable usage button',
    (tester) async {
      await _launch(tester);
      final button = _key('open-usage');
      final frame = tester.getRect(button);
      final identity = tester.element(button);
      final tide = tester.widget<TideArt>(find.byType(TideArt)).drift;
      expect(tide.value, 0);
      expect(
        find.ancestor(of: button, matching: find.byType(GlassFusionGroup)),
        findsOneWidget,
      );
      await tester.timedDragFrom(
        Offset(28, frame.center.dy),
        const Offset(154, 0),
        const Duration(milliseconds: 500),
      );
      await tester.pumpAndSettle();
      expect(tide.value, greaterThan(65));
      expect(tester.getRect(button), frame);
      expect(tester.element(button), same(identity));
      await tester.tap(button);
      await tester.pumpAndSettle();
      expect(_key('usage-back'), findsOneWidget);
      await _finish(tester);
    },
  );

  testWidgets(
    'photo shares its thumbnail, fills the system insets and returns by edge drag',
    (tester) async {
      await _launch(tester);
      final media = _key('photo-media');
      final original = tester.element(media);
      final thumb = tester.getRect(media);
      await tester.tapAt(thumb.center);
      await tester.pumpAndSettle();
      expect(tester.getRect(media), Offset.zero & _size);
      expect(tester.element(media), same(original));
      expect(
        tester.getTopLeft(_key('photo-close')).dy,
        greaterThanOrEqualTo(_insets.top),
      );
      final edge = tester.getCenter(find.byKey(EdgeReturnStage.edgeKey));
      await tester.timedDragFrom(
        edge,
        const Offset(75, 0),
        const Duration(milliseconds: 500),
      );
      await tester.pumpAndSettle();
      expect(tester.getRect(media), Offset.zero & _size);
      await tester.timedDragFrom(
        edge,
        const Offset(240, 0),
        const Duration(milliseconds: 650),
      );
      await tester.pumpAndSettle();
      expect(tester.getRect(media), thumb);
      expect(tester.element(media), same(original));
      await _finish(tester);
    },
  );

  testWidgets(
    'bottom player opens full screen and lyrics and returns to the same cover',
    (tester) async {
      await _launch(tester);
      final cover = find.byKey(PlayerMotionStage.coverKey);
      final coverElement = tester.element(cover);
      final miniRect = tester.getRect(cover);
      await tester.tap(find.byKey(PlayerMotionStage.miniKey));
      await tester.pumpAndSettle();
      final fullRect = tester.getRect(cover);
      expect(fullRect.width, greaterThan(miniRect.width));
      expect(
        tester.getTopLeft(find.byKey(PlayerMotionStage.backKey)).dy,
        greaterThanOrEqualTo(_insets.top),
      );
      await tester.tap(find.byKey(PlayerMotionStage.lyricsKey));
      await tester.pumpAndSettle();
      expect(find.text('潮声沿着堤岸走'), findsOneWidget);
      expect(tester.element(cover), same(coverElement));
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(tester.getRect(cover), fullRect);
      await tester.dragFrom(
        tester.getCenter(find.byKey(PlayerMotionStage.handleKey)),
        const Offset(0, 340),
      );
      await tester.pumpAndSettle();
      expect(tester.getRect(cover), miniRect);
      expect(tester.element(cover), same(coverElement));
      await _finish(tester);
    },
  );

  testWidgets(
    'glass track changes detents by actual pointer input and returns to deck',
    (tester) async {
      await _launch(tester);
      await tester.tap(_key('open-optics'));
      await tester.pumpAndSettle();
      expect(
        tester.getTopLeft(_key('optics-close')).dy,
        greaterThanOrEqualTo(_insets.top),
      );
      final slider = _key('optics-slider');
      final bounds = tester.getRect(slider);
      expect(find.text('3 / 5'), findsOneWidget);
      await tester.timedDragFrom(
        bounds.center,
        Offset(bounds.width * .45, 6),
        const Duration(milliseconds: 420),
      );
      await tester.pumpAndSettle();
      expect(find.text('5 / 5'), findsOneWidget);
      await tester.tap(_key('optics-choice'));
      await tester.pumpAndSettle();
      expect(
        tester.widget<LiquidGlassSlider>(slider).enableRefraction,
        isFalse,
      );
      await tester.tap(_key('optics-close'));
      await tester.pumpAndSettle();
      expect(_key('open-usage'), findsOneWidget);
      await _finish(tester);
    },
  );
}
