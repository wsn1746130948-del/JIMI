import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

MotionFlow<int> _router(WidgetTester tester, [int initial = 0]) =>
    const FlutterMotionTransitions(
            duration: Duration(milliseconds: 320), curve: Curves.linear)
        .createFlow(vsync: tester, initial: initial, parentOf: (_) => 0);

void main() {
  testWidgets(
      'an in-tab detail does not rebuild visited tab layers on every tick',
      (tester) async {
    final flow = _router(tester);
    addTearDown(flow.dispose);
    await tester.pumpWidget(Directionality(
      textDirection: TextDirection.ltr,
      child: MotionTabStage<int>(
        flow: flow,
        pages: [
          for (var i = 0; i < 5; i++)
            MotionTabPage(
                destinations: {i, if (i == 0) 10},
                child: SizedBox.expand(key: ValueKey('page$i'))),
        ],
      ),
    ));
    flow.setReducedMotion(true);
    for (final tab in [1, 2, 3, 4, 0]) {
      await flow.to(tab);
      await tester.pump();
    }
    flow.setReducedMotion(false);
    List<Widget> layers() => [
          for (var i = 0; i < 5; i++)
            tester
                .widget<Offstage>(find.byKey(ValueKey(i), skipOffstage: false)),
        ];
    var previous = layers();
    Future<int> replacements(int target, int first) async {
      final result = flow.to(target);
      await tester.pump();
      var count = 0;
      for (var tick = 1; tick <= 20; tick++) {
        await tester.pump(const Duration(milliseconds: 16));
        final now = layers();
        for (var i = first; i < now.length; i++) {
          if (!identical(now[i], previous[i])) count++;
        }
        previous = now;
      }
      await tester.pumpAndSettle();
      expect(await result, MotionOutcome.settled);
      previous = layers();
      return count;
    }

    final detail = await replacements(10, 0);
    final hidden = await replacements(1, 2);
    debugPrint('20 ticks / 5 visited tabs: in-tab replacements=$detail '
        'unrelated replacements during tab switch=$hidden');
    expect(detail, 0);
    expect(hidden, 0);
    expect(find.byKey(const ValueKey('page1')), findsOneWidget);
    expect(find.byKey(const ValueKey('page0')), findsNothing);
    expect(tester.binding.hasScheduledFrame, isFalse);
  });

  testWidgets('tab cache reflects new children, direction, tab count and flow',
      (tester) async {
    final first = _router(tester);
    final second = _router(tester, 1);
    addTearDown(first.dispose);
    addTearDown(second.dispose);
    Widget host(MotionFlow<int> flow, String label, TextDirection direction,
            {int count = 3}) =>
        Directionality(
          textDirection: direction,
          child: MotionTabStage<int>(
            flow: flow,
            pages: [
              for (var i = 0; i < count; i++)
                MotionTabPage(
                    destinations: {i},
                    child: SizedBox.expand(key: ValueKey('$label$i'))),
            ],
          ),
        );

    await tester.pumpWidget(host(first, 'old', TextDirection.ltr));
    first.to(1);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 160));
    final left = tester.getTopLeft(find.byKey(const ValueKey('old0'))).dx;
    expect(left, lessThan(0));
    await tester.pumpWidget(host(first, 'new', TextDirection.rtl, count: 2));
    expect(
        find.byKey(const ValueKey('old0'), skipOffstage: false), findsNothing);
    expect(tester.getTopLeft(find.byKey(const ValueKey('new0'))).dx, -left);
    first.back();
    await tester.pump();
    expect(tester.getTopLeft(find.byKey(const ValueKey('new0'))).dx, -left);
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('new1')), findsNothing);
    expect(find.byKey(const ValueKey('new1'), skipOffstage: false),
        findsOneWidget);

    await tester.pumpWidget(host(second, 'new', TextDirection.rtl));
    expect(
        find.byKey(const ValueKey('new0'), skipOffstage: false), findsNothing);
    expect(find.byKey(const ValueKey('new1')), findsOneWidget);
    first.to(2);
    await tester.pumpAndSettle();
    expect(
        find.byKey(const ValueKey('new2'), skipOffstage: false), findsNothing);
  });

  testWidgets(
      'redirecting in place updates input, semantics and ticker ownership',
      (tester) async {
    final flow = _router(tester);
    addTearDown(flow.dispose);
    final stage = MotionTabStage<int>(
      flow: flow,
      pages: const [
        MotionTabPage(
            destinations: {0}, child: SizedBox.expand(key: ValueKey('a'))),
        MotionTabPage(
            destinations: {1}, child: SizedBox.expand(key: ValueKey('b'))),
      ],
    );
    Widget host(TextDirection direction) =>
        Directionality(textDirection: direction, child: stage);
    Finder page(String key) => find.byKey(ValueKey(key), skipOffstage: false);
    W wrapper<W extends Widget>(String key) => tester.widget<W>(find
        .ancestor(
          of: page(key),
          matching: find.byType(W, skipOffstage: false),
        )
        .first);
    void check(String key, {required bool active, required bool visible}) {
      expect(wrapper<IgnorePointer>(key).ignoring, !active);
      expect(wrapper<ExcludeSemantics>(key).excluding, !active);
      expect(wrapper<ExcludeFocus>(key).excluding, !active);
      expect(wrapper<TickerMode>(key).enabled, visible);
      expect(wrapper<Offstage>(key).offstage, !visible);
    }

    await tester.pumpWidget(host(TextDirection.ltr));
    flow.to(1);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 90));
    check('a', active: false, visible: true);
    check('b', active: true, visible: true);
    final dx = tester.getTopLeft(page('a')).dx;
    expect(dx, lessThan(0));
    await tester.pumpWidget(host(TextDirection.rtl));
    expect(tester.getTopLeft(page('a')).dx, -dx);
    flow.back();
    await tester.pump();
    expect(tester.getTopLeft(page('a')).dx, -dx);
    check('a', active: true, visible: true);
    check('b', active: false, visible: true);
    await tester.pumpAndSettle();
    check('b', active: false, visible: false);
  });
}
