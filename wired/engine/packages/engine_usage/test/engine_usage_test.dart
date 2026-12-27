import 'package:engine_core/engine_core.dart';
import 'package:engine_usage/engine_usage.dart';
import 'package:test/test.dart';

Map<String, Object?> app(String id, String? name, int ms) =>
    {'packageName': id, 'label': name, 'foregroundMs': ms};

Map<String, Object?> wire(List<Object?> rows, {String status = 'ok'}) => {
      'status': status,
      'windowStartMs': 14400000,
      'windowEndMs': 604800000,
      'apps': rows,
    };

UsageReport summarize(List<Object?> rows) =>
    const UsageAnalysisService().analyze(UsageSnapshot.fromMap(wire(rows)));

void main() {
  test('usage is optional and can be resolved through the engine lifecycle',
      () async {
    final engine = EngineCore();
    await engine.start();
    expect(() => engine.service<UsageAnalysisService>(),
        throwsA(isA<EngineException>()));
    await engine.stop();
    engine.register(EngineUsageModule());
    await engine.start();
    final empty = engine
        .service<UsageAnalysisService>()
        .analyze(UsageSnapshot.fromMap(wire([])));
    expect(empty.totalForegroundMs, 0);
    expect(empty.categories, isEmpty);
    expect(empty.visibleApps, isEmpty);
    expect(empty.unmatchedApps, isEmpty);
    await engine.stop();
    expect(() => engine.service<UsageAnalysisService>(),
        throwsA(isA<EngineException>()));
  });

  test('exact allowlist classifies four ordinary tools with app evidence', () {
    final result = summarize([
      app('com.android.camera2', 'Synthetic camera', 200),
      app('com.google.android.GoogleCamera', 'Another camera', 50),
      app('com.google.android.calendar', 'Synthetic calendar', 300),
      app('com.google.android.apps.docs.editors.docs', 'Synthetic docs', 100),
      app('org.krita', 'Synthetic drawing', 400),
    ]);
    expect(result.categories.map((t) => t.category), [
      UsageCategory.drawing,
      UsageCategory.calendar,
      UsageCategory.camera,
      UsageCategory.documents,
    ]);
    for (final group in result.categories) {
      expect(group.foregroundMs,
          group.apps.fold<int>(0, (sum, a) => sum + a.foregroundMs));
      expect(result.visibleApps, containsAll(group.apps));
    }
    final camera = result.categories
        .singleWhere((g) => g.category == UsageCategory.camera);
    expect(camera.apps.map((a) => a.packageName),
        ['com.android.camera2', 'com.google.android.GoogleCamera']);
    expect(camera.foregroundMs, 250);
    expect(result.totalForegroundMs, 1050);
    expect(result.startMs, 14400000);
    expect(result.endMs, 604800000);
  });

  test(
      'labels and similar IDs cannot introduce a recognized or sensitive class',
      () {
    final result = summarize([
      app('org.example.private', '合成敏感应用标签', 30),
      app('com.android.camera2.fake', '相机工具', 10),
      app('org.example.docs', 'Google Docs', 20),
    ]);
    final group = result.categories.single;
    expect(group.category, UsageCategory.unknown);
    expect(group.apps.map((a) => a.packageName), [
      'org.example.private',
      'org.example.docs',
      'com.android.camera2.fake'
    ]);
    expect(group.foregroundMs, 60);
  });

  test(
      'visible zero-use apps stay listed; unmatched time is counted separately',
      () {
    final result = summarize([
      app('org.example.idle', 'Visible', 0),
      app('org.krita', null, 100), // Exact ID without a current visible label.
      app('org.example.hidden', '  ', 5),
      app('org.example.hidden.zero', null, 0),
      app('org.example.visible', 'Other', 20),
    ]);
    expect(result.visibleApps.map((a) => a.packageName),
        ['org.example.visible', 'org.example.idle']);
    expect(result.unmatchedApps.map((a) => a.packageName),
        ['org.krita', 'org.example.hidden']);
    expect(result.unmatchedForegroundMs, 105);
    expect(result.categories.single.category, UsageCategory.unknown);
    expect(result.categories.single.foregroundMs, 20);
    expect(result.totalForegroundMs, 125);
    expect(summarize([app('org.example.idle', 'Idle', 0)]).categories, isEmpty);
  });

  test(
      'deduplicates overlapping whole-window totals and preserves a visible name',
      () {
    final result = summarize([
      app('org.krita', null, 70),
      app('org.krita', 'Synthetic Paint', 40),
      app('org.krita', 'Synthetic Paint', 70),
      app('com.android.systemui', 'System', 15000),
      app('android', null, 60),
      app('com.android.launcher3', 'Home', 7000),
    ]);
    expect(result.unmatchedApps, isEmpty);
    expect(result.visibleApps.single.label, 'Synthetic Paint');
    expect(result.visibleApps.single.foregroundMs, 70);
    expect(result.categories.single.apps.single.packageName, 'org.krita');
    expect(result.totalForegroundMs, 70);
  });

  test('refused, unavailable, or malformed snapshots cannot yield a report',
      () {
    for (final state in ['denied', 'unavailable']) {
      expect(
          () => UsageSnapshot.fromMap(
              wire([app('org.krita', 'Stale', 1)], status: state)),
          throwsFormatException);
    }
    for (final input in [
      {...wire([]), 'windowStartMs': 700000000},
      {...wire([]), 'apps': 'bad'},
      wire([app('', 'Missing identifier', 1)]),
      wire([app('org.example.bad', 'Negative total', -20)]),
      wire([
        {'packageName': 'org.example.bad', 'foregroundMs': 'one'}
      ]),
    ]) {
      expect(() => UsageSnapshot.fromMap(input), throwsFormatException);
    }
  });

  test('a later query is independent and the returned evidence is immutable',
      () {
    const service = UsageAnalysisService();
    final first = service
        .analyze(UsageSnapshot.fromMap(wire([app('org.krita', 'Paint', 20)])));
    final second = service.analyze(UsageSnapshot.fromMap(wire([])));
    expect(second.totalForegroundMs, 0);
    expect(first.totalForegroundMs, 20);
    expect(first.visibleApps.clear, throwsUnsupportedError);
    expect(first.categories.single.apps.clear, throwsUnsupportedError);
  });
}
