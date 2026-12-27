import 'package:engine_acceptance/gallery.dart';
import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

Finder _id(String name) => find.byKey(ValueKey(name));

void main() {
  testWidgets(
    'real entry: album tab, immersive photo, paging and two levels of system back',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(384, 640);
      t.view.padding = const FakeViewPadding(top: 24, bottom: 18);
      addTearDown(t.view.reset);
      await app.main();
      await t.pumpAndSettle();

      final tab = _id('tab-gallery');
      final tile = _id('gallery-thumbnail-0');
      final bar = _id('bottom-tabs');
      await t.tap(tab);
      await t.pumpAndSettle();
      expect(t.widget<GlassBottomTabs>(bar).selectedIndex, 1);
      final source = t.getRect(tile);
      await t.tap(tile);
      await t.pump();
      final frame = _id('photo-viewer-frame');
      expect(t.getRect(frame), source);
      await t.pumpAndSettle();
      expect(t.getRect(frame), const Rect.fromLTWH(0, 0, 384, 640));
      expect(bar, findsNothing);
      expect(
        t.getTopLeft(_id('photo-viewer-close')).dy,
        greaterThanOrEqualTo(24),
      );

      final surface = _id('photo-viewer-surface');
      await t.timedDrag(
        surface,
        const Offset(-245, 0),
        const Duration(milliseconds: 380),
      );
      await t.pumpAndSettle();
      expect(_id('photo-viewer-item-1'), findsOneWidget);
      await t.timedDrag(
        surface,
        const Offset(0, 80),
        const Duration(milliseconds: 480),
      );
      await t.pumpAndSettle();
      expect(bar, findsNothing);
      expect(t.getRect(frame), const Rect.fromLTWH(0, 0, 384, 640));

      await t.binding.handlePopRoute();
      await t.pumpAndSettle();
      expect(surface, findsNothing);
      expect(t.widget<GlassBottomTabs>(bar).selectedIndex, 1);
      expect(_id('gallery-thumbnail-1').hitTestable(), findsOneWidget);
      await t.binding.handlePopRoute();
      await t.pumpAndSettle();
      expect(t.widget<GlassBottomTabs>(bar).selectedIndex, 0);

      await t.tapAt(t.getCenter(_id('photo-media')));
      await t.pumpAndSettle();
      await t.tap(_id('featured-1'));
      await t.pumpAndSettle();
      expect(t.widget<Text>(_id('photo-title')).data, galleryPhotos[1].title);
      await t.tap(_id('featured-more'));
      await t.pumpAndSettle();
      expect(t.widget<GlassBottomTabs>(bar).selectedIndex, 1);
      expect(_id('gallery-thumbnail-1').hitTestable(), findsOneWidget);
      await t.pumpWidget(const SizedBox.shrink());
      await t.pumpAndSettle();
      expect(t.takeException(), isNull);
    },
  );
}
