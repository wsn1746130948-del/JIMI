import 'dart:async';

import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_core/engine_core.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

typedef _Destination = app.LabDestination;

Finder _byKey(String key) => find.byKey(ValueKey(key));

/// An independent startup registration. It exposes only the new contract.
class _InstantModule extends EngineModule {
  static const transitions = FlutterMotionTransitions(duration: Duration.zero);

  @override
  String get id => 'acceptance.instant';
  @override
  Version get version => Version(1, 0, 0);

  @override
  void start(EngineContext context) =>
      context.provide<MotionTransitions>(transitions);

  @override
  void stop() {}
}

Future<List<_Destination>> _launch(
  WidgetTester tester, {
  EngineModule? motionModule,
}) async {
  tester.view.physicalSize = const Size(390, 760);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  final engine = await app.startAcceptanceEngine(motionModule: motionModule);
  final settled = <_Destination>[];
  await tester.pumpWidget(
    app.AcceptanceHost(engine: engine, onSettled: settled.add),
  );
  await tester.pumpAndSettle();
  settled.clear();
  return settled;
}

Future<void> _unmount(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox.shrink());
  await tester.pumpAndSettle();
  expect(tester.takeException(), isNull);
}

void main() {
  for (final instant in [false, true]) {
    testWidgets(
      '${instant ? "replacement" : "normal"} startup drives real photo, player and usage entries',
      (tester) async {
        final settled = await _launch(
          tester,
          motionModule: instant ? _InstantModule() : null,
        );
        final photo = _byKey('photo-media');
        final cover = find.byKey(PlayerMotionStage.coverKey);
        final mini = find.byKey(PlayerMotionStage.miniKey);
        final thumbnail = tester.getRect(photo);
        final miniCover = tester.getRect(cover);

        await tester.tapAt(thumbnail.center);
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 80));
        final interimPhoto = tester.getRect(photo);
        await tester.pumpAndSettle();
        final fullPhoto = tester.getRect(photo);
        expect(interimPhoto.width, greaterThan(thumbnail.width));
        expect(
          interimPhoto.width,
          instant ? fullPhoto.width : lessThan(fullPhoto.width),
        );
        expect(fullPhoto.size, const Size(390, 760));
        await tester.tap(_byKey('photo-close'));
        await tester.pumpAndSettle();
        expect(tester.getRect(photo), thumbnail);

        await tester.tap(mini);
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 80));
        final interimCover = tester.getRect(cover);
        await tester.pumpAndSettle();
        final fullCover = tester.getRect(cover);
        expect(interimCover.width, greaterThan(miniCover.width));
        expect(
          interimCover.width,
          instant ? fullCover.width : lessThan(fullCover.width),
        );
        await tester.tap(find.byKey(PlayerMotionStage.backKey));
        await tester.pumpAndSettle();
        expect(tester.getRect(cover), miniCover);

        await tester.tap(_byKey('open-usage'));
        await tester.pump();
        expect(settled.contains(_Destination.usage), instant);
        await tester.pumpAndSettle();
        await tester.tap(_byKey('usage-back'));
        await tester.pumpAndSettle();
        expect(_byKey('open-usage').hitTestable(), findsOneWidget);
        expect(settled, [
          _Destination.photo,
          _Destination.home,
          _Destination.player,
          _Destination.home,
          _Destination.usage,
          _Destination.home,
        ]);
        await _unmount(tester);
      },
    );
  }

  testWidgets(
    'system back reverses the in-flight photo without remounting or jumping',
    (tester) async {
      final settled = await _launch(tester);
      final photo = _byKey('photo-media');
      final original = tester.element(photo);
      final thumbnail = tester.getRect(photo);
      await tester.tapAt(thumbnail.center);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 140));
      final atBack = tester.getRect(photo);
      expect(atBack.width, inExclusiveRange(thumbnail.width, 390));
      await tester.binding.handlePopRoute();
      await tester.pump();
      expect(
        tester.getRect(photo),
        atBack,
        reason: 'Changing intent must keep the currently rendered geometry.',
      );
      await tester.pump(const Duration(milliseconds: 36));
      expect(
        tester.getRect(photo).width,
        inExclusiveRange(thumbnail.width, atBack.width),
      );
      await tester.pumpAndSettle();
      expect(tester.getRect(photo), thumbnail);
      expect(tester.element(photo), same(original));
      expect(settled, isNot(contains(_Destination.photo)));
      await _unmount(tester);
    },
  );

  testWidgets('a second actual home button can take over a reversing photo', (
    tester,
  ) async {
    final settled = await _launch(tester);
    final photo = _byKey('photo-media');
    final button = _byKey('open-usage');
    final thumbnail = tester.getRect(photo);
    await tester.tapAt(thumbnail.center);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 160));
    await tester.binding.handlePopRoute();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 12));
    final reversing = tester.getRect(photo);
    expect(reversing.width, inExclusiveRange(thumbnail.width, 390));
    expect(button.hitTestable(), findsOneWidget);
    await tester.tap(button);
    await tester.pump();
    expect(tester.getRect(photo), reversing);
    await tester.pumpAndSettle();
    expect(settled, [_Destination.usage]);
    expect(_byKey('usage-back').hitTestable(), findsOneWidget);
    await _unmount(tester);
  });

  testWidgets(
    'new public destination takes over the actual host before the photo can commit',
    (tester) async {
      final settled = await _launch(tester);
      final photo = _byKey('photo-media');
      final flow = MotionHost.of<_Destination>(tester.element(photo));
      final original = tester.element(photo);
      final thumbnail = tester.getRect(photo);
      await tester.tapAt(thumbnail.center);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 120));
      final atSwitch = tester.getRect(photo);
      final oldWeight = flow.value.weight(_Destination.photo);
      expect(oldWeight, inExclusiveRange(0, 1));
      // A new host intent uses the same public contract as the physical entry.
      // No finder or test callback triggers a hidden button behind the photo.
      unawaited(flow.to(_Destination.usage));
      expect(flow.value.target, _Destination.usage);
      expect(
        flow.value.weight(_Destination.photo),
        closeTo(oldWeight, 0.00001),
      );
      await tester.pump();
      expect(tester.getRect(photo), atSwitch);
      await tester.pump(const Duration(milliseconds: 36));
      expect(flow.value.weight(_Destination.usage), greaterThan(0));
      expect(flow.value.weight(_Destination.photo), lessThan(oldWeight));
      expect(tester.element(photo), same(original));
      await tester.pumpAndSettle();
      expect(settled, [_Destination.usage]);
      expect(_byKey('usage-back').hitTestable(), findsOneWidget);
      await tester.tap(_byKey('usage-back'));
      await tester.pumpAndSettle();
      expect(tester.getRect(photo), thumbnail);
      expect(settled, [_Destination.usage, _Destination.home]);
      await _unmount(tester);
    },
  );
}
