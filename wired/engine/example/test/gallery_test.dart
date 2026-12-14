import 'package:engine_acceptance/gallery.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

enum _Route { album, photo }

Finder _key(String id) => find.byKey(ValueKey(id));
Finder get _surface => _key('photo-viewer-surface');
Finder get _frame => _key('photo-viewer-frame');

Future<MotionFlow<_Route>> _open(WidgetTester t, {bool instant = false}) async {
  t.view.devicePixelRatio = 1;
  t.view.physicalSize = const Size(390, 760);
  t.view.padding = const FakeViewPadding(top: 30, bottom: 20);
  addTearDown(t.view.reset);
  late MotionFlow<_Route> flow;
  await t.pumpWidget(
    MaterialApp(
      home: Scaffold(
        body: MotionHost<_Route>(
          transitions: FlutterMotionTransitions(
            duration:
                instant ? Duration.zero : const Duration(milliseconds: 440),
          ),
          initial: _Route.album,
          parentOf: (r) => r == _Route.album ? null : _Route.album,
          builder: (_, owner) {
            flow = owner;
            return GalleryPanel(
              onBack: owner.back,
              binding: owner.bind(_Route.values),
            );
          },
        ),
      ),
    ),
  );
  await t.pumpAndSettle();
  return flow;
}

Future<void> _doubleTap(WidgetTester t, Offset point) async {
  await t.tapAt(point);
  await t.pump(const Duration(milliseconds: 75));
  await t.tapAt(point);
  await t.pumpAndSettle();
}

Future<void> _finish(WidgetTester t) async {
  await t.pumpWidget(const SizedBox.shrink());
  await t.pumpAndSettle();
  expect(t.takeException(), isNull);
}

void main() {
  testWidgets(
    'a partially visible source returns to its exact original location',
    (t) async {
      await _open(t);
      final source = _key('gallery-thumbnail-1');
      final initial = t.getRect(source);
      await t.tap(source);
      await t.pumpAndSettle();
      await t.tap(_key('photo-viewer-close'));
      await t.pumpAndSettle();
      expect(t.getRect(source), initial);
      await _finish(t);
    },
  );

  testWidgets(
    'tapped source expands to the edges, pages, filmstrip selects, pull cancels or returns to the new tile',
    (t) async {
      final flow = await _open(t);
      final tile = _key('gallery-thumbnail-0');
      final start = t.getRect(tile);
      await t.tap(tile);
      await t.pump();
      expect(t.getRect(_frame), start);
      await t.pump(const Duration(milliseconds: 200));
      expect(t.getSize(_frame).height, inExclusiveRange(start.height, 760));
      await t.pumpAndSettle();
      expect(t.getRect(_frame), const Rect.fromLTWH(0, 0, 390, 760));
      await t.timedDrag(
        _surface,
        const Offset(-260, 0),
        const Duration(milliseconds: 350),
      );
      await t.pumpAndSettle();
      expect(find.text('2  /  10'), findsOneWidget);
      await t.tap(_key('photo-viewer-film-3'));
      await t.pumpAndSettle();
      expect(find.text('4  /  10'), findsOneWidget);
      final drag = await t.startGesture(t.getCenter(_surface));
      await drag.moveBy(const Offset(0, 50));
      await t.pump(const Duration(milliseconds: 80));
      await drag.moveBy(const Offset(0, 45));
      await t.pump(const Duration(milliseconds: 300));
      expect(t.getSize(_frame).height, lessThan(760));
      await drag.up();
      await t.pumpAndSettle();
      expect(flow.value.settled, _Route.photo);
      expect(t.getSize(_frame).height, 760);
      final expected = t.getRect(_key('gallery-thumbnail-3'));
      await t.timedDrag(
        _surface,
        const Offset(0, 255),
        const Duration(milliseconds: 610),
      );
      await t.pumpAndSettle();
      expect(flow.value.settled, _Route.album);
      expect(_frame, findsNothing);
      expect(t.getRect(_key('gallery-thumbnail-3')), expected);
      await _finish(t);
    },
  );

  testWidgets(
    'viewer handles double tap, two-finger zoom, fit, and cancelled drags',
    (t) async {
      final flow = await _open(t);
      await t.tap(_key('gallery-thumbnail-0'));
      await t.pumpAndSettle();
      final image =
          find
              .descendant(
                of: _key('photo-viewer-item-0'),
                matching: find.byType(Image),
              )
              .first;
      final center = t.getCenter(_surface);
      final height = t.getSize(image).height;
      await _doubleTap(t, center);
      expect(t.getSize(image).height, greaterThan(height * 2));
      await _doubleTap(t, center);
      expect(t.getSize(image).height, closeTo(height, .01));
      final left = await t.startGesture(
        center - const Offset(40, 0),
        pointer: 7,
      );
      final right = await t.startGesture(
        center + const Offset(40, 0),
        pointer: 8,
      );
      for (int i = 0; i < 6; i++) {
        await left.moveBy(const Offset(-13, 0));
        await right.moveBy(const Offset(13, 0));
        await t.pump(const Duration(milliseconds: 30));
      }
      await left.up();
      await right.up();
      await t.pumpAndSettle();
      expect(t.getSize(image).height, greaterThan(height * 1.25));
      await t.tap(_key('photo-viewer-fit'));
      await t.pumpAndSettle();
      expect(t.getSize(image).width, closeTo(390, .01));
      await t.tap(_key('photo-viewer-fit'));
      await t.pumpAndSettle();
      expect(t.getSize(image).height, closeTo(height, .01));
      final drag = await t.startGesture(center);
      await drag.moveBy(const Offset(0, 35));
      await t.pump();
      await drag.moveBy(const Offset(0, 215));
      await t.pump();
      await drag.cancel();
      await t.pumpAndSettle();
      expect(flow.value.settled, _Route.photo);
      expect(t.getSize(_frame).height, 760);
      await t.tap(_key('photo-viewer-close'));
      await t.pumpAndSettle();
      expect(flow.value.settled, _Route.album);
      await _finish(t);
    },
  );

  testWidgets(
    'route reversal retains geometry, instant animation provider preserves photo navigation',
    (t) async {
      final flow = await _open(t);
      await t.tap(_key('gallery-thumbnail-1'));
      await t.pump();
      await t.pump(const Duration(milliseconds: 180));
      final before = t.getRect(_frame);
      flow.back();
      await t.pump();
      expect(t.getRect(_frame), before);
      await t.pumpAndSettle();
      expect(flow.value.settled, _Route.album);
      await _finish(t);
      final instant = await _open(t, instant: true);
      await t.tap(_key('gallery-thumbnail-0'));
      await t.pump();
      expect(instant.value.settled, _Route.photo);
      await t.tap(_key('photo-viewer-close'));
      await t.pump();
      expect(instant.value.settled, _Route.album);
      await _finish(t);
    },
  );
}
