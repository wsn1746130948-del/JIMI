import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';

// Dedicated Android-platform fixture. Other shader tests use a desktop host
// and their FakeAsync zones must not carry a platform-channel queue into this.
void main() {
  testWidgets(
    'refresh preference is one lease for many surfaces and restores after removal',
    (tester) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.android;
      addTearDown(() => debugDefaultTargetPlatformOverride = null);
      const channel = MethodChannel('jimi/liquid_glass/performance');
      final requests = <bool>[];
      bool rejectNext = false;
      tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, (
        call,
      ) async {
        expect(call.method, 'setActive');
        requests.add((call.arguments as Map)['active'] as bool);
        if (rejectNext && requests.last) {
          rejectNext = false;
          throw PlatformException(code: 'oem_policy');
        }
        return null;
      });
      addTearDown(
        () => tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
          channel,
          null,
        ),
      );
      await tester.runAsync(() => LiquidProgram.capabilities());
      await tester.pumpWidget(
        MaterialApp(
          home: Column(
            children: List.generate(
              6,
              (_) => const SizedBox(
                width: 100,
                height: 24,
                child: LiquidSurface(child: SizedBox.expand()),
              ),
            ),
          ),
        ),
      );
      await tester.pump();
      await tester.runAsync(() => Future<void>.delayed(Duration.zero));
      expect(requests, [true]);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.runAsync(() => Future<void>.delayed(Duration.zero));
      expect(requests, [true, false]);
      expect(tester.binding.transientCallbackCount, 0);
      // Even an unacknowledged/denied request must be followed by restoration;
      // an optional refresh failure cannot poison the next appearance change.
      rejectNext = true;
      for (int cycle = 0; cycle < 2; cycle++) {
        await tester.pumpWidget(
          const MaterialApp(
            home: SizedBox(
              width: 100,
              height: 24,
              child: LiquidSurface(child: SizedBox.expand()),
            ),
          ),
        );
        await tester.pump();
        await tester.runAsync(() => Future<void>.delayed(Duration.zero));
        await tester.pumpWidget(const SizedBox.shrink());
        await tester.runAsync(() => Future<void>.delayed(Duration.zero));
      }
      expect(requests, [true, false, true, false, true, false]);
      debugDefaultTargetPlatformOverride = null;
    },
  );
}
