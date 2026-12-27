import 'package:engine_acceptance/main.dart';
import 'package:engine_adaptive/engine_adaptive.dart';
import 'package:engine_cache/engine_cache.dart';
import 'package:engine_core/engine_core.dart';
import 'package:engine_database/engine_database.dart';
import 'package:engine_motion/glass.dart';
import 'package:engine_motion/manual.dart';
import 'package:engine_network/engine_network.dart';
import 'package:engine_network_android/engine_network_android.dart';
import 'package:engine_scheduler/engine_scheduler.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  testWidgets('optional route observer stays dormant in the offline host', (
    t,
  ) async {
    final core = await startAcceptanceEngine(monitorNetwork: true);
    expect(
      core.service<AndroidNetworkStatus>().state,
      AndroidNetworkState.offline,
    );
    await core.stop();
  });

  testWidgets(
    'manual runs the assembled modules, memory and motion change together',
    (t) async {
      t.view.physicalSize = const Size(360, 760);
      t.view.devicePixelRatio = 1;
      addTearDown(t.view.reset);
      final calls = <String>[];
      final rows = <Map>[];
      bool keepRows = false;
      final core = await startAcceptanceEngine(
        databaseModule: DatabaseModule(
          transport: (name, args) async {
            calls.add(name);
            if (name == 'close') return null;
            expect(args['account'], 'wired-acceptance');
            expect(args['collection'], startsWith('wired.lab.'));
            switch (name) {
              case 'upsert':
                rows.addAll((args['records'] as List).cast<Map>().reversed);
                return rows.length;
              case 'page':
                if (rows.isEmpty) return {'records': [], 'more': false};
                return {
                  'records': [args['after'] == null ? rows.first : rows.last],
                  'more': args['after'] == null,
                };
              case 'clear':
                final count = rows.length;
                if (!keepRows) rows.clear();
                return count;
              default:
                throw UnsupportedError(name);
            }
          },
        ),
      );
      expect(
        core.moduleIds.toSet(),
        containsAll([
          'engine_database',
          'engine_adaptive',
          'engine_cache',
          'engine_resources',
          'engine_scheduler',
          'engine_network',
        ]),
      );
      expect(core.service<NetworkClient>().allowedOrigins, isEmpty);
      expect(core.optional<AndroidNetworkStatus>(), isNull);
      await t.pumpWidget(AcceptanceHost(engine: core));
      await t.pumpAndSettle();
      final jobs = core.service<WorkScheduler>();
      final cache = core.service<ResourceCache>();
      final budget = core.service<AdaptiveBudget>();
      expect(calls, isEmpty);
      final glass = find.byKey(
        const ValueKey('navigation-scene'),
        skipOffstage: false,
      );
      expect(t.widget<GlassScene>(glass).theme!.sampleScale, 1);
      await t.tap(find.byKey(const ValueKey('open-docs')));
      await t.pump(const Duration(milliseconds: 60));
      expect(jobs.interacting, isTrue);
      await t.pumpAndSettle();
      await t.runAsync(() => EngineManualLibrary.load());
      await t.pumpAndSettle();
      expect(jobs.interacting, isFalse);
      await t.tap(find.byKey(const ValueKey('runtime-checks')));
      await t.pumpAndSettle();
      await t.tap(find.text('节省资源'));
      await t.pumpAndSettle();
      expect(budget.lowPower, isTrue);
      expect(jobs.prefetchLimit, 0);
      expect(cache.memoryLimit, 2 << 20);
      expect(t.widget<GlassScene>(glass).theme!.sampleScale, .55);

      final messenger = t.binding.defaultBinaryMessenger;
      messenger.setMockMessageHandler(
        'flutter/assets',
        (data) async => ByteData.sublistView(Uint8List.fromList([2, 3, 5, 7])),
      );
      addTearDown(
        () => messenger.setMockMessageHandler('flutter/assets', null),
      );
      await t.tap(find.byKey(const ValueKey('runtime-local-probe')));
      await t.pumpAndSettle();
      expect(calls, ['upsert', 'page', 'page', 'clear', 'page']);
      expect(rows, isEmpty);
      expect(find.textContaining('6 次取图，实际读取 1 次'), findsOneWidget);
      expect(find.textContaining('SQLite 写入、翻页和清理通过'), findsOneWidget);
      expect(cache.stats.memoryEntries, 0);
      keepRows = true;
      await t.tap(find.byKey(const ValueKey('runtime-local-probe')));
      await t.pumpAndSettle();
      expect(find.textContaining('SQLite 检查未完成'), findsOneWidget);
      expect(find.textContaining('SQLite 写入、翻页和清理通过'), findsNothing);
      await t.pumpWidget(const SizedBox.shrink());
      for (int i = 0; i < 10 && core.state != EngineState.idle; i++) {
        await t.runAsync(() => Future<void>.delayed(Duration.zero));
        await t.pump();
      }
      expect(core.state, EngineState.idle);
      expect(calls.last, 'close');
    },
  );
}
