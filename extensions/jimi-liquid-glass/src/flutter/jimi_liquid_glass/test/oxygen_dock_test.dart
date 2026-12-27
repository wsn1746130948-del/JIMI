import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/oxygen_dock.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart';
import 'package:jimi_liquid_glass/src/liquid_tabs.dart';
import 'package:jimi_liquid_glass/src/primary_navigation_gate.dart';

class _PagePaintCounter extends CustomPainter {
  int paints = 0;

  @override
  void paint(Canvas canvas, Size size) {
    paints++;
    canvas.drawRect(Offset.zero & size, Paint()..color = Colors.orange);
  }

  @override
  bool shouldRepaint(_PagePaintCounter oldDelegate) => false;
}

void main() {
  testWidgets('dock layers reuse geometry until the next spring tick', (
    tester,
  ) async {
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        bottomNavigationBar: SizedBox(
          height: 64,
          child: OxygenDockView(
            index: 0,
            liquid: true,
            dark: false,
            accent: Colors.blue,
            onChange: (_) {},
          ),
        ),
      ),
    ));
    await tester.pumpAndSettle();
    final track = find.byType(NativeLiquidTabs);
    final dynamic state = tester.state(track);
    final layers = [
      for (final id in ['base', 'blue-map', 'lens'])
        tester.renderObject(find.byKey(ValueKey('liquid-tabs-$id'))),
    ];
    final box = tester.getRect(track);
    await tester.tapAt(Offset(box.right - box.width / 10, box.center.dy));
    await tester.pump();
    final before = state.debugGeometryBuildCount as int;
    final positions = <double>{};
    for (var i = 0; i < 24; i++) {
      await tester.pump(const Duration(microseconds: 8333));
      // Reproduce the screen-coordinate queries from independently painting
      // glass layers without requiring Impeller on the development machine.
      for (final layer in layers) {
        final matrix = layer.getTransformTo(null);
        if (layer == layers.last) positions.add(matrix.entry(0, 3));
      }
    }
    final builds = state.debugGeometryBuildCount - before;
    debugPrint('OXYGEN_GEOMETRY frames=24 snapshots=$builds');
    expect(positions.length, greaterThan(12));
    expect(builds, lessThanOrEqualTo(24));
    await tester.pumpAndSettle();
    // Even at rest, a width change must invalidate the retained transforms.
    addTearDown(tester.view.resetPhysicalSize);
    tester.view.physicalSize = tester.view.physicalSize * .8;
    await tester.pumpAndSettle();
    expect(identical(tester.state(track), state), isTrue);
    final resized = tester.getSize(track).width;
    expect(resized, lessThan(box.width));
    expect(state.debugLensBounds.right, closeTo(resized - 4, .5));
  });

  testWidgets('Oxygen tap and host echo retain the live glass and glyphs', (
    tester,
  ) async {
    expect((await tester.runAsync(LiquidProgram.capabilities))?['available'], isTrue);
    final selected = ValueNotifier(0);
    addTearDown(selected.dispose);
    final changes = <int>[];
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        bottomNavigationBar: SizedBox(
          height: 64,
          child: ValueListenableBuilder<int>(
            valueListenable: selected,
            builder: (_, index, _) => OxygenDockView(
              index: index,
              liquid: true,
              dark: false,
              accent: Colors.blue,
              onChange: changes.add,
            ),
          ),
        ),
      ),
    ));
    await tester.pumpAndSettle();
    final track = find.byType(NativeLiquidTabs);
    final dynamic state = tester.state(track);
    final int builds = state.debugMotionBuildCount;
    final surfaces = tester.allRenderObjects.whereType<RenderLiquidSurface>().toSet();
    expect(surfaces, hasLength(3));
    int updates() => surfaces.fold(0, (sum, s) => sum + s.debugWidgetUpdateCount);
    final initialUpdates = updates();
    final base = tester.renderObject<RenderLiquidSurface>(
      find.byKey(const ValueKey('liquid-tabs-base')),
    );
    final lens = tester.renderObject<RenderLiquidSurface>(
      find.byKey(const ValueKey('liquid-tabs-lens')),
    );
    final rect = tester.getRect(track);
    await tester.tapAt(Offset(rect.right - rect.width / 10, rect.center.dy));
    await tester.pump();
    expect(changes, [4]);
    selected.value = 4; // Flet sends back the newly selected index.
    await tester.pump(const Duration(microseconds: 8333));
    final initialBase = base.debugPaintCount;
    final initialLens = lens.debugPaintCount;
    final edgePaints = Set<Paint>.identity();
    final lensHighlights = <double>{};
    var sawLiveDispersion = false;
    for (var i = 0; i < 110 && state.debugHasActiveMotion; i++) {
      await tester.pump(const Duration(microseconds: 8333));
      for (final surface in surfaces) {
        final edge = surface.debugEdgePaint;
        if (edge != null) edgePaints.add(edge);
      }
      lensHighlights.add(lens.debugSettings.highlight);
      if (lens.debugLensShaderActive && lens.debugSettings.dispersion) {
        sawLiveDispersion = true;
        expect(base.debugLensShaderActive, isTrue);
      }
    }
    expect(state.debugHasActiveMotion, isFalse);
    final basePaints = base.debugPaintCount - initialBase;
    final lensPaints = lens.debugPaintCount - initialLens;
    final trackBuilds = state.debugMotionBuildCount - builds;
    final surfaceUpdates = updates() - initialUpdates;
    debugPrint('OXYGEN_FAR_TAP track_builds=$trackBuilds surface_updates=$surfaceUpdates '
        'base_paints=$basePaints lens_paints=$lensPaints '
        'edge_paints=${edgePaints.length} highlights=${lensHighlights.length}');
    expect(lensHighlights.length, greaterThan(10));
    expect(edgePaints, hasLength(3),
        reason: 'Each surface can vary highlight alpha on one stroke paint.');
    expect(sawLiveDispersion, isTrue);
    expect(trackBuilds, 0);
    expect(surfaceUpdates, 0);
    expect(basePaints, lessThan(lensPaints));
    expect(base.debugHasBackdropFilter, isTrue);
    expect(base.debugSettings.lensHeight, 24);
    expect(state.debugSelectedIndex, 4);
    expect(tester.getSemantics(find.bySemanticsLabel('我的')).flagsCollection.isSelected,
        ui.Tristate.isTrue);
    selected.value = 2; // A different external selection must still take effect.
    await tester.pumpAndSettle();
    expect(state.debugSelectedIndex, 2);
    expect(base.debugHasBackdropFilter, isFalse);
    expect(changes, [4]);
  });

  for (final liquid in [false, true]) {
    testWidgets('a tap on the current search tab returns to its panels (liquid=$liquid)', (tester) async {
      final changes = <int>[];
      await tester.pumpWidget(MaterialApp(home: Scaffold(
        bottomNavigationBar: SizedBox(height: 64, child: OxygenDockView(
          index: 1, liquid: liquid, dark: false, accent: Colors.blue, onChange: changes.add,
        )),
      )));
      await tester.pumpAndSettle();
      final target = liquid
          ? tester.getRect(find.byType(NativeLiquidTabs))
          : tester.getRect(find.text('搜索'));
      await tester.tapAt(liquid
          ? Offset(target.left + target.width * .3, target.center.dy)
          : target.center);
      await tester.pumpAndSettle();
      expect(changes, [1]);
    });
  }

  testWidgets('liquid dock and page ignore taps until the chosen page settles', (tester) async {
    final changes = <int>[];
    var pageTaps = 0;
    final button = GlobalKey();
    await tester.pumpWidget(MaterialApp(home: PrimaryNavigationGate(
      enabled: true,
      child: Scaffold(
        body: Center(child: TextButton(key: button, onPressed: () => pageTaps++, child: const Text('页面'))),
        bottomNavigationBar: SizedBox(height: 64, child: OxygenDockView(
          index: 2, liquid: true, dark: false, accent: Colors.blue, onChange: changes.add,
        )),
      ),
    )));
    await tester.pumpAndSettle();
    Future<void> tapTab(int index) {
      final track = tester.getRect(find.byType(NativeLiquidTabs));
      return tester.tapAt(Offset(track.left + track.width * (index + .5) / 5, track.center.dy));
    }
    await tapTab(3);
    await tester.pump();
    expect(changes, [3]);
    await tester.tap(find.byKey(button), warnIfMissed: false);
    const PrimaryNavigationMotion(2, moving: false).dispatch(button.currentContext!);
    await tester.pump();
    await tapTab(4);
    expect(changes, [3]);
    expect(pageTaps, 0);
    const PrimaryNavigationMotion(3, moving: false).dispatch(button.currentContext!);
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(button));
    expect(pageTaps, 1);
    await tapTab(4);
    await tester.pump();
    expect(changes, [3, 4]);
    // Older shells may never acknowledge. Input is still recovered.
    await tester.pump(const Duration(milliseconds: 1201));
    await tester.pump();
    await tester.tap(find.byKey(button));
    expect(pageTaps, 2);
  });

  testWidgets('dock drops interrupted taps and accepts input once landed', (
    tester,
  ) async {
    final changes = <int>[];
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          bottomNavigationBar: SizedBox(
            height: 64,
            child: OxygenDockView(
              index: 2,
              liquid: false,
              dark: false,
              accent: Colors.blue,
              onChange: changes.add,
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('聊天'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 90));
    await tester.tap(find.text('我的'), warnIfMissed: false);
    expect(changes, [3]);
    await tester.pumpAndSettle();
    await tester.tap(find.text('我的'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('首页'));
    await tester.pumpAndSettle();
    expect(changes, [3, 4, 2]);
  });

  testWidgets('classic press highlight fits the selected button in both dock positions', (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          bottomNavigationBar: SizedBox(
            height: 64,
            child: OxygenDockView(
              index: 2,
              style: 'legacy',
              liquid: false,
              dark: false,
              accent: Colors.blue,
              onChange: (_) {},
            ),
          ),
        ),
      ),
    );
    final indicator = find.descendant(
      of: find.byType(AnimatedAlign),
      matching: find.byType(DecoratedBox),
    );
    void expectAlignedWith(String label) {
      final button = find.ancestor(of: find.text(label), matching: find.byType(InkWell));
      final bounds = tester.getRect(button);
      final pill = tester.getRect(indicator);
      expect(bounds.left, closeTo(pill.left, 0.001));
      expect(bounds.top, closeTo(pill.top, 0.001));
      expect(bounds.size.width, closeTo(pill.width, 0.001));
      expect(bounds.size.height, closeTo(pill.height, 0.001));
      final decoration = tester.widget<DecoratedBox>(indicator).decoration as BoxDecoration;
      expect(tester.widget<InkWell>(button).borderRadius, decoration.borderRadius);
    }

    expectAlignedWith('首页');
    await tester.tap(find.text('我的'));
    await tester.pumpAndSettle();
    expectAlignedWith('我的');
  });

  testWidgets('liquid morph retains track and real-size glyph layout', (
    tester,
  ) async {
    final changes = <int>[];
    final page = _PagePaintCounter();
    await tester.pumpWidget(
      MaterialApp(
        home: Stack(
          children: [
            Positioned.fill(child: CustomPaint(painter: page)),
            Positioned(
              left: 0,
              right: 0,
              bottom: 0,
              height: 64,
              child: OxygenDockView(
                index: 2,
                liquid: true,
                dark: false,
                accent: Colors.blue,
                onChange: changes.add,
              ),
            ),
          ],
        ),
      ),
    );
    await tester.pumpAndSettle();
    final track = find.byType(NativeLiquidTabs);
    LiquidSettings material(String key) => tester
        .widget<LiquidSurface>(find.byKey(ValueKey(key)))
        .paintSettings!();
    const base = 'liquid-tabs-base';
    const highlight = 'liquid-tabs-blue-map';
    for (final surface in [base, highlight]) {
      expect(material(surface).blurRadius, 0);
      expect(material(surface).saturation, 1);
    }
    final dynamic state = tester.state(track);
    final originalSize = tester.getSize(track);
    expect(originalSize.height, 50);
    expect(tester.widget<NativeLiquidTabs>(track).iconSize, 21);
    expect(find.byType(FittedBox), findsNothing);
    final box = tester.getRect(track);
    await tester.tapAt(Offset(box.left + box.width * .7, box.center.dy));
    expect(changes, isEmpty); // Destination work waits for the response frame.
    await tester.pump();
    expect(changes, [3]);
    final layouts = state.debugTrackLayoutCount as int;
    final pagePaints = page.paints;
    final neutralTrack = find.byKey(const ValueKey('liquid-tabs-base'));
    final neutralLayers = find.descendant(
      of: neutralTrack,
      matching: find.byType(RepaintBoundary),
    );
    var dockRebuilds = 0;
    final previous = debugOnRebuildDirtyWidget;
    debugOnRebuildDirtyWidget = (element, builtOnce) {
      previous?.call(element, builtOnce);
      if (element.findAncestorWidgetOfExactType<OxygenDockView>() != null) {
        dockRebuilds++;
      }
    };
    addTearDown(() => debugOnRebuildDirtyWidget = previous);
    for (var frame = 0; frame < 28; frame++) {
      await tester.pump(const Duration(microseconds: 8333));
      expect(identical(tester.state(track), state), isTrue);
      expect(tester.getSize(track), originalSize);
      expect(state.debugTrackLayoutCount, layouts);
      expect(page.paints, pagePaints);
      expect(material(base).blurRadius, 8);
      expect(material(highlight).blurRadius, 8);
    }
    expect(material(base).lensAmount, 24);
    debugOnRebuildDirtyWidget = previous;
    debugPrint('OXYGEN_DOCK_LIFT frames=28 subtree_rebuilds=$dockRebuilds '
        'neutral_layers=${neutralLayers.evaluate().length}');
    expect(dockRebuilds, 0, reason: 'Dock motion should only repaint');
    expect(neutralLayers, findsOneWidget);
    await tester.pumpAndSettle();
    final raised = tester.getRect(track);
    expect(raised.top, closeTo(box.top - 8, .001));
    await tester.tapAt(
      Offset(raised.left + raised.width * .5, raised.center.dy),
    );
    await tester.pumpAndSettle();
    expect(changes, [3, 2]);
    expect(identical(tester.state(track), state), isTrue);
    expect(tester.getSize(track), originalSize);
    for (final surface in [base, highlight]) {
      expect(material(surface).blurRadius, 0);
      expect(material(surface).saturation, 1);
    }
  });
}
