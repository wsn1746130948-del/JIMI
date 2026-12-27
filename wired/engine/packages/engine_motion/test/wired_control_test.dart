import 'dart:ui' as ui;

import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

Widget _app(Widget child, {bool reduced = false}) => MaterialApp(
      home: Material(
        child: MediaQuery(
          data: MediaQueryData(disableAnimations: reduced),
          child: Center(child: child),
        ),
      ),
    );

void main() {
  testWidgets('scoped UI applies to a subtree, local UI wins on each control',
      (tester) async {
    var taps = 0;
    void tap() => taps++;
    Widget decorate(BuildContext context, WiredControlState state, Widget child,
            Widget defaultSurface) =>
        ColoredBox(color: Colors.orange, child: child);
    Widget controls({WiredControlBuilder? override}) => Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            GlassControl(
                controlBuilder: override,
                onPressed: tap,
                child: const Text('卡片')),
            GlassButton(controlBuilder: override, label: '播放', onPressed: tap),
            GlassIconButton(
                controlBuilder: override,
                icon: Icons.close,
                tooltip: '关闭',
                onPressed: tap),
            GlassChoice(
                controlBuilder: override,
                label: '跟随',
                value: false,
                onChanged: (_) => tap()),
          ],
        );
    await tester
        .pumpWidget(_app(Column(mainAxisSize: MainAxisSize.min, children: [
      WiredStyle(
        controlBuilder: (context, state, child, builtIn) =>
            ColoredBox(color: Colors.cyan, child: builtIn),
        child: Row(mainAxisSize: MainAxisSize.min, children: [
          controls(),
          controls(override: decorate),
        ]),
      ),
      GlassButton(label: '默认', onPressed: tap),
    ])));
    Finder boxes(Color color) => find.byWidgetPredicate(
        (widget) => widget is ColoredBox && widget.color == color);
    expect(boxes(Colors.cyan), findsNWidgets(4));
    expect(boxes(Colors.orange), findsNWidgets(4));
    expect(find.byType(GlassControlSurface), findsNWidgets(5));
    for (var i = 0; i < 4; i++) {
      await tester.tap(boxes(Colors.orange).at(i));
    }
    await tester.pumpAndSettle();
    expect(taps, 4);
  });

  testWidgets('a nested style can inherit partially or opt back into glass',
      (tester) async {
    const control = GlassButton(label: '按钮', onPressed: null);
    await tester.pumpWidget(_app(WiredStyle(
      controlBuilder: (context, state, child, builtIn) =>
          ColoredBox(color: Colors.pink, child: child),
      child: const Column(mainAxisSize: MainAxisSize.min, children: [
        WiredStyle(duration: Duration.zero, child: control),
        WiredStyle(inherit: false, child: control),
      ]),
    )));
    expect(
        find.byWidgetPredicate(
            (widget) => widget is ColoredBox && widget.color == Colors.pink),
        findsOneWidget);
    expect(find.byType(GlassControlSurface), findsOneWidget);
  });

  testWidgets('a replacement can render engine pressure, rebound and contact',
      (tester) async {
    var taps = 0;
    late WiredControlState frame;
    Widget view(bool reduced) => _app(
          GlassButton(
            label: '开启',
            tint: Colors.green,
            foregroundColor: Colors.black,
            radius: 15,
            onPressed: () => taps++,
            controlBuilder: (context, state, child, builtIn) {
              frame = state;
              return Transform.translate(
                offset: Offset(0, state.pressure * 6),
                transformHitTests: false,
                child: child,
              );
            },
          ),
          reduced: reduced,
        );
    await tester.pumpWidget(view(false));
    expect(find.byType(GlassControlSurface), findsNothing);
    expect(frame.foreground, Colors.black);
    expect(frame.tint, Colors.green);
    expect(frame.radius, 15);
    expect(frame.reduceMotion, isFalse);
    final box = tester.getRect(find.byType(GlassButton));
    final resting = tester.getCenter(find.text('开启'));
    final down = await tester.startGesture(box.topLeft + const Offset(8, 10));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));
    expect(frame.pressure, greaterThan(0));
    expect(frame.contact.dx, lessThan(0));
    expect(tester.getCenter(find.text('开启')).dy, greaterThan(resting.dy));
    await down.moveBy(const Offset(6, 3));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 60));
    expect(frame.strain.dx, greaterThan(0));
    await down.cancel();
    await tester.pumpAndSettle();
    expect(frame.pressure, 0);
    expect(frame.strain, Offset.zero);
    expect(tester.getCenter(find.text('开启')), resting);
    expect(taps, 0);
    await tester.pumpWidget(view(true));
    final second = await tester.startGesture(box.center);
    await tester.pump(const Duration(milliseconds: 80));
    expect(frame.reduceMotion, isTrue);
    expect(frame.pressure, 0);
    await second.up();
    await tester.pumpAndSettle();
    expect(taps, 1);
    expect(tester.binding.transientCallbackCount, 0);
  });

  testWidgets(
      'custom choice keeps focus, keyboard, semantics and disabled state',
      (tester) async {
    final focus = FocusNode();
    addTearDown(focus.dispose);
    late WiredControlState frame;
    var selected = false;
    var enabled = true;
    late StateSetter update;
    await tester.pumpWidget(_app(StatefulBuilder(builder: (context, setState) {
      update = setState;
      return GlassChoice(
        value: selected,
        label: '显示',
        focusNode: focus,
        onChanged: enabled ? (v) => setState(() => selected = v) : null,
        controlBuilder: (context, state, child, builtIn) {
          frame = state;
          return child;
        },
      );
    })));
    final choice = find.bySemanticsLabel('显示');
    focus.requestFocus();
    await tester.pumpAndSettle();
    expect(frame.focused, isTrue);
    await tester.sendKeyEvent(LogicalKeyboardKey.space);
    await tester.pumpAndSettle();
    expect(frame.selected, isTrue);
    expect(
        tester
            .getSemantics(choice)
            .getSemanticsData()
            .flagsCollection
            .isToggled,
        ui.Tristate.isTrue);
    update(() => enabled = false);
    await tester.pumpAndSettle();
    expect(frame.enabled, isFalse);
    expect(
        tester
            .getSemantics(choice)
            .getSemanticsData()
            .hasAction(ui.SemanticsAction.tap),
        isFalse);
    await tester.tapAt(tester.getCenter(find.byType(GlassChoice)));
    await tester.pumpAndSettle();
    expect(selected, isTrue);
  });

  testWidgets('pass-through replacement leaves a child gesture owner intact',
      (tester) async {
    var moved = 0.0;
    await tester.pumpWidget(_app(GlassControl(
      passThrough: true,
      controlBuilder: (context, state, child, builtIn) {
        expect(state.passThrough, isTrue);
        expect(state.enabled, isTrue);
        return child;
      },
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onHorizontalDragUpdate: (event) => moved += event.delta.dx,
        child: const SizedBox(width: 160, height: 48),
      ),
    )));
    await tester.drag(find.byType(GlassControl), const Offset(60, 0));
    await tester.pumpAndSettle();
    expect(moved, greaterThan(0));
    expect(tester.binding.transientCallbackCount, 0);
  });
}
