import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:wired_ultra/anime_companion.dart';

void main() {
  testWidgets('Illustrated companion renders all modes, including low motion',
      (t) async {
    await t.pumpWidget(const Directionality(
        textDirection: TextDirection.ltr, child: SizedBox()));
    await t.runAsync(() => precacheImage(
          const AssetImage('assets/frieren.png'),
          t.element(find.byType(SizedBox)),
          onError: (error, stack) =>
              fail('Portrait asset did not decode: $error'),
        ));
    for (final mode in [
      'idle',
      'listening',
      'thinking',
      'speaking',
      'offline',
      'error'
    ]) {
      await t.pumpWidget(MediaQuery(
        data: MediaQueryData(disableAnimations: mode == 'offline'),
        child: Directionality(
            textDirection: TextDirection.ltr,
            child: Center(
                child: RepaintBoundary(
              key: const Key('proof'),
              child: ColoredBox(
                color: const Color(0xff182345),
                child: SizedBox(
                    width: 230,
                    height: 260,
                    child: AnimeCompanion(
                      mode: mode,
                      info: {
                        'charging': mode == 'speaking',
                        'battery': mode == 'error' ? 8 : 90
                      },
                    )),
              ),
            ))),
      ));
      await t.pump();
      await t.pump(const Duration(milliseconds: 251));
      expect(t.widget<RawImage>(find.byType(RawImage)).image?.width, 1024);
      if (const bool.fromEnvironment('PORTRAIT_PREVIEW')) {
        final boundary = t.renderObject<RenderRepaintBoundary>(
            find.byKey(const Key('proof')));
        await t.runAsync(() async {
          final image = await boundary.toImage(pixelRatio: 2);
          final png = await image.toByteData(format: ui.ImageByteFormat.png);
          await File('build/portrait-$mode.png')
              .writeAsBytes(png!.buffer.asUint8List());
          image.dispose();
        });
      }
      expect(t.takeException(), isNull);
    }
    await t.pumpWidget(const SizedBox.shrink());
  });
}
