import 'package:engine_acceptance/usage_screen.dart';
import 'package:engine_core/engine_core.dart';
import 'package:engine_motion/glass.dart';
import 'package:engine_usage/engine_usage.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

class _SampleSource implements UsagePlatformAdapter {
  int reads = 0;

  @override
  Future<bool> hasAccess() async => true;

  @override
  Future<bool> openSettings() async => true;

  @override
  Future<UsageSnapshot> readRecent() async {
    reads++;
    return UsageSnapshot(
      startMs: 0,
      endMs: 11000,
      apps: [
        AppUsage(
          packageName: 'org.example.sample',
          label: 'Fixture',
          foregroundMs: 11000,
        ),
      ],
    );
  }
}

void main() {
  testWidgets(
    'an outgoing but still mounted usage view drops its glass texture and report',
    (tester) async {
      final source = _SampleSource();
      final engine = EngineCore()..register(EngineUsageModule(adapter: source));
      await engine.start();
      final data = engine.service<UsageInformation>();
      Widget screen(bool active) => MaterialApp(
        home: UsageScreen(information: data, active: active, onBack: () {}),
      );
      await tester.pumpWidget(screen(true));
      await tester.pumpAndSettle();
      expect(source.reads, 0);
      await tester.tap(find.byKey(const ValueKey('usage-query')));
      await tester.pumpAndSettle();
      expect(find.text('前台时长合计 11 秒'), findsOneWidget);
      final view = tester.state(find.byType(UsageScreen));
      final oldGlass = tester.state(find.byType(GlassScene).first);

      await tester.pumpWidget(screen(false));
      expect(tester.state(find.byType(UsageScreen)), same(view));
      expect(oldGlass.mounted, isFalse);
      expect(find.text('前台时长合计 11 秒'), findsNothing);
      await tester.pumpWidget(screen(true));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('usage-query')), findsOneWidget);
      expect(find.text('本次查询'), findsNothing);
      expect(source.reads, 1);
      await tester.pumpWidget(const SizedBox.shrink());
      await engine.stop();
    },
  );
}
