import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  testWidgets(
      'a cropped backdrop uses its own origin and releases it on empty input or detach',
      (t) async {
    const sample = ValueKey('sample');
    Widget build(Rect region) => MaterialApp(
        home: Center(
            child: SizedBox(
                width: 300,
                height: 400,
                child: GlassScene(
                    captureRegion: region,
                    backdrop: const ColoredBox(color: Colors.amber),
                    child: const Stack(children: [
                      Positioned(
                          top: 349,
                          left: 72,
                          child: SizedBox(key: sample, width: 30, height: 20))
                    ])))));
    await t.pumpWidget(build(const Rect.fromLTWH(48, 310, 290, 150)));
    final box = t.renderObject<RenderBox>(find.byKey(sample));
    final source = GlassScene.sourceOf(t.element(find.byKey(sample)))!;
    void notify() {}
    source.addListener(notify);
    await t.pumpAndSettle();
    expect(source.hasImage, isTrue);
    expect(source.logicalSize, const Size(252, 90));
    expect(MatrixUtils.transformPoint(source.transformFrom(box)!, Offset.zero),
        const Offset(24, 39));
    await t.pumpWidget(build(const Rect.fromLTWH(0, 500, 100, 60)));
    await t.pumpAndSettle();
    expect(source.hasImage, isFalse);
    await t.pumpWidget(build(const Rect.fromLTWH(4, 300, 296, 100)));
    await t.pumpAndSettle();
    expect(MatrixUtils.transformPoint(source.transformFrom(box)!, Offset.zero),
        const Offset(68, 49));
    source.removeListener(notify);
    expect(source.hasImage, isFalse);
  });
  testWidgets(
      'reverse and retarget tabs without a position jump, retain page identity and detach hidden chrome',
      (t) async {
    final commits = <int>[];
    final flow = const FlutterMotionTransitions().createFlow<int>(
        vsync: t,
        initial: 0,
        parentOf: (d) => d == 0 ? null : (d == 3 ? 2 : 0),
        onSettled: commits.add);
    addTearDown(flow.dispose);
    const bar = ValueKey('bar');
    Finder page(int i) => find.byKey(ValueKey(i + 100));
    await t.pumpWidget(MaterialApp(
        home: Stack(fit: StackFit.expand, children: [
      MotionTabStage<int>(flow: flow, pages: [
        for (int i = 0; i < 3; i++)
          MotionTabPage(
              destinations: {i, if (i == 2) 3},
              child: SizedBox.expand(key: ValueKey(i + 100)))
      ]),
      MotionTabBarLayer<int>(
          flow: flow,
          visibleAt: const {0, 1, 2},
          child: const SizedBox(key: bar))
    ])));
    final first = t.element(page(0));
    flow.to(1);
    await t.pump();
    await t.pump(const Duration(milliseconds: 140));
    final p0 = t.getTopLeft(page(0)), p1 = t.getTopLeft(page(1));
    expect(p0.dx, lessThan(0));
    expect(p1.dx, greaterThan(0));
    expect(t.getTopRight(page(0)).dx, closeTo(p1.dx, 1e-6));
    flow.back();
    await t.pump();
    expect(t.getTopLeft(page(0)), p0);
    flow.to(2);
    await t.pump();
    expect(t.getTopLeft(page(1)), p1);
    await t.pumpAndSettle();
    expect(commits, [2]);
    expect(t.getTopLeft(page(2)), Offset.zero);
    flow.to(3);
    await t.pumpAndSettle();
    expect(find.byKey(bar), findsNothing);
    expect(t.getTopLeft(page(2)), Offset.zero);
    flow.back();
    await t.pumpAndSettle();
    expect(find.byKey(bar), findsOneWidget);
    flow.back();
    await t.pumpAndSettle();
    expect(t.element(page(0)), same(first));
    expect(commits, [2, 3, 2, 0]);
  });
}
