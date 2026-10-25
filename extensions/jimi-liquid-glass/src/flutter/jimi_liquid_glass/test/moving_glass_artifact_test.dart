import 'dart:io';
import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart';
import 'package:jimi_liquid_glass/src/primary_pages.dart';

Future<Uint8List> _capture(
  WidgetTester tester,
  GlobalKey key,
  String name,
) async => (await tester.runAsync(() async {
  final boundary =
      key.currentContext!.findRenderObject() as RenderRepaintBoundary;
  final image = await boundary.toImage(
    pixelRatio: tester.view.devicePixelRatio,
  );
  try {
    final bytes = await image.toByteData(format: ui.ImageByteFormat.rawRgba);
    if (const bool.fromEnvironment('JIMI_GLASS_EVIDENCE')) {
      final dir = Directory('D:/JIMI测试输出/液态玻璃_20261017/motion');
      await dir.create(recursive: true);
      final png = await image.toByteData(format: ui.ImageByteFormat.png);
      await File(
        '${dir.path}/$name.png',
      ).writeAsBytes(png!.buffer.asUint8List());
    }
    return bytes!.buffer.asUint8List();
  } finally {
    image.dispose();
  }
}))!;

class _Pattern extends CustomPainter {
  const _Pattern();
  @override
  void paint(Canvas canvas, Size size) {
    canvas.drawRect(
      Offset.zero & size,
      Paint()..color = const Color(0xffe7edf2),
    );
    for (var y = 0; y < 600; y += 50) {
      for (var x = 0; x < 400; x += 40) {
        canvas.drawRect(
          Rect.fromLTWH(x.toDouble(), y.toDouble(), 40, 50),
          Paint()
            ..color = [
              const Color(0xff459bd0),
              const Color(0xffe8af8d),
              const Color(0xff7fc6a8),
            ][(x ~/ 40 + y ~/ 50) % 3],
        );
      }
    }
  }

  @override
  bool shouldRepaint(covariant _Pattern oldDelegate) => false;
}

