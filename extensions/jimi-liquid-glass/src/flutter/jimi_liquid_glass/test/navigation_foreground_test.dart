import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart';

Future<List<int>> _pixels(WidgetTester tester, GlobalKey key) async =>
    (await tester.runAsync(() async {
      final boundary =
          key.currentContext!.findRenderObject() as RenderRepaintBoundary;
      final image = await boundary.toImage(pixelRatio: 1);
      try {
        final bytes = await image.toByteData(
          format: ui.ImageByteFormat.rawRgba,
        );
        return bytes!.buffer.asUint8List().toList();
      } finally {
        image.dispose();
      }
    }))!;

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
        'tap crosses search without activating or filtering its glyph',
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
          expect(find.byIcon(Icons.search_rounded), findsOneWidget);
          expect(find.text('搜索'), findsOneWidget);
          final original = await _pixels(tester, boundary);
          final origin = tester.getTopLeft(find.byKey(boundary));
          final glyph = tester
              .getRect(find.byIcon(Icons.search_rounded))
              .shift(-origin);
          final neutral = dark ? 221 : 51;
          // Only fully covered glyph pixels are compared. Background changes and
          // anti-aliased edges can vary, but opaque foreground pixels must remain
          // exactly sharp and neutral even when the live lens passes underneath.
          final opaqueGlyph = <int>[];
          for (var y = glyph.top.ceil(); y < glyph.bottom.floor(); y++) {
            for (var x = glyph.left.ceil(); x < glyph.right.floor(); x++) {
              final offset = (y * 360 + x) * 4;
              if (original[offset] == neutral &&
                  original[offset + 1] == neutral &&
                  original[offset + 2] == neutral) {
                opaqueGlyph.add(offset);
              }
            }
          }
          expect(opaqueGlyph.length, greaterThan(12));
          final dynamic state = navigation.currentState;
          await tester.tapAt(
            tester.getCenter(find.byIcon(Icons.person_outline_rounded)),
          );
          expect(state.debugSelectedIndex, 2);
          await tester.pump();
          final builds = state.debugMotionBuildCount;
          final layouts = state.debugTrackLayoutCount;
          var crossedSearch = false;
          var refracted = false;
          for (var frame = 0; frame < 24; frame++) {
            await tester.pump(const Duration(microseconds: 8333));
            final Rect lens = state.debugLensBounds;
            if (lens.contains(glyph.center)) {
              crossedSearch = true;
              final actual = await _pixels(tester, boundary);
              for (final offset in opaqueGlyph) {
                expect(
                  actual.sublist(offset, offset + 4),
                  original.sublist(offset, offset + 4),
                  reason:
                      'Search must stay crisp and neutral under a passing lens',
                );
              }
            }
            final selector = tester.renderObject<RenderLiquidSurface>(
              find.byKey(const ValueKey('liquid-tabs-lens')),
            );
            refracted |= selector.debugLensShaderActive;
            expect(selector.debugSettings.blurRadius, 0);
            expect(
              tester.widget<Icon>(find.byIcon(Icons.search_rounded)).color,
              Color(dark ? 0xffdddddd : 0xff333333),
            );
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
          final surfaces = tester.allRenderObjects
              .whereType<RenderLiquidSurface>()
              .toSet()
              .toList();
          expect(surfaces.length, 2);
          expect(
            surfaces.first.debugBackdropKey,
            isNot(same(surfaces.last.debugBackdropKey)),
            reason: 'Overlapping shells cannot reuse one backdrop input',
          );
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
