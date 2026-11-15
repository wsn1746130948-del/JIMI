// 测试阅读说明：本文件覆盖“advanced_page_motion_test”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/liquid_page_frame.dart';
import 'package:jimi_liquid_glass/src/primary_pages.dart';
import 'package:jimi_liquid_glass/src/primary_motion_scope.dart';
import 'package:jimi_liquid_glass/src/scene_stack.dart';
import 'package:jimi_liquid_glass/src/scene_snapshot.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart'
    show LiquidMotionScope, LiquidTransformClock;
import 'performance_test.dart' show sample, pixels;

void main() {
  testWidgets(
    'native primary motion does not start a duplicate fallback clock',
    (tester) async {
      final native = ValueNotifier<double>(0);
      addTearDown(native.dispose);
      var pulses = 0;
      Widget scene(bool ancestor) => MaterialApp(
        home: ancestor
            ? LiquidMotionScope(
                motion: native,
                child: NativePrimaryMotionScope(
                  moving: true,
                  child: _MotionProbe(onPulse: () => pulses++),
                ),
              )
            : NativePrimaryMotionScope(
                moving: true,
                child: _MotionProbe(onPulse: () => pulses++),
              ),
      );
      await tester.pumpWidget(scene(true));
      expect(LiquidTransformClock.debugListenerCount, 0);
      final initial = pulses;
      native.value = 1;
      expect(pulses, initial + 1);
      await tester.pump(const Duration(milliseconds: 20));
      expect(
        pulses,
        initial + 1,
        reason: 'only the real transform clock pulses leaves',
      );
      await tester.pumpWidget(scene(false));
      expect(LiquidTransformClock.debugListenerCount, 1);
      await tester.pump(const Duration(milliseconds: 20));
      await tester.pump(const Duration(milliseconds: 20));
      expect(
        pulses,
        greaterThan(initial + 1),
        reason: 'legacy transform fallback still runs',
      );
      await tester.pumpWidget(const SizedBox.shrink());
      expect(LiquidTransformClock.debugListenerCount, 0);
    },
  );
  testWidgets('anchored panel never retires its scene background at settle', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(400, 800);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    final capture = GlobalKey();
    final frame = GlobalKey<NativeLiquidPageFrameState>();
    Widget scene(bool opened) => MaterialApp(
      home: RepaintBoundary(
        key: capture,
        child: NativeSceneStack(
          advancedMaterial: true,
          ids: const [1, 2],
          children: [
            const ColoredBox(color: Color(0xff20c060)),
            NativeLiquidPageFrame(
              key: frame,
              advancedMaterial: true,
              opened: opened,
              source: const EdgeInsets.fromLTRB(.85, .4, .05, .55),
              target: const EdgeInsets.fromLTRB(.1, .25, .1, .5),
              radius: 20,
              targetRadius: 24,
              color: Colors.transparent,
              onSettled: (_) {},
              child: const ColoredBox(color: Colors.red),
            ),
          ],
        ),
      ),
    );
    await tester.pumpWidget(scene(true));
    await tester.pumpAndSettle();
    final background = await sample(tester, capture, 20, 80);
    expect(
      background[1],
      greaterThan(background[0] * 2),
      reason: 'the green source scene must remain painted behind a small menu',
    );
    expect(await sample(tester, capture, 200, 300), [244, 67, 54, 255]);
    await tester.pumpWidget(scene(false));
    await tester.pumpAndSettle();
    expect(await sample(tester, capture, 20, 80), [32, 192, 96, 255]);
    expect(tester.takeException(), isNull);
  });
  testWidgets('retained primary scopes relay the advanced native track clock', (
    tester,
  ) async {
    var pulses = 0;
    final pane = NativePrimaryMotionScope(
      moving: false,
      child: _MotionProbe(onPulse: () => pulses++),
    );
    Widget scene(int selected) => MaterialApp(
      home: NativePrimaryPages(
        selectedIndex: selected,
        advancedMaterial: true,
        onSettled: (_) {},
        children: [pane, const SizedBox(), const SizedBox()],
      ),
    );
    await tester.pumpWidget(scene(0));
    await tester.pumpWidget(scene(2));
    await tester.pump();
    for (var i = 0; i < 8; i++) {
      await tester.pump(const Duration(microseconds: 8333));
    }
    expect(pulses, greaterThan(4));
    await tester.pumpAndSettle();
    await tester.pumpWidget(const SizedBox());
    expect(tester.takeException(), isNull);
  });
  testWidgets(
    'advanced shared frame reverses position velocity and veil continuously',
    (tester) async {
      final key = GlobalKey<NativeLiquidPageFrameState>();
      final events = <bool>[];
      Widget scene(bool opened) => MaterialApp(
        home: NativeLiquidPageFrame(
          key: key,
          advancedMaterial: true,
          opened: opened,
          source: const EdgeInsets.fromLTRB(.1, .2, .1, .7),
          color: Colors.white,
          onSettled: events.add,
          child: const Text('Retained page'),
        ),
      );
      await tester.pumpWidget(scene(true));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 65));
      final render = tester.allRenderObjects
          .whereType<RenderLiquidPageFrame>()
          .toSet()
          .single;
      final position = key.currentState!.debugProgress;
      final velocity = key.currentState!.debugVelocity;
      final veil = render.returnVeil;
      final layouts = render.debugLayoutCount;
      await tester.pumpWidget(scene(false));
      expect(key.currentState!.debugProgress, closeTo(position, 1e-8));
      expect(key.currentState!.debugVelocity, closeTo(velocity, 1e-8));
      expect(render.returnVeil, closeTo(veil, 1e-8));
      await tester.pump(const Duration(milliseconds: 40));
      final reversingPosition = key.currentState!.debugProgress;
      final reversingVelocity = key.currentState!.debugVelocity;
      await tester.pumpWidget(scene(true));
      expect(key.currentState!.debugProgress, closeTo(reversingPosition, 1e-8));
      expect(key.currentState!.debugVelocity, closeTo(reversingVelocity, 1e-8));
      await tester.pumpAndSettle();
      expect(events, [true]);
      expect(render.debugLayoutCount, layouts);
      expect(key.currentState!.debugSnapshotting, false);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'anchored native panel lays out final content once with uniform scale',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(400, 800);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      final key = GlobalKey<NativeLiquidPageFrameState>();
      final events = <bool>[];
      Widget scene(bool opened) => MaterialApp(
        home: NativeLiquidPageFrame(
          key: key,
          advancedMaterial: true,
          opened: opened,
          source: const EdgeInsets.fromLTRB(.85, .4, .05, .55),
          target: const EdgeInsets.fromLTRB(.1, .25, .1, .5),
          radius: 20,
          targetRadius: 24,
          color: Colors.white,
          onSettled: events.add,
          child: const Text('菜单选择'),
        ),
      );
      await tester.pumpWidget(scene(true));
      await tester.pump();
      final render = tester.allRenderObjects
          .whereType<RenderLiquidPageFrame>()
          .toSet()
          .single;
      expect(render.pageChild!.size, const Size(320, 200));
      final layouts = render.debugLayoutCount;
      for (var i = 0; i < 60; i++) {
        await tester.pump(const Duration(microseconds: 8333));
        expect(
          render.pageTransform.entry(0, 0),
          render.pageTransform.entry(1, 1),
        );
        expect(render.debugLayoutCount, layouts);
      }
      await tester.pumpAndSettle();
      expect(render.frame, const Rect.fromLTWH(40, 200, 320, 200));
      await tester.pumpWidget(scene(false));
      await tester.pumpAndSettle();
      expect(render.retired, true);
      expect(events, [true, false]);
    },
  );

  testWidgets(
    'twenty primary retargets preserve velocity and settle only the latest target',
    (tester) async {
      final key = GlobalKey<NativePrimaryPagesState>();
      final events = <int>[];
      Widget scene(int selected) => MaterialApp(
        home: NativePrimaryPages(
          key: key,
          selectedIndex: selected,
          advancedMaterial: true,
          onSettled: events.add,
          children: const [Text('聊天'), Text('搜索'), Text('我的')],
        ),
      );
      await tester.pumpWidget(scene(0));
      final render = tester.allRenderObjects
          .whereType<RenderPrimaryTrack>()
          .toSet()
          .single;
      final layouts = render.debugLayoutCount;
      for (var i = 0; i < 20; i++) {
        final position = key.currentState!.debugPosition;
        final velocity = key.currentState!.debugVelocity;
        await tester.pumpWidget(scene([2, 0, 1][i % 3]));
        expect(key.currentState!.debugPosition, closeTo(position, 1e-8));
        expect(key.currentState!.debugVelocity, closeTo(velocity, 1e-8));
        await tester.pump(const Duration(milliseconds: 24));
        expect(render.debugLayoutCount, layouts);
      }
      await tester.pumpAndSettle();
      expect(
        key.currentState!.debugPosition,
        key.currentState!.debugTargetSlot,
      );
      expect(render.debugPaintedPages, [0]);
      expect(events, [0]);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'direct first-to-third motion skips search and retains scroll identities',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(400, 800);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      final key = GlobalKey<NativePrimaryPagesState>();
      final capture = GlobalKey();
      final scroll = ScrollController(initialScrollOffset: 180);
      addTearDown(scroll.dispose);
      Widget scene(int selected) => MaterialApp(
        home: RepaintBoundary(
          key: capture,
          child: NativePrimaryPages(
            key: key,
            selectedIndex: selected,
            advancedMaterial: true,
            onSettled: (_) {},
            children: [
              ColoredBox(
                color: const Color(0xffe02020),
                child: ListView(
                  controller: scroll,
                  children: const [SizedBox(height: 2000)],
                ),
              ),
              const ColoredBox(color: Color(0xff20e020)),
              const ColoredBox(color: Color(0xff2020e0)),
            ],
          ),
        ),
      );
      await tester.pumpWidget(scene(0));
      final position = scroll.position;
      await tester.pumpWidget(scene(2));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 95));
      final at = key.currentState!.debugPosition;
      expect(at, inExclusiveRange(0.0, 1.0));
      for (final x in [40, 180, 320]) {
        final page = (at + x / 400).floor().clamp(0, 1);
        expect(
          await sample(tester, capture, x, 350),
          [
            [224, 32, 32, 255],
            [32, 32, 224, 255],
          ][page],
        );
      }
      await tester.pumpAndSettle();
      await tester.pumpWidget(scene(0));
      await tester.pumpAndSettle();
      expect(identical(scroll.position, position), true);
      expect(scroll.offset, 180);
    },
  );

  testWidgets(
    'reduced motion during primary motion settles and retires the ticker',
    (tester) async {
      final key = GlobalKey<NativePrimaryPagesState>();
      final events = <int>[];
      Widget scene(int selected, bool reduced) => MaterialApp(
        home: MediaQuery(
          data: MediaQueryData(disableAnimations: reduced),
          child: NativePrimaryPages(
            key: key,
            selectedIndex: selected,
            advancedMaterial: true,
            onSettled: events.add,
            children: const [Text('聊天'), Text('搜索'), Text('我的')],
          ),
        ),
      );
      await tester.pumpWidget(scene(0, false));
      await tester.pumpWidget(scene(2, false));
      await tester.pump(const Duration(milliseconds: 60));
      await tester.pumpWidget(scene(2, true));
      await tester.pumpAndSettle();
      expect(
        key.currentState!.debugPosition,
        key.currentState!.debugTargetSlot,
      );
      expect(key.currentState!.debugVisiblePages, {2});
      expect(key.currentState!.debugAnimating, false);
      expect(events, [2]);
      await tester.pumpWidget(const SizedBox());
      expect(tester.takeException(), isNull);
    },
  );

  for (final advanced in [false, true]) {
    testWidgets(
      'direct primary motion is live, gap-free and skips unrelated pages (advanced=$advanced)',
      (tester) async {
        tester.view.devicePixelRatio = 1;
        tester.view.physicalSize = const Size(120, 80);
        addTearDown(tester.view.resetDevicePixelRatio);
        addTearDown(tester.view.resetPhysicalSize);
        final key = GlobalKey<NativePrimaryPagesState>();
        final capture = GlobalKey();
        final events = <int>[];
        var taps = 0;
        Widget scene(int selected) => MaterialApp(
          home: RepaintBoundary(
            key: capture,
            child: NativePrimaryPages(
              key: key,
              selectedIndex: selected,
              advancedMaterial: advanced,
              onSettled: events.add,
              children: [
                const ColoredBox(color: Colors.red),
                const ColoredBox(color: Colors.green),
                GestureDetector(
                  onTap: () => taps++,
                  child: const ColoredBox(color: Colors.blue),
                ),
              ],
            ),
          ),
        );
        await tester.pumpWidget(scene(0));
        final render = tester.allRenderObjects
            .whereType<RenderPrimaryTrack>()
            .toSet()
            .single;
        final layouts = render.debugLayoutCount;
        await tester.pumpWidget(scene(2));
        await tester.pump();
        expect(key.currentState!.debugAnimating, true);
        for (var frame = 0; frame < 24; frame++) {
          await tester.pump(const Duration(milliseconds: 16));
          expect(render.debugPaintedPages, isNot(contains(1)));
          expect(render.debugPaintedPages.length, lessThanOrEqualTo(2));
          expect(render.debugLayoutCount, layouts);
          final rgba = await pixels(tester, capture);
          // Every horizontal pixel belongs to the source or destination. A
          // seam can blend those colors, but cannot reveal green or a gap.
          for (var x = 0; x < 120; x++) {
            final at = (40 * 120 + x) * 4;
            expect(rgba[at + 3], 255);
            expect(rgba[at + 1], lessThan(160));
          }
        }
        await tester.pumpAndSettle();
        expect(render.debugPaintedPages, [2]);
        expect(events, [2]);
        await tester.tapAt(const Offset(60, 40));
        expect(taps, 1);
      },
    );
  }

  testWidgets(
    'third target preserves visible pixels and latest intent over 20 taps',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(120, 80);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      final key = GlobalKey<NativePrimaryPagesState>();
      final capture = GlobalKey();
      final events = <int>[];
      Widget scene(int selected) => MaterialApp(
        home: RepaintBoundary(
          key: capture,
          child: NativePrimaryPages(
            key: key,
            selectedIndex: selected,
            advancedMaterial: true,
            onSettled: events.add,
            children: const [
              ColoredBox(color: Colors.red),
              ColoredBox(color: Colors.green),
              ColoredBox(color: Colors.blue),
            ],
          ),
        ),
      );
      await tester.pumpWidget(scene(0));
      await tester.pumpWidget(scene(2));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 60));
      final render = tester.allRenderObjects
          .whereType<RenderPrimaryTrack>()
          .toSet()
          .single;
      final layouts = render.debugLayoutCount;
      for (var tap = 0; tap < 20; tap++) {
        final before = await pixels(tester, capture);
        final at = key.currentState!.debugPosition;
        final velocity = key.currentState!.debugVelocity;
        await tester.pumpWidget(scene([1, 0, 2][tap % 3]));
        expect(key.currentState!.debugPosition, closeTo(at, 1e-8));
        expect(key.currentState!.debugVelocity, closeTo(velocity, 1e-8));
        expect(
          await pixels(tester, capture),
          before,
          reason: 'retarget must not swap a visible page or teleport',
        );
        await tester.pump(const Duration(milliseconds: 24));
        expect(render.debugLayoutCount, layouts);
        expect(render.debugPaintedPages.length, inInclusiveRange(1, 2));
        final rgba = await pixels(tester, capture);
        for (var x = 0; x < 120; x++) {
          final at = (40 * 120 + x) * 4;
          expect(rgba[at + 3], 255);
          expect(
            rgba.sublist(at, at + 3),
            isNot([0, 0, 0]),
            reason: 'no uncovered viewport while the pair reverses',
          );
        }
      }
      await tester.pumpAndSettle();
      expect(events, [0]);
      expect(render.debugPaintedPages, [0]);
      expect(key.currentState!.debugAnimating, false);
    },
  );

  testWidgets('advanced secondary content stays live without whole-page blur', (
    tester,
  ) async {
    final key = GlobalKey<NativeLiquidPageFrameState>();
    final label = ValueNotifier('before');
    addTearDown(label.dispose);
    var taps = 0;
    await tester.pumpWidget(
      MaterialApp(
        home: NativeLiquidPageFrame(
          key: key,
          advancedMaterial: true,
          source: const EdgeInsets.fromLTRB(.1, .2, .1, .7),
          color: Colors.white,
          onSettled: (_) {},
          child: Center(
            child: ValueListenableBuilder<String>(
              valueListenable: label,
              builder: (_, value, _) =>
                  TextButton(onPressed: () => taps++, child: Text(value)),
            ),
          ),
        ),
      ),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 45));
    final render = tester.allRenderObjects
        .whereType<RenderLiquidPageFrame>()
        .toSet()
        .single;
    final snapshot = tester.state<SceneSnapshotState>(
      find.byType(SceneSnapshot),
    );
    expect(render.returnVeil, inExclusiveRange(0.0, 1.0));
    expect(render.returnBlur, 0);
    expect(snapshot.debugFrozen, false);
    label.value = 'current';
    await tester.pump();
    expect(find.text('current'), findsOneWidget);
    expect(snapshot.debugCaptures, 0);
    await tester.pumpAndSettle();
    await tester.tap(find.text('current'));
    expect(taps, 1);
  });
}

class _MotionProbe extends StatefulWidget {
  const _MotionProbe({required this.onPulse});
  final VoidCallback onPulse;
  @override
  State<_MotionProbe> createState() => _MotionProbeState();
}

class _MotionProbeState extends State<_MotionProbe> {
  Listenable? _motion;
  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final next = LiquidMotionScope.maybeOf(context);
    if (identical(next, _motion)) return;
    _motion?.removeListener(widget.onPulse);
    _motion = next;
    _motion?.addListener(widget.onPulse);
  }

  @override
  Widget build(BuildContext context) => const SizedBox();
  @override
  void dispose() {
    _motion?.removeListener(widget.onPulse);
    super.dispose();
  }
}
