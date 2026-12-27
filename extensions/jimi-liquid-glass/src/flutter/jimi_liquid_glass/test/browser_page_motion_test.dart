// 测试阅读说明：本文件覆盖“browser_page_motion_test”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/liquid_page_frame.dart';
import 'package:jimi_liquid_glass/src/scene_snapshot.dart';

void main() {
  testWidgets('browser transitions never freeze missing platform-view pixels', (
    tester,
  ) async {
    final key = GlobalKey<NativeLiquidPageFrameState>();
    Widget scene(bool opened) => MaterialApp(
      home: NativeLiquidPageFrame(
        key: key,
        platformContent: true,
        opened: opened,
        source: const EdgeInsets.fromLTRB(.05, .7, .05, .2),
        color: Colors.white,
        onSettled: (_) {},
        child: const Text('Native browser viewport'),
      ),
    );
    await tester.pumpWidget(scene(true));
    await tester.pump(const Duration(milliseconds: 80));
    expect(key.currentState!.debugAnimating, isTrue);
    expect(tester.widget<SceneSnapshot>(find.byType(SceneSnapshot)).frozen, isFalse);
    await tester.pumpAndSettle();
    await tester.pumpWidget(scene(false));
    await tester.pump(const Duration(milliseconds: 80));
    expect(key.currentState!.debugAnimating, isTrue);
    expect(tester.widget<SceneSnapshot>(find.byType(SceneSnapshot)).frozen, isFalse);
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
  });
}
