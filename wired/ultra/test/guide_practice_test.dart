import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:wired_ultra/aurora.dart';
import 'package:wired_ultra/guide_practice.dart';

void main() {
  final swipe = find.byKey(const Key('guide-swipe'));
  final hold = find.byKey(const Key('guide-hold'));
  var completed = 0;
  setUp(() => completed = 0);

  Future<void> open(WidgetTester t, int lesson,
      {bool reduced = false, double height = 310}) async {
    await t.pumpWidget(MaterialApp(
      home: Center(
        child: MediaQuery(
          data: MediaQueryData(
            disableAnimations: reduced,
            textScaler: const TextScaler.linear(2),
          ),
          child: SizedBox(
            width: 300,
            height: height,
            child: GuidePractice(lesson: lesson, onComplete: () => completed++),
          ),
        ),
      ),
    ));
  }

  Future<void> settle(WidgetTester t) async {
    await t.pump();
    await t.pump(const Duration(milliseconds: 300));
    await t.pump(const Duration(milliseconds: 420));
  }

  for (final lesson in [0, 1]) {
    testWidgets('Lesson $lesson follows the drag and only accepts a full swipe',
        (t) async {
      await open(t, lesson);
      final delta = Offset(0, lesson == 0 ? -98 : 98);
      final panel =
          find.byIcon(lesson == 0 ? Icons.search_rounded : Icons.wifi);
      await t.drag(swipe, -delta);
      await settle(t);
      expect(completed, 0);
      await t.drag(swipe, delta * .32);
      await settle(t);
      expect(completed, 0);
      expect(panel, findsNothing);
      final g = await t.startGesture(t.getCenter(swipe));
      await g.moveBy(delta * .6);
      await t.pump();
      final before = t.getCenter(panel);
      await g.moveBy(delta * .4);
      await t.pump();
      expect((t.getCenter(panel).dy - before.dy) * delta.dy, greaterThan(0));
      await g.up();
      await t.pump();
      await t.pump(const Duration(milliseconds: 310));
      expect(panel, findsOneWidget);
      expect(completed, 0);
      await t.drag(swipe, delta);
      await settle(t);
      expect(completed, 1);
    });
  }

  for (final reduced in [true, false]) {
    testWidgets('Practice power key needs 700 ms, reduced = $reduced',
        (t) async {
      await open(t, 2, height: 210, reduced: reduced);
      expect(t.getSize(hold).shortestSide, greaterThanOrEqualTo(48));
      await t.tapAt(t.getCenter(find.byType(GuidePractice)));
      await settle(t);
      expect(completed, 0);
      final aborted = await t.startGesture(t.getCenter(hold));
      await t.pump(const Duration(milliseconds: 699));
      await aborted.up();
      await settle(t);
      expect(completed, 0);
      final g = await t.startGesture(t.getCenter(hold));
      await t.pump(const Duration(milliseconds: 700));
      await t.pump(const Duration(milliseconds: 300));
      expect(completed, 0);
      expect(
          find.byWidgetPredicate(
              (w) => w is CustomPaint && w.painter is RigMark),
          findsOneWidget);
      await t.pump(const Duration(milliseconds: 390));
      expect(completed, 1);
      await g.up();
      await settle(t);
      expect(completed, 1);
    });
  }

  testWidgets('Changing lesson and leaving cancel pending callbacks',
      (t) async {
    await open(t, 0, reduced: true);
    await t.drag(swipe, const Offset(0, -150));
    await t.pump();
    expect(find.byIcon(Icons.search_rounded), findsOneWidget);
    await open(t, 1);
    await settle(t);
    expect(completed, 0);
    await t.drag(swipe, const Offset(0, 100));
    await t.pump();
    await t.pump(const Duration(milliseconds: 290));
    await t.pumpWidget(const SizedBox.shrink());
    await settle(t);
    expect(completed, 0);
  });

  testWidgets('Accessible activation works without a physical key', (t) async {
    await open(t, 2, height: 450);
    t.semantics.tap(find.semantics.byLabel('练习长按电源键唤起助手'));
    await settle(t);
    expect(completed, 1);
  });
}
