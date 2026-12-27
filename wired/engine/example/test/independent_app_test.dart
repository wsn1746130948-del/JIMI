import 'package:engine_acceptance/gallery_data.dart';
import 'package:engine_acceptance/independent_app.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

Finder _part(String id) => find.byKey(ValueKey('independent-$id'));

Future<void> _open(WidgetTester t, VoidCallback exit) async {
  t.view.devicePixelRatio = 1;
  t.view.physicalSize = const Size(320, 604);
  t.view.viewPadding = const FakeViewPadding(top: 28, bottom: 20);
  t.view.padding = const FakeViewPadding(top: 28, bottom: 20);
  addTearDown(t.view.reset);
  await t.pumpWidget(IndependentApp(onExit: exit));
  await t.pumpAndSettle();
  expect(find.text('旅行相册'), findsOneWidget);
  expect(find.text(galleryPhotos.first.title), findsOneWidget);
  expect(t.getTopLeft(_part('back')).dy, greaterThanOrEqualTo(28));
  expect(t.getBottomRight(_part('thumb-0')).dy, lessThanOrEqualTo(584));
}

void main() {
  testWidgets(
    'standalone journal can reverse, drag and cancel on a small screen',
    (t) async {
      var exits = 0;
      await _open(t, () => exits++);
      final photo = find.descendant(
        of: _part('photo-0'),
        matching: find.byType(Image),
      );
      final start = t.getCenter(photo);
      await t.tap(_part('next'));
      await t.pump();
      await t.pump(const Duration(milliseconds: 100));
      final mid = t.getCenter(photo);
      expect(
        mid.dx,
        inExclusiveRange(start.dx - t.getSize(photo).width, start.dx),
      );
      expect(mid.dy, greaterThan(start.dy));
      await t.tap(_part('prev'));
      await t.pump();
      expect(t.getCenter(photo), mid);
      await t.pumpAndSettle();
      expect(t.getCenter(photo), start);
      final drag = await t.startGesture(start);
      await drag.moveBy(const Offset(-30, 0));
      await drag.moveBy(const Offset(-70, 0));
      await t.pump();
      expect(t.getCenter(photo).dx, lessThan(start.dx - 50));
      await drag.cancel();
      await t.pumpAndSettle();
      expect(t.getCenter(photo), start);
      await t.timedDrag(
        _part('canvas'),
        const Offset(-210, 0),
        const Duration(milliseconds: 380),
      );
      await t.pumpAndSettle();
      expect(find.text(galleryPhotos[1].title), findsOneWidget);
      expect(find.text(galleryPhotos[1].caption), findsOneWidget);
      await t.tap(_part('thumb-3'));
      await t.pumpAndSettle();
      expect(find.text(galleryPhotos[3].title), findsOneWidget);
      await t.tap(_part('back'));
      expect(exits, 1);
      await t.tap(_part('next'));
      await t.pump();
      await t.pump(const Duration(milliseconds: 60));
      await t.pumpWidget(const SizedBox.shrink());
      await t.pumpAndSettle();
      expect(t.binding.transientCallbackCount, 0);
      expect(t.takeException(), isNull);
    },
  );

  testWidgets(
    'reduced motion stops a turn and supports all ten photos and system back',
    (t) async {
      final platform = t.binding.platformDispatcher;
      addTearDown(platform.clearAccessibilityFeaturesTestValue);
      var exits = 0;
      await _open(t, () => exits++);
      await t.tap(_part('next'));
      await t.pump();
      await t.pump(const Duration(milliseconds: 50));
      expect(_part('photo-0'), findsOneWidget);
      platform.accessibilityFeaturesTestValue = const FakeAccessibilityFeatures(
        disableAnimations: true,
      );
      await t.pump();
      expect(_part('photo-0'), findsNothing);
      expect(_part('photo-1'), findsOneWidget);
      for (var i = 2; i < galleryPhotos.length; i++) {
        await t.tap(_part('next'));
        await t.pump();
        expect(_part('photo-${i - 1}'), findsNothing);
        expect(_part('photo-$i'), findsOneWidget);
        expect(_part('thumb-$i').hitTestable(), findsOneWidget);
        expect(find.text(galleryPhotos[i].title), findsOneWidget);
        expect(find.text(galleryPhotos[i].caption), findsOneWidget);
      }
      final earth = t.widget<Image>(
        find.descendant(of: _part('photo-9'), matching: find.byType(Image)),
      );
      expect((earth.image as ResizeImage).width, 1440);
      expect(t.widget<IconButton>(_part('next')).onPressed, isNull);
      await t.drag(_part('canvas'), const Offset(223, 0));
      await t.pump();
      expect(_part('photo-8'), findsOneWidget);
      await t.pumpAndSettle();
      expect(t.binding.transientCallbackCount, 0);
      await t.binding.handlePopRoute();
      await t.pumpAndSettle();
      expect(exits, 1);
      expect(t.takeException(), isNull);
    },
  );

  testWidgets(
    'layout survives rotation and large type without losing selection',
    (t) async {
      await _open(t, () {});
      await t.tap(_part('thumb-2'));
      await t.pumpAndSettle();
      final dispatcher = t.binding.platformDispatcher;
      dispatcher.textScaleFactorTestValue = 2;
      addTearDown(dispatcher.clearTextScaleFactorTestValue);
      await t.pumpAndSettle();
      expect(_part('canvas').hitTestable(), findsOneWidget);
      dispatcher.textScaleFactorTestValue = 1;
      await t.pumpAndSettle();
      await t.drag(_part('thumb-2'), const Offset(-380, 0));
      await t.pumpAndSettle();
      await t.tap(_part('thumb-9'));
      await t.pumpAndSettle();
      t.view.physicalSize = const Size(604, 320);
      await t.pumpAndSettle();
      expect(find.text(galleryPhotos[9].caption), findsOneWidget);
      expect(_part('next').hitTestable(), findsOneWidget);
      expect(_part('photo-9'), findsOneWidget);
      expect(_part('thumb-9').hitTestable(), findsOneWidget);
      expect(t.takeException(), isNull);
    },
  );
}
