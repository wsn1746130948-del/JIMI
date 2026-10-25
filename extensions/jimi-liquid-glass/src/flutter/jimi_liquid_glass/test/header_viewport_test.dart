import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/header_viewport.dart';
import 'package:jimi_liquid_glass/src/scene_snapshot.dart';

class _Stripes extends CustomPainter {
  @override
  void paint(Canvas canvas, Size size) {
    final paint = Paint();
    for (var x = 0.0; x < size.width; x += 4) {
      paint.color = (x ~/ 4).isEven
          ? const Color(0xff204080)
          : const Color(0xff80a0e0);
      canvas.drawRect(Rect.fromLTWH(x, 0, 4, size.height), paint);
    }
  }

  @override
  bool shouldRepaint(_Stripes oldDelegate) => false;
}

void main() {
  testWidgets(
    'header viewport keeps content full height and toolbar usable under IME',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(390, 844);
      addTearDown(tester.view.reset);
      final controller = ScrollController();
      addTearDown(controller.dispose);
      Widget view(double height) => MaterialApp(
        home: Align(
          alignment: Alignment.topCenter,
          child: SizedBox(
            height: height,
            child: NativeHeaderViewport(
              header: const SizedBox(height: 64),
              toolbar: const SizedBox(height: 180),
              horizontalPadding: 16,
              bottomPadding: 90,
              content: ListView.builder(
                controller: controller,
                itemCount: 50,
                itemExtent: 40,
                itemBuilder: (_, i) => Text('row $i'),
              ),
            ),
          ),
        ),
      );
      await tester.pumpWidget(view(844));
      await tester.pumpAndSettle();
      final position = controller.position;
      expect(tester.getSize(find.byType(ListView)).height, 844);
      expect(tester.getTopLeft(find.text('row 0')).dy, 244);
      controller.jumpTo(300);
      await tester.pump();
      await tester.pumpWidget(view(260));
      await tester.pumpAndSettle();
      expect(identical(controller.position, position), isTrue);
      expect(controller.offset, 300);
      expect(tester.getSize(find.byType(ListView)).height, 260);
      final toolScroll = find.byType(SingleChildScrollView);
      expect(tester.getSize(toolScroll).height, closeTo((260 - 64) * .45, .1));
      controller.jumpTo(controller.position.maxScrollExtent);
      await tester.pump();
      expect(tester.getBottomLeft(find.text('row 49')).dy, closeTo(170, .01));
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'continuous header blur softens scrolling ink while title stays sharp',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(240, 400);
      addTearDown(tester.view.reset);
      final capture = GlobalKey();
      final controller = ScrollController();
      addTearDown(controller.dispose);
      await tester.pumpWidget(
        MaterialApp(
          home: RepaintBoundary(
            key: capture,
            child: ColoredBox(
              color: const Color(0xff204080),
              child: NativeHeaderViewport(
                header: const SizedBox(
                  height: 64,
                  child: Align(
                    alignment: Alignment.topLeft,
                    child: SizedBox(
                      width: 20,
                      height: 20,
                      child: ColoredBox(color: Color(0xffff0000)),
                    ),
                  ),
                ),
                content: ListView(
                  controller: controller,
                  children: [
                    SizedBox(
                      height: 1600,
                      child: CustomPaint(painter: _Stripes()),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      );
      await tester.runAsync(() async {
        await ui.FragmentProgram.fromAsset(
          'packages/jimi_liquid_glass/shaders/header_blur.frag',
        );
        await Future<void>.delayed(const Duration(milliseconds: 100));
      });
      await tester.pumpAndSettle();
      controller.jumpTo(140);
      await tester.pump();
      expect(find.byType(ProgressiveHeaderBlur), findsOneWidget);
      final data = (await tester.runAsync(() async {
        final image =
            await (capture.currentContext!.findRenderObject()!
                    as RenderRepaintBoundary)
                .toImage();
        try {
          return (await image.toByteData(
            format: ui.ImageByteFormat.rawRgba,
          ))!.buffer.asUint8List();
        } finally {
          image.dispose();
        }
      }))!;
      List<int> rgb(int x, int y) =>
          data.sublist((y * 240 + x) * 4, (y * 240 + x) * 4 + 3);
      double contrast(int y) {
        var total = 0.0;
        for (var x = 80; x < 176; x++) {
          total += (rgb(x, y)[0] - rgb(x + 4, y)[0]).abs();
        }
        return total / 96;
      }

      expect(rgb(10, 10), [255, 0, 0]);
      expect(contrast(35), lessThan(contrast(120) * .5));
      expect(contrast(82), greaterThan(contrast(35)));
      expect(contrast(120), greaterThan(70));
      for (var y = 36; y < 92; y++) {
        expect(
          contrast(y + 1),
          greaterThanOrEqualTo(contrast(y) - 2),
          reason: 'The fade must never sharpen then blur again at y=$y',
        );
      }
      // Blur averages the underlying blue ink, without tinting it white.
      final average = rgb(100, 35);
      expect(average[2], greaterThan(average[0] + 60));
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'heading blocks covered cards but keeps header actions and visible rows usable',
    (tester) async {
      var cards = 0, actions = 0;
      await tester.pumpWidget(
        MaterialApp(
          home: NativeHeaderViewport(
            header: SizedBox(
              height: 64,
              child: Align(
                alignment: Alignment.topRight,
                child: GestureDetector(
                  onTap: () => actions++,
                  behavior: HitTestBehavior.opaque,
                  child: const SizedBox(width: 48, height: 48),
                ),
              ),
            ),
            content: ListView(
              padding: EdgeInsets.zero,
              children: [
                for (var i = 0; i < 20; i++)
                  GestureDetector(
                    onTap: () => cards++,
                    behavior: HitTestBehavior.opaque,
                    child: const SizedBox(height: 80),
                  ),
              ],
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      await tester.tapAt(const Offset(30, 24));
      expect(cards, 0);
      await tester.tapAt(
        Offset(
          tester.getSize(find.byType(NativeHeaderViewport)).width - 24,
          24,
        ),
      );
      expect(actions, 1);
      await tester.tapAt(const Offset(30, 90));
      expect(cards, 1);
      await tester.drag(find.byType(ListView), const Offset(0, -180));
      await tester.pumpAndSettle();
      expect(
        tester.state<ScrollableState>(find.byType(Scrollable)).position.pixels,
        greaterThan(0),
      );
    },
  );

  testWidgets(
    'header fade keeps its local boundary in offset live and frozen scenes',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(240, 400);
      addTearDown(tester.view.reset);
      for (final frozen in [false, true]) {
        final capture = GlobalKey();
        final controller = ScrollController(initialScrollOffset: 140);
        await tester.pumpWidget(
          MaterialApp(
            home: RepaintBoundary(
              key: capture,
              child: Padding(
                padding: const EdgeInsets.only(top: 44),
                child: SceneSnapshot(
                  frozen: frozen,
                  child: ColoredBox(
                    color: const Color(0xff204080),
                    child: NativeHeaderViewport(
                      header: const SizedBox(height: 64),
                      content: ListView(
                        controller: controller,
                        children: [
                          SizedBox(
                            height: 1600,
                            child: CustomPaint(painter: _Stripes()),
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
        await tester.runAsync(() async {
          await ui.FragmentProgram.fromAsset(
            'packages/jimi_liquid_glass/shaders/header_blur.frag',
          );
          await Future<void>.delayed(const Duration(milliseconds: 100));
        });
        await tester.pumpAndSettle();
        final data = (await tester.runAsync(() async {
          final image =
              await (capture.currentContext!.findRenderObject()!
                      as RenderRepaintBoundary)
                  .toImage();
          try {
            return (await image.toByteData(
              format: ui.ImageByteFormat.rawRgba,
            ))!.buffer.asUint8List();
          } finally {
            image.dispose();
          }
        }))!;
        double contrast(int localY) {
          var total = 0.0;
          for (var x = 80; x < 176; x++) {
            final p = ((localY + 44) * 240 + x) * 4;
            total += (data[p] - data[p + 16]).abs();
          }
          return total / 96;
        }

        expect(contrast(35), lessThan(10), reason: 'frozen=$frozen');
        expect(
          contrast(84),
          greaterThan(70),
          reason: 'fade must end below local title, frozen=$frozen',
        );
        expect(contrast(120), greaterThan(70));
        await tester.pumpWidget(const SizedBox.shrink());
        controller.dispose();
      }
    },
  );
}
