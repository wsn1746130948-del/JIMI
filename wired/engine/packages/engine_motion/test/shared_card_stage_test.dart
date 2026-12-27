import 'package:engine_core/engine_core.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

const _titleKey = ValueKey<String>('existing-title');
const _stageSize = Size(360, 560);
const _duration = Duration(milliseconds: 400);
final _card = find.byKey(SharedCardStage.surfaceKey);
final _title = find.byKey(_titleKey);
final _handle = find.byKey(SharedCardStage.handleKey);

Rect _collapsedRect(Size size) => Rect.fromLTWH(32, 170, size.width - 80, 144);

Widget _host(
  CardMotionSession session, {
  ValueChanged<CardMotionResult>? onSettled,
}) {
  return MaterialApp(
    home: Material(
      child: Center(
        child: SizedBox.fromSize(
          size: _stageSize,
          child: SharedCardStage(
            session: session,
            onSettled: onSettled,
            duration: _duration,
            title: const Text('Existing title', key: _titleKey),
            collapsedRect: _collapsedRect,
            collapsedTitlePadding: const EdgeInsets.fromLTRB(14, 18, 12, 0),
            expandedTitlePadding: const EdgeInsets.fromLTRB(20, 62, 14, 0),
            collapsedContent: const SizedBox.shrink(),
            detailContent: const SizedBox.shrink(),
          ),
        ),
      ),
    ),
  );
}

typedef _Pose = ({Rect card, Offset title});

_Pose _pose(WidgetTester tester) =>
    (card: tester.getRect(_card), title: tester.getTopLeft(_title));

void _expectNear(_Pose actual, _Pose expected, {double tolerance = 0.01}) {
  expect(actual.card.left, closeTo(expected.card.left, tolerance));
  expect(actual.card.top, closeTo(expected.card.top, tolerance));
  expect(actual.card.right, closeTo(expected.card.right, tolerance));
  expect(actual.card.bottom, closeTo(expected.card.bottom, tolerance));
  expect(actual.title.dx, closeTo(expected.title.dx, tolerance));
  expect(actual.title.dy, closeTo(expected.title.dy, tolerance));
}

// Compare both paths at a measured card width. Forward and reverse timing may
// differ, so equal elapsed times alone would not establish spatial symmetry.
void _expectOnRecordedPath(_Pose measured, List<_Pose> path) {
  for (var i = 1; i < path.length; i++) {
    final from = path[i - 1];
    final to = path[i];
    final widthDelta = to.card.width - from.card.width;
    if (widthDelta > 0 &&
        from.card.width <= measured.card.width &&
        measured.card.width <= to.card.width) {
      final t = (measured.card.width - from.card.width) / widthDelta;
      _expectNear(
          measured,
          (
            card: Rect.lerp(from.card, to.card, t)!,
            title: Offset.lerp(from.title, to.title, t)!,
          ),
          tolerance: 1.2);
      return;
    }
  }
  fail('Reverse width ${measured.card.width} outside the recorded path');
}

