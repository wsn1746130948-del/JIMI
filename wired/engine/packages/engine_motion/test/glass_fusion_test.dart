import 'package:engine_motion/glass.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

const _left = ValueKey('left');
const _right = ValueKey('right');

class _Fixture extends StatefulWidget {
  const _Fixture(
      {this.reduced = false, this.source = true, this.disabled = false});
  final bool reduced, source, disabled;
  @override
  State<_Fixture> createState() => _FixtureState();
}

class _FixtureState extends State<_Fixture> {
  bool expanded = false;
  final commits = <bool>[];
  final activations = <int>[];
  final modes = <bool>[];
  int captures = 0;
  void change(bool next) {
    commits.add(next);
    setState(() => expanded = next);
  }

  @override
  Widget build(BuildContext context) {
    final group = Center(
        child: SizedBox(
      width: 260,
      height: 110,
      child: GlassFusionGroup(
        expanded: expanded,
        onExpansionChanged: change,
        onRefractionChanged: modes.add,
        actions: [
          GlassFusionAction(
              id: 0,
              key: _left,
              label: 'Left',
              compactRect: const Rect.fromLTWH(65, 23, 64, 64),
              expandedRect: const Rect.fromLTWH(15, 23, 64, 64),
              onPressed: () => activations.add(0),
              child: const Icon(Icons.edit)),
          GlassFusionAction(
              id: 1,
              key: _right,
              label: 'Right',
              compactRect: const Rect.fromLTWH(131, 23, 64, 64),
              expandedRect: const Rect.fromLTWH(181, 23, 64, 64),
              onPressed: widget.disabled ? null : () => activations.add(1),
              child: const Icon(Icons.close)),
        ],
      ),
    ));
    return MaterialApp(
        home: MediaQuery(
      data: MediaQueryData(disableAnimations: widget.reduced),
      child: widget.source
          ? GlassScene(
              onCapture: (_) => captures++,
              backdrop: const ColoredBox(color: Color(0xff286298)),
              child: group,
            )
          : group,
    ));
  }
}

GlassFusionSurface readFrame(WidgetTester t) =>
    t.widget<GlassFusionSurface>(find.byType(GlassFusionSurface));

Future<_FixtureState> mount(WidgetTester t,
    [_Fixture fixture = const _Fixture()]) async {
  await t.pumpWidget(fixture);
  await t.pumpAndSettle();
  return t.state<_FixtureState>(find.byType(_Fixture));
}

