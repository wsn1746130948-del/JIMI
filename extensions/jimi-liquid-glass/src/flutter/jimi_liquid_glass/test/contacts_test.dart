// 测试阅读说明：本文件覆盖“contacts_test”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:io';
import 'dart:ui' as ui;
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart'
    show RenderLiquidSurface;

Future<void> mount(
  WidgetTester tester,
  List<int> changes, {
  double width = 390,
  bool rtl = false,
  bool enabled = true,
  bool advanced = false,
  bool copy = false,
  int selected = 0,
  ScrollController? friends,
  ScrollController? groups,
}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = Size(width, 600);
  await tester.runAsync(() => LiquidProgram.capabilities());
  await tester.pumpWidget(
    MaterialApp(
      home: Directionality(
        textDirection: rtl ? TextDirection.rtl : TextDirection.ltr,
        child: Stack(
          children: [
            const Positioned.fill(child: ColoredBox(color: Color(0xff60bbd3))),
            Positioned.fill(
              child: NativeLiquidContacts(
                key: const ValueKey('pager'),
                enabled: enabled,
                advancedMaterial: advanced,
                selectedIndex: selected,
                transitionCopy: copy,
                onChange: changes.add,
                friend: ListView.builder(
                  key: const PageStorageKey('friends'),
                  controller: friends,
                  itemExtent: 64,
                  itemCount: 50,
                  itemBuilder: (_, i) => Text('friend-$i'),
                ),
                group: ListView.builder(
                  key: const PageStorageKey('groups'),
                  controller: groups,
                  itemExtent: 64,
                  itemCount: 50,
                  itemBuilder: (_, i) => Text('group-$i'),
                ),
              ),
            ),
          ],
        ),
      ),
    ),
  );
  await tester.pump();
}

PageController pages(WidgetTester tester) =>
    tester.widget<PageView>(find.byType(PageView)).controller!;
Rect bar(WidgetTester tester) =>
    tester.getRect(find.byType(NativeLiquidContactSegment));
List<Text> glyphs(WidgetTester tester) => tester
    .widgetList<Text>(
      find.descendant(
        of: find.byType(NativeLiquidContactSegment),
        matching: find.byType(Text),
      ),
    )
    .toList();

LiquidSettings optics(WidgetTester tester, Finder finder) {
  final surface = tester.widget<LiquidSurface>(finder);
  return surface.paintSettings?.call() ?? surface.settings;
}

Future<void> clean(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox.shrink());
  await tester.pump();
  expect(tester.takeException(), isNull);
  expect(tester.binding.transientCallbackCount, 0);
  expect(SchedulerBinding.instance.debugGetRequestedPerformanceMode(), isNull);
}

