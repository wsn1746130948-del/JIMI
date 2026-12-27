// 测试阅读说明：本文件覆盖“performance_test”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:ui' as ui;
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart'
    show RenderLiquidSurface, LiquidTransformClock, LiquidMotionScope;

Future<List<int>> sample(
  WidgetTester tester,
  GlobalKey key,
  int x,
  int y,
) async => (await tester.runAsync(() async {
  final render =
      key.currentContext!.findRenderObject() as RenderRepaintBoundary;
  final image = await render.toImage(pixelRatio: 1);
  final data = (await image.toByteData(format: ui.ImageByteFormat.rawRgba))!;
  final width = image.width;
  image.dispose();
  return List.generate(4, (i) => data.getUint8((y * width + x) * 4 + i));
}))!;

Future<List<int>> pixels(WidgetTester tester, GlobalKey key) async =>
    (await tester.runAsync(() async {
      final render =
          key.currentContext!.findRenderObject() as RenderRepaintBoundary;
      final image = await render.toImage(pixelRatio: 1);
      final data = (await image.toByteData(
        format: ui.ImageByteFormat.rawRgba,
      ))!;
      final result = data.buffer.asUint8List().toList();
      image.dispose();
      return result;
    }))!;

void main() {
  testWidgets('inset animation does not rebuild retained optical surfaces', (tester) async {
    expect((await tester.runAsync(() => LiquidProgram.capabilities()))?['available'], true);
    final metrics = ValueNotifier(const MediaQueryData());
    addTearDown(metrics.dispose);
    await tester.pumpWidget(ValueListenableBuilder<MediaQueryData>(
      valueListenable: metrics,
      child: const Row(textDirection: TextDirection.ltr, children: [
        LiquidSurface(child: SizedBox.square(dimension: 32)),
        LiquidSurface(advancedMaterial: true, child: SizedBox.square(dimension: 32)),
      ]),
      builder: (_, data, child) => MediaQuery(data: data, child: child!),
    ));
    await tester.pump();
    final builds = <bool>[];
    final previous = debugOnRebuildDirtyWidget;
    debugOnRebuildDirtyWidget = (element, builtOnce) {
      previous?.call(element, builtOnce);
      final widget = element.widget;
      if (widget is LiquidSurface) builds.add(widget.advancedMaterial);
    };
    addTearDown(() => debugOnRebuildDirtyWidget = previous);
    for (final inset in [40.0, 90.0, 180.0, 90.0, 40.0, 0.0]) {
      metrics.value = metrics.value.copyWith(viewInsets: EdgeInsets.only(bottom: inset));
      await tester.pump();
    }
    expect(builds, isEmpty);
    metrics.value = metrics.value.copyWith(highContrast: true);
    await tester.pump();
    expect(builds, [true]);
    builds.clear();
    metrics.value = metrics.value.copyWith(devicePixelRatio: 2);
    await tester.pump();
    expect(builds, unorderedEquals([false, true]));
  });

  testWidgets('zero optics matches identity shader pixels and restores live lens', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(300, 240);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    expect(
      (await tester.runAsync(() => LiquidProgram.capabilities()))?['available'],
      true,
    );
    final key = GlobalKey();
    const radius = BorderRadius.all(Radius.circular(28));
    const rect = Rect.fromLTWH(40, 40, 160, 80);
    Future<void> mount(
      Widget child, {
      Color color = const Color(0xffed374b),
    }) async {
      await tester.pumpWidget(
        MaterialApp(
          home: RepaintBoundary(
            key: key,
            child: Stack(
              children: [
                Positioned.fill(
                  child: DecoratedBox(
                    decoration: BoxDecoration(
                      gradient: LinearGradient(
                        colors: [
                          color,
                          const Color(0xff35becf),
                          const Color(0xffffb923),
                        ],
                      ),
                    ),
                  ),
                ),
                Positioned(
                  left: rect.left,
                  top: rect.top,
                  width: rect.width,
                  height: rect.height,
                  child: child,
                ),
              ],
            ),
          ),
        ),
      );
      await tester.pump();
    }

    for (final settings in const [
      LiquidSettings(lensHeight: 0, lensAmount: 24, highlight: 0),
      LiquidSettings(lensHeight: 24, lensAmount: 0, highlight: 0),
      LiquidSettings(lensHeight: 24, lensAmount: -14, highlight: 0),
      LiquidSettings(
        blurRadius: 0,
        saturation: 1,
        lensHeight: 0,
        lensAmount: 0,
        highlight: 0,
      ),
    ]) {
      await mount(
        LiquidSurface(
          settings: settings,
          borderRadius: radius,
          child: const SizedBox.expand(),
        ),
      );
      final surface = tester.allRenderObjects
          .whereType<RenderLiquidSurface>()
          .toSet()
          .single;
      expect(surface.debugLensShaderActive, false);
      expect(surface.debugHasBackdropFilter, surface.debugInputFilter != null);
      final optimized = await pixels(tester, key);
      final shader = LiquidProgram.readyProgram!.fragmentShader();
      LiquidProgram.setUniforms(
        shader,
        rect: rect,
        radii: radius,
        pixelScale: 1,
        settings: settings,
      );
      ui.ImageFilter referenceFilter = ui.ImageFilter.shader(shader);
      if (surface.debugInputFilter != null) {
        referenceFilter = ui.ImageFilter.compose(
          outer: referenceFilter,
          inner: surface.debugInputFilter!,
        );
      }
      await mount(
        ClipRRect(
          borderRadius: radius,
          child: BackdropFilter(
            filter: referenceFilter,
            blendMode: ui.BlendMode.src,
            child: const SizedBox.expand(),
          ),
        ),
      );
      final reference = await pixels(tester, key);
      var maxError = 0;
      var totalError = 0;
      for (var i = 0; i < optimized.length; i++) {
        final error = (optimized[i] - reference[i]).abs();
        if (error > maxError) maxError = error;
        totalError += error;
      }
      debugPrint(
        'LIQUID_IDENTITY_PIXEL_ERROR height=${settings.lensHeight} amount=${settings.lensAmount} max=$maxError mean=${totalError / optimized.length}',
      );
      expect(
        maxError,
        lessThanOrEqualTo(2),
        reason:
            'Skip only an identity lens; retain live blur/vibrancy and rounded edges',
      );
      expect(totalError / optimized.length, lessThan(0.05));
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump();
      shader.dispose();
    }
    final optics = ValueNotifier<double>(0);
    addTearDown(optics.dispose);
    await mount(
      LiquidMotionScope(
        motion: optics,
        child: LiquidSurface(
          paintSettings: () => LiquidSettings(
            lensHeight: 24 * optics.value,
            lensAmount: 24 * optics.value,
            highlight: 0,
          ),
          child: const SizedBox.expand(),
        ),
      ),
    );
    final surface = tester.allRenderObjects
        .whereType<RenderLiquidSurface>()
        .toSet()
        .single;
    final input = surface.debugInputFilter;
    expect(surface.debugLensShaderActive, false);
    final updates = surface.debugWidgetUpdateCount;
    optics.value = 1;
    await tester.pump(const Duration(microseconds: 8333));
    expect(surface.debugLensShaderActive, true);
    expect(identical(surface.debugInputFilter, input), true);
    expect(surface.debugWidgetUpdateCount, updates);
    optics.value = 0;
    await tester.pump(const Duration(microseconds: 8333));
    expect(surface.debugLensShaderActive, false);
    final red = await sample(tester, key, 100, 70);
    await mount(
      LiquidSurface(
        settings: const LiquidSettings(
          lensHeight: 0,
          lensAmount: 0,
          highlight: 0,
        ),
        child: const SizedBox.expand(),
      ),
      color: const Color(0xff3832d8),
    );
    expect(await sample(tester, key, 100, 70), isNot(red));
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'many tracked surfaces share one clock and stop on mute or unmount',
    (tester) async {
      expect(
        (await tester.runAsync(
          () => LiquidProgram.capabilities(),
        ))?['available'],
        true,
      );
      Future<void> mount({
        int count = 12,
        bool tracking = true,
        bool enabled = true,
      }) async {
        await tester.pumpWidget(
          MaterialApp(
            home: TickerMode(
              enabled: enabled,
              child: Wrap(
                children: List.generate(
                  count,
                  (index) => SizedBox(
                    width: 60,
                    height: 40,
                    child: LiquidSurface(
                      key: ValueKey(index),
                      trackTransform: tracking,
                      child: const SizedBox.expand(),
                    ),
                  ),
                ),
              ),
            ),
          ),
        );
        await tester.pump();
      }

      await mount();
      expect(LiquidTransformClock.debugListenerCount, 12);
      expect(LiquidTransformClock.debugActive, true);
      expect(
        tester.binding.transientCallbackCount,
        1,
        reason:
            'One mounted frame clock, rather than twelve independent tickers',
      );
      final before = LiquidTransformClock.debugTickCount;
      for (var i = 0; i < 24; i++) {
        await tester.pump(const Duration(microseconds: 8333));
      }
      expect(LiquidTransformClock.debugTickCount - before, 24);
      await mount(count: 6);
      expect(LiquidTransformClock.debugListenerCount, 6);
      expect(tester.binding.transientCallbackCount, 1);
      await mount(count: 6, enabled: false);
      expect(LiquidTransformClock.debugListenerCount, 0);
      expect(LiquidTransformClock.debugActive, false);
      expect(tester.binding.transientCallbackCount, 0);
      final paused = LiquidTransformClock.debugTickCount;
      await tester.pump(const Duration(milliseconds: 100));
      expect(LiquidTransformClock.debugTickCount, paused);
      await mount(count: 6);
      expect(LiquidTransformClock.debugListenerCount, 6);
      await mount(count: 6, tracking: false);
      expect(LiquidTransformClock.debugListenerCount, 0);
      expect(tester.binding.transientCallbackCount, 0);
      await mount();
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump();
      expect(LiquidTransformClock.debugListenerCount, 0);
      expect(LiquidTransformClock.debugActive, false);
      expect(tester.binding.transientCallbackCount, 0);
      expect(
        SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
        isNull,
      );
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'retained tabs preserve RTL geometry resize semantics and live optics',
    (tester) async {
      tester.view.devicePixelRatio = 2;
      tester.view.physicalSize = const Size(800, 480);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      expect(
        (await tester.runAsync(
          () => LiquidProgram.capabilities(),
        ))?['available'],
        true,
      );
      final boundary = GlobalKey();
      final tabs = GlobalKey();
      final background = ValueNotifier<Color>(const Color(0xffed374b));
      addTearDown(background.dispose);
      final semantics = tester.ensureSemantics();
      final changes = <int>[];
      Future<void> mount({
        bool rtl = false,
        double width = 300,
        bool dark = false,
        int selected = 0,
        List<String> labels = const ['聊天', '搜索', '我的'],
      }) async {
        await tester.pumpWidget(
          MaterialApp(
            home: Directionality(
              textDirection: rtl ? TextDirection.rtl : TextDirection.ltr,
              child: RepaintBoundary(
                key: boundary,
                child: Stack(
                  children: [
                    Positioned.fill(
                      child: ValueListenableBuilder<Color>(
                        valueListenable: background,
                        builder: (_, color, _) => ColoredBox(color: color),
                      ),
                    ),
                    Positioned(
                      left: 0,
                      top: 160,
                      width: width,
                      height: 64,
                      child: NativeLiquidTabs(
                        key: tabs,
                        onChange: changes.add,
                        selectedIndex: selected,
                        labels: labels,
                        dark: dark,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        );
        await tester.pump();
      }

      for (final rtl in [false, true]) {
        await mount(rtl: rtl);
        await tester.pumpAndSettle();
        final lens = find.byKey(const ValueKey('liquid-tabs-lens'));
        final start = tester.getCenter(lens).dx;
        expect(start, closeTo(rtl ? 247.333 : 52.667, 0.01));
        await tester.tapAt(Offset(rtl ? 45 : 250, 190));
        await tester.pump(const Duration(microseconds: 8333));
        final dynamic motion = tester.state(find.byType(NativeLiquidTabs));
        final int builds = motion.debugMotionBuildCount;
        final int layouts = motion.debugTrackLayoutCount;
        for (var frame = 0; frame < 18; frame++) {
          await tester.pump(const Duration(microseconds: 8333));
        }
        expect((tester.getCenter(lens).dx - start).abs(), greaterThan(80));
        expect(motion.debugMotionBuildCount, builds);
        expect(motion.debugTrackLayoutCount, layouts);
        final surfaces = tester.allRenderObjects
            .whereType<RenderLiquidSurface>()
            .toSet()
            .toList();
        expect(surfaces.length, 3);
        expect(surfaces.first.debugSettings.blurRadius, 8);
        expect(surfaces.first.debugSettings.saturation, 1.5);
        expect(surfaces.first.debugSettings.lensHeight, 24);
        expect(surfaces.last.debugSettings.dispersion, true);
        expect(surfaces.last.debugSettings.press, greaterThan(0));
        expect(surfaces.last.debugLensShaderActive, true);
        final red = await sample(tester, boundary, 150, 169);
        background.value = const Color(0xff35becf);
        await tester.pump(const Duration(microseconds: 8333));
        expect(await sample(tester, boundary, 150, 169), isNot(red));
        await tester.pumpAndSettle();
        expect(
          tester.getCenter(lens).dx,
          closeTo(rtl ? 52.667 : 247.333, 0.01),
        );
        expect(
          tester
              .getSemantics(find.bySemanticsLabel('我的'))
              .flagsCollection
              .isSelected,
          ui.Tristate.isTrue,
        );
        await mount(
          rtl: rtl,
          width: 390,
          dark: true,
          selected: 2,
          labels: const ['聊天', '搜索', '我的', '设置'],
        );
        await tester.pumpAndSettle();
        expect(motion.debugTrackLayoutCount, greaterThan(layouts));
        expect(tester.getSize(lens).width, closeTo((390 - 8) / 4, 0.1));
        expect(tester.getCenter(lens).dx, closeTo(rtl ? 147.25 : 242.75, 0.01));
        expect(surfaces.first.debugSettings.dark, true);
        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
        background.value = const Color(0xffed374b);
      }
      expect(changes, [2, 2]);
      expect(tester.binding.transientCallbackCount, 0);
      expect(tester.takeException(), isNull);
      semantics.dispose();
    },
  );

  testWidgets('120Hz click measures native frame operations', (tester) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(300, 240);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    final capabilities = await tester.runAsync(
      () => LiquidProgram.capabilities(),
    );
    expect(capabilities?['available'], isTrue);
    await tester.pumpWidget(
      MaterialApp(
        home: Stack(
          children: [
            const Positioned.fill(child: ColoredBox(color: Color(0xff64bad5))),
            Positioned(
              left: 0,
              top: 160,
              width: 300,
              height: 64,
              child: NativeLiquidTabs(onChange: (_) {}),
            ),
          ],
        ),
      ),
    );
    await tester.pump();
    final dynamic motion = tester.state(find.byType(NativeLiquidTabs));
    final surfaces = tester.allRenderObjects
        .whereType<RenderLiquidSurface>()
        .toSet()
        .toList();
    expect(surfaces.length, 3);
    final int builds = motion.debugMotionBuildCount;
    final int trackLayouts = motion.debugTrackLayoutCount;
    final updates = surfaces
        .map((s) => s.debugWidgetUpdateCount)
        .reduce((a, b) => a + b);
    final layouts = surfaces
        .map((s) => s.debugLayoutCount)
        .reduce((a, b) => a + b);
    final paints = surfaces
        .map((s) => s.debugPaintCount)
        .reduce((a, b) => a + b);
    await tester.tapAt(const Offset(250, 190));
    for (var frame = 0; frame < 72; frame++) {
      await tester.pump(const Duration(microseconds: 8333));
    }
    final summary = {
      'synthetic_frame_us': 8333,
      'sample_frames': 72,
      'motion_widget_builds': motion.debugMotionBuildCount - builds,
      'surface_widget_updates':
          surfaces
              .map((s) => s.debugWidgetUpdateCount)
              .reduce((a, b) => a + b) -
          updates,
      'surface_layouts':
          surfaces.map((s) => s.debugLayoutCount).reduce((a, b) => a + b) -
          layouts,
      'track_layouts': motion.debugTrackLayoutCount - trackLayouts,
      'live_surface_paints':
          surfaces.map((s) => s.debugPaintCount).reduce((a, b) => a + b) -
          paints,
    };
    debugPrint('LIQUID_CLICK_FRAME_OPERATIONS $summary');
    expect(
      summary['motion_widget_builds'],
      1,
      reason: 'Only the selected semantics/configuration may rebuild',
    );
    expect(summary['surface_widget_updates'], 3);
    expect(
      summary['track_layouts'],
      0,
      reason: 'All moving/deforming placement belongs to paint transforms',
    );
    expect(summary['surface_layouts'], 0);
    expect(summary['live_surface_paints'] as int, greaterThan(30));
    await tester.pumpAndSettle();
    expect(
      surfaces.where((surface) => surface.debugLensShaderActive).length,
      1,
      reason: 'Only the reference base has a lens at the neutral endpoint',
    );
    expect(surfaces.last.debugSettings.press, 0);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
  });

  testWidgets('retained optical filters still sample new backdrop pixels', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(300, 240);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    final capabilities = await tester.runAsync(
      () => LiquidProgram.capabilities(),
    );
    expect(capabilities?['available'], isTrue);
    expect(capabilities?['shader_ready'], isTrue);
    final key = GlobalKey();
    Future<void> render(
      Color background,
      LiquidSettings settings, {
      double x = 40,
    }) async {
      await tester.pumpWidget(
        MaterialApp(
          home: RepaintBoundary(
            key: key,
            child: Stack(
              children: [
                Positioned.fill(child: ColoredBox(color: background)),
                Positioned(
                  left: x,
                  top: 40,
                  width: 160,
                  height: 80,
                  child: LiquidSurface(
                    settings: settings,
                    child: const SizedBox.expand(),
                  ),
                ),
              ],
            ),
          ),
        ),
      );
      await tester.pump();
    }

    const initial = LiquidSettings(highlight: 0);
    await render(const Color(0xffed374b), initial);
    final surface = tester.allRenderObjects
        .whereType<RenderLiquidSurface>()
        .toSet()
        .single;
    final input = surface.debugInputFilter;
    final lens = surface.debugLensFilter;
    final red = await sample(tester, key, 120, 80);
    await render(const Color(0xff35becf), initial);
    expect(identical(surface.debugInputFilter, input), isTrue);
    expect(identical(surface.debugLensFilter, lens), isTrue);
    expect(
      await sample(tester, key, 120, 80),
      isNot(red),
      reason: 'Cache objects, not a frozen screenshot of the background',
    );
    await render(
      const Color(0xff35becf),
      const LiquidSettings(highlight: 0, press: 0.5, pointer: Offset(60, 30)),
    );
    expect(identical(surface.debugInputFilter, input), isTrue);
    expect(
      identical(surface.debugLensFilter, lens),
      isTrue,
      reason:
          'Pointer lighting must not reallocate unchanged lens/blur filters',
    );
    await render(const Color(0xff35becf), initial, x: 70);
    expect(identical(surface.debugInputFilter, input), isTrue);
    expect(
      identical(surface.debugLensFilter, lens),
      isFalse,
      reason: 'Changed global geometry requires a fresh uniform snapshot',
    );
    final movedLens = surface.debugLensFilter;
    await render(
      const Color(0xff35becf),
      const LiquidSettings(blurRadius: 12, highlight: 0),
      x: 70,
    );
    expect(identical(surface.debugInputFilter, input), isFalse);
    expect(identical(surface.debugLensFilter, movedLens), isFalse);
    await render(const Color(0xff35becf), const LiquidSettings());
    final edge = surface.debugEdgePaint;
    expect(edge, isNotNull);
    final stationaryLens = surface.debugLensFilter;
    await render(const Color(0xff35becf), const LiquidSettings(), x: 64);
    expect(surface.debugEdgePaint, same(edge));
    expect(surface.debugLensFilter, isNot(same(stationaryLens)));
    final edgePixel = await sample(tester, key, 144, 40);
    await render(const Color(0xff35becf), const LiquidSettings(highlight: .8), x: 64);
    expect(await sample(tester, key, 144, 40), isNot(edgePixel),
        reason: 'A retained stroke must still follow the animated highlight.');
    expect(surface.debugEdgePaint, same(edge));
    await render(const Color(0xff35becf),
        const LiquidSettings(highlight: .8, softHighlight: true), x: 64);
    expect(surface.debugEdgePaint, isNot(same(edge)));
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
  });

  testWidgets('drag frames retain glyph widgets and release all motion work', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(300, 240);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    final capabilities = await tester.runAsync(
      () => LiquidProgram.capabilities(),
    );
    expect(capabilities?['available'], isTrue);
    expect(capabilities?['shader_ready'], isTrue);
    final changes = <int>[];
    await tester.pumpWidget(
      MaterialApp(
        home: Stack(
          children: [
            const Positioned.fill(child: ColoredBox(color: Color(0xff64bad5))),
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
    );
    await tester.pump();
    final glyphs = tester.widgetList<Text>(find.byType(Text)).toList();
    expect(glyphs.length, 6);
    final lens = find.byKey(const ValueKey('liquid-tabs-lens'));
    final initialCenter = tester.getCenter(lens).dx;
    final gesture = await tester.startGesture(const Offset(45, 190));
    for (int frame = 0; frame < 12; frame++) {
      await gesture.moveTo(Offset(45 + 17.0 * frame, 190));
      await tester.pump(const Duration(microseconds: 8333));
      final now = tester.widgetList<Text>(find.byType(Text)).toList();
      for (int i = 0; i < now.length; i++) {
        expect(
          identical(now[i], glyphs[i]),
          isTrue,
          reason:
              'The 120Hz drag must not rebuild Text/Icon glyphs every frame',
        );
      }
      expect(changes, isEmpty);
    }
    expect(
      tester.getCenter(lens).dx,
      greaterThan(initialCenter + 30),
      reason:
          'The spring must advance while input arrives every frame, not only after the finger stops',
    );
    await gesture.up();
    await tester.pumpAndSettle();
    expect(changes, [2]);
    expect(tester.binding.transientCallbackCount, 0);
    expect(
      SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
      isNull,
    );
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
  });

  testWidgets(
    'pointer bursts retarget once per frame and keep the final sample',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(300, 240);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      final capabilities = await tester.runAsync(
        () => LiquidProgram.capabilities(),
      );
      expect(capabilities?['available'], isTrue);
      final changes = <int>[];
      await tester.pumpWidget(
        MaterialApp(
          home: Stack(
            children: [
              const Positioned.fill(
                child: ColoredBox(color: Color(0xff64bad5)),
              ),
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
      );
      await tester.pump();
      final dynamic motion = tester.state(find.byType(NativeLiquidTabs));
      final gesture = await tester.startGesture(const Offset(45, 190));
      await tester.pump(const Duration(milliseconds: 600));
      await gesture.moveBy(const Offset(20, 0));
      await tester.pump(const Duration(microseconds: 8333));
      final int previous = motion.debugDragRetargetCount;
      for (int event = 0; event < 8; event++) {
        await gesture.moveBy(const Offset(12, 0));
      }
      expect(motion.debugHasPendingDragFrame, isTrue);
      expect(motion.debugDragRetargetCount, previous);
      await tester.pump(const Duration(microseconds: 8333));
      expect(motion.debugDragRetargetCount, previous + 1);
      expect(motion.debugHasPendingDragFrame, isFalse);
      expect(changes, isEmpty);
      // Release before the next frame: this unrendered displacement must still
      // determine the final selected tab and must leave no scheduled callback.
      await gesture.moveBy(const Offset(90, 0));
      expect(motion.debugHasPendingDragFrame, isTrue);
      await gesture.up();
      expect(motion.debugHasPendingDragFrame, isFalse);
      await tester.pumpAndSettle();
      expect(changes, [2]);
      expect(tester.binding.transientCallbackCount, 0);
      expect(
        SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
        isNull,
      );
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump();
    },
  );

  testWidgets('unmount cancels a queued drag frame', (tester) async {
    final capabilities = await tester.runAsync(
      () => LiquidProgram.capabilities(),
    );
    expect(capabilities?['available'], isTrue);
    await tester.pumpWidget(
      MaterialApp(
        home: Align(
          alignment: Alignment.bottomCenter,
          child: SizedBox(
            width: 300,
            height: 64,
            child: NativeLiquidTabs(onChange: (_) {}),
          ),
        ),
      ),
    );
    await tester.pump();
    final dynamic motion = tester.state(find.byType(NativeLiquidTabs));
    final center = tester.getCenter(find.byType(NativeLiquidTabs));
    final gesture = await tester.startGesture(center - const Offset(100, 0));
    await gesture.moveBy(const Offset(20, 0));
    await gesture.moveBy(const Offset(20, 0));
    expect(motion.debugHasPendingDragFrame, isTrue);
    await tester.pumpWidget(const SizedBox.shrink());
    expect(motion.debugHasPendingDragFrame, isFalse);
    await gesture.cancel();
    await tester.pump();
    expect(tester.binding.transientCallbackCount, 0);
    expect(
      SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
      isNull,
    );
    expect(tester.takeException(), isNull);
  });

  testWidgets('overscroll reverses immediately and keeps the existing chase', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(300, 240);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    final capabilities = await tester.runAsync(
      () => LiquidProgram.capabilities(),
    );
    expect(capabilities?['shader_ready'], isTrue);
    final changes = <int>[];
    await tester.pumpWidget(
      MaterialApp(
        home: Align(
          alignment: Alignment.bottomCenter,
          child: SizedBox(
            width: 300,
            height: 64,
            child: NativeLiquidTabs(onChange: changes.add),
          ),
        ),
      ),
    );
    await tester.pump();
    final dynamic motion = tester.state(find.byType(NativeLiquidTabs));
    final start =
        tester.getCenter(find.byType(NativeLiquidTabs)) - const Offset(100, 0);
    final gesture = await tester.startGesture(start);
    await gesture.moveBy(const Offset(20, 0));
    await gesture.moveBy(const Offset(3000, 0));
    await tester.pump(const Duration(microseconds: 8333));
    expect(motion.debugPanelDisplacement, 300);
    final int retargets = motion.debugDragRetargetCount;
    expect(retargets, 1);
    await gesture.moveBy(const Offset(3000, 0));
    await tester.pump(const Duration(microseconds: 8333));
    expect(motion.debugPanelDisplacement, 300);
    expect(
      motion.debugDragRetargetCount,
      retargets,
      reason:
          'Repeated input against the same clamped target retains its spring',
    );
    await gesture.moveBy(const Offset(-30, 0));
    await tester.pump(const Duration(microseconds: 8333));
    expect(
      motion.debugPanelDisplacement,
      270,
      reason: 'Reverse movement must not first repay invisible overscroll',
    );
    expect(motion.debugDragRetargetCount, retargets + 1);
    // The last overscroll sample is flushed on release without a frame, and
    // must stay bounded while preserving the final target/callback.
    await gesture.moveBy(const Offset(6000, 0));
    await gesture.up();
    expect(motion.debugPanelDisplacement, 300);
    expect(motion.debugHasPendingDragFrame, isFalse);
    await tester.pumpAndSettle();
    expect(changes, [2]);
    expect(tester.binding.transientCallbackCount, 0);
    expect(
      SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
      isNull,
    );
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
  });

  testWidgets('held inner shadow retains local path across drag transforms', (
    tester,
  ) async {
    final capabilities = await tester.runAsync(
      () => LiquidProgram.capabilities(),
    );
    expect(capabilities?['available'], isTrue);
    Future<void> render({
      double x = 40,
      double scale = 1,
      double width = 160,
      double press = 1,
      BorderRadius radii = const BorderRadius.all(Radius.circular(28)),
    }) async {
      await tester.pumpWidget(
        MaterialApp(
          home: Stack(
            children: [
              const Positioned.fill(
                child: ColoredBox(color: Color(0xff64bad5)),
              ),
              Positioned(
                left: x,
                top: 40,
                width: width,
                height: 80,
                child: Transform.scale(
                  scale: scale,
                  child: LiquidSurface(
                    borderRadius: radii,
                    settings: LiquidSettings(
                      press: press,
                      pointer: Offset(x, 40),
                      innerShadow: true,
                      highlight: 0,
                    ),
                    child: const SizedBox.expand(),
                  ),
                ),
              ),
            ],
          ),
        ),
      );
      await tester.pump();
    }

    await render();
    final surface = tester.allRenderObjects
        .whereType<RenderLiquidSurface>()
        .toSet()
        .single;
    final path = surface.debugInnerShadowPath;
    expect(path, isNotNull);
    await render(x: 80, scale: 1.3);
    expect(identical(surface.debugInnerShadowPath, path), isTrue);
    await render(press: .6);
    final pressed = surface.debugInnerShadowPath;
    expect(identical(pressed, path), isFalse);
    await render(press: .6, width: 180);
    final resized = surface.debugInnerShadowPath;
    expect(identical(resized, pressed), isFalse);
    await render(
      press: .6,
      width: 180,
      radii: const BorderRadius.all(Radius.circular(16)),
    );
    expect(identical(surface.debugInnerShadowPath, resized), isFalse);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
  });
}
