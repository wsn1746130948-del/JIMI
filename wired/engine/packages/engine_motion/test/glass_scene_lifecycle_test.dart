import 'dart:ui' as ui;

import 'package:engine_motion/src/glass_renderer.dart';
import 'package:engine_motion/src/glass_scene.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';

Widget _frame(Widget child) => MaterialApp(
      home: Center(child: SizedBox(width: 200, height: 100, child: child)),
    );

Future<void> _waitReady(WidgetTester tester, bool Function() ready) async {
  for (var i = 0; i < 20 && !ready(); i++) {
    await tester
        .runAsync(() => Future<void>.delayed(const Duration(milliseconds: 20)));
    await tester.pumpAndSettle();
  }
  expect(ready(), isTrue);
}

Future<List<int>> _pixel(
    WidgetTester tester, Finder finder, int x, int y) async {
  final boundary = tester.renderObject<RenderRepaintBoundary>(finder);
  return (await tester.runAsync(() async {
    final img = await boundary.toImage();
    try {
      final bytes = (await img.toByteData(format: ui.ImageByteFormat.rawRgba))!;
      return List.generate(
          3, (i) => bytes.getUint8((y * img.width + x) * 4 + i));
    } finally {
      img.dispose();
    }
  }))!;
}

void main() {
  test('copyWith retains global capture and color settings for local optics',
      () {
    const parent = GlassControlTheme(
        enableRefraction: false,
        tint: Colors.teal,
        foreground: Colors.black,
        sampleScale: .6,
        refraction: .8);
    final media = parent.copyWith(refraction: .18, specularStrength: .2);
    expect(media.enableRefraction, isFalse);
    expect(media.sampleScale, .6);
    expect(media.tint, Colors.teal);
    expect(media.foreground, Colors.black);
    expect(media.refraction, .18);
    expect(media.specularStrength, .2);
    expect(media.copyWith(), media);
    expect(media.copyWith().hashCode, media.hashCode);
    expect(parent.refraction, .8);
    expect(parent.specularStrength, 1);
  });

  testWidgets(
      'a nested media theme tempers only the rim while the control keeps sampling',
      (tester) async {
    var isSampled = false;
    final amount = ValueNotifier(1.0);
    addTearDown(amount.dispose);
    const captureKey = ValueKey('rim capture');
    final subject = Builder(builder: (context) {
      final inherited = GlassScene.themeOf(context);
      return ValueListenableBuilder<double>(
          valueListenable: amount,
          builder: (context, v, _) => GlassScene(
                theme: inherited.copyWith(specularStrength: v),
                backdrop: const ColoredBox(color: Color(0xff233b48)),
                child: Center(
                    child: GlassControlSurface(
                        radius: 12,
                        onRefractionChanged: (active) {
                          if (active) isSampled = true;
                        },
                        child: const SizedBox(width: 80, height: 40))),
              ));
    });
    await tester.pumpWidget(_frame(RepaintBoundary(
        key: captureKey,
        child: GlassScene(
            theme: const GlassControlTheme(sampleScale: .8, refraction: .25),
            backdrop: const ColoredBox(color: Colors.black),
            child: subject))));
    await _waitReady(tester, () => isSampled);
    final shot = find.byKey(captureKey);
    Future<List<int>> row() async {
      // The upper-left arc faces the key. A straight part of the upper
      // edge must not acquire a continuous bright stroke.
      final border = await _pixel(tester, shot, 66, 34);
      final flat = await _pixel(tester, shot, 100, 31);
      final core = await _pixel(tester, shot, 100, 50);
      final outside = await _pixel(tester, shot, 20, 20);
      return [border[1], core[1], outside[1], flat[1]];
    }

    final full = await row();
    amount.value = .2;
    await tester.pumpAndSettle();
    final quiet = await row();
    amount.value = 0;
    await tester.pumpAndSettle();
    final zero = await row();
    expect(full[0], greaterThan(quiet[0] + 12));
    expect(quiet[0], greaterThan(zero[0] + 2));
    expect(quiet.sublist(1, 3), full.sublist(1, 3));
    expect(zero.sublist(1, 3), full.sublist(1, 3));
    expect((full.last - zero.last).abs(), lessThan(6));
    await tester.pumpWidget(const SizedBox());
    await tester.pumpAndSettle();
  });

  testWidgets(
      'retained ancestor translation reprojects button into its new source region',
      (tester) async {
    final offset = ValueNotifier(0.0);
    addTearDown(offset.dispose);
    const key = ValueKey('stage');
    var sampled = false;
    final btn = RepaintBoundary(
        child: GlassControlSurface(
      tint: Colors.transparent,
      radius: 8,
      onRefractionChanged: (active) {
        if (active) sampled = true;
      },
      child: const SizedBox(width: 50, height: 36),
    ));
    final captures = <int>[];
    await tester.pumpWidget(_frame(RepaintBoundary(
        key: key,
        child: GlassScene(
          onCapture: captures.add,
          backdrop: const Row(children: [
            Expanded(child: ColoredBox(color: Color(0xffc02022))),
            Expanded(child: ColoredBox(color: Color(0xff259b72))),
          ], crossAxisAlignment: CrossAxisAlignment.stretch),
          child: Stack(children: [
            Positioned(
                left: 18,
                top: 25,
                child: ValueListenableBuilder<double>(
                  valueListenable: offset,
                  child: btn,
                  builder: (context, x, child) =>
                      Transform.translate(offset: Offset(x, 0), child: child),
                ))
          ]),
        ))));
    await _waitReady(tester, () => sampled);
    final red = await _pixel(tester, find.byKey(key), 43, 43);
    expect(red.first, greaterThan(red[1] + 80));
    final count = captures.length;
    offset.value = 100;
    await tester.pumpAndSettle();
    final green = await _pixel(tester, find.byKey(key), 143, 43);
    expect(green[1], greaterThan(green[0] + 60));
    expect(captures.length, count);
    await tester.pumpWidget(const SizedBox());
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'nested retained paints update both scenes then idle; own backdrop never samples itself',
      (tester) async {
    final flash = ValueNotifier(false);
    addTearDown(flash.dispose);
    var inner = 0, outer = 0;
    bool? backgroundSawOwnScene;
    late GlassSceneSource source;
    await tester.pumpWidget(_frame(GlassScene(
      onCapture: (n) => outer = n,
      backdrop: Builder(builder: (context) {
        backgroundSawOwnScene = GlassScene.sourceOf(context) != null;
        return GlassScene(
          onCapture: (n) => inner = n,
          backdrop: RepaintBoundary(
              child: ValueListenableBuilder<bool>(
                  valueListenable: flash,
                  builder: (context, value, _) =>
                      ColoredBox(color: value ? Colors.blue : Colors.green))),
          child: const Align(
              alignment: Alignment.centerLeft,
              child:
                  GlassControlSurface(child: SizedBox(width: 40, height: 30))),
        );
      }),
      child: Builder(builder: (context) {
        source = GlassScene.sourceOf(context)!;
        return const Align(
            alignment: Alignment.centerRight,
            child: GlassControlSurface(child: SizedBox(width: 40, height: 30)));
      }),
    )));
    await _waitReady(tester, () => inner > 0 && outer > 0);
    expect(backgroundSawOwnScene, isFalse);
    await tester.pumpAndSettle();
    final priorInner = inner, priorOuter = outer;
    flash.value = true;
    await tester.pumpAndSettle();
    expect(inner, greaterThan(priorInner));
    expect(outer, greaterThan(priorOuter));
    final settledInner = inner, settledOuter = outer;
    await tester.pump(const Duration(seconds: 2));
    expect(tester.binding.hasScheduledFrame, isFalse);
    expect(inner, settledInner);
    expect(outer, settledOuter);
    await tester.pumpWidget(const SizedBox());
    await tester.pumpAndSettle();
    expect(source.hasImage, isFalse);
    expect(tester.takeException(), isNull);
  });
}
