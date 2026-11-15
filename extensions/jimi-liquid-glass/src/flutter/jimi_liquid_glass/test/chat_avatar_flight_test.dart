// 测试阅读说明：本文件覆盖“头像共享过渡”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/chat_avatar_flight.dart';
import 'package:jimi_liquid_glass/src/liquid_page_frame.dart';
import 'package:jimi_liquid_glass/src/scene_stack.dart';

import 'chat_wallpaper_snapshot_test.dart' show DelayedWallpaper;
import 'performance_test.dart' show pixels, sample;

const viewport = Size(216, 400);
const row = Rect.fromLTWH(20, 285, 50, 50);
const header = Rect.fromLTWH(102, 26, 40, 40);
const marker = DecoratedBox(
  decoration: BoxDecoration(color: Color(0xffed003a), shape: BoxShape.circle),
);

Widget anchor(Rect rect, String id, {bool destination = false}) =>
    Positioned.fromRect(
      rect: rect,
      child: ChatAvatarAnchor(
        flightId: id,
        destination: destination,
        child: marker,
      ),
    );

class ChatScene {
  final capture = GlobalKey();
  final page = GlobalKey<NativeLiquidPageFrameState>();
  final events = <bool>[];

  Widget build({
    bool chat = true,
    bool opened = true,
    bool advanced = false,
    String owner = 'dm:15',
    String rowId = 'dm:15',
    Rect rowRect = row,
    bool hideRow = false,
    ImageProvider? wallpaper,
  }) => MaterialApp(
    home: RepaintBoundary(
      key: capture,
      child: NativeSceneStack(
        ids: [1, if (chat) 2],
        advancedMaterial: advanced,
        children: [
          ColoredBox(
            color: const Color(0xff204051),
            child: Offstage(
              offstage: hideRow,
              child: Stack(children: [anchor(rowRect, rowId)]),
            ),
          ),
          if (chat)
            NativeLiquidPageFrame(
              key: page,
              opened: opened,
              advancedMaterial: advanced,
              flightId: owner,
              color: const Color(0xff475566),
              source: const EdgeInsets.fromLTRB(.02, .68, .02, .13),
              onSettled: events.add,
              backgroundImage: wallpaper,
              background: wallpaper == null ? null : Image(image: wallpaper),
              child: Stack(
                children: [anchor(header, owner, destination: true)],
              ),
            ),
        ],
      ),
    ),
  );
}

void setViewport(WidgetTester tester) {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = viewport;
  addTearDown(tester.view.reset);
}

// Read the composited pixels, including both route snapshots. Looking at widget
// visibility alone would not detect an avatar baked into a previous capture.
Future<Rect> avatarPixels(WidgetTester tester, ChatScene scene) async {
  final data = await pixels(tester, scene.capture);
  final width = viewport.width.toInt();
  var left = width, top = viewport.height.toInt(), right = -1, bottom = -1;
  var count = 0;
  for (var offset = 0; offset < data.length; offset += 4) {
    if (data[offset] < 130 ||
        data[offset] - data[offset + 1] < 90 ||
        data[offset] - data[offset + 2] < 70) {
      continue;
    }
    final x = (offset ~/ 4) % width;
    final y = (offset ~/ 4) ~/ width;
    left = math.min(left, x);
    right = math.max(right, x);
    top = math.min(top, y);
    bottom = math.max(bottom, y);
    ++count;
  }
  expect(count, greaterThan(1130), reason: 'a complete avatar stays visible');
  final bounds = Rect.fromLTRB(
    left.toDouble(),
    top.toDouble(),
    (right + 1).toDouble(),
    (bottom + 1).toDouble(),
  );
  expect(bounds.width, lessThanOrEqualTo(52), reason: 'no second avatar');
  expect(bounds.height, lessThanOrEqualTo(52), reason: 'no snapshot ghost');
  return bounds;
}

