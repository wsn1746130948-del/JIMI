import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  testWidgets(
      'reversals and cancelled gestures release gates on the final frame',
      (t) async {
    final arrivals = <int>[];
    final endings = <int>[];
    late MotionFlow<int> flow;
    await t.pumpWidget(Directionality(
        textDirection: TextDirection.ltr,
        child: MotionHost<int>(
            transitions: const FlutterMotionTransitions(),
            initial: 0,
            parentOf: (page) => page == 0 ? null : 0,
            onSettled: arrivals.add,
            onTransitionEnd: endings.add,
            rebuildOnTick: false,
            builder: (_, f) {
              flow = f;
              return Text('${f.value.target}');
            })));
    expect(endings, isEmpty);
    flow.to(1);
    await t.pump();
    await t.pump(const Duration(milliseconds: 100));
    flow.back();
    expect(endings, isEmpty);
    await t.pumpAndSettle();
    expect(arrivals, isEmpty);
    expect(endings, [0]);
    flow.to(1);
    await t.pumpAndSettle();
    final binding = flow.bind([0, 1]);
    binding.beginReturn();
    binding.dragBy(.33);
    binding.endReturn(confirm: false);
    await t.pumpAndSettle();
    expect(endings, [0, 1, 1]);
    expect(arrivals, [1]);
  });

  testWidgets(
      'only the last presented instant intent reports, never after unmount',
      (t) async {
    late MotionFlow<int> flow;
    final endings = <int>[];
    await t.pumpWidget(MotionHost<int>(
        transitions: const FlutterMotionTransitions(duration: Duration.zero),
        initial: 0,
        parentOf: (_) => null,
        onTransitionEnd: endings.add,
        builder: (_, f) {
          flow = f;
          return const SizedBox.shrink();
        }));
    flow.to(3);
    flow.to(4);
    flow.to(0);
    expect(endings, isEmpty);
    await t.pump();
    expect(endings, [0]);
    flow.to(1);
    await t.pumpWidget(const SizedBox.shrink());
    expect(endings, [0]);
  });

  testWidgets(
      'unobserved conversation projections are bounded, active ones survive',
      (t) async {
    final f = const FlutterMotionTransitions(duration: Duration.zero)
        .createFlow<int>(vsync: t, initial: 1, parentOf: (_) => 0);
    addTearDown(f.dispose);
    final old = f.bind([0, 100]);
    final active = f.bind([0, 1]);
    var calls = 0;
    void changed() {
      calls++;
    }

    active.addListener(changed);
    for (int i = 101; i < 1201; i++) {
      f.bind([0, i]);
    }
    expect(f.bind([0, 1]), same(active));
    expect(f.bind([0, 100]), isNot(same(old)));
    await old.select(1);
    expect(f.value.settled, 100);
    expect(calls, greaterThan(0));
    active.removeListener(changed);
  });

  testWidgets(
      'retarget caps nested clocks while retaining translations and an opt out',
      (t) async {
    final f = const FlutterMotionTransitions()
        .createFlow<int>(vsync: t, initial: 0, parentOf: (_) => 0);
    addTearDown(f.dispose);
    final pages = List.generate(
        5,
        (i) => MotionTabPage(
            destinations: {i},
            child: SizedBox.expand(key: ValueKey('page-$i'))));
    Widget host(bool limit) => Directionality(
        textDirection: TextDirection.ltr,
        child: MotionTabStage<int>(
            flow: f, pages: pages, limitBackgroundTickers: limit));
    await t.pumpWidget(host(true));
    for (final i in [4, 1, 3, 2]) {
      f.to(i);
      await t.pump();
      await t.pump(const Duration(milliseconds: 70));
    }
    Finder tab(int i) => find.byKey(ValueKey('page-$i'));
    bool ticking(int i) => TickerMode.valuesOf(t.element(tab(i))).enabled;
    final order = List.generate(5, (i) => i);
    final before = order.map((i) => t.getTopLeft(tab(i))).toList();
    expect(order.where(ticking).length, 2);
    expect(ticking(2), isTrue);
    await t.pumpWidget(host(false));
    expect(order.where(ticking).length, 5);
    expect(order.map((i) => t.getTopLeft(tab(i))), before);
    await t.pumpAndSettle();
    expect(tab(2), findsOneWidget);
    expect(tab(1), findsNothing);
  });
}
