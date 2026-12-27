import 'package:engine_adaptive/engine_adaptive.dart';
import 'package:engine_adaptive/flutter.dart';
import 'package:engine_core/engine_core.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  late EngineCore engine;
  late AdaptiveBudget budget;
  setUp(() async {
    engine = EngineCore()..register(AdaptiveModule(windowSize: 10));
    await engine.start();
    budget = engine.service<AdaptiveBudget>();
  });
  tearDown(() => engine.stop());

  test(
    'integer frame durations at 60 Hz fit the target after quantization',
    () {
      for (var i = 0; i < 10; i++) {
        budget.record(
          build: const Duration(microseconds: 16667),
          raster: Duration.zero,
        );
      }
      expect(budget.lastWindow!.missed, 0);
      expect(budget.level, BudgetLevel.full);
      for (var i = 0; i < 10; i++) {
        budget.record(
          build: const Duration(microseconds: 16668),
          raster: Duration.zero,
        );
      }
      expect(budget.lastWindow!.missed, 10);
    },
  );

  test(
    'minor refresh reporting jitter does not erase evidence of slow frames',
    () {
      for (var i = 0; i < 10; i++) {
        budget.setRefreshRate(i.isEven ? 119.88 : 120);
        budget.record(
          build: Duration.zero,
          raster: const Duration(milliseconds: 12),
        );
      }
      expect(budget.lastWindow?.missed, 10);
      expect(budget.level, BudgetLevel.balanced);
      budget.setRefreshRate(60);
      expect(budget.lastWindow, isNull);
    },
  );

  void window(int slow, {int base = 5, int cost = 18}) {
    for (var i = 0; i < 10; i++) {
      budget.record(
        build: Duration(milliseconds: base),
        raster: Duration(milliseconds: i < slow ? cost : base),
      );
    }
  }

  test(
    'build and raster are separate and compared to the active refresh rate',
    () {
      window(0, base: 10);
      expect(budget.lastWindow!.missed, 0);
      budget.setRefreshRate(120);
      expect(budget.lastWindow, isNull);
      window(0, base: 10);
      expect(budget.lastWindow!.missed, 10);
      expect(budget.level, BudgetLevel.balanced);
      budget.setRefreshRate(90);
      window(0, base: 10);
      expect(budget.lastWindow!.missed, 0);
      expect(() => budget.setRefreshRate(double.nan), throwsArgumentError);
    },
  );

  test(
    'isolated slow frames do not cause oscillation; recovery takes sustained headroom',
    () {
      window(2);
      window(0);
      window(2);
      expect(budget.level, BudgetLevel.full);
      window(2);
      expect(budget.level, BudgetLevel.balanced);
      window(6);
      expect(budget.level, BudgetLevel.economy);
      for (int i = 0; i < 3; i++) {
        window(0);
      }
      expect(budget.level, BudgetLevel.economy);
      window(0);
      expect(budget.level, BudgetLevel.balanced);
      for (int i = 0; i < 4; i++) {
        window(0);
      }
      expect(budget.level, BudgetLevel.full);
    },
  );

  test(
    'no per-frame changes and repeated memory warnings are not lost',
    () async {
      final states = <BudgetState>[];
      budget.changes.listen(states.add);
      window(0);
      budget.setLowPower(true);
      window(10);
      budget.memoryPressure();
      budget.memoryPressure();
      budget.setForeground(false);
      window(10);
      expect(budget.lastWindow, isNull);
      await pumpEventQueue();
      expect(states.length, 4);
      expect(states.last.pressureCount, 2);
      expect(states.last.foreground, isFalse);
      expect(states.last.level, BudgetLevel.economy);
    },
  );

  test('detached module closes its previous budget', () async {
    await engine.detach('engine_adaptive');
    expect(() => budget.memoryPressure(), throwsStateError);
    await engine.attach(AdaptiveModule());
    expect(engine.service<AdaptiveBudget>().level, BudgetLevel.full);
  });

  testWidgets(
    'Flutter adapter forwards real lifecycle hooks and can be unmounted',
    (tester) async {
      final source = FlutterBudgetSource(targetHz: () => 90);
      await engine.detach('engine_adaptive');
      await engine.attach(AdaptiveModule(createSource: () => source));
      final view = engine.service<AdaptiveBudget>();
      expect(view.refreshHz, 90);
      tester.binding.handleMemoryPressure();
      expect(view.state.pressureCount, 1);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
      expect(view.state.foreground, isFalse);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      expect(view.state.foreground, isTrue);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      expect(view.state.foreground, isTrue);
      await engine.detach('engine_adaptive');
      tester.binding.handleMemoryPressure();
      expect(view.state.pressureCount, 1);
    },
  );
}
