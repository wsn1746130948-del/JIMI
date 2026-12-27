// From example/: flutter test tool/verify_media_foreground_test.dart
import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:engine_acceptance/gallery.dart';
import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';

Finder _id(String id) => find.byKey(ValueKey(id));

class _Frame {
  _Frame(this.bytes, this.width, this.height);
  final Uint8List bytes;
  final int width, height;

  int changed(_Frame other, Rect rect) {
    expect(other.width, width);
    expect(other.height, height);
    var count = 0;
    for (var y = rect.top.ceil(); y < rect.bottom.floor(); y++) {
      for (var x = rect.left.ceil(); x < rect.right.floor(); x++) {
        final i = 4 * (y * width + x);
        if (bytes[i] != other.bytes[i] ||
            bytes[i + 1] != other.bytes[i + 1] ||
            bytes[i + 2] != other.bytes[i + 2])
          count++;
      }
    }
    return count;
  }
}

Future<_Frame> _frame(WidgetTester t, Finder finder) async {
  final boundary = t.renderObject<RenderRepaintBoundary>(finder);
  return (await t.runAsync(() async {
    final image = await boundary.toImage();
    try {
      final data =
          (await image.toByteData(format: ui.ImageByteFormat.rawRgba))!;
      return _Frame(
        Uint8List.fromList(
          data.buffer.asUint8List(data.offsetInBytes, data.lengthInBytes),
        ),
        image.width,
        image.height,
      );
    } finally {
      image.dispose();
    }
  }))!;
}

Future<void> _checkPress(
  WidgetTester tester,
  String label,
  Offset point,
  Map<String, Rect> protected, {
  bool compareCover = false,
  Finder? linkedInk,
}) async {
  final root = _id('acceptance-frame');
  final before = await _frame(tester, root);
  if (compareCover) {
    final cover = find.byKey(PlayerMotionStage.coverKey);
    final ref = await _frame(tester, cover);
    final rect = tester.getRect(cover);
    // Compare interior patches with the isolated original artwork from the
    // same mounted element. Fractional origins can differ by a raster subpixel.
    var total = 0, errors = 0, delta = 0;
    final bins = <int>{};
    for (var y = (ref.height * .20).ceil(); y < ref.height * .80; y++) {
      for (var x = (ref.width * .20).ceil(); x < ref.width * .80; x++) {
        final a = 4 * (y * ref.width + x),
            b =
                4 *
                ((rect.top.floor() + y) * before.width + rect.left.floor() + x);
        final dr = (ref.bytes[a] - before.bytes[b]).abs(),
            dg = (ref.bytes[a + 1] - before.bytes[b + 1]).abs(),
            db = (ref.bytes[a + 2] - before.bytes[b + 2]).abs();
        total++;
        delta += dr + dg + db;
        if (dr + dg + db > 45) errors++;
        bins.add(
          (ref.bytes[a] >> 4) * 256 +
              (ref.bytes[a + 1] >> 4) * 16 +
              (ref.bytes[a + 2] >> 4),
        );
      }
    }
    expect(bins.length, greaterThan(3));
    expect(
      delta / (total * 3),
      lessThan(4),
      reason: '$label original artwork must survive compositing',
    );
    expect(
      errors / total,
      lessThan(.06),
      reason: '$label must not resample or warp the cover',
    );
    print(
      '$label original cover: $total compared, mean channel error ${(delta / (total * 3)).toStringAsFixed(2)}',
    );
  }
  final inkBefore = linkedInk == null ? null : tester.getRect(linkedInk);
  final gesture = await tester.startGesture(point);
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 160));
  if (linkedInk != null) {
    expect(
      tester.getRect(linkedInk).center.dy,
      greaterThan(inkBefore!.center.dy),
    );
  }
  // The bottom strip receives its sampled texture in a post-frame callback.
  // Flush paint without advancing the 160 ms press clock.
  await tester.pump();
  final pressed = await _frame(tester, root);
  final changed = before.changed(
    pressed,
    Offset.zero & Size(before.width.toDouble(), before.height.toDouble()),
  );
  expect(changed, greaterThan(0), reason: '$label chrome must visibly respond');
  for (final entry in protected.entries) {
    final count = before.changed(pressed, entry.value);
    expect(
      count,
      0,
      reason: '$label: ${entry.key} must stay pixel-identical during press',
    );
  }
  print(
    '$label pressed: $changed changed control pixels; ${protected.keys.join(', ')} unchanged',
  );
  await gesture.cancel();
  await tester.pumpAndSettle();
  if (linkedInk != null) expect(tester.getRect(linkedInk), inkBefore);
}

void main() {
  testWidgets(
    'unpressed foreground stays sharp and a pressed lyric travels with its own glass',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(400, 800);
      addTearDown(t.view.reset);
      await app.main();
      await t.pumpAndSettle();
      final photo = _id('photo-media');
      await t.runAsync(
        () => Future.wait([
          precacheImage(t.widget<Image>(photo).image, t.element(photo)),
          for (final image in galleryPhotos)
            precacheImage(
              ResizeImage(AssetImage(image.asset), width: 135),
              t.element(photo),
            ),
        ]),
      );
      await t.pumpAndSettle();
      for (var i = 0; i < 3; i++) {
        await t.runAsync(
          () => Future<void>.delayed(const Duration(milliseconds: 25)),
        );
        await t.pump(const Duration(milliseconds: 40));
      }
      final cover = find.byKey(PlayerMotionStage.coverKey),
          title = find.text('慢海岸');
      final mini = find.byKey(PlayerMotionStage.miniKey);
      Map<String, Rect> artAndTitle() => {
        'cover': t.getRect(cover).deflate(2),
        'track title': t.getRect(title).deflate(1),
      };
      final miniPos = t.getRect(mini);
      await _checkPress(
        t,
        'mini',
        Offset(miniPos.left + 8, miniPos.center.dy),
        artAndTitle(),
        compareCover: true,
      );
      await t.tap(mini);
      await t.pumpAndSettle();
      final lyrics = find.byKey(PlayerMotionStage.lyricsKey);
      await _checkPress(
        t,
        'full player',
        t.getCenter(lyrics),
        artAndTitle(),
        compareCover: true,
      );
      await t.tap(lyrics);
      await t.pumpAndSettle();
      final line = find.text('潮声沿着堤岸走');
      final row = _id('engine_motion.player.lyric.0');
      final rr = t.getRect(row);
      await _checkPress(
        t,
        'lyrics',
        Offset(rr.right - 16, rr.center.dy),
        {
          ...artAndTitle(),
          'neighboring lyric': t.getRect(find.text('把暮色留在身后')).deflate(1),
        },
        compareCover: true,
        linkedInk: line,
      );
      await t.tap(find.byKey(PlayerMotionStage.backKey));
      await t.pumpAndSettle();
      await t.tap(find.byKey(PlayerMotionStage.backKey));
      await t.pumpAndSettle();
      await t.tapAt(t.getCenter(photo));
      await t.pumpAndSettle();
      final pr = t.getRect(photo);
      await _checkPress(t, 'full photo', t.getCenter(_id('photo-close')), {
        'photograph': Rect.fromLTRB(
          pr.left + 35,
          pr.height * .25,
          pr.right - 35,
          pr.height * .80,
        ),
        'photo title': t.getRect(_id('photo-title')).deflate(1),
      });
      await t.pumpWidget(const SizedBox.shrink());
      await t.pumpAndSettle();
      expect(t.takeException(), isNull);
    },
  );
}
