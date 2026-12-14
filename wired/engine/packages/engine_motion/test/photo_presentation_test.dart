import 'dart:convert';

import 'package:engine_motion/engine_motion.dart';
import 'package:engine_motion/photos.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

// A consumer with its own data, views and trajectories. No app or asset bundle.
final _pixel = MemoryImage(base64Decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='));
final _photos = [
  for (final title in ['Lake', 'Forest'])
    ViewerPhoto(image: _pixel, title: title, aspectRatio: 1),
];
Finder _key(String name) => find.byKey(ValueKey(name));

Widget _thumbnail(BuildContext context, int index, ViewerPhoto photo,
        Widget image, VoidCallback open) =>
    InkWell(
      key: ValueKey('tile-$index'),
      onTap: open,
      child: Stack(fit: StackFit.expand, children: [image, Text(photo.title)]),
    );

Widget _toolbar(BuildContext context, PhotoControls actions) => Align(
      alignment: Alignment.topCenter,
      child: Row(children: [
        Text('${actions.photo.title} ${actions.index + 1}/${actions.length}'),
        TextButton(
            onPressed: actions.toggleFit,
            child: Text(actions.fitted ? 'Cover' : 'Fit')),
        TextButton(
            onPressed: () => actions.select(1), child: const Text('Next')),
        TextButton(onPressed: actions.close, child: const Text('Done')),
      ]),
    );

// Interpolate the anchor and viewport ourselves, including an arch above the
// midpoint. A second built-in transform would displace the measured bounds.
Widget _arc(BuildContext context, PhotoTransition frame) {
  final p = frame.progress;
  final rect = Rect.lerp(frame.source, frame.viewport, p)!
      .translate(0, -120 * p * (1 - p));
  return Stack(children: [
    Positioned.fromRect(
      rect: rect,
      child: ClipRRect(
        key: const ValueKey('arc'),
        borderRadius: BorderRadius.circular(frame.sourceRadius * (1 - p)),
        child: frame.media(rect.size),
      ),
    ),
  ]);
}

class _Album {
  _Album(WidgetTester t)
      : flow = const FlutterMotionTransitions(
          duration: Duration(milliseconds: 400),
          curve: Curves.linear,
        ).createFlow<int>(
            vsync: t, initial: 0, parentOf: (i) => i == 1 ? 0 : null) {
    addTearDown(flow.dispose);
  }
  final MotionFlow<int> flow;
  final selected = <int>[];
  int closes = 0;

  Widget build(
          {PhotoThumbnailBuilder? tile,
          PhotoControlsBuilder? buttons,
          PhotoTransitionBuilder? motion,
          bool reduced = false}) =>
      MaterialApp(
        home: Scaffold(
            body: MediaQuery(
          data: MediaQueryData(disableAnimations: reduced),
          child: PhotoViewerStage(
            binding: flow.bind(const [0, 1]),
            photos: _photos,
            onPhotoChanged: selected.add,
            onClose: () {
              closes++;
              flow.back();
            },
            catalogBuilder: (_, catalog) => Center(
                child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                for (int i = 0; i < catalog.length; i++)
                  SizedBox(
                      width: 140,
                      height: 100,
                      child: catalog.thumbnail(i, radius: 14, builder: tile)),
              ],
            )),
            controlsBuilder: buttons,
            transitionBuilder: motion,
          ),
        )),
      );
}

