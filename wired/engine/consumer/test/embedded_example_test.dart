import 'dart:io';

import 'package:engine_motion/glass.dart';
import 'package:engine_motion/manual.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:glass_consumer/fusion.dart' as demo;

void main() {
  testWidgets('the packaged example and the independent entry point agree', (
    tester,
  ) async {
    final topics = await tester.runAsync(() => EngineManualLibrary.load());
    final chapter = topics!.singleWhere((t) => t.id == 'fusion');
    final code = RegExp(
      r'```dart\n([\s\S]*?)\n```',
    ).firstMatch(chapter.markdown);
    expect(
      code!.group(1)!.trim(),
      File('lib/fusion.dart').readAsStringSync().trim(),
    );

    demo.main();
    await tester.pumpAndSettle();
    double separation() {
      final surface = tester.widget<GlassFusionSurface>(
        find.byType(GlassFusionSurface),
      );
      return surface.rectangles.last.left - surface.rectangles.first.right;
    }

    expect(separation(), 2);
    await tester.tap(find.bySemanticsLabel('分开'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 50));
    expect(separation(), inExclusiveRange(2, 100));
    await tester.pumpAndSettle();
    expect(separation(), 100);
    await tester.tap(find.bySemanticsLabel('合拢'));
    await tester.pumpAndSettle();
    expect(separation(), 2);
    await tester.pumpWidget(const SizedBox.shrink());
  });
}