void main() {
  testWidgets('a retained avatar in an inactive tab cannot start a flight', (
    tester,
  ) async {
    setViewport(tester);
    final scene = ChatScene();
    await tester.pumpWidget(scene.build(chat: false));
    await tester.pumpWidget(scene.build(chat: false, hideRow: true));
    await tester.pumpWidget(scene.build(hideRow: true));
    await tester.pump(const Duration(milliseconds: 90));
    expect(
      find.byWidgetPredicate(
        (widget) =>
            widget is CustomPaint && widget.painter is ChatAvatarPainter,
      ),
      findsNothing,
    );
    await tester.pumpAndSettle();
    expect(await avatarPixels(tester, scene), header);
  });

  testWidgets(
    'a group cannot borrow a private avatar with the same numeric ID',
    (tester) async {
      setViewport(tester);
      final scene = ChatScene();
      const unrelated = Rect.fromLTWH(2, 3, 50, 50);
      await tester.pumpWidget(scene.build(chat: false, rowRect: unrelated));
      await tester.pumpWidget(
        scene.build(owner: 'group:15', rowId: 'dm:15', rowRect: unrelated),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 45));
      final rgba = await sample(tester, scene.capture, 27, 28);
      expect(
        rgba.first - rgba[1],
        greaterThan(180),
        reason: 'the unmatched list avatar remains painted at its own location',
      );
      await tester.pumpAndSettle();
      expect(await avatarPixels(tester, scene), header);
    },
  );

  for (final advanced in [false, true]) {
    testWidgets(
      'avatar is single throughout native flight (advanced=$advanced)',
      (tester) async {
        setViewport(tester);
        final scene = ChatScene();
        await tester.pumpWidget(scene.build(chat: false, advanced: advanced));
        expect(await avatarPixels(tester, scene), row);
        await tester.pumpWidget(scene.build(advanced: advanced));
        expect(await avatarPixels(tester, scene), row);
        await tester.pump();
        var observedArc = false;
        var last = row;
        for (var i = 0; i < 40; ++i) {
          await tester.pump(const Duration(microseconds: 8333));
          final current = await avatarPixels(tester, scene);
          final x =
              (current.center.dx - row.center.dx) /
              (header.center.dx - row.center.dx);
          final y =
              (current.center.dy - row.center.dy) /
              (header.center.dy - row.center.dy);
          if (y > .22 && y < .78 && x - y > .12) observedArc = true;
          expect(current.center.dy, lessThanOrEqualTo(last.center.dy + 1));
          last = current;
        }
        expect(
          observedArc,
          true,
          reason: 'horizontal alignment leads the vertical settle',
        );
        await tester.pumpAndSettle();
        expect(await avatarPixels(tester, scene), header);
        await tester.pumpWidget(scene.build(opened: false, advanced: advanced));
        expect(await avatarPixels(tester, scene), header);
        for (var i = 0; i < 30; ++i) {
          await tester.pump(const Duration(milliseconds: 16));
          await avatarPixels(tester, scene);
        }
        await tester.pumpAndSettle();
        expect(await avatarPixels(tester, scene), row);
        expect(scene.events, [true, false]);
      },
    );
  }

  testWidgets('return during entry starts at the last composited location', (
    tester,
  ) async {
    setViewport(tester);
    final scene = ChatScene();
    await tester.pumpWidget(scene.build(chat: false));
    await tester.pumpWidget(scene.build());
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 75));
    final before = await avatarPixels(tester, scene);
    expect(
      before.center.dy,
      inExclusiveRange(header.center.dy + 15, row.center.dy - 15),
    );
    await tester.pumpWidget(scene.build(opened: false));
    final turnaround = await avatarPixels(tester, scene);
    expect((turnaround.center - before.center).distance, lessThan(2));
    await tester.pump(const Duration(microseconds: 8333));
    final coasting = await avatarPixels(tester, scene);
    expect(
      coasting.center.dy,
      lessThan(turnaround.center.dy),
      reason: 'the moving avatar keeps its incoming velocity while turning',
    );
    await tester.pump(const Duration(milliseconds: 170));
    final returning = await avatarPixels(tester, scene);
    expect(returning.center.dy, greaterThan(before.center.dy));
    await tester.pumpAndSettle();
    expect(await avatarPixels(tester, scene), row);
    expect(scene.events, [false]);
  });

  testWidgets('return measures the row again after a list reorder', (
    tester,
  ) async {
    setViewport(tester);
    final scene = ChatScene();
    await tester.pumpWidget(scene.build(chat: false));
    await tester.pumpWidget(scene.build());
    await tester.pumpAndSettle();
    const newRow = Rect.fromLTWH(20, 135, 50, 50);
    await tester.pumpWidget(scene.build(rowRect: newRow));
    await tester.pumpWidget(scene.build(opened: false, rowRect: newRow));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 330));
    final landing = await avatarPixels(tester, scene);
    expect((landing.center - newRow.center).distance, lessThan(15));
    await tester.pumpAndSettle();
    expect(await avatarPixels(tester, scene), newRow);
  });

  testWidgets(
    'removing the chat midflight restores the row for the next opening',
    (tester) async {
      setViewport(tester);
      final scene = ChatScene();
      await tester.pumpWidget(scene.build(chat: false));
      await tester.pumpWidget(scene.build());
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      final moving = await avatarPixels(tester, scene);
      expect(
        moving.center.dy,
        inExclusiveRange(header.center.dy, row.center.dy),
      );
      await tester.pumpWidget(scene.build(chat: false));
      await tester.pump();
      expect(await avatarPixels(tester, scene), row);
      await tester.pumpWidget(scene.build());
      await tester.pumpAndSettle();
      expect(await avatarPixels(tester, scene), header);
    },
  );

  testWidgets('cold wallpaper keeps the list avatar until chat can paint', (
    tester,
  ) async {
    setViewport(tester);
    final scene = ChatScene();
    final wallpaper = DelayedWallpaper();
    await tester.pumpWidget(scene.build(chat: false));
    await tester.pumpWidget(scene.build(wallpaper: wallpaper));
    await tester.pump(const Duration(milliseconds: 125));
    expect(await avatarPixels(tester, scene), row);
    expect(scene.page.currentState!.debugProgress, 0);
    wallpaper.complete();
    await tester.pump();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    final moving = await avatarPixels(tester, scene);
    expect(moving.center.dy, inExclusiveRange(header.center.dy, row.center.dy));
    await tester.pumpAndSettle();
    expect(await avatarPixels(tester, scene), header);
  });
}
