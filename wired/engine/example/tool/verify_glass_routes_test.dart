import 'dart:ui' as ui;

import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

const _usageChannel = MethodChannel('dev.example.engine_acceptance/usage');
Finder _key(String value) => find.byKey(ValueKey(value));

Future<Uint8List> _pixels(WidgetTester tester) async {
  final frame = tester.renderObject<RenderRepaintBoundary>(
    _key('acceptance-frame'),
  );
  return (await tester.runAsync(() async {
    final image = await frame.toImage();
    try {
      final data =
          (await image.toByteData(format: ui.ImageByteFormat.rawRgba))!;
      return Uint8List.fromList(
        data.buffer.asUint8List(data.offsetInBytes, data.lengthInBytes),
      );
    } finally {
      image.dispose();
    }
  }))!;
}

Future<void> _pressAt(
  WidgetTester tester,
  Finder target, {
  bool cancel = false,
}) async {
  final at = tester.getCenter(target);
  final gesture = await tester.startGesture(at);
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 140));
  final responder = find.byWidgetPredicate(
    (w) =>
        (w is GlassControlSurface && w.pressure > .03) ||
        (w is GlassFusionSurface && w.pressure > .03),
  );
  // A whole card can place its small glass affordance beside the label.
  final localResponse =
      find.descendant(of: target, matching: responder).evaluate().isNotEmpty ||
      responder.evaluate().any(
        (e) => tester
            .getRect(find.byElementPredicate((other) => identical(e, other)))
            .contains(at),
      );
  expect(
    localResponse,
    isTrue,
    reason: 'Pressed control at $at must drive the common glass renderer',
  );
  if (cancel) {
    await gesture.cancel();
  } else {
    await gesture.up();
  }
  await tester.pumpAndSettle();
}

void main() {
  testWidgets(
    'normal home, player and permission controls use pressure at the pointer; home material updates over a moving scene',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(400, 800);
      addTearDown(tester.view.reset);
      final nativeCalls = <String>[];
      final messenger = tester.binding.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(_usageChannel, (call) async {
        nativeCalls.add(call.method);
        if (call.method == 'hasUsageAccess') return false;
        if (call.method == 'openUsageSettings') return true;
        throw StateError('Unexpected native operation ${call.method}');
      });
      addTearDown(
        () => messenger.setMockMethodCallHandler(_usageChannel, null),
      );
      await app.main();
      await tester.pumpAndSettle();
      final home = _key('open-usage');
      await _pressAt(tester, home, cancel: true);
      final beforeRect = tester.getRect(home);
      final before = await _pixels(tester);
      await tester.dragFrom(
        Offset(45, beforeRect.center.dy),
        const Offset(145, 0),
      );
      await tester.pumpAndSettle();
      final after = await _pixels(tester);
      expect(tester.getRect(home), beforeRect);
      var changed = 0;
      final area = beforeRect.deflate(5);
      for (var y = area.top.ceil(); y < area.bottom.floor(); y++) {
        for (var x = area.left.ceil(); x < area.right.floor(); x++) {
          final i = 4 * (400 * y + x);
          final difference =
              (before[i] - after[i]).abs() +
              (before[i + 1] - after[i + 1]).abs() +
              (before[i + 2] - after[i + 2]).abs();
          if (difference > 12) changed++;
        }
      }
      expect(
        changed,
        greaterThan(30),
        reason:
            'Pixels inside the fixed ordinary home button must follow the live scene',
      );
      await _pressAt(tester, find.byKey(PlayerMotionStage.miniKey));
      await _pressAt(tester, find.byKey(PlayerMotionStage.lyricsKey));
      await _pressAt(tester, find.byKey(PlayerMotionStage.backKey));
      await _pressAt(tester, find.byKey(PlayerMotionStage.backKey));
      await _pressAt(tester, home);
      await _pressAt(tester, _key('usage-settings'));
      expect(nativeCalls, contains('openUsageSettings'));
      expect(nativeCalls, isNot(contains('queryRecentUsage')));
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
    },
  );
}
