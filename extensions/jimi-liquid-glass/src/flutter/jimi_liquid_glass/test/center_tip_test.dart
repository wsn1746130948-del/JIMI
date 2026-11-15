// 测试阅读说明：本文件覆盖“center_tip_test”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/center_tip.dart';

void main() {
  testWidgets(
    'tip paints above a dialog and keyboard but passes through taps',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(390, 844);
      tester.view.viewInsets = const FakeViewPadding(bottom: 300);
      addTearDown(tester.view.reset);
      final showTip = ValueNotifier(false);
      addTearDown(showTip.dispose);
      var activated = 0;
      await tester.pumpWidget(
        MaterialApp(
          home: Builder(
            builder: (ctx) {
              return Scaffold(
                body: Stack(
                  children: [
                    TextButton(
                      onPressed: () {
                        showDialog(
                          context: ctx,
                          builder: (_) => AlertDialog(
                            content: TextButton(
                              onPressed: () => activated++,
                              child: const Text('action'),
                            ),
                          ),
                        );
                      },
                      child: const Text('open'),
                    ),
                    ValueListenableBuilder<bool>(
                      valueListenable: showTip,
                      builder: (_, show, _) => show
                          ? const RootCenterTip(child: Text('visible'))
                          : const SizedBox.shrink(),
                    ),
                  ],
                ),
              );
            },
          ),
        ),
      );
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
      showTip.value = true;
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 200));
      final center = tester.getCenter(find.text('visible'));
      expect(center, const Offset(195, 272));
      await tester.tap(find.text('action'));
      expect(activated, 1);
      await tester.pump(const Duration(milliseconds: 3200));
      await tester.pump(const Duration(milliseconds: 180));
      await tester.pump();
      expect(find.text('visible'), findsNothing);
      expect(find.text('action'), findsOneWidget);
    },
  );
}
