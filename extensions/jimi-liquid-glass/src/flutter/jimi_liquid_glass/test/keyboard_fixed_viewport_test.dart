// 测试阅读说明：本文件覆盖“keyboard_fixed_viewport_test”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/keyboard_fixed_viewport.dart';

void main() {
  const artwork = Key('wallpaper');
  const dock = Key('dock');
  const composer = Key('composer');

  void window(WidgetTester tester) {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(390, 844);
    addTearDown(tester.view.reset);
  }

  Widget host({bool resize = true}) => MaterialApp(
    home: Scaffold(
      resizeToAvoidBottomInset: resize,
      body: Stack(
        fit: StackFit.expand,
        children: [
          const KeyboardFixedViewport(
            child: ColoredBox(
              key: artwork,
              color: Colors.blue,
              child: Stack(
                children: [
                  Positioned(
                    bottom: 20,
                    left: 10,
                    right: 10,
                    height: 60,
                    child: ColoredBox(key: dock, color: Colors.white),
                  ),
                ],
              ),
            ),
          ),
          const Positioned(
            bottom: 0,
            left: 0,
            right: 0,
            height: 48,
            child: ColoredBox(key: composer, color: Colors.black),
          ),
        ],
      ),
    ),
  );

  testWidgets(
    'IME fixes wallpaper crop and dock but preserves composer avoidance',
    (tester) async {
      window(tester);
      await tester.pumpWidget(host());
      final initialDock = tester.getTopLeft(find.byKey(dock));
      for (final inset in [40.0, 90.0, 180.0, 300.0, 180.0, 80.0, 0.0]) {
        tester.view.viewInsets = FakeViewPadding(bottom: inset);
        await tester.pump();
        expect(tester.getSize(find.byKey(artwork)), const Size(390, 844));
        expect(tester.getTopLeft(find.byKey(artwork)), Offset.zero);
        expect(tester.getTopLeft(find.byKey(dock)), initialDock);
        expect(tester.getBottomLeft(find.byKey(composer)).dy, 844 - inset);
        expect(tester.takeException(), isNull);
      }
    },
  );

  testWidgets('first mount with keyboard visible reconstructs full viewport', (
    tester,
  ) async {
    window(tester);
    tester.view.viewInsets = const FakeViewPadding(bottom: 300);
    await tester.pumpWidget(host());
    expect(tester.getSize(find.byKey(artwork)), const Size(390, 844));
    expect(tester.getBottomLeft(find.byKey(composer)).dy, 544);
  });

  testWidgets('full-height ancestor does not add keyboard height twice', (
    tester,
  ) async {
    window(tester);
    tester.view.viewInsets = const FakeViewPadding(bottom: 300);
    await tester.pumpWidget(host(resize: false));
    expect(tester.getSize(find.byKey(artwork)), const Size(390, 844));
  });

  testWidgets('rotation with keyboard visible adopts new screen shape', (
    tester,
  ) async {
    window(tester);
    await tester.pumpWidget(host());
    tester.view.viewInsets = const FakeViewPadding(bottom: 160);
    tester.view.physicalSize = const Size(844, 390);
    await tester.pump();
    expect(tester.getSize(find.byKey(artwork)), const Size(844, 390));
    expect(tester.getBottomLeft(find.byKey(composer)).dy, 230);
  });

  testWidgets('resize without keyboard still updates the real viewport', (
    tester,
  ) async {
    window(tester);
    await tester.pumpWidget(host());
    tester.view.physicalSize = const Size(390, 600);
    await tester.pump();
    expect(tester.getSize(find.byKey(artwork)), const Size(390, 600));
  });
}