void main() {
  for (final ui in [false, true]) {
    for (final motion in [false, true]) {
      testWidgets('independent photo replacements: UI=$ui motion=$motion',
          (t) async {
        final album = _Album(t);
        await t.pumpWidget(album.build(
          tile: ui ? _thumbnail : null,
          buttons: ui ? _toolbar : null,
          motion: motion ? _arc : null,
        ));
        await t.pumpAndSettle();
        final tile = _key(ui ? 'tile-0' : 'gallery-thumbnail-0');
        final source = t.getRect(tile);
        final viewport = t.getRect(find.byType(PhotoViewerStage));
        final media = _key(motion ? 'arc' : 'photo-viewer-frame');
        await t.tap(tile);
        await t.pump();
        expect(t.getRect(media), source);
        await t.pump(const Duration(milliseconds: 200));
        final half = Rect.lerp(source, viewport, .5)!;
        if (motion) {
          expect(t.getRect(media), half.translate(0, -30));
          expect(_key('photo-viewer-frame'), findsNothing);
          expect(t.widget<ClipRRect>(media).borderRadius,
              BorderRadius.circular(7));
        } else {
          expect(t.getRect(media).top, greaterThan(half.top));
          expect(_key('arc'), findsNothing);
        }
        await t.pumpAndSettle();
        expect(t.getRect(media), viewport);
        if (ui) {
          expect(find.byType(GlassScene), findsNothing);
          expect(find.byType(GlassControl), findsNothing);
          expect(find.text('Lake 1/2'), findsOneWidget);
          await t.tap(find.text('Fit'));
          await t.pumpAndSettle();
          expect(find.text('Cover'), findsOneWidget);
          await t.tap(find.text('Next'));
        } else {
          expect(find.byType(GlassScene), findsWidgets);
          expect(find.text('Done'), findsNothing);
          await t.tap(_key('photo-viewer-film-1'));
        }
        await t.pumpAndSettle();
        expect(album.selected, [0, 1]);
        expect(_key('photo-viewer-item-1'), findsOneWidget);
        await t.tap(ui ? find.text('Done') : _key('photo-viewer-close'));
        await t.pumpAndSettle();
        expect(album.closes, 1);
        expect(album.flow.value.settled, 0);
        expect(media, findsNothing);
        expect(tile.hitTestable(), findsOneWidget);
        await t.pumpWidget(const SizedBox.shrink());
        expect(t.takeException(), isNull);
      });
    }
  }

  testWidgets('replace both callbacks in place with reduced motion', (t) async {
    final album = _Album(t);
    album.flow.setReducedMotion(true);
    await t.pumpWidget(album.build(
        tile: _thumbnail, buttons: _toolbar, motion: _arc, reduced: true));
    await t.tap(_key('tile-1'));
    await t.pump();
    expect(album.flow.value.phase, MotionPhase.idle);
    expect(find.text('Forest 2/2'), findsOneWidget);

    final frames = <double>[];
    await t.pumpWidget(album.build(
      reduced: true,
      tile: (_, i, photo, image, open) => IconButton(
          tooltip: 'Show ${photo.title}', onPressed: open, icon: image),
      buttons: (_, controls) => Align(
          alignment: Alignment.bottomRight,
          child: IconButton(
              tooltip: 'Exit ${controls.photo.title}',
              onPressed: controls.close,
              icon: const Icon(Icons.close))),
      motion: (_, frame) {
        frames.add(frame.progress);
        final rect = Rect.lerp(
            frame.source, frame.viewport, frame.progress * frame.progress)!;
        return Stack(children: [
          Positioned.fromRect(
              rect: rect,
              child: ClipOval(
                  key: const ValueKey('iris'),
                  clipBehavior:
                      frame.progress == 1 ? Clip.none : Clip.antiAlias,
                  child: frame.media(rect.size)))
        ]);
      },
    ));
    expect(_key('arc'), findsNothing);
    expect(_key('iris'), findsOneWidget);
    expect(find.text('Done'), findsNothing);
    expect(album.selected, [1]);
    await t.tap(find.byTooltip('Exit Forest'));
    await t.pump();
    expect(_key('iris'), findsNothing);
    await t.tap(find.byTooltip('Show Lake'));
    await t.pump();
    expect(find.byTooltip('Exit Lake'), findsOneWidget);
    expect(frames, everyElement(1.0));
    expect(album.selected, [1, 0]);
    await t.pumpWidget(const SizedBox.shrink());
    await t.pumpAndSettle();
    expect(t.takeException(), isNull);
    expect(t.binding.transientCallbackCount, 0);
  });
}
