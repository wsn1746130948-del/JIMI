import 'package:engine_core/engine_core.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter_test/flutter_test.dart';

enum _View { home, photo, player, lyrics }

_View? _parent(_View destination) => switch (destination) {
      _View.home => null,
      _View.lyrics => _View.player,
      _ => _View.home,
    };

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  testWidgets(
      'back reverses from the current pose, without committing the abandoned target',
      (tester) async {
    final commits = <_View>[];
    final flow = const FlutterMotionTransitions().createFlow(
        vsync: tester,
        initial: _View.home,
        parentOf: _parent,
        onSettled: commits.add);
    addTearDown(flow.dispose);
    final opening = flow.to(_View.photo);
    expect(identical(opening, flow.to(_View.photo)), isTrue);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 180));
    final atReverse = flow.value.weight(_View.photo);
    expect(atReverse, inExclusiveRange(0, 1));
    final closing = flow.back();
    expect(await opening, MotionOutcome.superseded);
    expect(flow.value.target, _View.home);
    expect(flow.value.weight(_View.photo), atReverse);
    await tester.pumpAndSettle();
    expect(await closing, MotionOutcome.settled);
    expect(flow.value.weight(_View.home), 1);
    expect(commits, isEmpty);
  });

  testWidgets('a third destination immediately takes over both visible poses',
      (tester) async {
    final commits = <_View>[];
    final flow = const FlutterMotionTransitions().createFlow(
        vsync: tester,
        initial: _View.home,
        parentOf: _parent,
        onSettled: commits.add);
    addTearDown(flow.dispose);
    final first = flow.to(_View.photo);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 240));
    final before = flow.value;
    final third = flow.to(_View.lyrics);
    expect(flow.value.target, _View.lyrics);
    for (final view in _View.values) {
      expect(flow.value.weight(view), before.weight(view));
    }
    final media = flow.bind([_View.home, _View.player, _View.lyrics]);
    final photo = flow.bind([_View.home, _View.photo]);
    expect(identical(photo, flow.bind([_View.home, _View.photo])), true);
    expect(media.targetLevel, 2);
    expect(await first, MotionOutcome.superseded);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(flow.value.settled, _View.home);
    expect(photo.position, lessThan(before.weight(_View.photo)));
    expect(media.position, greaterThan(0));
    expect(
        flow.value.weights.values.reduce((a, b) => a + b), closeTo(1, 1e-12));
    await tester.pumpAndSettle();
    expect(await third, MotionOutcome.settled);
    expect(commits, [_View.lyrics]);
    expect(media.position, 2);
  });

  testWidgets(
      'a competing intent revokes the old gesture; cancellation restores its pose',
      (tester) async {
    final flow = const FlutterMotionTransitions()
        .createFlow(vsync: tester, initial: _View.player, parentOf: _parent);
    addTearDown(flow.dispose);
    final player = flow.bind([_View.home, _View.player, _View.lyrics]);
    player.beginReturn();
    player.dragBy(.4);
    expect(player.position, closeTo(.6, .0001));
    player.endReturn(confirm: false);
    expect(player.position, closeTo(.6, .0001));
    await tester.pumpAndSettle();
    expect(player.position, 1);
    player.beginReturn();
    player.dragBy(.2);
    final photo = flow.to(_View.photo);
    player.dragBy(.6);
    player.endReturn(confirm: true);
    expect(flow.value.target, _View.photo);
    await tester.pumpAndSettle();
    expect(await photo, MotionOutcome.settled);
    expect(flow.value.settled, _View.photo);
  });

  testWidgets('platform motion reduction, module stop and detached requests',
      (tester) async {
    final engine = EngineCore()..register(CardMotionModule());
    await engine.start();
    final transitions = engine.service<MotionTransitions>();
    final flow = transitions.createFlow(
        vsync: tester, initial: _View.home, parentOf: _parent);
    final request = flow.to(_View.player);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 90));
    flow.setReducedMotion(true);
    expect(await request, MotionOutcome.settled);
    expect(flow.value.weight(_View.player), 1);
    final binding = flow.bind([_View.home, _View.player]);
    binding.beginReturn();
    binding.dragBy(.7);
    expect(binding.position, 1);
    binding.endReturn(confirm: true);
    expect(flow.value.weight(_View.home), 1);
    flow.setReducedMotion(false);
    final pending = flow.to(_View.photo);
    await engine.stop();
    expect(await pending, MotionOutcome.detached);
    expect(await binding.select(1), MotionOutcome.detached);
    expect(flow.value.phase, MotionPhase.detached);
    flow.dispose();
    expect(
        () => transitions.createFlow(
            vsync: tester, initial: _View.home, parentOf: _parent),
        throwsStateError);
  });
  testWidgets(
      're-entrant listener commits remain ordered and stop may release inside a frame',
      (tester) async {
    final commits = <_View>[];
    final instant = const FlutterMotionTransitions(duration: Duration.zero)
        .createFlow(
            vsync: tester,
            initial: _View.home,
            parentOf: _parent,
            onSettled: commits.add);
    instant.addListener(() {
      if (instant.value.settled == _View.photo) instant.to(_View.lyrics);
    });
    await instant.to(_View.photo);
    expect(commits, [_View.photo, _View.lyrics]);
    expect(instant.value.target, _View.lyrics);
    instant.dispose();

    final flow = const FlutterMotionTransitions()
        .createFlow(vsync: tester, initial: _View.home, parentOf: _parent);
    flow.addListener(() {
      if (flow.value.target == _View.player) flow.dispose();
    });
    expect(await flow.to(_View.player), MotionOutcome.detached);
    await tester.pumpAndSettle();
    expect(flow.value.phase, MotionPhase.detached);
  });
}
