// 测试阅读说明：本文件覆盖“navigation_foreground_test”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart';

class _BusyBackdrop extends CustomPainter {
  @override
  void paint(Canvas canvas, Size size) {
    for (var x = 0; x < size.width; x += 5) {
      canvas.drawRect(
        Rect.fromLTWH(x.toDouble(), 0, 5, size.height),
        Paint()..color = x.isEven ? Colors.red : Colors.blue,
      );
    }
  }

  @override
  bool shouldRepaint(_BusyBackdrop oldDelegate) => false;
}

void main() {
  for (final advanced in [false, true]) {
    for (final dark in [false, true]) {
      testWidgets(
        '${advanced ? 'advanced' : 'normal'} ${dark ? 'dark' : 'light'} '
        '0.5.8 layered lens crosses search without selecting it',
        (tester) async {
          tester.view.devicePixelRatio = 1;
          tester.view.physicalSize = const Size(390, 650);
          addTearDown(tester.view.resetDevicePixelRatio);
          addTearDown(tester.view.resetPhysicalSize);
          expect(
            (await tester.runAsync(LiquidProgram.capabilities))?['available'],
            isTrue,
          );
          final semantics = tester.ensureSemantics();
          final boundary = GlobalKey(), navigation = GlobalKey();
          final changes = <int>[];
          await tester.pumpWidget(
            MaterialApp(
              home: Center(
                child: SizedBox(
                  width: 360,
                  height: 64,
                  child: RepaintBoundary(
                    key: boundary,
                    child: Stack(
                      children: [
                        Positioned.fill(
                          child: CustomPaint(painter: _BusyBackdrop()),
                        ),
                        NativeLiquidTabs(
                          key: navigation,
                          advancedMaterial: advanced,
                          dark: dark,
                          onChange: changes.add,
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          );
          await tester.pumpAndSettle();
          for (final icon in [
            Icons.chat_bubble_outline_rounded,
            Icons.search_rounded,
            Icons.person_outline_rounded,
          ]) {
            expect(find.byIcon(icon), findsNWidgets(2));
          }
          for (final label in ['聊天', '搜索', '我的']) {
            expect(find.text(label), findsNWidgets(2));
            expect(find.bySemanticsLabel(label), findsOneWidget);
          }
          final base = find.byKey(const ValueKey('liquid-tabs-base'));
          final blueMap = find.byKey(const ValueKey('liquid-tabs-blue-map'));
          final lens = find.byKey(const ValueKey('liquid-tabs-lens'));
          final surfaces = tester.allRenderObjects
              .whereType<RenderLiquidSurface>()
              .toSet();
          expect(surfaces.length, 3);
          final baseSurface = tester.renderObject<RenderLiquidSurface>(base);
          final mapSurface = tester.renderObject<RenderLiquidSurface>(blueMap);
          final lensSurface = tester.renderObject<RenderLiquidSurface>(lens);
          expect(
            baseSurface.debugBackdropKey,
            same(mapSurface.debugBackdropKey),
          );
          expect(
            lensSurface.debugBackdropKey,
            isNot(same(baseSurface.debugBackdropKey)),
          );
          final search = find.descendant(
            of: base,
            matching: find.byIcon(Icons.search_rounded),
          );
          final origin = tester.getTopLeft(find.byKey(boundary));
          final glyph = tester.getRect(search).shift(-origin);
          final dynamic state = navigation.currentState;
          await tester.tapAt(
            tester.getCenter(
              find.descendant(
                of: base,
                matching: find.byIcon(Icons.person_outline_rounded),
              ),
            ),
          );
          expect(state.debugSelectedIndex, 2);
          await tester.pump();
          final builds = state.debugMotionBuildCount;
          final layouts = state.debugTrackLayoutCount;
          var crossedSearch = false;
          var refracted = false;
          for (var frame = 0; frame < 24; frame++) {
            await tester.pump(const Duration(microseconds: 8333));
            final Rect lensBounds = state.debugLensBounds;
            final Rect mapBounds = state.debugBlueMapClipBounds;
            crossedSearch |= lensBounds.contains(glyph.center);
            expect(mapBounds.left, closeTo(lensBounds.left, 1e-7));
            expect(mapBounds.top, closeTo(lensBounds.top, 1e-7));
            expect(mapBounds.width, closeTo(lensBounds.width, 1e-7));
            expect(mapBounds.height, closeTo(lensBounds.height, 1e-7));
            refracted |= lensSurface.debugLensShaderActive;
            expect(baseSurface.debugSettings.blurRadius, 8);
            expect(mapSurface.debugSettings.blurRadius, 8);
            expect(lensSurface.debugSettings.blurRadius, 0);
            expect(
              tester.widget<Icon>(search).color,
              Color(dark ? 0xffdddddd : 0xff333333),
            );
            expect(
              tester
                  .widget<Icon>(
                    find.descendant(
                      of: blueMap,
                      matching: find.byIcon(Icons.search_rounded),
                    ),
                  )
                  .color,
              const Color(0xff0088ff),
            );
            expect(state.debugSelectedIndex, 2);
            expect(changes, [2]);
            expect(
              tester
                  .getSemantics(find.bySemanticsLabel('搜索'))
                  .flagsCollection
                  .isSelected,
              ui.Tristate.isFalse,
            );
            expect(state.debugMotionBuildCount, builds);
            expect(state.debugTrackLayoutCount, layouts);
          }
          expect(crossedSearch, isTrue);
          expect(
            refracted,
            isTrue,
            reason: 'The selector retains real local optics',
          );
          expect(changes, [2]);
          await tester.pumpAndSettle();
          expect(state.debugSelectedIndex, 2);
          expect(state.debugHasActiveMotion, isFalse);
          semantics.dispose();
          await tester.pumpWidget(const SizedBox.shrink());
          expect(tester.takeException(), isNull);
          expect(tester.binding.transientCallbackCount, 0);
        },
      );
    }
  }
}
