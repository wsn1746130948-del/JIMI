import 'dart:typed_data';
import 'dart:ui' as ui;
import 'package:flutter/foundation.dart' show listEquals;
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:wired_ultra/anime_companion.dart';

void main() {
  testWidgets(
      'Unzoomed surfaces reuse one bounded image with identical framing',
      (t) async {
    for (final illustrated in [true, false]) {
      final images = await t.runAsync(() => renderRigWallpapers(
          size: const Size(432, 864),
          pixelRatio: 2.5,
          anime: illustrated,
          figure: const Rect.fromLTWH(0, 203, 432, 552)));
      expect(images!.keys, unorderedEquals(['home', 'lock']));
      expect(images['home'], same(images['lock']));
      for (final png in images.values) {
        final header = ByteData.sublistView(png);
        expect(header.getUint32(0), 0x89504e47);
        expect(header.getUint32(16), 1080);
        expect(header.getUint32(20), 2160);
        expect(png.length, lessThanOrEqualTo(12 * 1024 * 1024));
      }
    }
  });

  testWidgets('MIX 2 system crop restores the unshifted portrait and scenery',
      (t) async {
    Future<ByteData> decode(Uint8List bytes) async {
      final codec = await ui.instantiateImageCodec(bytes);
      try {
        final image = (await codec.getNextFrame()).image;
        try {
          return (await image.toByteData())!;
        } finally {
          image.dispose();
        }
      } finally {
        codec.dispose();
      }
    }

    const viewport = Size(432, 864);
    const figure = Rect.fromLTWH(0, 203, 432, 552);
    final result = await t.runAsync(() async {
      final plain = await renderRigWallpapers(
          size: viewport, pixelRatio: 1, anime: true, figure: figure);
      final mix = await renderRigWallpapers(
          size: viewport,
          pixelRatio: 1,
          anime: true,
          figure: figure,
          homeScale: 1.1);
      return (
        listEquals(plain['home'], mix['lock']),
        await decode(mix['lock']!),
        await decode(mix['home']!)
      );
    });
    final (sameLock, lock, system) = result!;
    expect(sameLock, isTrue);
    // Match the picture after Android applies its centre zoom. Check
    // separate vertical bands so an aligned sky cannot mask a shifted face.
    for (var y0 = 0; y0 < 864; y0 += 144) {
      var error = 0, samples = 0;
      for (int y = y0; y < y0 + 144; y += 3) {
        for (int x = 0; x < 432; x += 3) {
          final sx = (216 + (x + .5 - 216) / 1.1).floor();
          final sy = (432 + (y + .5 - 432) / 1.1).floor();
          expect(system.getUint8((y * 432 + x) * 4 + 3), 255);
          for (int c = 0; c < 3; c++) {
            final a = lock.getUint8((y * 432 + x) * 4 + c);
            final b = system.getUint8((sy * 432 + sx) * 4 + c);
            error += (a - b).abs();
            samples++;
          }
        }
      }
      expect(error / samples, lessThan(6), reason: 'Band starting at $y0');
    }
  });

  testWidgets(
      'Excess pixels are capped and invalid sizes fail before rendering',
      (t) async {
    await expectLater(
        renderRigWallpapers(size: Size.zero, pixelRatio: 1, anime: false),
        throwsArgumentError);
    await expectLater(
        renderRigWallpapers(
            size: const Size(432, 864),
            pixelRatio: 1,
            anime: true,
            homeScale: double.nan),
        throwsArgumentError);
    final images = await t.runAsync(() => renderRigWallpapers(
        size: const Size(432, 864), pixelRatio: 8, anime: false));
    final header = ByteData.sublistView(images!['lock']!);
    final width = header.getUint32(16);
    final height = header.getUint32(20);
    expect(width * height, lessThanOrEqualTo(4194304));
    expect(height / width, closeTo(2, .002));
  });
}
