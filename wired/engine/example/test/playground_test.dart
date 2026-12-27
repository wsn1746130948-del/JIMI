import 'package:engine_acceptance/playground.dart';
import 'package:engine_motion/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

Finder _item(String key) => find.byKey(ValueKey(key));

Future<void> _mount(WidgetTester t, {bool quiet = false}) async {
  t.view.devicePixelRatio = 1;
  t.view.physicalSize = quiet ? const Size(320, 650) : const Size(390, 810);
  addTearDown(t.view.reset);
  await t.pumpWidget(
    MaterialApp(
      home: Scaffold(
        body: MediaQuery(
          data: MediaQueryData.fromView(
            t.view,
          ).copyWith(disableAnimations: quiet),
          child: const PlaygroundPanel(),
        ),
      ),
    ),
  );
  await t.pumpAndSettle();
}

void main() {
  testWidgets('throw, cancel and tap through a cyclic ticket deck', (t) async {
    await _mount(t);
    final front = _item('ticket-0');
    final start = t.getCenter(front);
    final drag = await t.startGesture(start);
    await drag.moveBy(const Offset(150, 0));
    await t.pump();
    expect(t.getCenter(front).dx, greaterThan(start.dx + 90));
    await drag.cancel();
    await t.pumpAndSettle();
    expect(t.getCenter(front), start);
    final nudge = await t.startGesture(start);
    await nudge.moveBy(const Offset(-36, 0));
    await t.pump(const Duration(milliseconds: 180));
    await nudge.up();
    await t.pumpAndSettle();
    expect(t.getCenter(front), start);
    await t.drag(front, const Offset(-158, 0));
    await t.pumpAndSettle();
    expect(_item('ticket-1'), findsOneWidget);
    await t.drag(_item('ticket-1'), const Offset(164, 0));
    await t.pumpAndSettle();
    await t.tap(_item('ticket-2'));
    await t.pumpAndSettle();
    await t.tap(_item('ticket-3'));
    await t.pumpAndSettle();
    expect(t.getCenter(front), start);
    expect(t.takeException(), isNull);
  });

  testWidgets('2D lens follows a drag, keeps scroll free outside and resets', (
    t,
  ) async {
    await _mount(t);
    final lens = find.byKey(GlassLoupe.lensKey);
    final at = t.getCenter(lens);
    final drag = await t.startGesture(at);
    await drag.moveBy(const Offset(30, 6));
    await t.pump(const Duration(milliseconds: 50));
    await drag.moveBy(const Offset(39, 15));
    await t.pump(const Duration(milliseconds: 70));
    expect(t.getCenter(lens).dx, closeTo(at.dx + 69, .1));
    expect(t.getCenter(lens).dy, closeTo(at.dy + 21, .1));
    expect(t.getSize(lens).width, greaterThan(t.getSize(lens).height));
    await drag.up();
    await t.pumpAndSettle();
    expect(t.getCenter(lens), at + const Offset(69, 21));
    expect(t.getSize(lens).width, t.getSize(lens).height);
    await t.tap(lens);
    await t.pumpAndSettle();
    expect(t.getCenter(lens), at);
    final vertical = await t.startGesture(at);
    await vertical.moveBy(const Offset(0, -8));
    await t.pump();
    await vertical.moveBy(const Offset(0, -29));
    await t.pump();
    expect(t.getCenter(lens).dy, closeTo(at.dy - 37, .1));
    await vertical.cancel();
    await t.pumpAndSettle();
    expect(t.getCenter(lens), at);
    await t.dragFrom(at - const Offset(117, 0), const Offset(0, -240));
    await t.pumpAndSettle();
    expect(t.getCenter(lens).dy, lessThan(at.dy - 100));
    expect(t.takeException(), isNull);
  });

  for (final quiet in [false, true]) {
    testWidgets('fan changes sky and closes, reduced motion = $quiet', (
      t,
    ) async {
      await _mount(t, quiet: quiet);
      final hub = find.byKey(FanMenu.anchorKey);
      await t.drag(_item('playground-scroll'), const Offset(0, -450));
      await t.pumpAndSettle();
      await t.ensureVisible(hub);
      await t.pumpAndSettle();
      await t.tap(hub);
      await t.pump();
      if (!quiet) {
        await t.pump(const Duration(milliseconds: 54));
        await t.tap(hub);
        await t.pumpAndSettle();
        expect(_item('play-fan-0'), findsNothing);
        await t.tap(hub);
      }
      await t.pumpAndSettle();
      expect(_item('play-fan-1').hitTestable(), findsOneWidget);
      await t.tap(_item('play-fan-0'));
      await t.pumpAndSettle();
      expect(_item('play-fan-0'), findsNothing);
      expect(find.text('落日'), findsOneWidget);
      await t.tap(hub);
      await t.pumpAndSettle();
      await t.tap(_item('play-fan-2'));
      await t.pumpAndSettle();
      expect(find.text('晴空'), findsOneWidget);
      expect(t.takeException(), isNull);
      expect(t.binding.transientCallbackCount, 0);
    });
  }
}