void main() {
  late EngineCore engine;
  late CardMotionService service;
  late CardMotionSession session;

  setUp(() async {
    engine = EngineCore()..register(CardMotionModule());
    await engine.start();
    service = engine.service<CardMotionService>();
    session = service.createSession();
  });

  tearDown(() async {
    session.dispose();
    await engine.stop();
  });

  testWidgets('same card and existing title travel out and back on one path', (
    tester,
  ) async {
    await tester.pumpWidget(_host(session));
    final original = _pose(tester);
    final activeChanges = <bool>[];
    void recordActive() => activeChanges.add(session.active.value);
    session.active.addListener(recordActive);
    final cardElement = tester.element(_card);
    final titleElement = tester.element(_title);
    final stage = tester.getRect(find.byType(SharedCardStage));
    expect(original.card, _collapsedRect(_stageSize).shift(stage.topLeft));
    final opening = session.open();
    await tester.pump();
    final forward = [original];
    for (var i = 0; i < 20; i++) {
      await tester.pump(const Duration(milliseconds: 20));
      forward.add(_pose(tester));
      expect(tester.element(_card), same(cardElement));
      expect(tester.element(_title), same(titleElement));
    }
    await tester.pumpAndSettle();
    expect(await opening, CardMotionResult.expanded);
    expect(forward.last.card, stage);
    final middle = forward[10];
    expect(
      middle.card.width,
      inExclusiveRange(original.card.width, stage.width),
    );
    expect(
      middle.title.dy,
      inExclusiveRange(forward.last.title.dy, original.title.dy),
    );
    expect(
      middle.title.dx,
      inExclusiveRange(forward.last.title.dx, original.title.dx),
    );
    final closing = session.close();
    await tester.pump();
    var reverseSamples = 0;
    for (var i = 0; i < 8; i++) {
      await tester.pump(const Duration(milliseconds: 50));
      final measured = _pose(tester);
      if (measured.card.width > original.card.width + 1 &&
          measured.card.width < stage.width - 1) {
        _expectOnRecordedPath(measured, forward);
        reverseSamples++;
      }
      expect(tester.element(_card), same(cardElement));
      expect(tester.element(_title), same(titleElement));
    }
    expect(reverseSamples, greaterThanOrEqualTo(3));
    await tester.pumpAndSettle();
    expect(await closing, CardMotionResult.collapsed);
    _expectNear(_pose(tester), original);
    expect(session.active.value, isFalse);
    expect(activeChanges, [true, false]);
    session.active.removeListener(recordActive);
  });

  testWidgets('rapid intents reverse in place and resolve every caller', (
    tester,
  ) async {
    await tester.pumpWidget(_host(session));
    final first = session.open();
    final duplicate = session.open();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 190));
    final turning = _pose(tester);
    final reverse = session.close();
    await tester.pump();
    _expectNear(_pose(tester), turning);
    await tester.pump(const Duration(milliseconds: 65));
    final secondTurn = _pose(tester);
    expect(secondTurn.card.width, lessThan(turning.card.width));
    final last = session.open();
    await tester.pump();
    _expectNear(_pose(tester), secondTurn);
    await tester.pumpAndSettle();
    expect(await first, CardMotionResult.interrupted);
    expect(await duplicate, CardMotionResult.interrupted);
    expect(await reverse, CardMotionResult.interrupted);
    expect(await last, CardMotionResult.expanded);
    expect(session.active.value, isTrue);
    expect(tester.takeException(), isNull);
  });

  testWidgets('destroying a stage resolves its pending intent and ticker', (
    tester,
  ) async {
    await tester.pumpWidget(_host(session));
    final pending = session.open();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    await tester.pumpWidget(const SizedBox.shrink());
    expect(await pending, CardMotionResult.detached);
    expect(await session.open(), CardMotionResult.detached);
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);

    final fresh = service.createSession();
    await tester.pumpWidget(_host(fresh));
    final opening = fresh.open();
    await tester.pumpAndSettle();
    expect(await opening, CardMotionResult.expanded);
    await tester.pumpWidget(const SizedBox.shrink());
    fresh.dispose();
  });

  testWidgets('replacing a stage session detaches the old caller', (
    tester,
  ) async {
    await tester.pumpWidget(_host(session));
    final original = _pose(tester);
    final opening = session.open();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 160));
    final replacement = service.createSession();
    await tester.pumpWidget(_host(replacement));
    expect(await opening, CardMotionResult.detached);
    expect(await session.close(), CardMotionResult.detached);
    _expectNear(_pose(tester), original);
    final next = replacement.open();
    await tester.pumpAndSettle();
    expect(await next, CardMotionResult.expanded);
    expect(session.active.value, isFalse);
    await tester.pumpWidget(const SizedBox.shrink());
    replacement.dispose();
  });

  testWidgets('engine shutdown detaches a mounted surface mid-transition', (
    tester,
  ) async {
    await tester.pumpWidget(_host(session));
    final original = _pose(tester);
    final opening = session.open();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 135));
    await engine.stop();
    await tester.pump();
    expect(await opening, CardMotionResult.detached);
    expect(await session.open(), CardMotionResult.detached);
    expect(service.createSession, throwsStateError);
    _expectNear(_pose(tester), original);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
  });

  testWidgets('system reduced motion snaps in flight and on the next intent', (
    tester,
  ) async {
    await tester.pumpWidget(_host(session));
    final original = _pose(tester);
    final opening = session.open();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 120));
    final stage = tester.getRect(find.byType(SharedCardStage));
    expect(
      _pose(tester).card.width,
      inExclusiveRange(original.card.width, stage.width),
    );
    final dispatcher = tester.platformDispatcher;
    addTearDown(dispatcher.clearAccessibilityFeaturesTestValue);
    dispatcher.accessibilityFeaturesTestValue = const FakeAccessibilityFeatures(
      disableAnimations: true,
    );
    await tester.pump();
    expect(_pose(tester).card, stage);
    expect(await opening, CardMotionResult.expanded);
    final closing = session.close();
    await tester.pump();
    _expectNear(_pose(tester), original);
    expect(await closing, CardMotionResult.collapsed);
    expect(tester.takeException(), isNull);
  });

  for (final cancel in [false, true]) {
    final action =
        cancel ? 'pointer cancellation beyond threshold' : 'short drag release';
    testWidgets('$action restores detail', (tester) async {
      final settled = <CardMotionResult>[];
      await tester.pumpWidget(_host(session, onSettled: settled.add));
      final opening = session.open();
      await tester.pumpAndSettle();
      expect(await opening, CardMotionResult.expanded);
      final detail = _pose(tester);
      final drag = await tester.startGesture(tester.getCenter(_handle));
      await drag.moveBy(const Offset(0, 25));
      await tester.pump(const Duration(milliseconds: 80));
      await drag.moveBy(Offset(0, cancel ? 235 : 45));
      await tester.pump(const Duration(milliseconds: 180));
      final scrubbed = _pose(tester);
      expect(scrubbed.card.width, lessThan(detail.card.width));
      expect(scrubbed.title.dy, greaterThan(detail.title.dy));
      if (cancel) {
        await drag.cancel();
      } else {
        await drag.up();
      }
      await tester.pumpAndSettle();
      _expectNear(_pose(tester), detail);
      expect(session.active.value, isTrue);
      expect(settled, [CardMotionResult.expanded]);
    });
  }

  testWidgets('a committed return drag brings the original geometry back', (
    tester,
  ) async {
    final settled = <CardMotionResult>[];
    await tester.pumpWidget(_host(session, onSettled: settled.add));
    final original = _pose(tester);
    await tester.tap(_card);
    await tester.pumpAndSettle();
    expect(settled, [CardMotionResult.expanded]);
    final drag = await tester.startGesture(tester.getCenter(_handle));
    await drag.moveBy(const Offset(0, 25));
    await tester.pump(const Duration(milliseconds: 100));
    await drag.moveBy(const Offset(0, 255));
    await tester.pump(const Duration(milliseconds: 180));
    expect(
      _pose(tester).card.width,
      inExclusiveRange(original.card.width, _stageSize.width),
    );
    await drag.up();
    await tester.pumpAndSettle();
    _expectNear(_pose(tester), original);
    expect(session.active.value, isFalse);
    expect(settled, [CardMotionResult.expanded, CardMotionResult.collapsed]);
  });
}
