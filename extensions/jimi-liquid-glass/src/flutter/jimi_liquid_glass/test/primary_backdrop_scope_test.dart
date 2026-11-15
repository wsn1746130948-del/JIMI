// 测试阅读说明：本文件覆盖“玻璃背景采样作用域”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart'
    show RenderLiquidSurface, LiquidTransformClock;

Future<List<int>> _physicalPixels(WidgetTester tester, GlobalKey key) async =>
    (await tester.runAsync(() async {
      final boundary =
          key.currentContext!.findRenderObject() as RenderRepaintBoundary;
      // Match both the view's physical shader coordinates and capture scale;
      // capturing at ratio 1 would not exercise the phone's DPR-3 render path.
      final image = await boundary.toImage(
        pixelRatio: tester.view.devicePixelRatio,
      );
      try {
        expect(
          image.width,
          (boundary.size.width * tester.view.devicePixelRatio).round(),
        );
        expect(
          image.height,
          (boundary.size.height * tester.view.devicePixelRatio).round(),
        );
        final data = await image.toByteData(format: ui.ImageByteFormat.rawRgba);
        return data!.buffer.asUint8List();
      } finally {
        image.dispose();
      }
    }))!;

RenderLiquidSurface _surface(WidgetTester tester, String key) =>
    tester.renderObject<RenderLiquidSurface>(find.byKey(ValueKey(key)));

BackdropKey? _primaryKey(WidgetTester tester, String key) => tester
    .widget<BackdropGroup>(
      find
          .descendant(
            of: find.byKey(ValueKey(key)),
            matching: find.byType(BackdropGroup),
          )
          .first,
    )
    .backdropKey;

Widget _card(String key, {bool grouped = true, Widget? child}) => LiquidSurface(
  key: ValueKey(key),
  backdropGrouped: grouped,
  child: SizedBox(width: 150, height: 64, child: child),
);

class _Wallpaper extends CustomPainter {
  const _Wallpaper(this.dark, this.alternate);
  final bool dark, alternate;

  @override
  void paint(Canvas canvas, Size size) {
    canvas.drawRect(
      Offset.zero & size,
      Paint()..color = dark ? const Color(0xff18212d) : const Color(0xffdceeff),
    );
    for (var i = 0; i < 14; i++) {
      final color = alternate
          ? [
              const Color(0xffe75c76),
              const Color(0xffa87cdd),
              const Color(0xfff6c253),
            ][i % 3]
          : [
              const Color(0xff48c6a6),
              const Color(0xff4e8eda),
              const Color(0xfff59d47),
            ][i % 3];
      canvas.drawCircle(
        Offset((i * 83 % 320).toDouble(), (i * 61 % 430).toDouble()),
        35 + i * 2,
        Paint()..color = color.withValues(alpha: dark ? .6 : .85),
      );
    }
  }

  @override
  bool shouldRepaint(covariant _Wallpaper oldDelegate) =>
      dark != oldDelegate.dark || alternate != oldDelegate.alternate;
}

