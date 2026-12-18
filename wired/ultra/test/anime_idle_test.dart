import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart' show listEquals;
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:wired_ultra/anime_companion.dart';

void main() {
  testWidgets('A system handoff pauses idle ticks and restores a resting pose',
      (t) async {
    final active = ValueNotifier(true);
    final moving = ValueNotifier(false);
    addTearDown(active.dispose);
    addTearDown(moving.dispose);
    await t.pumpWidget(MediaQuery(
      data: const MediaQueryData(),
      child: AnimeCompanion(
          mode: 'idle',
          info: const {},
          fullBody: true,
          sceneActive: active,
          motion: moving),
    ));
    int frame() => t
        .widget<ValueListenableBuilder<int>>(
            find.byType(ValueListenableBuilder<int>))
        .valueListenable
        .value;
    await t.pump(const Duration(milliseconds: 2900));
    expect(moving.value, isTrue);
    final frozen = frame();
    active.value = false;
    await t.pump(const Duration(seconds: 2));
    expect(frame(), frozen);
    active.value = true;
    await t.pump();
    expect(frame(), 0);
    expect(moving.value, isFalse);
    await t.pump(const Duration(milliseconds: 2800));
    expect(moving.value, isTrue);
    await t.pumpWidget(const SizedBox.shrink());
    active.value = false;
    active.value = true;
    expect(t.takeException(), isNull);
  });

  testWidgets('Idle holds lengthen after one cycle until the next touch',
      (t) async {
    final moving = ValueNotifier(false);
    addTearDown(moving.dispose);
    await t.pumpWidget(MediaQuery(
      data: const MediaQueryData(),
      child: AnimeCompanion(
          mode: 'idle', info: const {}, fullBody: true, motion: moving),
    ));
    await t.pump(const Duration(milliseconds: 2800));
    expect(moving.value, isTrue);
    await t.pump(const Duration(milliseconds: 17200));
    expect(moving.value, isFalse);
    await t.pump(const Duration(seconds: 3));
    expect(moving.value, isFalse);
    await t.tap(find.byKey(const Key('rig-full-body')));
    await t.pump(const Duration(milliseconds: 2800));
    expect(moving.value, isTrue);
    await t.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('Body motion and independent hair beats return to the wallpaper',
      (t) async {
    await t.pumpWidget(const Directionality(
        textDirection: TextDirection.ltr, child: SizedBox()));
    await t.runAsync(() => precacheImage(
        const AssetImage('assets/frieren-full.png'),
        t.element(find.byType(SizedBox)),
        onError: (e, s) => fail('Cel could not decode $e')));

    final moving = ValueNotifier(false);
    addTearDown(moving.dispose);
    const key = Key('idle');
    await t.pumpWidget(Directionality(
        textDirection: TextDirection.ltr,
        child: MediaQuery(
          data: const MediaQueryData(),
          child: Center(
            child: RepaintBoundary(
              key: key,
              child: SizedBox(
                width: 432,
                height: 536,
                child: AnimeCompanion(
                    mode: 'idle',
                    info: const {},
                    fullBody: true,
                    motion: moving),
              ),
            ),
          ),
        )));
    await t.pump();

    Future<List<int>> read(String name) async {
      final layer = t.renderObject<RenderRepaintBoundary>(find.byKey(key));
      return (await t.runAsync(() async {
        final image = await layer.toImage();
        try {
          if (const bool.fromEnvironment('PORTRAIT_PREVIEW')) {
            final png = await image.toByteData(format: ui.ImageByteFormat.png);
            await File('build/idle-$name.png')
                .writeAsBytes(png!.buffer.asUint8List());
          }
          return (await image.toByteData())!.buffer.asUint8List();
        } finally {
          image.dispose();
        }
      }))!;
    }

    final still = await read('still');
    int changes(List<int> pixels, int x0, int x1, int y0, int y1) {
      var count = 0;
      for (int y = y0; y < y1; y++) {
        for (int x = x0; x < x1; x++) {
          final i = 4 * (y * 432 + x);
          if ((pixels[i] - still[i]).abs() > 3) count++;
        }
      }
      return count;
    }

    // Only the two outer contours should move during a breeze.
    await t.pump(const Duration(milliseconds: 3270));
    expect(moving.value, isTrue);
    expect(changes(await read('shift'), 158, 277, 55, 175), greaterThan(1000));
    await t.pump(const Duration(milliseconds: 840));
    expect(moving.value, isFalse);
    expect(listEquals(still, await read('rest')), isTrue);
    await t.pump(const Duration(milliseconds: 1400));
    final leading = await read('leading');
    expect(changes(leading, 45, 130, 160, 413), greaterThan(20));
    expect(changes(leading, 300, 392, 160, 413), 0);
    await t.pump(const Duration(milliseconds: 500));
    final breeze = await read('breeze');
    expect(changes(breeze, 45, 130, 160, 413), greaterThan(1500));
    expect(changes(breeze, 300, 392, 160, 413), greaterThan(1500));
    expect(changes(breeze, 158, 277, 55, 413), 0);
    await t.pump(const Duration(milliseconds: 1070));
    expect(moving.value, isFalse);
    expect(listEquals(still, await read('calm')), isTrue);

    await t.pump(const Duration(milliseconds: 5700));
    final breath = await read('breath');
    expect(changes(breath, 158, 277, 307, 396), greaterThan(400));
    await t.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('Power and visibility changes cancel an active standing beat',
      (t) async {
    final moving = ValueNotifier(false);
    addTearDown(moving.dispose);
    Future<void> mount(Map<String, dynamic> info, {bool visible = true}) =>
        t.pumpWidget(MediaQuery(
          data: const MediaQueryData(),
          child: TickerMode(
              enabled: visible,
              child: AnimeCompanion(
                  mode: 'idle', info: info, fullBody: true, motion: moving)),
        ));

    for (final state in [
      {'powerSave': true},
      {'thermal': 2},
      {'temp': 40},
      {'battery': 15},
      {'hidden': true}
    ]) {
      await mount({});
      await t.pump(const Duration(milliseconds: 2900));
      expect(moving.value, isTrue);
      await mount(state, visible: !state.containsKey('hidden'));
      expect(moving.value, isFalse);
      await t.pump(const Duration(seconds: 20));
      expect(moving.value, isFalse);
      expect(t.binding.transientCallbackCount, 0);
    }
    await t.pumpWidget(const SizedBox.shrink());
  });
}
