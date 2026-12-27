import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  testWidgets(
      'custom page follows the same reversible clock, pauses input on exit and is superseded',
      (t) async {
    final targets = <int>[];
    final flow = const FlutterMotionTransitions(
      duration: Duration(milliseconds: 500),
      curve: Curves.linear,
    ).createFlow<int>(
        vsync: t, initial: 0, parentOf: (_) => 0, onSettled: targets.add);
    addTearDown(flow.dispose);
    int taps = 0;
    double? first, second;
    await t.pumpWidget(MaterialApp(
      home: WiredStyle(
        pageBuilder: (_, w, child) {
          first = w;
          return FractionalTranslation(
              translation: Offset(0, 1 - w), child: child);
        },
        child: WiredStyle(
          duration: Duration.zero,
          child: Stack(fit: StackFit.expand, children: [
            MotionPageLayer<int>(
              flow: flow,
              destination: 1,
              builder: (_) => GestureDetector(
                  onTap: () => taps++,
                  behavior: HitTestBehavior.opaque,
                  child: const SizedBox.expand(key: ValueKey('a'))),
            ),
            MotionPageLayer<int>(
              flow: flow,
              destination: 2,
              transitionBuilder: (_, w, child) {
                second = w;
                return Transform.scale(scale: .8 + .2 * w, child: child);
              },
              builder: (_) => const SizedBox.expand(key: ValueKey('b')),
            ),
          ]),
        ),
      ),
    ));
    final a = flow.to(1);
    await t.pump();
    await t.pump(const Duration(milliseconds: 200));
    expect(first, closeTo(.4, 1e-6));
    expect(t.getTopLeft(find.byKey(const ValueKey('a'))).dy, closeTo(360, .1));
    final returning = flow.back();
    await t.pump();
    expect(await a, MotionOutcome.superseded);
    expect(first, closeTo(.4, 1e-6));
    await t.tapAt(const Offset(120, 520));
    expect(taps, 0);
    await t.pump(const Duration(milliseconds: 50));
    expect(first, closeTo(.3, 1e-6));
    final b = flow.to(2);
    await t.pump();
    expect(await returning, MotionOutcome.superseded);
    expect(second, 0);
    expect(first, closeTo(.3, 1e-6));
    await t.pump(const Duration(milliseconds: 250));
    expect(first, closeTo(.15, 1e-6));
    expect(second, closeTo(.5, 1e-6));
    await t.pumpAndSettle();
    expect(await b, MotionOutcome.settled);
    expect(second, 1);
    expect(targets, [2]);
    expect(find.byKey(const ValueKey('a')), findsNothing);
    await t.pumpWidget(const SizedBox.shrink());
  });

  testWidgets(
      'nested opt-out restores built-in slide, reduced mode commits custom page directly',
      (t) async {
    final flow = const FlutterMotionTransitions(
      duration: Duration(milliseconds: 600),
      curve: Curves.linear,
    ).createFlow<int>(vsync: t, initial: 0, parentOf: (_) => 0);
    addTearDown(flow.dispose);
    final observed = <double>[];
    await t.pumpWidget(MaterialApp(
        home: WiredStyle(
      pageBuilder: (_, w, child) {
        observed.add(w);
        return child;
      },
      child: Stack(fit: StackFit.expand, children: [
        WiredStyle(
            inherit: false,
            child: MotionPageLayer<int>(
                flow: flow,
                destination: 1,
                builder: (_) => const SizedBox.expand(key: ValueKey('page')))),
        MotionPageLayer<int>(
            flow: flow,
            destination: 2,
            builder: (_) => const SizedBox.expand()),
      ]),
    )));
    flow.to(1);
    await t.pump();
    await t.pump(const Duration(milliseconds: 300));
    expect(observed, isEmpty);
    expect(
        t.getTopLeft(find.byKey(const ValueKey('page'))).dx, closeTo(400, .1));
    flow.setReducedMotion(true);
    flow.to(2);
    await t.pump();
    expect(observed, [1]);
    expect(flow.value.phase, MotionPhase.idle);
    await t.pumpWidget(const SizedBox.shrink());
  });
}
