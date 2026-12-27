// 测试阅读说明：本文件覆盖“primary_motion_scope_test”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart'
    show LiquidMotionScope, LiquidTransformClock, RenderLiquidSurface;

class _MotionProbe extends StatefulWidget {
  const _MotionProbe({required this.pulses, required this.builds});
  final List<int> pulses, builds;

  @override
  State<_MotionProbe> createState() => _MotionProbeState();
}

class _MotionProbeState extends State<_MotionProbe> {
  Listenable? _motion;
  void _pulse() => widget.pulses.add(1);

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final motion = LiquidMotionScope.maybeOf(context);
    if (identical(_motion, motion)) return;
    _motion?.removeListener(_pulse);
    _motion = motion;
    _motion?.addListener(_pulse);
  }

  @override
  Widget build(BuildContext context) {
    widget.builds.add(1);
    return const SizedBox(width: 20, height: 20);
  }

  @override
  void dispose() {
    _motion?.removeListener(_pulse);
    super.dispose();
  }
}

class _CountBuild extends StatelessWidget {
  const _CountBuild({required this.builds, required this.child});
  final List<int> builds;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    builds.add(1);
    return child;
  }
}

class _PrimaryHarness extends StatefulWidget {
  const _PrimaryHarness({
    super.key,
    required this.background,
    required this.scopeOutside,
  });
  final ValueNotifier<Color> background;
  final bool scopeOutside;

  @override
  State<_PrimaryHarness> createState() => _PrimaryHarnessState();
}

class _PrimaryHarnessState extends State<_PrimaryHarness>
    with SingleTickerProviderStateMixin {
  late final AnimationController _slide = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 330),
  );
  late final Animation<double> _curve = CurvedAnimation(
    parent: _slide,
    curve: Curves.easeOutQuart,
  );
  final builds = <int>[];
  late final Widget contacts = _CountBuild(
    builds: builds,
    child: NativeLiquidContacts(
      onChange: (_) {},
      friend: Column(children: [_card('friend-card'), _card('friend-card-2')]),
      group: Column(children: [_card('group-card')]),
    ),
  );
  late final Widget mine = _CountBuild(
    builds: builds,
    child: Column(children: [_card('mine-card'), _card('mine-card-2')]),
  );
  bool moving = false;

  Widget _card(String id) => Padding(
    padding: const EdgeInsets.all(12),
    child: RepaintBoundary(
      child: LiquidSurface(
        key: ValueKey(id),
        settings: const LiquidSettings(
          blurRadius: 0,
          saturation: 1,
          lensHeight: 24,
          lensAmount: 24,
          highlight: 0,
        ),
        child: const SizedBox(height: 110, width: double.infinity),
      ),
    ),
  );

  Future<void> _select(int index) async {
    if (index != 2) return;
    setState(() => moving = true);
    await _slide.forward(from: 0);
    if (mounted) setState(() => moving = false);
  }

  Widget _pane(Widget child, Animation<Offset> position) => widget.scopeOutside
      ? NativePrimaryMotionScope(
          moving: moving,
          child: SlideTransition(position: position, child: child),
        )
      : SlideTransition(
          position: position,
          child: NativePrimaryMotionScope(moving: moving, child: child),
        );

  @override
  Widget build(BuildContext context) => Stack(
    clipBehavior: Clip.hardEdge,
    children: [
      Positioned.fill(
        child: ValueListenableBuilder<Color>(
          valueListenable: widget.background,
          builder: (_, color, __) => ColoredBox(color: color),
        ),
      ),
      Positioned.fill(
        bottom: 90,
        child: _pane(
          contacts,
          Tween(begin: Offset.zero, end: const Offset(-1, 0)).animate(_curve),
        ),
      ),
      Positioned.fill(
        bottom: 90,
        child: _pane(
          mine,
          Tween(begin: const Offset(1, 0), end: Offset.zero).animate(_curve),
        ),
      ),
      Positioned(
        left: 0,
        right: 0,
        bottom: 10,
        height: 64,
        child: NativeLiquidTabs(onChange: _select),
      ),
    ],
  );

  @override
  void dispose() {
    _slide.dispose();
    super.dispose();
  }
}

Future<List<int>> _pixel(
  WidgetTester tester,
  GlobalKey key,
  Offset point,
) async => (await tester.runAsync(() async {
  final boundary =
      key.currentContext!.findRenderObject() as RenderRepaintBoundary;
  final image = await boundary.toImage(pixelRatio: 1);
  final bytes = (await image.toByteData(format: ui.ImageByteFormat.rawRgba))!;
  final at = (point.dy.floor() * image.width + point.dx.floor()) * 4;
  final result = List.generate(4, (channel) => bytes.getUint8(at + channel));
  image.dispose();
  return result;
}))!;

RenderLiquidSurface _surface(WidgetTester tester, String id) =>
    tester.renderObject<RenderLiquidSurface>(
      find.descendant(
        of: find.byKey(ValueKey(id)),
        matching: find.byWidgetPredicate(
          (widget) => widget.runtimeType.toString() == '_LiquidRenderWidget',
        ),
      ),
    );

