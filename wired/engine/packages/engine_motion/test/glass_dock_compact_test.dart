import 'package:engine_motion/glass.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

final _handle = find.byKey(const ValueKey('glass-dock-handle'));
final _anchor = find.byIcon(Icons.link_rounded);
final _star = find.byIcon(Icons.auto_awesome_rounded);

GlassFusionShape _shape(WidgetTester t) =>
    t.widget<GlassControlSurface>(find.byType(GlassControlSurface)).fusion!;

Future<List<bool>> _mount(WidgetTester t,
    {double width = 320, bool still = false}) async {
  var docked = true;
  final changes = <bool>[];
  await t.pumpWidget(MaterialApp(
      home: Scaffold(
          body: MediaQuery(
              data: MediaQueryData(disableAnimations: still),
              child: SizedBox(
                  width: width,
                  child: StatefulBuilder(
                    builder: (context, rebuild) => GlassDock(
                      docked: docked,
                      onChanged: (value) => rebuild(() {
                        docked = value;
                        changes.add(value);
                      }),
                    ),
                  ))))));
  await t.pumpAndSettle();
  return changes;
}

void _expectCircle(WidgetTester t) {
  final shape = _shape(t);
  expect(shape.anchor, shape.moving);
  expect(_star, findsOneWidget);
  expect(_anchor, findsNothing);
  expect(t.getCenter(_star), shape.moving);
  expect(t.getRect(_handle),
      Rect.fromCircle(center: shape.moving, radius: shape.radius));
  expect(shape.outline().getBounds(), t.getRect(_handle));
  expect(find.byTooltip('分开玻璃'), findsOneWidget);
}

void main() {
  testWidgets(
      'one centered glyph and both edges activate the same round button',
      (t) async {
    final changes = await _mount(t);
    _expectCircle(t);
    final hit = t.getRect(_handle);
    for (final sign in [-1, 1]) {
      final press = await t
          .startGesture(hit.center + Offset(sign * (hit.width / 2 - 2), 0));
      await t.pump();
      await t.pump(const Duration(milliseconds: 120));
      final shape = _shape(t);
      expect(shape.anchor, shape.moving);
      expect(t.getCenter(_star), shape.moving);
      expect(t.getRect(_handle), hit);
      await press.up();
      await t.pumpAndSettle();
      expect(_anchor, findsOneWidget);
      expect(find.byTooltip('合并玻璃'), findsOneWidget);
      await t.tap(_handle);
      await t.pumpAndSettle();
      _expectCircle(t);
    }
    expect(changes, [false, true, false, true]);
    expect(t.binding.hasScheduledFrame, isFalse);
  });

  testWidgets(
      'in-flight reversal keeps the single keyboard button and its pose',
      (t) async {
    final changes = await _mount(t);
    expect(
        t.getSemantics(find.byType(IconButton)),
        matchesSemantics(
            isButton: true,
            hasTapAction: true,
            hasEnabledState: true,
            isEnabled: true,
            isFocusable: true,
            hasFocusAction: true,
            tooltip: '分开玻璃'));
    await t.sendKeyEvent(LogicalKeyboardKey.tab);
    await t.pumpAndSettle();
    await t.sendKeyEvent(LogicalKeyboardKey.enter);
    await t.pump();
    await t.pump(const Duration(milliseconds: 65));
    final mid = _shape(t);
    expect(mid.moving.dx - mid.anchor.dx, inExclusiveRange(0, 232));
    await t.sendKeyEvent(LogicalKeyboardKey.space);
    await t.pump();
    expect(_shape(t).moving, mid.moving);
    await t.pumpAndSettle();
    _expectCircle(t);
    expect(changes, [false, true]);
  });

  testWidgets('drag reveal is reversible and cancellation leaves no stray icon',
      (t) async {
    final changes = await _mount(t);
    final drag = await t.startGesture(t.getCenter(_handle));
    await drag.moveBy(const Offset(90, 0));
    await t.pump();
    expect(_anchor, findsOneWidget);
    await drag.moveBy(const Offset(-70, 0));
    await t.pump();
    expect(_anchor, findsNothing);
    expect(_shape(t).moving.dx - _shape(t).anchor.dx, closeTo(20, .001));
    await drag.moveBy(const Offset(170, 0));
    await t.pump();
    await drag.cancel();
    await t.pumpAndSettle();
    _expectCircle(t);
    expect(changes, isEmpty);
  });

  testWidgets('reduced motion holds the circle until drag commit at 48dp',
      (t) async {
    final changes = await _mount(t, width: 148, still: true);
    _expectCircle(t);
    expect(t.getSize(_handle), const Size.square(48));
    final drag = await t.startGesture(t.getCenter(_handle));
    await drag.moveBy(const Offset(63, 0));
    await t.pump();
    _expectCircle(t);
    await drag.up();
    await t.pump();
    expect(_anchor, findsOneWidget);
    expect(changes, [false]);
    await t.tap(_handle);
    await t.pump();
    _expectCircle(t);
    expect(changes, [false, true]);
  });

  testWidgets('small fallback retains a single labelled, tappable icon',
      (t) async {
    final changes = await _mount(t, width: 112);
    expect(t.getSize(_handle), const Size.square(48));
    expect(_star, findsOneWidget);
    expect(find.bySemanticsLabel('分开玻璃'), findsOneWidget);
    await t.tap(_handle);
    await t.pumpAndSettle();
    expect(find.bySemanticsLabel('合并玻璃'), findsOneWidget);
    expect(changes, [false]);
  });
}
