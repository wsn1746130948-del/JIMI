import 'package:engine_3d/engine_3d.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

/// Worker isolates need real event-loop turns in widget tests. Pumping the
/// fake frame clock alone can accidentally capture the loading placeholder.
Future<void> waitForPortrait(WidgetTester tester) async {
  final pending = find.byKey(const ValueKey('portrait-loading'));
  for (int i = 0; i < 1000 && pending.evaluate().isNotEmpty; i++) {
    await tester.runAsync(
      () => Future<void>.delayed(const Duration(milliseconds: 10)),
    );
    await tester.pump();
  }
  expect(pending, findsNothing);
  final view = tester.widget<ModelViewport>(
    find.byKey(const ValueKey('portrait-view')),
  );
  expect(
    (view.renderer as PreparedModelRenderer).isPrepared(view.mesh),
    isTrue,
  );
}