void main() {
  testWidgets(
    'frosted base stays intact; holding restores the deeper contact lens',
    (tester) async {
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      await mount(tester, []);
      final base = tester.widget<LiquidSurface>(
        find.byKey(const ValueKey('contacts-frosted-base')),
      );
      final shell = find.byKey(const ValueKey('contacts-liquid-selector'));
      var lens = optics(tester, shell);
      expect(base.settings.blurRadius, inInclusiveRange(8, 12));
      expect(base.settings.lensHeight, 0);
      expect(base.settings.lensAmount, 0);
      expect(lens.blurRadius, base.settings.blurRadius);
      expect(lens.lensAmount, 0);
      expect(lens.dispersion, isTrue);
      final gesture = await tester.startGesture(tester.getCenter(shell));
      await tester.pump(const Duration(milliseconds: 600));
      await tester.pump(const Duration(milliseconds: 300));
      lens = optics(tester, shell);
      expect(lens.lensHeight, closeTo(12, .05));
      expect(lens.lensAmount, closeTo(16, .05));
      expect(lens.blurRadius, base.settings.blurRadius);
      await gesture.up();
      await tester.pumpAndSettle();
      await clean(tester);
    },
  );

  testWidgets('tap animates pager and emits one final integer only', (
    tester,
  ) async {
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    final changes = <int>[];
    await mount(tester, changes);
    final rect = bar(tester);
    await tester.tapAt(Offset(rect.left + rect.width * .75, rect.center.dy));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(pages(tester).page, inExclusiveRange(0, 1));
    expect(changes, isEmpty);
    await tester.pumpAndSettle();
    expect(pages(tester).page, closeTo(1, .001));
    expect(changes, [1]);
    await clean(tester);
  });

  for (final advanced in [false, true]) {
    testWidgets(
      'hold grows only shell width; height, corners and glyphs stay fixed advanced=$advanced',
      (tester) async {
        addTearDown(tester.view.resetDevicePixelRatio);
        addTearDown(tester.view.resetPhysicalSize);
        final changes = <int>[];
        await mount(tester, changes, advanced: advanced);
        final shell = find.byKey(const ValueKey('contacts-liquid-selector'));
        final baseline = tester.getRect(shell);
        final foreground = find.descendant(
          of: find.byType(NativeLiquidContactSegment),
          matching: find.byWidgetPredicate(
            (widget) => widget is Text || widget is Icon,
          ),
        );
        final bounds = foreground.evaluate().map((element) {
          final box = element.renderObject! as RenderBox;
          return box.localToGlobal(Offset.zero) & box.size;
        }).toList();
        final gesture = await tester.startGesture(baseline.center);
        await tester.pump(const Duration(milliseconds: 600));
        for (var frame = 0; frame < 20; frame++) {
          await tester.pump(const Duration(microseconds: 8333));
          expect(tester.getRect(shell).height, closeTo(baseline.height, .01));
          expect(
            tester.getRect(shell).center.dy,
            closeTo(baseline.center.dy, .01),
          );
        }
        final held = tester.getRect(shell);
        expect(held.width, greaterThan(baseline.width * 1.03));
        expect(held.height, closeTo(baseline.height, .01));
        expect(
          tester.widget<LiquidSurface>(shell).borderRadius,
          BorderRadius.circular(13),
        );
        final now = foreground.evaluate().map((element) {
          final box = element.renderObject! as RenderBox;
          return box.localToGlobal(Offset.zero) & box.size;
        }).toList();
        expect(
          now,
          bounds,
          reason: 'Glass growth must not move or resize icons or labels',
        );
        expect(changes, isEmpty);
        await gesture.up();
        await tester.pumpAndSettle();
        final released = tester.getRect(shell);
        expect(released.width, closeTo(baseline.width, .25));
        expect(released.height, closeTo(baseline.height, .05));
        expect(released.center.dy, closeTo(baseline.center.dy, .01));
        expect(changes, isEmpty);
        await clean(tester);
      },
    );
  }

  testWidgets(
    'long press drag directly controls list, holds still and retains glyphs',
    (tester) async {
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      final changes = <int>[];
      await mount(tester, changes);
      final rect = bar(tester);
      final slot = (rect.width - 6) / 2;
      final start = Offset(rect.left + 3 + slot / 2, rect.center.dy);
      final saved = glyphs(tester);
      final gesture = await tester.startGesture(start);
      await tester.pump(const Duration(milliseconds: 600));
      for (var frame = 1; frame <= 10; frame++) {
        await gesture.moveTo(start + Offset(slot * .72 * frame / 10, 0));
        await tester.pump(const Duration(microseconds: 8333));
        expect(pages(tester).page, closeTo(.72 * frame / 10, .002));
        final now = glyphs(tester);
        expect(now.length, saved.length);
        for (var i = 0; i < now.length; i++) {
          expect(identical(now[i], saved[i]), isTrue);
        }
        expect(changes, isEmpty);
      }
      await tester.pump(const Duration(milliseconds: 180));
      expect(
        pages(tester).page,
        closeTo(.72, .002),
        reason:
            'PageScrollPhysics must not snap while the finger is held still',
      );
      await gesture.up();
      await tester.pumpAndSettle();
      expect(pages(tester).page, closeTo(1, .001));
      expect(changes, [1]);
      await clean(tester);
    },
  );

  testWidgets('short horizontal drag and cancellation return to nearest page', (
    tester,
  ) async {
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    final changes = <int>[];
    await mount(tester, changes);
    final rect = bar(tester);
    final gesture = await tester.startGesture(
      Offset(rect.left + rect.width / 4, rect.center.dy),
    );
    await gesture.moveBy(const Offset(25, 0));
    await tester.pump();
    await gesture.moveBy(const Offset(50, 0));
    await tester.pump();
    expect(pages(tester).page, inExclusiveRange(0, .5));
    await gesture.cancel();
    await tester.pumpAndSettle();
    expect(pages(tester).page, closeTo(0, .001));
    expect(changes, isEmpty);
    await clean(tester);
  });

  testWidgets(
    'body swipes drive selector and retain independent vertical offsets',
    (tester) async {
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      final changes = <int>[];
      final friends = ScrollController(), groups = ScrollController();
      await mount(tester, changes, friends: friends, groups: groups);
      await tester.drag(find.byType(PageView), const Offset(0, -250));
      await tester.pumpAndSettle();
      expect(friends.offset, greaterThan(150));
      final saved = friends.offset;
      expect(changes, isEmpty);
      final gesture = await tester.startGesture(const Offset(340, 240));
      await gesture.moveBy(const Offset(-25, 0));
      await tester.pump();
      await gesture.moveBy(const Offset(-210, 0));
      await tester.pump();
      final progress = pages(tester).page!;
      expect(progress, inExclusiveRange(.5, 1));
      final rect = bar(tester);
      final slot = (rect.width - 6) / 2;
      final selector = tester.getRect(
        find.byKey(const ValueKey('contacts-liquid-selector')),
      );
      final lens = optics(
        tester,
        find.byKey(const ValueKey('contacts-liquid-selector')),
      );
      expect(lens.lensAmount, greaterThan(5));
      expect(selector.height, closeTo(40, .01));
      expect(
        selector.center.dx,
        closeTo(rect.left + 3 + slot / 2 + progress * slot, .01),
      );
      expect(changes, isEmpty);
      await gesture.up();
      await tester.pumpAndSettle();
      expect(changes, [1]);
      expect(
        optics(
          tester,
          find.byKey(const ValueKey('contacts-liquid-selector')),
        ).lensAmount,
        0,
      );
      await tester.drag(find.byType(PageView), const Offset(300, 0));
      await tester.pumpAndSettle();
      expect(changes, [1, 0]);
      expect(friends.offset, closeTo(saved, .01));
      await clean(tester);
      friends.dispose();
      groups.dispose();
    },
  );

  testWidgets(
    'disabled and transition copies are inert and clean up mid-motion',
    (tester) async {
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      final changes = <int>[];
      await mount(tester, changes);
      final rect = bar(tester);
      await tester.tapAt(Offset(rect.left + rect.width * .75, rect.center.dy));
      await tester.pump(const Duration(milliseconds: 70));
      await mount(tester, changes, enabled: false);
      await tester.pumpAndSettle();
      expect(changes, isEmpty);
      await mount(tester, changes, enabled: false, selected: 1);
      expect(pages(tester).page, closeTo(1, .001));
      await mount(tester, changes, selected: 1);
      expect(pages(tester).page, closeTo(1, .001));
      final lens = optics(
        tester,
        find.byKey(const ValueKey('contacts-liquid-selector')),
      );
      expect(lens.press, 0);
      await mount(tester, changes, copy: true);
      await tester.tapAt(rect.center);
      await tester.drag(find.byType(PageView), const Offset(-300, 0));
      await tester.pumpAndSettle();
      expect(changes, isEmpty);
      await clean(tester);
    },
  );

  testWidgets(
    'a body drag interrupts a tap without committing an intermediate page',
    (tester) async {
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      final changes = <int>[];
      await mount(tester, changes);
      final rect = bar(tester);
      await tester.tapAt(Offset(rect.left + rect.width * .75, rect.center.dy));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 110));
      expect(pages(tester).page, greaterThan(.5));
      final gesture = await tester.startGesture(const Offset(180, 240));
      await tester.pump(const Duration(milliseconds: 100));
      expect(changes, isEmpty);
      await gesture.moveBy(const Offset(25, 0));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 70));
      expect(changes, isEmpty);
      await gesture.moveBy(const Offset(200, 0));
      await tester.pump();
      expect(changes, isEmpty);
      await gesture.up();
      await tester.pumpAndSettle();
      expect(pages(tester).page, closeTo(0, .001));
      expect(changes, isEmpty);
      await clean(tester);
    },
  );

  testWidgets(
    'RTL drag follows logical page and lens stays within narrow or wide base',
    (tester) async {
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      for (final width in [320.0, 430.0]) {
        final changes = <int>[];
        await mount(tester, changes, width: width, rtl: true);
        final rect = bar(tester);
        final slot = (rect.width - 6) / 2;
        final start = Offset(rect.right - 3 - slot / 2, rect.center.dy);
        final gesture = await tester.startGesture(start);
        await tester.pump(const Duration(milliseconds: 600));
        await gesture.moveTo(start - Offset(slot * .9, 0));
        await tester.pump(const Duration(milliseconds: 100));
        expect(pages(tester).page, closeTo(.9, .002));
        final selector = tester.getRect(
          find.byKey(const ValueKey('contacts-liquid-selector')),
        );
        expect(selector.left, greaterThanOrEqualTo(rect.left + 2.9));
        expect(selector.right, lessThanOrEqualTo(rect.right - 2.9));
        await gesture.up();
        await tester.pumpAndSettle();
        expect(changes, [1]);
        await clean(tester);
      }
    },
  );

  testWidgets(
    'page motion repaints retained glass cards against live backdrop coordinates',
    (tester) async {
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(390, 600);
      await tester.runAsync(() => LiquidProgram.capabilities());
      final capture = GlobalKey(), card = GlobalKey();
      await tester.pumpWidget(
        MaterialApp(
          home: RepaintBoundary(
            key: capture,
            child: Stack(
              children: [
                const Positioned.fill(
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Expanded(child: ColoredBox(color: Color(0xffed374b))),
                      Expanded(child: ColoredBox(color: Color(0xff35becf))),
                    ],
                  ),
                ),
                Positioned.fill(
                  child: NativeLiquidContacts(
                    onChange: (_) {},
                    friend: ListView(
                      children: [
                        Padding(
                          padding: const EdgeInsets.fromLTRB(215, 60, 25, 0),
                          child: LiquidSurface(
                            key: card,
                            settings: const LiquidSettings(
                              blurRadius: 0,
                              saturation: 1,
                              lensHeight: 8,
                              lensAmount: 8,
                              highlight: 0,
                            ),
                            child: const SizedBox(height: 80),
                          ),
                        ),
                      ],
                    ),
                    group: const SizedBox.expand(),
                  ),
                ),
              ],
            ),
          ),
        ),
      );
      await tester.pump();
      final render =
          card.currentContext!.findRenderObject()! as RenderLiquidSurface;
      final originalFilter = render.debugLensFilter;
      Future<List<int>> sample(Offset point, {bool save = false}) async =>
          (await tester.runAsync(() async {
            final boundary =
                capture.currentContext!.findRenderObject()!
                    as RenderRepaintBoundary;
            final image = await boundary.toImage(pixelRatio: 1);
            final raw = (await image.toByteData(
              format: ui.ImageByteFormat.rawRgba,
            ))!;
            final offset =
                (point.dy.round() * image.width + point.dx.round()) * 4;
            final pixel = List.generate(4, (i) => raw.getUint8(offset + i));
            if (save) {
              final output = Platform.environment['JIMI_CONTACTS_CAPTURE'];
              if (output != null) {
                final png = (await image.toByteData(
                  format: ui.ImageByteFormat.png,
                ))!;
                await File(output).writeAsBytes(png.buffer.asUint8List());
              }
            }
            image.dispose();
            return pixel;
          }))!;
      final before = await sample(
        tester.getCenter(find.byKey(card)),
        save: true,
      );
      final rect = bar(tester), slot = (bar(tester).width - 6) / 2;
      final start = Offset(rect.left + 3 + slot / 2, rect.center.dy);
      final gesture = await tester.startGesture(start);
      await tester.pump(const Duration(milliseconds: 600));
      await gesture.moveTo(start + Offset(slot * .5, 0));
      await tester.pump();
      expect(
        identical(render.debugLensFilter, originalFilter),
        isFalse,
        reason:
            'Ancestor PageView movement must update lens uniforms even with a retained vertical ListView',
      );
      final after = await sample(tester.getCenter(find.byKey(card)));
      expect(before[1], greaterThan(before[0]));
      expect(after[0], greaterThan(after[1]));
      await gesture.cancel();
      await tester.pumpAndSettle();
      await clean(tester);
    },
  );
}
