// 测试阅读说明：本文件覆盖“page_motion_test”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flet/flet.dart';
import 'package:provider/provider.dart';
import 'flet_projection_test.dart' show OfflineBackend;
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/liquid_page_frame.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart';
import 'performance_test.dart' show sample;

void main() {
  testWidgets(
    'custom wallpaper fills entry gaps and return veil without theme flashes',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(390, 844);
      addTearDown(tester.view.reset);
      final capture = GlobalKey();
      final page = GlobalKey<NativeLiquidPageFrameState>();
      Widget scene(bool opened) => MaterialApp(
        home: RepaintBoundary(
          key: capture,
          child: Stack(
            fit: StackFit.expand,
            children: [
              const ColoredBox(color: Color(0xff2040c0)),
              NativeLiquidPageFrame(
                key: page,
                opened: opened,
                source: const EdgeInsets.fromLTRB(.05, .2, .05, .7),
                color: Colors.white,
                backgroundColors: const [
                  Colors.white,
                  Colors.white,
                  Colors.white,
                  Colors.white,
                ],
                background: const ColoredBox(color: Color(0xff20b060)),
                onSettled: (_) {},
                child: const ColoredBox(color: Color(0xffc02020)),
              ),
            ],
          ),
        ),
      );
      await tester.pumpWidget(scene(true));
      await tester.pump();
      final render = tester.allRenderObjects
          .whereType<RenderLiquidPageFrame>()
          .toSet()
          .single;
      expect(render.hasBackground, true);
      expect(
        await sample(tester, capture, 45, 190),
        [32, 176, 96, 255],
        reason:
            'entry gap uses the actual target wallpaper, never the default gradient',
      );
      final layouts = render.debugLayoutCount;
      for (var frame = 0; frame < 8; frame++) {
        await tester.pump(const Duration(microseconds: 8333));
        expect(render.debugLayoutCount, layouts);
      }
      await tester.pumpAndSettle();
      await tester.pumpWidget(scene(false));
      await tester.pump(const Duration(milliseconds: 260));
      expect(render.returnVeil, greaterThan(.8));
      final point = render.frame.center;
      final closing = await sample(
        tester,
        capture,
        point.dx.round(),
        point.dy.round(),
      );
      expect(
        closing[1],
        greaterThan(closing[0] * 2),
        reason:
            'the same return clock reveals wallpaper instead of a white or default-color veil',
      );
      expect(closing.take(3).every((channel) => channel > 220), false);
      await tester.pumpAndSettle();
      expect(
        await sample(tester, capture, 45, 190),
        [32, 64, 192, 255],
        reason: 'completed return reveals the original source page normally',
      );
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'early wide source frame fills its letterbox with the viewport theme gradient',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(390, 844);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      const colors = [
        Color(0xff263448),
        Color(0xff547aa3),
        Color(0xff759274),
        Color(0xffb58b87),
      ];
      const gradient = LinearGradient(
        begin: Alignment.topLeft,
        end: Alignment.bottomRight,
        colors: colors,
        stops: [0, .34, .70, 1],
      );
      final capture = GlobalKey();
      Widget scene(bool framed) => MaterialApp(
        home: RepaintBoundary(
          key: capture,
          child: Stack(
            fit: StackFit.expand,
            children: [
              const DecoratedBox(decoration: BoxDecoration(gradient: gradient)),
              if (framed)
                NativeLiquidPageFrame(
                  source: const EdgeInsets.fromLTRB(.05, .2, .05, .7),
                  color: Colors.white,
                  backgroundColors: colors,
                  onSettled: (_) {},
                  child: const ColoredBox(color: Colors.red),
                ),
            ],
          ),
        ),
      );
      const points = [Offset(45, 190), Offset(345, 230)];
      await tester.pumpWidget(scene(false));
      final expected = <List<int>>[];
      for (final point in points) {
        expected.add(
          await sample(tester, capture, point.dx.toInt(), point.dy.toInt()),
        );
      }
      await tester.pumpWidget(scene(true));
      await tester.pump();
      final render = tester.allRenderObjects
          .whereType<RenderLiquidPageFrame>()
          .toSet()
          .single;
      expect(render.progress, 0);
      final miniature = MatrixUtils.transformRect(
        render.pageTransform,
        Offset.zero & render.targetRect.size,
      );
      for (var index = 0; index < points.length; index++) {
        final point = points[index];
        expect(render.frame.contains(point), true);
        expect(miniature.contains(point), false);
        final actual = await sample(
          tester,
          capture,
          point.dx.toInt(),
          point.dy.toInt(),
        );
        for (var channel = 0; channel < 4; channel++) {
          expect(actual[channel], closeTo(expected[index][channel], 1));
        }
        expect(
          actual.take(3).any((value) => value < 240),
          true,
          reason: 'the letterbox must not flash as the old flat white fill',
        );
      }
      final layouts = render.debugLayoutCount;
      for (var frame = 0; frame < 8; frame++) {
        await tester.pump(const Duration(microseconds: 8333));
        expect(render.debugLayoutCount, layouts);
      }
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
    },
  );
  testWidgets(
    'late return blurs and covers contents before revealing the source card',
    (tester) async {
      final capture = GlobalKey();
      final page = GlobalKey<NativeLiquidPageFrameState>();
      Widget scene(bool opened) => MaterialApp(
        home: RepaintBoundary(
          key: capture,
          child: Stack(
            fit: StackFit.expand,
            children: [
              const ColoredBox(color: Color(0xff2abf70)),
              NativeLiquidPageFrame(
                key: page,
                opened: opened,
                animateEntry: false,
                source: const EdgeInsets.fromLTRB(.1, .2, .1, .7),
                color: Colors.white,
                onSettled: (_) {},
                child: const ColoredBox(color: Colors.red),
              ),
            ],
          ),
        ),
      );
      await tester.pumpWidget(scene(true));
      await tester.pumpAndSettle();
      final render = tester.allRenderObjects
          .whereType<RenderLiquidPageFrame>()
          .toSet()
          .single;
      await tester.pumpWidget(scene(false));
      await tester.pump(const Duration(milliseconds: 100));
      final layouts = render.debugLayoutCount;
      expect(render.returnBlur, 0);
      expect(render.returnVeil, 0);
      expect(render.returnHandover, 0);
      await tester.pump(const Duration(milliseconds: 120));
      expect(render.returnBlur, greaterThan(0));
      expect(render.returnVeil, greaterThan(0));
      final layers = <Layer>[];
      void collectLayers(Layer layer) {
        layers.add(layer);
        if (layer is ContainerLayer) {
          for (
            var child = layer.firstChild;
            child != null;
            child = child.nextSibling
          ) {
            collectLayers(child);
          }
        }
      }

      collectLayers(
        (capture.currentContext!.findRenderObject() as RenderRepaintBoundary)
            .debugLayer!,
      );
      expect(
        layers.whereType<ImageFilterLayer>().any(
          (layer) => layer.imageFilter != null,
        ),
        true,
        reason: 'the blurred pixels must actually use a native image filter',
      );
      final firstVeil = render.returnVeil;
      await tester.pump(const Duration(milliseconds: 85));
      expect(render.returnVeil, greaterThan(firstVeil));
      expect(render.returnHandover, greaterThan(0));
      final center = render.sourceRect.center;
      final arriving = await sample(
        tester,
        capture,
        center.dx.round(),
        center.dy.round(),
      );
      expect(
        arriving[1],
        greaterThan(arriving[0]),
        reason: 'actual green card is already visible before removal',
      );
      expect(
        render.debugLayoutCount,
        layouts,
        reason: 'blur must not relayout the page',
      );
      await tester.pumpAndSettle();
      expect(render.retired, true);
      expect(
        await sample(tester, capture, center.dx.round(), center.dy.round()),
        [42, 191, 112, 255],
      );
      await tester.pumpWidget(scene(true));
      expect(render.returnBlur, 0);
      expect(render.returnVeil, 0);
      expect(render.returnHandover, 0);
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
    },
  );
  testWidgets(
    'closed miniature retires locally while host removal is delayed',
    (tester) async {
      final events = <bool>[];
      final key = GlobalKey<NativeLiquidPageFrameState>();
      Widget scene(bool opened) => MaterialApp(
        home: NativeLiquidPageFrame(
          key: key,
          opened: opened,
          source: const EdgeInsets.fromLTRB(.1, .2, .1, .7),
          color: Colors.white,
          onSettled: events.add,
          child: const Text('Secondary'),
        ),
      );
      await tester.pumpWidget(scene(true));
      await tester.pumpAndSettle();
      final render = tester.allRenderObjects
          .whereType<RenderLiquidPageFrame>()
          .toSet()
          .single;
      await tester.pumpWidget(scene(false));
      await tester.pumpAndSettle();
      expect(events, [true, false]);
      expect(render.retired, true);
      expect(
        render.hitTest(BoxHitTestResult(), position: const Offset(40, 40)),
        false,
      );
      final children = <RenderObject>[];
      render.visitChildrenForSemantics(children.add);
      expect(children, isEmpty);
      expect(key.currentState!.debugSnapshotting, false);
      // A late host patch must not resurrect the thumbnail.
      await tester.pump(const Duration(seconds: 3));
      await tester.pumpWidget(scene(false));
      expect(render.retired, true);
      await tester.pumpWidget(scene(true));
      expect(render.retired, false);
      await tester.pumpAndSettle();
      expect(events, [true, false, true]);
      expect(tester.takeException(), isNull);
    },
  );
  testWidgets(
    'Flet page control reports settled endpoints and retains content on close',
    (tester) async {
      final backend = OfflineBackend();
      final frame = Control(
        id: 501,
        type: 'JimiLiquidPageFrame',
        backend: backend,
        properties: {
          'on_settled': true,
          'source_left': .05,
          'source_top': .2,
          'source_right': .05,
          'source_bottom': .7,
          'background_colors': ['#FAFAFA', '#DCEEFF', '#E9E4FA', '#F3FBFC'],
        },
      );
      final text = Control(
        id: 502,
        type: 'Text',
        backend: backend,
        parent: frame,
        properties: {'value': 'Retained Flet page'},
      );
      frame.properties['content'] = text;
      backend.controlsIndex.set(frame.id, frame);
      backend.controlsIndex.set(text.id, text);
      await tester.pumpWidget(
        ChangeNotifierProvider<FletBackend>.value(
          value: backend,
          child: MaterialApp(home: ControlWidget(control: frame)),
        ),
      );
      await tester.pumpAndSettle();
      expect(backend.events, ['501:settled']);
      expect(backend.data.single, {'opened': true, 'motion_epoch': 0});
      expect(
        tester
            .widget<NativeLiquidPageFrame>(find.byType(NativeLiquidPageFrame))
            .backgroundColors,
        const [
          Color(0xfffafafa),
          Color(0xffdceeff),
          Color(0xffe9e4fa),
          Color(0xfff3fbfc),
        ],
      );
      final state = tester.state<NativeLiquidPageFrameState>(
        find.byType(NativeLiquidPageFrame),
      );
      frame.updateProperties({'opened': false}, python: false, notify: true);
      await tester.pumpAndSettle();
      expect(backend.events, ['501:settled', '501:settled']);
      expect(backend.data.last, {'opened': false, 'motion_epoch': 0});
      expect(
        identical(state, tester.state(find.byType(NativeLiquidPageFrame))),
        true,
      );
      expect(find.text('Retained Flet page'), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
      backend.dispose();
    },
  );
  testWidgets(
    'page motion retains full-size layout and live glass at 120Hz steps',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(390, 844);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      expect(
        (await tester.runAsync(LiquidProgram.capabilities))?['available'],
        true,
      );
      final key = GlobalKey<NativeLiquidPageFrameState>();
      final settled = <bool>[];
      var builds = 0;
      var taps = 0;
      Widget scene(bool opened) => MaterialApp(
        home: NativeLiquidPageFrame(
          key: key,
          opened: opened,
          source: const EdgeInsets.fromLTRB(.05, .18, .05, .73),
          color: const Color(0xffeeeeee),
          onSettled: settled.add,
          child: Builder(
            builder: (_) {
              builds++;
              return Stack(
                children: [
                  const Positioned.fill(
                    child: DecoratedBox(
                      decoration: BoxDecoration(
                        gradient: LinearGradient(
                          colors: [Colors.blue, Colors.pink],
                        ),
                      ),
                    ),
                  ),
                  Positioned(
                    top: 80,
                    left: 30,
                    width: 300,
                    height: 80,
                    child: LiquidSurface(
                      settings: const LiquidSettings(),
                      borderRadius: BorderRadius.circular(24),
                      child: GestureDetector(
                        onTap: () => taps++,
                        child: const ColoredBox(color: Color(0x22000000)),
                      ),
                    ),
                  ),
                  const Positioned(
                    top: 180,
                    left: 30,
                    child: Text('Retained content'),
                  ),
                ],
              );
            },
          ),
        ),
      );
      await tester.pumpWidget(scene(true));
      await tester.pump();
      final render = tester.allRenderObjects
          .whereType<RenderLiquidPageFrame>()
          .toSet()
          .single;
      final layouts = render.debugLayoutCount;
      final initialBuilds = builds;
      final glass = tester.allRenderObjects
          .whereType<RenderLiquidSurface>()
          .toSet()
          .single;
      final firstTransform = glass.getTransformTo(null).clone();
      for (var i = 0; i < 72; i++) {
        await tester.pump(const Duration(microseconds: 8333));
        expect(render.debugLayoutCount, layouts);
        expect(builds, initialBuilds);
        expect(render.frame.left, greaterThanOrEqualTo(0));
        expect(render.frame.right, lessThanOrEqualTo(390));
      }
      await tester.pumpAndSettle();
      expect(settled, [true]);
      expect(render.frame, const Rect.fromLTWH(0, 0, 390, 844));
      expect(glass.getTransformTo(null), isNot(firstTransform));
      expect(glass.debugHasBackdropFilter, true);
      expect(
        identical(
          glass,
          tester.allRenderObjects
              .whereType<RenderLiquidSurface>()
              .toSet()
              .single,
        ),
        true,
      );
      await tester.tapAt(const Offset(100, 120));
      expect(taps, 1);
      await tester.pumpWidget(scene(false));
      final closeLayouts = render.debugLayoutCount;
      for (var i = 0; i < 72; i++) {
        await tester.pump(const Duration(microseconds: 8333));
        expect(render.debugLayoutCount, closeLayouts);
      }
      await tester.pumpAndSettle();
      expect(settled, [true, false]);
      expect(render.progress, 0);
      expect(render.frame, render.sourceRect);
      await tester.pumpWidget(const SizedBox());
      expect(LiquidTransformClock.debugListenerCount, 0);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'rapid reverse is continuous, resize is bounded, disposal cancels completion',
    (tester) async {
      final key = GlobalKey<NativeLiquidPageFrameState>();
      final events = <bool>[];
      Widget scene(bool opened) => MaterialApp(
        home: NativeLiquidPageFrame(
          key: key,
          opened: opened,
          color: Colors.white,
          onSettled: events.add,
          source: const EdgeInsets.fromLTRB(.1, .2, .1, .7),
          child: const Text('Page'),
        ),
      );
      await tester.pumpWidget(scene(true));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      final before = key.currentState!.debugProgress;
      await tester.pumpWidget(scene(false));
      expect(key.currentState!.debugProgress, closeTo(before, 0.000001));
      await tester.pump(const Duration(milliseconds: 40));
      await tester.pumpWidget(scene(true));
      await tester.pumpAndSettle();
      expect(events, [true]);
      tester.view.physicalSize = const Size(844, 390);
      addTearDown(tester.view.resetPhysicalSize);
      await tester.pump();
      final render = tester.allRenderObjects
          .whereType<RenderLiquidPageFrame>()
          .toSet()
          .single;
      expect(render.frame, Offset.zero & render.size);
      await tester.pumpWidget(scene(false));
      await tester.pump(const Duration(milliseconds: 50));
      await tester.pumpWidget(const SizedBox());
      await tester.pump(const Duration(seconds: 1));
      expect(events, [true]);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('coalesced close-reopen-close uses the newest motion epoch', (
    tester,
  ) async {
    final frame = GlobalKey<NativeLiquidPageFrameState>();
    final events = <String>[];
    Widget scene(bool opened, int epoch) => MaterialApp(
      home: NativeLiquidPageFrame(
        key: frame,
        opened: opened,
        motionEpoch: epoch,
        color: Colors.white,
        source: const EdgeInsets.fromLTRB(.1, .2, .1, .7),
        onSettled: (value) => events.add('$epoch:$value'),
        child: const Text('page'),
      ),
    );
    await tester.pumpWidget(scene(true, 0));
    await tester.pumpAndSettle();
    await tester.pumpWidget(scene(false, 1));
    await tester.pump(const Duration(milliseconds: 50));
    final progress = frame.currentState!.debugProgress;
    await tester.pumpWidget(scene(false, 3));
    expect(frame.currentState!.debugProgress, closeTo(progress, .000001));
    await tester.pumpAndSettle();
    expect(events, ['0:true', '3:false']);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'reduced motion reaches exact endpoints and keeps content mounted',
    (tester) async {
      final key = GlobalKey<NativeLiquidPageFrameState>();
      final events = <bool>[];
      Widget scene(bool opened) => MaterialApp(
        home: MediaQuery(
          data: const MediaQueryData(disableAnimations: true),
          child: NativeLiquidPageFrame(
            key: key,
            opened: opened,
            color: Colors.white,
            onSettled: events.add,
            source: EdgeInsets.zero,
            child: const Text('Page'),
          ),
        ),
      );
      await tester.pumpWidget(scene(true));
      await tester.pump();
      expect(key.currentState!.debugProgress, 1);
      await tester.pumpWidget(scene(false));
      await tester.pump();
      expect(key.currentState!.debugProgress, 0);
      expect(events, [true, false]);
      expect(find.text('Page'), findsOneWidget);
    },
  );
}
