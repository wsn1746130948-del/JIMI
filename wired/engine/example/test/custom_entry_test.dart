import 'package:engine_core/host.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_acceptance/custom_main.dart' as direct;
import 'package:engine_acceptance/independent_app.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

Finder _key(String name) => find.byKey(ValueKey(name));
void _checkIsolation() {
  expect(find.byType(IndependentApp), findsOneWidget);
  expect(find.byType(app.AcceptanceHost, skipOffstage: false), findsNothing);
  expect(
    find.byType(MotionHost<app.LabDestination>, skipOffstage: false),
    findsNothing,
  );
  for (final type in <Type>[
    WiredMotion,
    WiredStyle,
    GlassControl,
    GlassScene,
    GlassBottomTabs,
  ]) {
    expect(find.byType(type, skipOffstage: false), findsNothing);
  }
  expect(find.byType(MaterialApp, skipOffstage: false), findsOneWidget);
}

void main() {
  testWidgets(
    'custom cold start owns the root and never loads motion services',
    (t) async {
      final session = await direct.startIndependent(onExit: () {});
      expect(session.root, isA<IndependentApp>());
      expect(session.engine.state, EngineState.running);
      expect(
        () => session.engine.service<MotionTransitions>(),
        throwsA(isA<EngineException>()),
      );
      expect(
        () => session.engine.service<CardMotionService>(),
        throwsA(isA<EngineException>()),
      );
      await t.pumpWidget(session.root);
      await t.pumpAndSettle();
      _checkIsolation();
      await t.pumpWidget(const SizedBox.shrink());
      await session.stop();
      expect(session.engine.state, EngineState.idle);
    },
  );

  testWidgets(
    'playground shortcut opens the same album, keeping services alive',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 820);
      addTearDown(t.view.reset);
      await app.main();
      await t.pumpAndSettle();
      final start =
          t.widget<app.AcceptanceHost>(find.byType(app.AcceptanceHost)).engine;
      await t.tap(_key('tab-playground'));
      await t.pumpAndSettle();
      await t.dragFrom(const Offset(22, 420), const Offset(0, -960));
      await t.pumpAndSettle();
      await t.tap(_key('open-gallery-design'));
      await t.pumpAndSettle();
      await t.tap(_key('gallery-ui'));
      await t.pumpAndSettle();
      expect(_key('journal-index'), findsOneWidget);
      await t.tap(_key('tab-home'));
      await t.pumpAndSettle();
      await t.tap(_key('tab-gallery'));
      await t.pumpAndSettle();
      expect(_key('journal-index'), findsOneWidget);
      expect(
        t.widget<app.AcceptanceHost>(find.byType(app.AcceptanceHost)).engine,
        same(start),
      );
      expect(start.state, EngineState.running);
      await t.pumpWidget(const SizedBox.shrink());
      await t.pumpAndSettle();
      expect(start.state, EngineState.idle);
      expect(t.takeException(), isNull);
    },
  );
}
