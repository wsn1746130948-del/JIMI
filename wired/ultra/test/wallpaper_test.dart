import 'dart:typed_data';
import 'package:flutter/foundation.dart' show listEquals;
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:wired_ultra/anime_companion.dart';

void main() {
  testWidgets('System renders use two distinct, bounded PNGs without a UI tree',
      (t) async {
    for (final illustrated in [true, false]) {
      final images = await t.runAsync(() => renderRigWallpapers(
          size: const Size(432, 864),
          pixelRatio: 2.5,
          anime: illustrated,
          figure: const Rect.fromLTWH(0, 203, 432, 552)));
      expect(images!.keys, unorderedEquals(['home', 'lock']));
      expect(listEquals(images['home'], images['lock']), isFalse);
      for (final png in images.values) {
        final header = ByteData.sublistView(png);
        expect(header.getUint32(0), 0x89504e47);
        expect(header.getUint32(16), 1080);
        expect(header.getUint32(20), 2160);
        expect(png.length, lessThanOrEqualTo(12 * 1024 * 1024));
      }
    }
  });

  testWidgets(
      'Excess pixels are capped and invalid sizes fail before rendering',
      (t) async {
    await expectLater(
        renderRigWallpapers(size: Size.zero, pixelRatio: 1, anime: false),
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
