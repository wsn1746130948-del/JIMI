// 测试阅读说明：本文件覆盖“壁纸快照交接”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:async';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/liquid_page_frame.dart';
import 'package:jimi_liquid_glass/src/scene_snapshot.dart';
import 'package:jimi_liquid_glass/src/scene_stack.dart';

import 'performance_test.dart' show sample;

class DelayedWallpaper extends ImageProvider<DelayedWallpaper> {
  final frame = Completer<ImageInfo>();

  @override
  Future<DelayedWallpaper> obtainKey(ImageConfiguration configuration) =>
      SynchronousFuture(this);

  @override
  ImageStreamCompleter loadImage(
    DelayedWallpaper key,
    ImageDecoderCallback decode,
  ) => OneFrameImageStreamCompleter(frame.future);

  void complete() {
    final recorder = ui.PictureRecorder();
    Canvas(recorder).drawColor(Colors.blue, BlendMode.src);
    final picture = recorder.endRecording();
    final image = picture.toImageSync(8, 8);
    picture.dispose();
    frame.complete(ImageInfo(image: image));
  }
}

Widget photoScene(
  GlobalKey<NativeLiquidPageFrameState> page,
  ImageProvider wallpaper, {
  GlobalKey? capture,
  bool opened = true,
  ValueChanged<bool>? onSettled,
}) => MaterialApp(
  home: RepaintBoundary(
    key: capture,
    child: NativeSceneStack(
      ids: const [1, 2],
      children: [
        const ColoredBox(color: Colors.amber),
        NativeLiquidPageFrame(
          key: page,
          opened: opened,
          color: Colors.white,
          source: const EdgeInsets.fromLTRB(.1, .3, .1, .6),
          backgroundImage: wallpaper,
          background: Image(
            image: wallpaper,
            fit: BoxFit.cover,
            errorBuilder: (_, error, stack) =>
                const ColoredBox(color: Colors.white),
          ),
          onSettled: onSettled ?? (_) {},
          child: const SizedBox.expand(),
        ),
      ],
    ),
  ),
);

void main() {
  testWidgets('cold chat wallpaper is ready before the first route capture', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(390, 844);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    final wallpaper = DelayedWallpaper();
    final capture = GlobalKey();
    final page = GlobalKey<NativeLiquidPageFrameState>();
    await tester.pumpWidget(photoScene(page, wallpaper, capture: capture));
    await tester.pump(const Duration(milliseconds: 160));
    expect(page.currentState!.debugProgress, 0);
    expect(page.currentState!.debugSnapshotting, false);
    expect(await sample(tester, capture, 190, 290), [255, 193, 7, 255]);
    wallpaper.complete();
    await tester.pump();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 96));
    expect(page.currentState!.debugProgress, greaterThan(0));
    expect(page.currentState!.debugSnapshotting, true);
    expect(await sample(tester, capture, 190, 290), [33, 150, 243, 255]);
    final snapshots = tester
        .stateList<SceneSnapshotState>(find.byType(SceneSnapshot))
        .where((state) => state.debugFrozen)
        .toList();
    final captures = snapshots.map((state) => state.debugCaptures).toList();
    await tester.pump(const Duration(milliseconds: 64));
    expect(snapshots.map((state) => state.debugCaptures).toList(), captures);
    await tester.pumpAndSettle();
    expect(page.currentState!.debugSnapshotting, false);
    expect(await sample(tester, capture, 190, 290), [33, 150, 243, 255]);
    await tester.pumpWidget(const SizedBox());
    expect(tester.takeException(), isNull);
  });

  testWidgets('warm wallpaper starts without a fixed loading delay', (
    tester,
  ) async {
    final wallpaper = DelayedWallpaper();
    await tester.pumpWidget(MaterialApp(home: Image(image: wallpaper)));
    wallpaper.complete();
    await tester.pumpAndSettle();
    final page = GlobalKey<NativeLiquidPageFrameState>();
    await tester.pumpWidget(photoScene(page, wallpaper));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 16));
    expect(page.currentState!.debugSnapshotting, true);
    expect(page.currentState!.debugProgress, greaterThan(0));
    await tester.pumpAndSettle();
    expect(page.currentState!.debugProgress, 1);
    await tester.pumpWidget(const SizedBox());
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'back or disposal cancels a pending photo without reopening later',
    (tester) async {
      for (final dispose in [false, true]) {
        final wallpaper = DelayedWallpaper();
        final page = GlobalKey<NativeLiquidPageFrameState>();
        final events = <bool>[];
        await tester.pumpWidget(
          photoScene(page, wallpaper, onSettled: events.add),
        );
        await tester.pump(const Duration(milliseconds: 16));
        expect(page.currentState!.debugSnapshotting, false);
        await tester.pumpWidget(
          dispose
              ? const SizedBox()
              : photoScene(
                  page,
                  wallpaper,
                  opened: false,
                  onSettled: events.add,
                ),
        );
        await tester.pumpAndSettle();
        expect(events, dispose ? isEmpty : [false]);
        wallpaper.complete();
        await tester.pumpAndSettle();
        expect(events, dispose ? isEmpty : [false]);
        if (!dispose) {
          expect(page.currentState!.debugProgress, 0);
          expect(page.currentState!.debugAnimating, false);
        }
        await tester.pumpWidget(const SizedBox());
        expect(tester.takeException(), isNull);
      }
    },
  );

  testWidgets('unreadable or stalled wallpaper cannot block the chat forever', (
    tester,
  ) async {
    for (final error in [false, true]) {
      final wallpaper = DelayedWallpaper();
      final page = GlobalKey<NativeLiquidPageFrameState>();
      final events = <bool>[];
      await tester.pumpWidget(
        photoScene(page, wallpaper, onSettled: events.add),
      );
      if (error)
        wallpaper.frame.completeError(StateError('fixture photo failure'));
      await tester.pump(const Duration(milliseconds: 1250));
      await tester.pump();
      await tester.pumpAndSettle();
      expect(page.currentState!.debugProgress, 1);
      expect(page.currentState!.debugSnapshotting, false);
      expect(events, [true]);
      await tester.pumpWidget(const SizedBox());
      expect(tester.takeException(), isNull);
    }
  });
}
