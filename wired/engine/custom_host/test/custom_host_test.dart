import 'dart:convert';
import 'dart:io';

import 'package:engine_core/host.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:wired_custom_host/main.dart' as app;

void main() {
  test('the only wired dependency is engine_core', () {
    final config =
        jsonDecode(File('.dart_tool/package_config.json').readAsStringSync());
    final names = (config['packages'] as List).map((p) => p['name'] as String);
    expect(names, isNot(contains('engine_motion')));
    expect(names.where((name) => name.startsWith('engine_')), ['engine_core']);
  });

  testWidgets('own widget tree, recipe service, animation and shutdown',
      (tester) async {
    var disposed = false;
    final session =
        await app.coffeeHost(onDispose: () => disposed = true).start();
    expect(session.engine.state, EngineState.running);
    expect(session.engine.service<app.Recipe>().waterInGrams(3), 720);
    expect(session.root, isA<app.CoffeeApp>());
    await tester.pumpWidget(session.root);
    expect(find.text('注水 240 克'), findsOneWidget);
    await tester.tap(find.text('改为两杯'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    final transition = tester.widget<ScaleTransition>(find
        .ancestor(
          of: find.text('注水 480 克'),
          matching: find.byType(ScaleTransition),
        )
        .first);
    expect(transition.scale.value, inExclusiveRange(0, 1));
    await tester.pumpAndSettle();
    expect(find.text('注水 240 克'), findsNothing);
    expect(find.text('注水 480 克'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
    expect(disposed, isTrue);
    await session.stop();
    expect(session.engine.state, EngineState.idle);
  });

  testWidgets('the application entry point mounts and unmounts cleanly',
      (tester) async {
    await app.main();
    await tester.pumpAndSettle();
    await tester.tap(find.text('改为两杯'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('改为一杯'));
    await tester.pumpAndSettle();
    expect(find.text('注水 240 克'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
  });
}
