import 'package:engine_core/engine_core.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart';
import 'package:jimi_wired/jimi_wired.dart';

import '../example/main.dart' as demo;

void main() {
  late EngineCore core;
  late MotionTransitions service;

  setUp(() async {
    core = EngineCore()..register(CardMotionModule());
    await core.start();
    service = core.service<MotionTransitions>();
  });
  tearDown(() async => core.stop());

  testWidgets('glass uses the same frames and only reports committed routes', (
    tester,
  ) async {
    late MotionFlow<int> flow;
    late Listenable glass;
    final committed = <int>[];
    await tester.pumpWidget(
      MaterialApp(
        home: JimiWiredHost<int>(
          transitions: service,
          initial: 0,
          parentOf: (id) => id == 0 ? null : 0,
          onSettled: committed.add,
          builder: (context, current) {
            flow = current;
            glass = LiquidMotionScope.maybeOf(context)!;
            return const SizedBox.expand();
          },
        ),
      ),
    );
    var frames = 0;
    var pulses = 0;
    flow.addListener(() => frames++);
    glass.addListener(() => pulses++);
    final first = flow.to(1);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 190));
    expect(LiquidTransformClock.debugListenerCount, 0);
    final pose = flow.value.weight(1);
    expect(pose, inExclusiveRange(0, 1));
    final second = flow.to(2);
    expect(flow.value.weight(1), pose);
    expect(await first, MotionOutcome.superseded);
    await tester.pumpAndSettle();
    expect(await second, MotionOutcome.settled);
    expect(committed, [2]);
    expect(frames, greaterThan(2));
    expect(pulses, frames);
    final pending = flow.back();
    await tester.pumpWidget(const SizedBox.shrink());
    expect(await pending, MotionOutcome.detached);
    expect(committed, [2]);
    expect(LiquidTransformClock.debugListenerCount, 0);
  });

  final open = find.byKey(const Key('open'));
  final conversation = find.byKey(const Key('conversation'));

  testWidgets('desktop controls follow the phone flow and reduce motion', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(1100, 800);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    await tester.pumpWidget(
      MaterialApp(home: demo.Preview(transitions: service)),
    );
    await tester.tap(find.text('打开会话'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 210));
    expect(
      tester
          .widget<LinearProgressIndicator>(find.byType(LinearProgressIndicator))
          .value,
      inExclusiveRange(0, 1),
    );
    await tester.tap(find.text('返回消息'));
    await tester.pumpAndSettle();
    expect(conversation, findsNothing);
    await tester.tap(find.byType(Switch));
    await tester.pumpAndSettle();
    await tester.tap(open);
    await tester.pump();
    expect(find.text('100%'), findsOneWidget);
    expect(conversation, findsOneWidget);
  });

  Future<void> preview(WidgetTester tester, {bool reduced = false}) async {
    await tester.binding.setSurfaceSize(const Size(360, 720));
    addTearDown(() => tester.binding.setSurfaceSize(null));
    await tester.pumpWidget(
      MaterialApp(
        home: MediaQuery(
          data: MediaQueryData(disableAnimations: reduced),
          child: demo.Preview(transitions: service),
        ),
      ),
    );
    expect(find.byType(LiquidSurface), findsOneWidget);
    await tester.tap(open);
    await tester.pump();
  }

  testWidgets('system back reverses the opening from its current position', (
    tester,
  ) async {
    await preview(tester);
    await tester.pump(const Duration(milliseconds: 220));
    final left = tester.getTopLeft(conversation).dx;
    expect(left, inExclusiveRange(0, 360));
    expect(LiquidTransformClock.debugListenerCount, 0);
    await tester.binding.handlePopRoute();
    await tester.pump();
    expect(tester.getTopLeft(conversation).dx, closeTo(left, .01));
    await tester.pumpAndSettle();
    expect(conversation, findsNothing);
    expect(open.hitTestable(), findsOneWidget);
  });

  testWidgets('short swipe cancels, long swipe returns to the inbox', (
    tester,
  ) async {
    await preview(tester);
    await tester.pumpAndSettle();
    expect(tester.getTopLeft(conversation).dx, 0);
    await tester.dragFrom(const Offset(8, 280), const Offset(80, 0));
    await tester.pumpAndSettle();
    expect(tester.getTopLeft(conversation).dx, 0);
    await tester.dragFrom(const Offset(8, 280), const Offset(240, 0));
    await tester.pumpAndSettle();
    expect(conversation, findsNothing);
    expect(open.hitTestable(), findsOneWidget);
  });

  testWidgets('reduce motion opens and closes without intermediate frames', (
    tester,
  ) async {
    await preview(tester, reduced: true);
    expect(tester.getTopLeft(conversation).dx, 0);
    await tester.tap(find.byType(BackButton));
    await tester.pump();
    expect(conversation, findsNothing);
    expect(LiquidTransformClock.debugListenerCount, 0);
  });
}
