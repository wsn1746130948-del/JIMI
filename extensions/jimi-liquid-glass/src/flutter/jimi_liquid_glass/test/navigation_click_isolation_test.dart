// 测试阅读说明：本文件覆盖“navigation_click_isolation_test”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart'
    show RenderLiquidSurface;

class _PagePaintCounter extends CustomPainter {
  int paints = 0;

  @override
  void paint(Canvas canvas, Size size) {
    paints++;
    // Represent the retained page's cards, labels and individual glass layers.
    canvas.drawRect(Offset.zero & size, Paint()..color = Colors.transparent);
  }

  @override
  bool shouldRepaint(covariant _PagePaintCounter oldDelegate) => false;
}

Future<List<int>> _sample(
  WidgetTester tester,
  GlobalKey key,
  int x,
  int y,
) async => (await tester.runAsync(() async {
  final render =
      key.currentContext!.findRenderObject() as RenderRepaintBoundary;
  final image = await render.toImage(pixelRatio: 1);
  final bytes = (await image.toByteData(format: ui.ImageByteFormat.rawRgba))!;
  final result = List.generate(
    4,
    (channel) => bytes.getUint8((y * image.width + x) * 4 + channel),
  );
  image.dispose();
  return result;
}))!;

void main() {
  testWidgets('navigation tap repaint does not repaint the retained page', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(300, 240);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    expect(
      (await tester.runAsync(LiquidProgram.capabilities))?['shader_ready'],
      isTrue,
    );
    final pagePaint = _PagePaintCounter();
    final background = ValueNotifier<Color>(const Color(0xffed374b));
    addTearDown(background.dispose);
    final boundary = GlobalKey();
    final changes = <int>[];
    await tester.pumpWidget(
      MaterialApp(
        home: RepaintBoundary(
          key: boundary,
          child: Stack(
            children: [
              Positioned.fill(
                child: ValueListenableBuilder<Color>(
                  valueListenable: background,
                  builder: (context, color, _) => ColoredBox(color: color),
                ),
              ),
              Positioned.fill(child: CustomPaint(painter: pagePaint)),
              Positioned(
                left: 0,
                top: 160,
                width: 300,
                height: 64,
                child: NativeLiquidTabs(onChange: changes.add),
              ),
            ],
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    await tester.tapAt(const Offset(250, 192));
    await tester.pump(const Duration(microseconds: 8333));
    // The selection commit may paint the page once. Its subsequent six local
    // spring simulations must paint only the navigation's retained subtree.
    final initialPaints = pagePaint.paints;
    final surfaces = tester.allRenderObjects
        .whereType<RenderLiquidSurface>()
        .toSet();
    expect(surfaces, hasLength(3));
    final initialSurfacePaints = surfaces
        .map((surface) => surface.debugPaintCount)
        .toList();
    for (var frame = 0; frame < 72; frame++) {
      await tester.pump(const Duration(microseconds: 8333));
    }
    expect(
      pagePaint.paints,
      initialPaints,
      reason: 'A local navigation spring must not repaint the whole page',
    );
    for (var index = 0; index < surfaces.length; index++) {
      expect(
        surfaces.elementAt(index).debugPaintCount,
        greaterThan(initialSurfacePaints[index]),
      );
    }
    debugPrint(
      'LIQUID_NAV_PAGE_ISOLATION sample_frames=72 '
      'page_paints=${pagePaint.paints - initialPaints} '
      'live_surface_paints=${surfaces.fold<int>(0, (sum, surface) => sum + surface.debugPaintCount) - initialSurfacePaints.fold<int>(0, (sum, count) => sum + count)}',
    );
    expect(changes, [2]);
    // A repaint boundary is a display-list boundary, not a frozen photograph:
    // all three glass filters must still see changed pixels behind the bar.
    await tester.pumpAndSettle();
    final red = await _sample(tester, boundary, 150, 174);
    background.value = const Color(0xff2874e8);
    await tester.pump();
    final blue = await _sample(tester, boundary, 150, 174);
    expect(red[0], greaterThan(red[2] + 20));
    expect(blue[2], greaterThan(blue[0] + 20));
    // Held presses and finger-chasing drags use the same local paint boundary.
    final gesture = await tester.startGesture(const Offset(250, 192));
    await tester.pump(const Duration(milliseconds: 120));
    final heldPagePaints = pagePaint.paints;
    for (var frame = 0; frame < 12; frame++) {
      await gesture.moveBy(const Offset(-8, 0));
      await tester.pump(const Duration(microseconds: 8333));
    }
    expect(pagePaint.paints, heldPagePaints);
    // Probe the left interior, outside the moving/colored glyphs and capsule.
    final heldBlue = await _sample(tester, boundary, 20, 192);
    background.value = const Color(0xffed374b);
    await tester.pump();
    final heldRed = await _sample(tester, boundary, 20, 192);
    expect(heldBlue[2], greaterThan(heldBlue[0] + 20));
    expect(heldRed[0], greaterThan(heldRed[2] + 20));
    await gesture.up();
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
    expect(tester.binding.transientCallbackCount, 0);
  });
}