void main() {
  testWidgets('toggling liquid scroll keeps retained list state and position', (
    tester,
  ) async {
    final scroll = ScrollController();
    Widget host(bool enabled) => MaterialApp(
      theme: ThemeData(platform: TargetPlatform.android),
      home: LiquidScrollScope(
        enabled: enabled,
        child: StatefulBuilder(
          builder: (context, setState) => ListView(
            controller: scroll,
            children: List.generate(
              30,
              (index) => SizedBox(height: 64, child: Text('row $index')),
            ),
          ),
        ),
      ),
    );
    await tester.pumpWidget(host(true));
    await tester.pumpAndSettle();
    scroll.jumpTo(360);
    await tester.pumpAndSettle();
    final listState = tester.state(find.byType(StatefulBuilder));
    final scrollState = tester.state<ScrollableState>(find.byType(Scrollable));
    for (final enabled in [false, true, false, true]) {
      await tester.pumpWidget(host(enabled));
      await tester.pumpAndSettle();
      expect(tester.state(find.byType(StatefulBuilder)), same(listState));
      expect(tester.state(find.byType(Scrollable)), same(scrollState));
      expect(
        tester.widget<ListView>(find.byType(ListView)).controller,
        same(scroll),
      );
      expect(scroll.offset, 360);
      expect(
        find.byType(StretchingOverscrollIndicator),
        enabled ? findsNothing : findsOneWidget,
        reason: 'only liquid mode overrides the inherited scroll behavior',
      );
    }
    await tester.pumpWidget(const SizedBox.shrink());
    scroll.dispose();
    expect(tester.binding.transientCallbackCount, 0);
  });
  for (final advanced in [false, true]) {
    testWidgets('scroll edge holds live wallpaper material advanced=$advanced', (
      tester,
    ) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(400, 600);
      addTearDown(tester.view.reset);
      final capability = await tester.runAsync(LiquidProgram.capabilities);
      expect(capability?['shader_ready'], isTrue, reason: '$capability');
      final capture = GlobalKey();
      final scroll = ScrollController();
      await tester.pumpWidget(
        MaterialApp(
          home: RepaintBoundary(
            key: capture,
            child: Stack(
              fit: StackFit.expand,
              children: [
                const CustomPaint(painter: _Pattern()),
                LiquidScrollScope(
                  child: ListView(
                    controller: scroll,
                    physics: const ClampingScrollPhysics(),
                    padding: const EdgeInsets.symmetric(horizontal: 24),
                    children: List.generate(
                      18,
                      (index) => Padding(
                        padding: const EdgeInsets.symmetric(vertical: 8),
                        child: LiquidSurface(
                          advancedMaterial: advanced,
                          settings: const LiquidSettings(
                            surfaceColor: Color(0x60ffffff),
                          ),
                          child: SizedBox(
                            height: 72,
                            child: Center(child: Text('row $index')),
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
      await tester.pumpAndSettle();
      expect(find.byType(StretchingOverscrollIndicator), findsNothing);
      for (final end in [false, true]) {
        scroll.jumpTo(end ? scroll.position.maxScrollExtent : 0);
        await tester.pumpAndSettle();
        final before = await _capture(
          tester,
          capture,
          'scroll-rest-$advanced-$end',
        );
        final originalOffset = scroll.offset;
        final gesture = await tester.startGesture(const Offset(200, 300));
        for (var frame = 0; frame < 5; frame++) {
          await gesture.moveBy(Offset(0, end ? -24 : 24));
          await tester.pump(const Duration(milliseconds: 16));
          expect(scroll.offset, originalOffset);
          final held = await _capture(
            tester,
            capture,
            'scroll-held-$advanced-$end-$frame',
          );
          expect(
            held,
            orderedEquals(before),
            reason:
                'edge pull must not isolate, flatten or displace the glass input',
          );
        }
        await gesture.up();
        await tester.pumpAndSettle();
        final released = await _capture(
          tester,
          capture,
          'scroll-release-$advanced-$end',
        );
        expect(released, orderedEquals(before));
      }
      scroll.jumpTo(200);
      await tester.pump();
      await tester.dragFrom(const Offset(200, 300), const Offset(0, -100));
      await tester.pumpAndSettle();
      expect(
        scroll.offset,
        greaterThan(200),
        reason: 'normal scrolling remains enabled',
      );
      await tester.pumpWidget(const SizedBox.shrink());
      scroll.dispose();
      expect(tester.binding.transientCallbackCount, 0);
    });
  }
  for (final dpr in [1.0, 3.0]) {
    testWidgets(
      'moving patterned panes match freshly placed live optics dpr=$dpr',
      (tester) async {
        tester.view.devicePixelRatio = dpr;
        tester.view.physicalSize = Size(400 * dpr, 600 * dpr);
        addTearDown(tester.view.resetDevicePixelRatio);
        addTearDown(tester.view.resetPhysicalSize);
        await tester.runAsync(LiquidProgram.capabilities);
        final capture = GlobalKey();
        final paneKeys = [for (var i = 0; i < 3; i++) GlobalKey()];
        Widget pane([GlobalKey? key]) => NativePrimaryMotionScope(
          key: key,
          child: Padding(
            padding: const EdgeInsets.fromLTRB(24, 40, 24, 0),
            child: Column(
              children: [
                for (var i = 0; i < 5; i++)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 20),
                    child: LiquidSurface(
                      backdropGrouped: true,
                      borderRadius: BorderRadius.circular(22),
                      settings: const LiquidSettings(
                        blurRadius: 8,
                        saturation: 1.5,
                        lensHeight: 24,
                        lensAmount: 24,
                        surfaceColor: Color(0x60ffffff),
                      ),
                      child: const SizedBox(width: double.infinity, height: 64),
                    ),
                  ),
              ],
            ),
          ),
        );
        final panes = [for (final key in paneKeys) pane(key)];
        Widget scene(Widget contents) => MaterialApp(
          home: RepaintBoundary(
            key: capture,
            child: Stack(
              fit: StackFit.expand,
              children: [
                const CustomPaint(painter: _Pattern()),
                contents,
              ],
            ),
          ),
        );
        Widget live(int selected) => NativePrimaryPages(
          selectedIndex: selected,
          onSettled: (_) {},
          children: panes,
        );
        await tester.pumpWidget(scene(live(0)));
        await tester.pumpWidget(scene(live(2)));
        await tester.pump();
        final frames = <(Uint8List, List<double>)>[];
        for (var tick = 0; tick < 5; tick++) {
          await tester.pump(const Duration(milliseconds: 32));
          final offsets = [
            for (final key in paneKeys)
              (key.currentContext!.findRenderObject() as RenderBox)
                  .localToGlobal(Offset.zero)
                  .dx,
          ];
          frames.add((
            await _capture(tester, capture, 'pattern-$dpr-$tick'),
            offsets,
          ));
        }
        for (var i = 0; i < frames.length; i++) {
          final (moving, offsets) = frames[i];
          await tester.pumpWidget(
            scene(
              Stack(
                key: ValueKey('reference-$i'),
                fit: StackFit.expand,
                clipBehavior: Clip.hardEdge,
                children: [
                  for (final x in offsets)
                    if (x < 400 && x > -400)
                      Transform.translate(
                        offset: Offset(x, 0),
                        child: RepaintBoundary(child: pane()),
                      ),
                ],
              ),
            ),
          );
          await tester.pump();
          final placed = await _capture(
            tester,
            capture,
            'pattern-reference-$dpr-$i',
          );
          var maxDelta = 0;
          for (var pixel = 0; pixel < moving.length; pixel++) {
            if (pixel % 4 == 3)
              expect(
                moving[pixel],
                255,
                reason: 'opaque backdrop must stay opaque',
              );
            final delta = (moving[pixel] - placed[pixel]).abs();
            if (delta > maxDelta) maxDelta = delta;
          }
          expect(
            maxDelta,
            lessThanOrEqualTo(3),
            reason: 'fresh optical reference frame=$i',
          );
        }
      },
    );
  }
  for (final advanced in [false, true]) {
    for (final dark in [false, true]) {
      for (final scale in [1, 3]) {
        testWidgets(
          'retained panes keep flat glass pixels through both directions advanced=$advanced dark=$dark dpr=$scale',
          (tester) async {
            tester.view.devicePixelRatio = scale.toDouble();
            tester.view.physicalSize = Size(400.0 * scale, 600.0 * scale);
            addTearDown(tester.view.resetDevicePixelRatio);
            addTearDown(tester.view.resetPhysicalSize);
            await tester.runAsync(LiquidProgram.capabilities);
            final capture = GlobalKey();
            final state = GlobalKey<NativePrimaryPagesState>();
            final panes = [
              for (var page = 0; page < 3; page++)
                NativePrimaryMotionScope(
                  child: Padding(
                    padding: const EdgeInsets.only(
                      left: 24,
                      right: 24,
                      top: 40,
                    ),
                    child: Column(
                      children: [
                        for (var i = 0; i < 5; i++)
                          Padding(
                            padding: const EdgeInsets.only(bottom: 20),
                            child: LiquidSurface(
                              key: ValueKey('page-$page-card-$i'),
                              backdropGrouped: true,
                              advancedMaterial: advanced,
                              borderRadius: BorderRadius.circular(22),
                              settings: LiquidSettings(
                                dark: dark,
                                blurRadius: 8,
                                saturation: 1.5,
                                lensHeight: 24,
                                lensAmount: 24,
                                highlight: 0,
                                surfaceColor: dark
                                    ? const Color(0x80212730)
                                    : const Color(0x80ffffff),
                              ),
                              child: const SizedBox(
                                width: double.infinity,
                                height: 64,
                              ),
                            ),
                          ),
                      ],
                    ),
                  ),
                ),
            ];
            Widget scene(int selected) => MaterialApp(
              home: RepaintBoundary(
                key: capture,
                child: ColoredBox(
                  color: dark
                      ? const Color(0xff202830)
                      : const Color(0xffe4edf4),
                  child: NativePrimaryPages(
                    key: state,
                    selectedIndex: selected,
                    advancedMaterial: advanced,
                    children: panes,
                    onSettled: (_) {},
                  ),
                ),
              ),
            );
            await tester.pumpWidget(scene(0));
            await tester.pump();
            final name = 'native-$advanced-$dark-$scale';
            final stationary = await _capture(tester, capture, '$name-still');
            for (final target in [2, 0, 2, 0]) {
              await tester.pumpWidget(scene(target));
              await tester.pump();
              for (var tick = 0; tick < 6; tick++) {
                await tester.pump(const Duration(milliseconds: 32));
                final pixels = await _capture(
                  tester,
                  capture,
                  '$name-$target-$tick',
                );
                final surfaces = tester.allRenderObjects
                    .whereType<RenderLiquidSurface>()
                    .toSet();
                var count = 0;
                var maxDelta = 0;
                var worst = '';
                for (final surface in surfaces) {
                  final origin = surface.localToGlobal(Offset.zero);
                  final startX = (origin.dx * scale).round();
                  final startY = (origin.dy * scale).round();
                  if (startX >= 400 * scale ||
                      startX + surface.size.width * scale < 0)
                    continue;
                  for (var y = 4 * scale; y < 60 * scale; y++) {
                    for (var x = 5 * scale; x < 346 * scale; x++) {
                      final globalX = x + startX;
                      if (globalX < 6 * scale || globalX >= 394 * scale)
                        continue;
                      final a = ((startY + y) * 400 * scale + globalX) * 4;
                      final b =
                          ((startY + y) * 400 * scale + 24 * scale + x) * 4;
                      for (var ch = 0; ch < 4; ch++) {
                        final delta = (pixels[a + ch] - stationary[b + ch])
                            .abs();
                        if (delta > maxDelta) {
                          maxDelta = delta;
                          worst =
                              'origin=$origin local=$x,$y channel=$ch current=${pixels[a + ch]} reference=${stationary[b + ch]}';
                        }
                        count++;
                      }
                    }
                  }
                }
                expect(count, greaterThan(0));
                expect(
                  maxDelta,
                  lessThanOrEqualTo(3),
                  reason: 'target=$target tick=$tick $worst',
                );
              }
              await tester.pumpAndSettle();
            }
          },
        );
      }
    }
  }
  for (final advanced in [false, true]) {
    for (final dpr in [1.0, 3.0]) {
      testWidgets(
        'flat backdrop stays translation invariant advanced=$advanced dpr=$dpr',
        (tester) async {
          tester.view.devicePixelRatio = dpr;
          tester.view.physicalSize = Size(400 * dpr, 600 * dpr);
          addTearDown(tester.view.resetDevicePixelRatio);
          addTearDown(tester.view.resetPhysicalSize);
          final capabilities = await tester.runAsync(
            LiquidProgram.capabilities,
          );
          expect(capabilities!['shader_ready'], isTrue);
          final key = GlobalKey();
          Future<Uint8List> render(double x) async {
            await tester.pumpWidget(
              MaterialApp(
                home: RepaintBoundary(
                  key: key,
                  child: ColoredBox(
                    color: const Color(0xffe4edf4),
                    child: NativePrimaryMotionScope(
                      moving: true,
                      child: Align(
                        alignment: Alignment.topLeft,
                        child: Transform.translate(
                          offset: Offset(x + 24, 40),
                          child: Column(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              for (var i = 0; i < 4; i++)
                                Padding(
                                  padding: const EdgeInsets.only(bottom: 20),
                                  child: LiquidSurface(
                                    key: ValueKey('card-$i'),
                                    backdropGrouped: true,
                                    advancedMaterial: advanced,
                                    borderRadius: BorderRadius.circular(22),
                                    settings: const LiquidSettings(
                                      blurRadius: 8,
                                      saturation: 1.5,
                                      lensHeight: 24,
                                      lensAmount: 24,
                                      surfaceColor: Color(0x80ffffff),
                                    ),
                                    child: const SizedBox(
                                      width: 260,
                                      height: 64,
                                    ),
                                  ),
                                ),
                            ],
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            );
            await tester.pump(const Duration(microseconds: 8333));
            return _capture(tester, key, 'flat-$advanced-$dpr-${x.toInt()}');
          }

          final still = await render(0);
          for (final dx in [67, -63]) {
            final moved = await render(dx.toDouble());
            var maxDifference = 0;
            var differences = 0;
            for (var y = 43 * dpr.toInt(); y < 350 * dpr.toInt(); y++) {
              for (var x = 94 * dpr.toInt(); x < 281 * dpr.toInt(); x++) {
                final original = (y * (400 * dpr).round() + x) * 4;
                final translated =
                    (y * (400 * dpr).round() + x + dx * dpr.toInt()) * 4;
                for (var channel = 0; channel < 4; channel++) {
                  final difference =
                      (still[original + channel] - moved[translated + channel])
                          .abs();
                  if (difference > 2) differences++;
                  if (difference > maxDifference) maxDifference = difference;
                }
              }
            }
            expect(
              maxDifference,
              lessThanOrEqualTo(2),
              reason: 'shift=$dx pixels>$differences',
            );
          }
          await tester.pumpWidget(const SizedBox.shrink());
          await tester.pump();
          expect(LiquidTransformClock.debugListenerCount, 0);
        },
      );
    }
  }
}