void main() {
  testWidgets('pressed ink and glass move together without moving hit targets',
      (t) async {
    final host = await mount(t);
    final left = find.byKey(_left);
    final ink = find.byIcon(Icons.edit);
    final other = find.byIcon(Icons.close);
    final topLeft = t.getTopLeft(find.byType(GlassFusionSurface));
    final start = t.getRect(ink);
    final sibling = t.getRect(other);
    final hit = t.getRect(left);
    final gesture = await t.startGesture(hit.center);
    await t.pump();
    await t.pump(const Duration(milliseconds: 130));
    final frame = readFrame(t);
    final lens = frame.lensRectangles.first.shift(topLeft);
    final content = t.getRect(ink);
    expect(content.center.dy, greaterThan(start.center.dy + 1));
    expect((content.center - lens.center).distance, lessThan(.001));
    expect(content.width / start.width, closeTo(lens.width / hit.width, .001));
    expect(t.getRect(left), hit);
    expect(t.getRect(other), sibling);
    expect(t.getSize(ink), start.size);
    await gesture.up();
    await t.pumpAndSettle();
    expect(host.activations, [0]);
    expect(t.getRect(ink), start);
  });

  testWidgets(
      'independent semantic targets, taps, disabled action and keyboard fallback',
      (t) async {
    final host = await mount(t, const _Fixture(source: false, disabled: true));
    expect(host.modes.last, false);
    expect(
        t.getSemantics(find.byKey(_left)),
        matchesSemantics(
            label: 'Left',
            isButton: true,
            hasEnabledState: true,
            isEnabled: true,
            hasTapAction: true));
    expect(
        t.getSemantics(find.byKey(_right)),
        matchesSemantics(
            label: 'Right', isButton: true, hasEnabledState: true));
    await t.tap(find.byKey(_right));
    await t.tap(find.byKey(_left));
    await t.pumpAndSettle();
    expect(host.activations, [0]);
    await t.sendKeyEvent(LogicalKeyboardKey.tab);
    await t.pumpAndSettle();
    await t.sendKeyEvent(LogicalKeyboardKey.enter);
    await t.pumpAndSettle();
    expect(host.activations, [0, 0]);
  });

  testWidgets(
      'drag is continuous in both directions and cancellation returns to declared pose',
      (t) async {
    final host = await mount(t);
    final left = find.byKey(_left);
    final identity = t.element(left);
    final at = t.getCenter(left);
    final drag = await t.startGesture(at);
    await t.pump();
    await t.pump(const Duration(milliseconds: 100));
    expect(readFrame(t).pressure, greaterThan(.5));
    await drag.moveBy(const Offset(-6, 0));
    await t.pump();
    expect(readFrame(t).progress, closeTo(.12, .001));
    await drag.moveBy(const Offset(-24, 0));
    await t.pump();
    expect(readFrame(t).progress, closeTo(.6, .001));
    await drag.moveBy(const Offset(10, 0));
    await t.pump();
    expect(readFrame(t).progress, closeTo(.4, .001));
    await drag.cancel();
    await t.pumpAndSettle();
    expect(readFrame(t).progress, 0);
    expect(readFrame(t).pressure, 0);
    expect(host.commits, isEmpty);
    expect(host.activations, isEmpty);
    expect(t.element(left), same(identity));
    expect(t.getCenter(left), at);
  });

  testWidgets('cancelling past the commit threshold never changes the target',
      (t) async {
    final host = await mount(t);
    final right = find.byKey(_right);
    for (final expanded in [false, true]) {
      if (expanded) {
        host.change(true);
        await t.pumpAndSettle();
        host.commits.clear();
      }
      final start = t.getRect(right);
      final drag = await t.startGesture(start.center);
      await drag.moveBy(Offset(expanded ? -38 : 38, 0));
      await t.pump(const Duration(milliseconds: 70));
      expect(readFrame(t).progress, closeTo(expanded ? .24 : .76, .001));
      await drag.cancel();
      await t.pumpAndSettle();
      expect(t.getRect(right), start);
      expect(host.commits, isEmpty);
      expect(host.activations, isEmpty);
    }
  });

  testWidgets('a split and a join commit once each and never activate a button',
      (t) async {
    final host = await mount(t);
    expect(host.modes.last, true);
    final initial = host.captures;
    await t.drag(find.byKey(_left), const Offset(-43, 0));
    await t.pumpAndSettle();
    expect(readFrame(t).progress, 1);
    await t.drag(find.byKey(_right), const Offset(-44, 0));
    await t.pumpAndSettle();
    expect(readFrame(t).progress, 0);
    expect(host.commits, [true, false]);
    expect(host.activations, isEmpty);
    expect(t.binding.hasScheduledFrame, false);
    expect(host.captures, initial);
  });

  testWidgets('mid-spring target change keeps pose and foreground identity',
      (t) async {
    final host = await mount(t);
    final before = t.element(find.byKey(_right));
    host.change(true);
    await t.pump();
    await t.pump(const Duration(milliseconds: 85));
    final pose = readFrame(t).rectangles.last;
    expect(readFrame(t).progress, inExclusiveRange(0, 1));
    host.change(false);
    await t.pump();
    expect(readFrame(t).rectangles.last, pose);
    await t.pumpAndSettle();
    expect(readFrame(t).progress, 0);
    expect(t.element(find.byKey(_right)), same(before));
    await t.tap(find.byKey(_right));
    await t.tap(find.byKey(_left));
    expect(host.activations, [1, 0]);
  });

  testWidgets(
      'reduced motion responds without oscillation and disposes during drag',
      (t) async {
    final host = await mount(t, const _Fixture(reduced: true));
    final drag = await t.startGesture(t.getCenter(find.byKey(_right)));
    await drag.moveBy(const Offset(43, 0));
    await t.pump();
    expect(readFrame(t).progress, 0);
    expect(readFrame(t).pressure, 0);
    await drag.up();
    await t.pump();
    expect(readFrame(t).progress, 1);
    expect(host.commits, [true]);
    final next = await t.startGesture(t.getCenter(find.byKey(_right)));
    await next.moveBy(const Offset(-26, 0));
    await t.pumpWidget(const SizedBox.shrink());
    await next.cancel();
    await t.pumpAndSettle();
    expect(t.takeException(), isNull);
  });
}
