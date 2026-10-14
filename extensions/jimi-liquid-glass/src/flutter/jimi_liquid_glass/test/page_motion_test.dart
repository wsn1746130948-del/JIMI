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
      expect(backend.data.single, {'opened': true});
      final state = tester.state<NativeLiquidPageFrameState>(
        find.byType(NativeLiquidPageFrame),
      );
      frame.updateProperties({'opened': false}, python: false, notify: true);
      await tester.pumpAndSettle();
      expect(backend.events, ['501:settled', '501:settled']);
      expect(backend.data.last, {'opened': false});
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