void main() {
  testWidgets('one moving page relays frames without rebuilding descendants', (
    tester,
  ) async {
    final pulses = <int>[], builds = <int>[];
    final latePulses = <int>[], lateBuilds = <int>[];
    final first = _MotionProbe(pulses: pulses, builds: builds);
    final second = _MotionProbe(pulses: latePulses, builds: lateBuilds);
    Future<void> mount({
      bool moving = true,
      bool enabled = true,
      bool late = false,
    }) => tester.pumpWidget(
      Directionality(
        textDirection: TextDirection.ltr,
        child: TickerMode(
          enabled: enabled,
          child: NativePrimaryMotionScope(
            moving: moving,
            child: Column(children: [first, if (late) second]),
          ),
        ),
      ),
    );
    await mount();
    expect(LiquidTransformClock.debugListenerCount, 1);
    final initialBuilds = builds.length;
    for (var frame = 0; frame < 12; frame++) {
      await tester.pump(const Duration(microseconds: 8333));
    }
    expect(pulses.length, greaterThanOrEqualTo(12));
    expect(builds.length, initialBuilds);
    await mount(late: true);
    await tester.pump(const Duration(microseconds: 8333));
    expect(latePulses, isNotEmpty);
    expect(LiquidTransformClock.debugListenerCount, 1);
    await mount(late: true, enabled: false);
    expect(LiquidTransformClock.debugListenerCount, 0);
    expect(LiquidTransformClock.debugActive, isFalse);
    final ticks = pulses.length;
    await tester.pump(const Duration(milliseconds: 100));
    expect(pulses.length, ticks);
    await mount(late: true);
    expect(LiquidTransformClock.debugListenerCount, 1);
    await mount(late: true, moving: false);
    expect(LiquidTransformClock.debugListenerCount, 0);
    await mount();
    expect(LiquidTransformClock.debugListenerCount, 1);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
    expect(LiquidTransformClock.debugListenerCount, 0);
    expect(tester.binding.transientCallbackCount, 0);
    expect(tester.takeException(), isNull);
    expect(
      SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
      isNull,
    );
  });

  for (final scopeOutside in [false, true]) {
    testWidgets(
      'scope ${scopeOutside ? 'outside' : 'inside'} page transform tracks real tab click and live glass',
      (tester) async {
        tester.view.devicePixelRatio = 1;
        tester.view.physicalSize = const Size(300, 600);
        addTearDown(tester.view.resetDevicePixelRatio);
        addTearDown(tester.view.resetPhysicalSize);
        expect(
          (await tester.runAsync(LiquidProgram.capabilities))?['shader_ready'],
          isTrue,
        );
        final background = ValueNotifier<Color>(const Color(0xffed374b));
        addTearDown(background.dispose);
        final imageKey = GlobalKey();
        final harnessKey = GlobalKey<_PrimaryHarnessState>();
        await tester.pumpWidget(
          MaterialApp(
            home: RepaintBoundary(
              key: imageKey,
              child: _PrimaryHarness(
                key: harnessKey,
                background: background,
                scopeOutside: scopeOutside,
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
        final friend = _surface(tester, 'friend-card');
        final mine = _surface(tester, 'mine-card');
        final friendFilter = friend.debugLensFilter;
        final initialFriendPaints = friend.debugPaintCount;
        await tester.tapAt(const Offset(250, 558));
        await tester.pump();
        expect(LiquidTransformClock.debugListenerCount, 2);
        final builds = harnessKey.currentState!.builds.length;
        final updates = [
          friend.debugWidgetUpdateCount,
          mine.debugWidgetUpdateCount,
        ];
        final layouts = [friend.debugLayoutCount, mine.debugLayoutCount];
        for (var frame = 0; frame < 24; frame++) {
          await tester.pump(const Duration(microseconds: 8333));
        }
        expect(friend.debugPaintCount, greaterThan(initialFriendPaints + 10));
        expect(
          identical(friend.debugLensFilter, friendFilter),
          isFalse,
          reason:
              'The nested contact scope must also see its parent page translation',
        );
        expect(harnessKey.currentState!.builds.length, builds);
        expect([
          friend.debugWidgetUpdateCount,
          mine.debugWidgetUpdateCount,
        ], updates);
        expect([friend.debugLayoutCount, mine.debugLayoutCount], layouts);
        expect(LiquidTransformClock.debugListenerCount, 2);
        final red = await _pixel(
          tester,
          imageKey,
          tester.getCenter(find.byKey(const ValueKey('mine-card'))),
        );
        background.value = const Color(0xff2874e8);
        await tester.pump(const Duration(microseconds: 8333));
        final blue = await _pixel(
          tester,
          imageKey,
          tester.getCenter(find.byKey(const ValueKey('mine-card'))),
        );
        expect(red[0], greaterThan(red[2] + 20));
        expect(blue[2], greaterThan(blue[0] + 20));
        await tester.pumpAndSettle();
        expect(LiquidTransformClock.debugListenerCount, 0);
        expect(LiquidTransformClock.debugActive, isFalse);
        expect(tester.binding.transientCallbackCount, 0);
        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
        expect(tester.takeException(), isNull);
        expect(
          SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
          isNull,
        );
      },
    );
  }
}
