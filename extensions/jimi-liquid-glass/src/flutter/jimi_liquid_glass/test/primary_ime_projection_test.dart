// 测试阅读说明：本文件覆盖“primary_ime_projection_test”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/compose_primary.dart';

class _LayoutProbe extends SingleChildRenderObjectWidget {
  const _LayoutProbe(this.layouts, {required super.child});
  final List<BoxConstraints> layouts;

  @override
  RenderObject createRenderObject(BuildContext context) => _ProbeBox(layouts);
}

class _ProbeBox extends RenderProxyBox {
  _ProbeBox(this.layouts);
  final List<BoxConstraints> layouts;

  @override
  void performLayout() {
    layouts.add(constraints);
    super.performLayout();
  }
}

void main() {
  testWidgets('IME resizes visible viewport but not hidden legacy pages', (
    tester,
  ) async {
    await tester.binding.setSurfaceSize(const Size(390, 844));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final layouts = <BoxConstraints>[];
    final metrics = <MediaQueryData>[];
    final legacy = _LayoutProbe(
      layouts,
      child: Builder(
        builder: (context) {
          metrics.add(MediaQuery.of(context));
          return const SizedBox.expand();
        },
      ),
    );
    Widget shell(double keyboard) => MaterialApp(
      home: MediaQuery(
        data: MediaQueryData(
          size: const Size(390, 844),
          viewInsets: EdgeInsets.only(bottom: keyboard),
          viewPadding: const EdgeInsets.only(bottom: 20),
          padding: EdgeInsets.only(bottom: keyboard == 0 ? 20 : 0),
        ),
        child: Align(
          alignment: Alignment.topLeft,
          child: SizedBox(
            width: 390,
            height: 700 - keyboard,
            child: Stack(
              fit: StackFit.expand,
              children: [
                RetainedPrimaryProjection(child: legacy),
                const SizedBox.expand(key: ValueKey('visible viewport')),
              ],
            ),
          ),
        ),
      ),
    );

    await tester.pumpWidget(shell(0));
    final initialLayouts = layouts.length;
    final initialBuilds = metrics.length;
    expect(layouts.last.maxHeight, 700);
    for (final keyboard in [40.0, 120.0, 210.0, 280.0, 200.0, 80.0, 0.0]) {
      await tester.pumpWidget(shell(keyboard));
      expect(
        tester.getSize(find.byKey(const ValueKey('visible viewport'))).height,
        700 - keyboard,
      );
      expect(layouts.last.maxHeight, 700);
      expect(layouts.length, initialLayouts);
      expect(metrics.length, initialBuilds);
      expect(metrics.last.viewInsets.bottom, 0);
      expect(metrics.last.padding.bottom, 20);
      expect(tester.takeException(), isNull);
    }
  });

  testWidgets('hidden projection still accepts genuine viewport size changes', (
    tester,
  ) async {
    await tester.binding.setSurfaceSize(const Size(800, 844));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    final layouts = <BoxConstraints>[];
    final child = _LayoutProbe(layouts, child: const SizedBox.expand());
    Widget shell(Size size) => MaterialApp(
      home: MediaQuery(
        data: MediaQueryData(size: size),
        child: Align(
          alignment: Alignment.topLeft,
          child: SizedBox.fromSize(
            size: size,
            child: RetainedPrimaryProjection(child: child),
          ),
        ),
      ),
    );
    await tester.pumpWidget(shell(const Size(390, 700)));
    expect(layouts.last.biggest, const Size(390, 700));
    await tester.pumpWidget(shell(const Size(700, 390)));
    expect(layouts.last.biggest, const Size(700, 390));
    expect(tester.takeException(), isNull);
  });
}