void main() {
  testWidgets(
    'primary panes own stable inputs and nested contacts override them',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(400, 600);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      await tester.runAsync(LiquidProgram.capabilities);
      final friend = Column(children: [_card('friend')]);
      final group = Column(children: [_card('group')]);
      Future<void> mount(bool moving) => tester.pumpWidget(
        MaterialApp(
          home: Row(
            children: [
              Expanded(
                child: NativePrimaryMotionScope(
                  key: const ValueKey('chat-pane'),
                  moving: moving,
                  child: Column(
                    children: [
                      _card('chat-leaf'),
                      Expanded(
                        child: NativeLiquidContacts(
                          friend: friend,
                          group: group,
                          onChange: (_) {},
                        ),
                      ),
                    ],
                  ),
                ),
              ),
              Expanded(
                child: NativePrimaryMotionScope(
                  key: const ValueKey('mine-pane'),
                  moving: moving,
                  child: Column(
                    children: [
                      _card('mine-a', child: _card('nested', grouped: false)),
                      _card('mine-b'),
                      _card('unmarked', grouped: false),
                    ],
                  ),
                ),
              ),
            ],
          ),
        ),
      );
      await mount(false);
      await tester.pumpAndSettle();
      final chat = _primaryKey(tester, 'chat-pane');
      final mine = _primaryKey(tester, 'mine-pane');
      expect(chat, isNotNull);
      expect(mine, isNotNull);
      expect(identical(chat, mine), isFalse);
      expect(
        identical(_surface(tester, 'chat-leaf').debugBackdropKey, chat),
        isTrue,
      );
      expect(
        identical(_surface(tester, 'mine-a').debugBackdropKey, mine),
        isTrue,
      );
      expect(
        identical(_surface(tester, 'mine-b').debugBackdropKey, mine),
        isTrue,
      );
      expect(_surface(tester, 'nested').debugBackdropKey, isNull);
      expect(_surface(tester, 'unmarked').debugBackdropKey, isNull);
      final friendKey = _surface(tester, 'friend').debugBackdropKey;
      expect(friendKey, isNotNull);
      expect(identical(friendKey, chat), isFalse);
      final page = tester.widget<PageView>(find.byType(PageView)).controller!;
      page.jumpToPage(1);
      await tester.pumpAndSettle();
      final groupKey = _surface(tester, 'group').debugBackdropKey;
      expect(groupKey, isNotNull);
      expect(identical(groupKey, chat), isFalse);
      expect(identical(groupKey, friendKey), isFalse);
      await mount(true);
      await tester.pump(const Duration(microseconds: 8333));
      expect(identical(_primaryKey(tester, 'chat-pane'), chat), isTrue);
      expect(identical(_primaryKey(tester, 'mine-pane'), mine), isTrue);
      expect(
        identical(_surface(tester, 'group').debugBackdropKey, groupKey),
        isTrue,
      );
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump();
      expect(LiquidTransformClock.debugListenerCount, 0);
      expect(tester.binding.transientCallbackCount, 0);
      expect(tester.takeException(), isNull);
    },
  );

  for (final dark in [false, true]) {
    for (final dpr in [1.0, 3.0]) {
      testWidgets(
        'grouping preserves live patterned glass during primary movement dark=$dark dpr=$dpr',
        (tester) async {
          tester.view.devicePixelRatio = dpr;
          tester.view.physicalSize = Size(320 * dpr, 430 * dpr);
          addTearDown(tester.view.resetDevicePixelRatio);
          addTearDown(tester.view.resetPhysicalSize);
          await tester.runAsync(LiquidProgram.capabilities);
          final boundary = GlobalKey();
          Future<List<int>> render({
            required bool grouped,
            required double x,
            bool alternate = false,
          }) async {
            await tester.pumpWidget(
              MaterialApp(
                home: RepaintBoundary(
                  key: boundary,
                  child: Stack(
                    clipBehavior: Clip.hardEdge,
                    children: [
                      Positioned.fill(
                        child: CustomPaint(
                          painter: _Wallpaper(dark, alternate),
                        ),
                      ),
                      NativePrimaryMotionScope(
                        key: const ValueKey('pane'),
                        moving: true,
                        child: Transform.translate(
                          offset: Offset(x, 0),
                          child: Padding(
                            padding: const EdgeInsets.all(18),
                            child: Column(
                              children: List.generate(
                                4,
                                (index) => Padding(
                                  padding: const EdgeInsets.only(bottom: 11),
                                  child: LiquidSurface(
                                    key: ValueKey('glass-$index'),
                                    backdropGrouped: grouped,
                                    borderRadius: BorderRadius.circular(22),
                                    settings: LiquidSettings(
                                      dark: dark,
                                      blurRadius: 8,
                                      saturation: 1.5,
                                      lensHeight: 24,
                                      lensAmount: 24,
                                      surfaceColor:
                                          (dark
                                                  ? const Color(0xff212730)
                                                  : const Color(0xffffffff))
                                              .withValues(alpha: .5),
                                    ),
                                    child: SizedBox(
                                      height: index == 0 ? 106 : 60,
                                      width: double.infinity,
                                    ),
                                  ),
                                ),
                              ),
                            ),
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            );
            await tester.pump(const Duration(microseconds: 8333));
            return _physicalPixels(tester, boundary);
          }

          for (final x in [0.0, 67.0, -41.0]) {
            final reference = await render(grouped: false, x: x);
            final grouped = await render(grouped: true, x: x);
            expect(
              grouped,
              reference,
              reason: 'dark=$dark dpr=$dpr translated x=$x',
            );
            final changed = await render(grouped: true, x: x, alternate: true);
            expect(
              changed,
              isNot(grouped),
              reason: 'grouped inputs must sample current wallpaper',
            );
            final changedReference = await render(
              grouped: false,
              x: x,
              alternate: true,
            );
            expect(
              changed,
              changedReference,
              reason: 'updated live wallpaper x=$x dpr=$dpr',
            );
          }
          await tester.pumpWidget(const SizedBox.shrink());
          await tester.pump();
          expect(LiquidTransformClock.debugListenerCount, 0);
          expect(tester.takeException(), isNull);
        },
      );
    }
  }
}
