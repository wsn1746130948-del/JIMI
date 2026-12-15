import 'dart:io';
import 'dart:ui' as ui;
import 'package:flutter/foundation.dart' show listEquals;
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:wired_ultra/anime_companion.dart';

void main() {
  testWidgets(
      'Extending the cel paints the hem and legs without rescaling the face',
      (t) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(432, 690);
    addTearDown(t.view.resetPhysicalSize);
    addTearDown(t.view.resetDevicePixelRatio);
    await t.pumpWidget(const Directionality(
        textDirection: TextDirection.ltr, child: SizedBox()));
    await t.runAsync(() => precacheImage(
        const AssetImage('assets/frieren-full.png'),
        t.element(find.byType(SizedBox)),
        onError: (e, s) => fail('Cel could not decode $e')));
    Future<List<int>> pixels(double tail) async {
      await t.pumpWidget(Directionality(
        textDirection: TextDirection.ltr,
        child: MediaQuery(
            data: const MediaQueryData(),
            child: Align(
              alignment: Alignment.topCenter,
              child: RepaintBoundary(
                  key: const Key('cel'),
                  child: SizedBox(
                    width: 432,
                    height: 536 + tail,
                    child: AnimeCompanion(
                        mode: 'idle',
                        info: const {},
                        fullBody: true,
                        bottomExtension: tail),
                  )),
            )),
      ));
      await t.pump();
      final layer =
          t.renderObject<RenderRepaintBoundary>(find.byKey(const Key('cel')));
      return (await t.runAsync(() async {
        final image = await layer.toImage();
        try {
          if (const bool.fromEnvironment('PORTRAIT_PREVIEW')) {
            final png = await image.toByteData(format: ui.ImageByteFormat.png);
            await File('build/figure-dock-${tail.toInt()}.png')
                .writeAsBytes(png!.buffer.asUint8List());
          }
          return (await image.toByteData())!.buffer.asUint8List();
        } finally {
          image.dispose();
        }
      }))!;
    }

    final previous = await pixels(0);
    for (final extra in [109, 133]) {
      final extended = await pixels(extra.toDouble());
      const stride = 432 * 4;
      // Head, torso and belt must remain pixel-identical. Moving the crop
      // boundary can change antialiasing at the lower sleeve/skirt edges.
      const waist = 440 * stride;
      expect(listEquals(previous.sublist(0, waist), extended.sublist(0, waist)),
          isTrue);
      var changes = 0;
      for (int n = waist; n < 520 * stride; n++) {
        if (previous[n] != extended[n]) {
          changes++;
          expect((previous[n] - extended[n]).abs(), lessThanOrEqualTo(2));
        }
      }
      expect(changes, lessThan(100));
      for (int y = 536; y < 536 + extra; y++) {
        final opaque = [
          for (int x = 0; x < 432; x++)
            if (extended[y * stride + x * 4 + 3] > 180) x
        ];
        expect(opaque.length, greaterThan(55),
            reason: 'missing character row $y');
      }
    }
    await t.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('Standing cel joints at rest, at both limits and after release',
      (t) async {
    await t.pumpWidget(const Directionality(
        textDirection: TextDirection.ltr, child: SizedBox()));
    await t.runAsync(() => precacheImage(
        const AssetImage('assets/frieren-full.png'),
        t.element(find.byType(SizedBox)),
        onError: (e, s) => fail('Cel could not decode $e')));
    await t.pumpWidget(const Directionality(
        textDirection: TextDirection.ltr,
        child: MediaQuery(
            data: MediaQueryData(),
            child: Center(
                child: RepaintBoundary(
              key: Key('proof'),
              child: ColoredBox(
                  color: Color(0xff547697),
                  child: SizedBox(
                      width: 432,
                      height: 536,
                      child: AnimeCompanion(
                          mode: 'idle', info: {}, fullBody: true))),
            )))));
    await t.pump();
    final pose = t
        .widget<ValueListenableBuilder<double>>(
            find.byKey(const Key('figure-pose')))
        .valueListenable;
    Future<List<int>> preview(String name) async {
      final b =
          t.renderObject<RenderRepaintBoundary>(find.byKey(const Key('proof')));
      final pixels = await t.runAsync(() async {
        final image = await b.toImage(pixelRatio: 1.4);
        try {
          if (const bool.fromEnvironment('PORTRAIT_PREVIEW')) {
            final png = await image.toByteData(format: ui.ImageByteFormat.png);
            await File('build/figure-$name.png')
                .writeAsBytes(png!.buffer.asUint8List());
          }
          final data = await image.toByteData();
          return data!.buffer.asUint8List();
        } finally {
          image.dispose();
        }
      });
      return pixels!;
    }

    final rest = await preview('rest');
    final gesture = await t
        .startGesture(t.getCenter(find.byKey(const Key('rig-full-body'))));
    await gesture.moveBy(const Offset(35, 0));
    await gesture.moveBy(const Offset(120, 0));
    await t.pump();
    expect(pose.value, 1);
    final right = await preview('right');
    expect(listEquals(rest, right), isFalse);
    await gesture.moveBy(const Offset(-260, 0));
    await t.pump();
    expect(pose.value, -1);
    final left = await preview('left');
    expect(listEquals(left, right), isFalse);
    await gesture.up();
    await t.pump();
    await t.pump(const Duration(milliseconds: 1700));
    await t.pump();
    expect(pose.value.abs(), lessThan(.005));
    // The same pose has to render the same pixels, even when a drag starts
    // above the eyebrows. Holding the face alone must preserve the original.
    final bounds = t.getRect(find.byKey(const Key('rig-full-body')));
    final hand =
        await t.startGesture(Offset(bounds.center.dx + 24, bounds.top + 102));
    await t.pump(const Duration(milliseconds: 210));
    expect(listEquals(await preview('hold'), rest), isTrue);
    await hand.moveBy(const Offset(35, 0));
    await hand.moveBy(const Offset(120, 0));
    await t.pump(const Duration(milliseconds: 110));
    expect(listEquals(await preview('face-right'), right), isTrue);
    await hand.moveBy(const Offset(-260, 0));
    await t.pump(const Duration(milliseconds: 110));
    expect(listEquals(await preview('face-left'), left), isTrue);
    await hand.up();
    await t.pumpWidget(const SizedBox.shrink());
  });
}
