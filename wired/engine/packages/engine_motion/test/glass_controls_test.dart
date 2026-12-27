import 'dart:ui' as ui;

import 'package:engine_motion/glass.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

Widget app(Widget child, {bool reduced = false}) => MaterialApp(
      home: Material(
        child: MediaQuery(
          data: MediaQueryData(
              size: const Size(800, 600), disableAnimations: reduced),
          child: Center(child: child),
        ),
      ),
    );

GlassControlSurface material(WidgetTester tester) =>
    tester.widget<GlassControlSurface>(find.byType(GlassControlSurface));

void main() {
  testWidgets(
      'one pointer drives contact and signed strain, cancel rebounds '
      'and the idle button stops ticking', (tester) async {
    var taps = 0;
    await tester.pumpWidget(app(GlassButton(
      label: '播放专辑',
      icon: Icons.play_arrow,
      onPressed: () => taps++,
    )));
    await tester.pumpAndSettle();
    final button = find.byType(GlassButton);
    final rect = tester.getRect(button);
    expect(rect.height, greaterThanOrEqualTo(48));
    final first = await tester.startGesture(rect.topLeft + const Offset(12, 15),
        pointer: 1);
    await tester.pump(const Duration(milliseconds: 80));
    await tester.pump(const Duration(milliseconds: 25));
    expect(material(tester).pressure, greaterThan(.1));
    expect(material(tester).contact.dx, lessThan(0));
    expect(material(tester).contact.dy, lessThan(0));
    final second = await tester
        .startGesture(rect.centerRight - const Offset(8, 0), pointer: 2);
    await second.cancel();
    await tester.pump();
    expect(material(tester).contact.dx, lessThan(0));
    await first.moveBy(const Offset(8, 5));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 60));
    expect(material(tester).strain.dx, greaterThan(0));
    expect(material(tester).strain.dy, greaterThan(0));
    await first.cancel();
    await tester.pumpAndSettle();
    expect(material(tester).pressure, 0);
    expect(material(tester).strain, Offset.zero);
    expect(taps, 0);
    expect(tester.binding.transientCallbackCount, 0);
    await tester.tap(button);
    await tester.pumpAndSettle();
    expect(taps, 1);
  });

  testWidgets(
      'a pass-through handle responds outside its ink, without '
      'blocking the button underneath', (tester) async {
    var taps = 0;
    await tester.pumpWidget(app(SizedBox(
        width: 120,
        height: 140,
        child: Stack(
          fit: StackFit.expand,
          children: [
            GestureDetector(
                behavior: HitTestBehavior.opaque, onTap: () => taps++),
            const GlassControl(
              passThrough: true,
              surfaceSize: Size(7, 52),
              surfaceAlignment: AlignmentDirectional.centerStart,
              constraints: BoxConstraints(),
              child: SizedBox.shrink(),
            ),
          ],
        ))));
    final area = tester.getRect(find.byType(GlassControl));
    expect(tester.getSize(find.byType(GlassControlSurface)), const Size(7, 52));
    final finger = await tester.startGesture(area.center + const Offset(16, 0));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 90));
    expect(material(tester).pressure, greaterThan(0));
    expect(material(tester).contact.dx, 1); // clamped to the actual handle
    await finger.up();
    await tester.pumpAndSettle();
    expect(taps, 1);
    expect(tester.binding.transientCallbackCount, 0);
  });

  testWidgets(
      'an existing drag recognizer keeps its entire gesture '
      'and a new press can interrupt a release', (tester) async {
    final moved = <double>[];
    await tester.pumpWidget(app(GestureDetector(
      behavior: HitTestBehavior.opaque,
      onHorizontalDragUpdate: (details) => moved.add(details.delta.dx),
      child: const SizedBox(
          width: 180,
          height: 60,
          child: GlassControl(
            passThrough: true,
            child: Center(child: Text('拖动')),
          )),
    )));
    final rect = tester.getRect(find.byType(GlassControl));
    final drag =
        await tester.startGesture(rect.centerLeft + const Offset(28, 0));
    await tester.pump();
    await drag.moveBy(const Offset(30, -10));
    await tester.pump();
    await drag.moveBy(const Offset(32, -9));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));
    final pose = material(tester);
    expect(
        moved.fold<double>(0, (total, next) => total + next), greaterThan(0));
    expect(pose.strain.dx, greaterThan(.1));
    expect(pose.strain.dy, lessThan(-.1));
    await drag.up();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 35));
    final partial = material(tester).pressure;
    final retouch = await tester.startGesture(rect.center);
    await tester.pump();
    expect(material(tester).pressure, closeTo(partial, .001));
    await retouch.cancel();
    await tester.pumpAndSettle();
    expect(material(tester).strain, Offset.zero);
    expect(tester.binding.transientCallbackCount, 0);
  });

  testWidgets(
      'icon and switch provide 48dp targets, precise spoken states, '
      'keyboard activation, hover and disabled behavior', (tester) async {
    final focus = FocusNode();
    addTearDown(focus.dispose);
    bool value = false;
    var taps = 0;
    var enabled = true;
    late StateSetter change;
    await tester.pumpWidget(app(StatefulBuilder(builder: (context, setState) {
      change = setState;
      return Column(mainAxisSize: MainAxisSize.min, children: [
        GlassIconButton(
            icon: Icons.close, tooltip: '关闭详情', onPressed: () => taps++),
        GlassChoice(
            label: '显示网格',
            value: value,
            focusNode: focus,
            onChanged: enabled ? (v) => setState(() => value = v) : null),
      ]);
    })));
    expect(tester.getSize(find.byType(GlassIconButton)).shortestSide,
        greaterThanOrEqualTo(48));
    final iconNode = tester.getSemantics(find.bySemanticsLabel('关闭详情'));
    expect(iconNode.getSemanticsData().flagsCollection.isButton, isTrue);
    iconNode.owner!.performAction(iconNode.id, ui.SemanticsAction.tap);
    await tester.pumpAndSettle();
    expect(taps, 1);
    final choice = find.byType(GlassChoice);
    final choiceSurface =
        find.descendant(of: choice, matching: find.byType(GlassControlSurface));
    final mouse = await tester.createGesture(kind: ui.PointerDeviceKind.mouse);
    addTearDown(mouse.removePointer);
    await mouse.addPointer(location: Offset.zero);
    await mouse.moveTo(tester.getCenter(choice));
    await tester.pump();
    expect(tester.widget<GlassControlSurface>(choiceSurface).hovered, isTrue);
    await mouse.moveTo(Offset.zero);
    await tester.pump();
    expect(tester.widget<GlassControlSurface>(choiceSurface).hovered, isFalse);
    focus.requestFocus();
    await tester.pumpAndSettle();
    expect(tester.widget<GlassControlSurface>(choiceSurface).focused, isTrue);
    await tester.sendKeyEvent(LogicalKeyboardKey.space);
    await tester.pumpAndSettle();
    expect(value, isTrue);
    final flags = tester
        .getSemantics(find.bySemanticsLabel('显示网格'))
        .getSemanticsData()
        .flagsCollection;
    expect(flags.isToggled, ui.Tristate.isTrue);
    await tester.sendKeyEvent(LogicalKeyboardKey.enter);
    await tester.pumpAndSettle();
    expect(value, isFalse);
    change(() => enabled = false);
    await tester.pumpAndSettle();
    final disabled =
        tester.getSemantics(find.bySemanticsLabel('显示网格')).getSemanticsData();
    expect(disabled.hasAction(ui.SemanticsAction.tap), isFalse);
    expect(disabled.flagsCollection.isEnabled, ui.Tristate.isFalse);
    await tester.tapAt(tester.getCenter(choice));
    await tester.pumpAndSettle();
    expect(value, isFalse);
    expect(tester.widget<GlassControlSurface>(choiceSurface).enabled, isFalse);
  });

  testWidgets(
      'reduced motion clears the active simulation; activation and '
      'controlled selection still work', (tester) async {
    var taps = 0;
    Widget view(bool reduced) =>
        app(GlassButton(label: '确定', onPressed: () => taps++),
            reduced: reduced);
    await tester.pumpWidget(view(false));
    final down =
        await tester.startGesture(tester.getCenter(find.byType(GlassButton)));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(material(tester).pressure, greaterThan(0));
    await tester.pumpWidget(view(true));
    expect(material(tester).pressure, 0);
    expect(material(tester).strain, Offset.zero);
    await down.up();
    await tester.pumpAndSettle();
    expect(taps, 1);
    final finger =
        await tester.startGesture(tester.getCenter(find.byType(GlassButton)));
    await tester.pump(const Duration(milliseconds: 120));
    expect(material(tester).pressure, 0);
    await finger.up();
    await tester.pumpAndSettle();
    expect(taps, 2);
  });
  testWidgets(
      'explicit foreground reaches the renderer and the label in high contrast',
      (tester) async {
    const darkInk = Color(0xff0c2741);
    await tester.pumpWidget(MaterialApp(
        home: MediaQuery(
      data: const MediaQueryData(highContrast: true),
      child: Material(
          child: Center(
              child: GlassButton(
        label: '确认',
        foregroundColor: darkInk,
        onPressed: () {},
      ))),
    )));
    final surface = material(tester);
    expect(surface.foregroundColor, darkInk);
    final text = tester.element(find.text('确认'));
    expect(DefaultTextStyle.of(text).style.color, darkInk);
    final tap =
        await tester.startGesture(tester.getCenter(find.byType(GlassButton)));
    await tester.pump(const Duration(milliseconds: 90));
    expect(material(tester).pressure, 0);
    await tap.cancel();
    await tester.pumpAndSettle();
    expect(tester.binding.transientCallbackCount, 0);
  });
}
