import 'dart:async';

import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_acceptance/usage_screen.dart';
import 'package:engine_usage/engine_usage.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

const _channel = MethodChannel('dev.example.engine_acceptance/usage');
Finder _byId(String id) => find.byKey(ValueKey(id));

// All rows are test fixtures. The widget tree uses the same MethodChannel as
// the Android entry point, with an in-memory stand-in for native responses.
class _UsageBridge {
  bool granted = false;
  final calls = <String>[];
  List<Map<String, Object?>> rows = [];
  Completer<Object?>? nextQuery;

  int count(String method) => calls.where((call) => call == method).length;
  int get queries => count('queryRecentUsage');

  Map<String, Object?> response(List<Map<String, Object?>> apps) => {
    'status': 'ok',
    'windowStartMs': 1783900800000,
    'windowEndMs': 1784505600000,
    'apps': apps,
  };

  Future<Object?> dispatch(MethodCall call) async {
    calls.add(call.method);
    expect(call.arguments, isNull);
    switch (call.method) {
      case 'hasUsageAccess':
        return granted;
      case 'openUsageSettings':
        return true;
      case 'queryRecentUsage':
        expect(
          granted,
          isTrue,
          reason: 'A denied bridge received a usage query',
        );
        final pending = nextQuery;
        nextQuery = null;
        return pending == null ? response(rows) : await pending.future;
      default:
        fail('Unexpected method ${call.method}');
    }
  }
}

// This source is installed at engine startup, without a platform channel or
// any fixture handling in the feature widget.
class _ControlledAdapter implements UsagePlatformAdapter {
  bool granted = true;
  int reads = 0;
  final pending = Completer<UsageSnapshot>();

  @override
  Future<bool> hasAccess() async => granted;

  @override
  Future<bool> openSettings() async => true;

  @override
  Future<UsageSnapshot> readRecent() {
    reads++;
    return pending.future;
  }
}

Map<String, Object?> _row(String id, String? name, int ms) => {
  'packageName': id,
  'label': name,
  'foregroundMs': ms,
};

Future<void> _enter(WidgetTester tester, _UsageBridge bridge) async {
  final messenger = tester.binding.defaultBinaryMessenger;
  messenger.setMockMethodCallHandler(_channel, bridge.dispatch);
  addTearDown(() => messenger.setMockMethodCallHandler(_channel, null));
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(412, 915);
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  await app.main();
  await tester.pumpAndSettle();
  expect(
    bridge.calls,
    isEmpty,
    reason: 'Opening the animation cannot read usage',
  );
  await tester.tap(_byId('open-usage'));
  await tester.pumpAndSettle();
  expect(bridge.count('hasUsageAccess'), greaterThan(0));
  expect(bridge.queries, 0);
}

Future<void> _tap(WidgetTester tester, String key) async {
  await _press(tester, _byId(key));
}

Future<void> _toggle(WidgetTester tester, String key) async {
  final control = find.descendant(
    of: find.byKey(ValueKey(key), skipOffstage: false),
    matching: find.byType(GlassControl, skipOffstage: false),
    skipOffstage: false,
  );
  final expanded = tester.widget<GlassControl>(control).expanded!;
  await _press(tester, control);
  await tester.pumpAndSettle();
  expect(tester.widget<GlassControl>(control).expanded, !expanded);
}

Future<void> _press(WidgetTester tester, Finder target) async {
  final scroll =
      find
          .descendant(
            of: find.byType(UsageScreen),
            matching: find.byType(Scrollable),
          )
          .first;
  if (target.evaluate().isEmpty) {
    tester.state<ScrollableState>(scroll).position.jumpTo(0);
    await tester.pump();
    await tester.scrollUntilVisible(target, 220, scrollable: scroll);
  }
  // The reading view has a pinned header. Center an off-screen control and
  // finish layout before dispatching a pointer to its global coordinates.
  for (
    var attempt = 0;
    attempt < 3 && target.hitTestable().evaluate().isEmpty;
    attempt++
  ) {
    await Scrollable.ensureVisible(tester.element(target), alignment: 0.5);
    await tester.pumpAndSettle();
  }
  expect(target.hitTestable(), findsOneWidget);
  await tester.tap(target);
  await tester.pump();
}

Future<void> _resume(WidgetTester tester) async {
  tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
  await tester.pump();
  tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
  await tester.pump();
}

Future<void> _unmount(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox.shrink());
  await tester.pumpAndSettle();
  expect(tester.takeException(), isNull);
}

void main() {
  testWidgets('exiting the feature discards its read before re-entry', (
    tester,
  ) async {
    final adapter = _ControlledAdapter();
    final engine = await app.startAcceptanceEngine(
      dataModule: EngineUsageModule(adapter: adapter),
    );
    await tester.pumpWidget(app.AcceptanceHost(engine: engine));
    await tester.pumpAndSettle();
    await tester.tap(_byId('open-usage'));
    await tester.pumpAndSettle();
    expect(adapter.reads, 0);
    await _tap(tester, 'usage-query');
    expect(adapter.reads, 1);
    await _tap(tester, 'usage-back');
    adapter.pending.complete(
      UsageSnapshot(
        startMs: 0,
        endMs: 120000,
        apps: [
          AppUsage(
            packageName: 'org.example.fixture',
            label: 'Old fixture',
            foregroundMs: 1000,
          ),
        ],
      ),
    );
    await tester.pump(const Duration(milliseconds: 32));
    expect(find.text('本次查询'), findsNothing);
    expect(find.textContaining('Old fixture'), findsNothing);
    await tester.pumpAndSettle();
    expect(find.byType(UsageScreen), findsNothing);
    await tester.tap(_byId('open-usage'));
    await tester.pumpAndSettle();
    expect(find.text('本次查询'), findsNothing);
    expect(find.textContaining('Old fixture'), findsNothing);
    expect(adapter.reads, 1);
    await _unmount(tester);
  });

  testWidgets('denied access explains purpose and leaves animation usable', (
    tester,
  ) async {
    final bridge = _UsageBridge();
    await _enter(tester, bridge);
    final top = _byId('usage-back');
    // The cropped global tab scene is outside both usage-specific sources.
    // With its last listener unmounted, it does not retain a page texture.
    expect(find.byKey(const ValueKey('bottom-tabs')), findsNothing);
    final tabs = find.byKey(const ValueKey('navigation-scene'));
    expect(tester.widget<GlassScene>(tabs).captureRegion, isNotNull);
    final pageSources = find.byWidgetPredicate(
      (widget) => widget is GlassScene && widget.captureRegion == null,
    );
    expect(find.ancestor(of: top, matching: pageSources), findsOneWidget);
    expect(
      find.ancestor(of: _byId('usage-settings'), matching: pageSources),
      findsNWidgets(2),
    );
    expect(
      find.descendant(of: top, matching: find.byType(GlassIconButton)),
      findsOneWidget,
    );
    expect(
      find.descendant(
        of: _byId('usage-settings'),
        matching: find.byType(GlassButton),
      ),
      findsOneWidget,
    );
    expect(find.textContaining('未授权使用情况访问'), findsOneWidget);
    expect(_byId('usage-query'), findsNothing);
    expect(find.textContaining('前台'), findsWidgets);
    expect(find.textContaining('本机'), findsWidgets);
    expect(bridge.count('openUsageSettings'), 0);
    await _tap(tester, 'usage-settings');
    await _resume(tester);
    expect(bridge.count('openUsageSettings'), 1);
    expect(bridge.queries, 0);

    await tester.binding.handlePopRoute();
    await tester.pumpAndSettle();
    final title = _byId('sample-title');
    final titleElement = tester.element(title);
    expect(
      find.ancestor(
        of: _byId('open-usage'),
        matching: find.byType(GlassFusionGroup),
      ),
      findsOneWidget,
    );
    expect(
      find.ancestor(of: title, matching: find.byType(GlassScene)),
      findsWidgets,
    );
    final start = tester.getTopLeft(title);
    await tester.tapAt(start + const Offset(8, 8));
    await tester.pumpAndSettle();
    expect(tester.getTopLeft(title).dy, lessThan(start.dy));
    expect(tester.element(title), same(titleElement));
    expect(
      find.descendant(
        of: _byId('detail-close'),
        matching: find.byType(GlassIconButton),
      ),
      findsOneWidget,
    );
    expect(bridge.queries, 0);
    await _unmount(tester);
  });

  testWidgets(
    'grant and resume only check access, manual query can return no usage',
    (tester) async {
      final bridge = _UsageBridge();
      await _enter(tester, bridge);
      bridge.granted = true;
      bridge.rows = [_row('org.example.launcheronly', 'Launcher Only', 0)];
      await _resume(tester);
      await tester.pump(const Duration(seconds: 7));
      expect(bridge.queries, 0);
      await _tap(tester, 'usage-query');
      await tester.pumpAndSettle();
      expect(bridge.queries, 1);
      expect(find.textContaining('没有可计量的前台用量'), findsOneWidget);
      await _toggle(tester, 'usage-visible-apps');
      expect(find.text('Launcher Only'), findsOneWidget);
      expect(find.text('0 秒'), findsOneWidget);
      await _unmount(tester);
    },
  );

  testWidgets('large usage groups build only rows near the viewport', (
    tester,
  ) async {
    final bridge =
        _UsageBridge()
          ..granted = true
          ..rows = List.generate(
            1200,
            (i) => _row(
              'org.demo.app${i.toString().padLeft(4, '0')}',
              'Fixture $i',
              1000,
            ),
          );
    await _enter(tester, bridge);

    // Count actual builds, including any intermediate rows built and discarded
    // during a large jump. Counting only mounted tiles would hide that work.
    var builds = 0;
    final previous = debugOnRebuildDirtyWidget;
    debugOnRebuildDirtyWidget = (element, builtOnce) {
      previous?.call(element, builtOnce);
      final widget = element.widget;
      if (widget case ListTile(
        title: Text(data: final String text),
      ) when text.startsWith('Fixture ')) {
        builds++;
      }
    };
    addTearDown(() => debugOnRebuildDirtyWidget = previous);

    await _tap(tester, 'usage-query');
    await tester.pumpAndSettle();
    expect(builds, 0);
    await _toggle(tester, 'usage-visible-apps');
    expect(find.text('Fixture 0'), findsOneWidget);
    expect(find.text('Fixture 1199'), findsNothing);
    final first = builds;
    debugPrint('1200 apps: $first builds on expansion');
    expect(first, inInclusiveRange(1, 40));

    final scroll = find.descendant(
      of: find.byType(UsageScreen),
      matching: find.byType(Scrollable),
    );
    expect(scroll, findsOneWidget);
    final position = tester.state<ScrollableState>(scroll).position;
    final start = position.pixels;
    position.jumpTo(position.maxScrollExtent);
    await tester.pumpAndSettle();
    debugPrint('1200 apps: ${builds - first} builds jumping to bottom');
    expect(find.text('Fixture 1199').hitTestable(), findsOneWidget);
    expect(find.text('Fixture 0', skipOffstage: false), findsNothing);
    expect(builds - first, inInclusiveRange(1, 40));

    position.jumpTo(start);
    await tester.pumpAndSettle();
    await _toggle(tester, 'usage-visible-apps');
    expect(find.textContaining('Fixture ', skipOffstage: false), findsNothing);
    await _toggle(tester, 'usage-visible-apps');
    expect(find.text('Fixture 0'), findsOneWidget);
    await _tap(tester, 'usage-clear');
    await tester.pumpAndSettle();
    expect(find.text('本次结果已清空。'), findsOneWidget);
    expect(find.textContaining('Fixture ', skipOffstage: false), findsNothing);
    expect(_byId('usage-visible-apps'), findsNothing);
    expect(bridge.queries, 1);
    await _unmount(tester);
  });

  testWidgets(
    'local groups and unmatched usage stay separate and clear together',
    (tester) async {
      final bridge = _UsageBridge()..granted = true;
      bridge.rows = [
        _row('com.android.camera2', 'Sample Camera', 900000),
        _row('org.example.unknown', 'Unknown Tool', 480000),
        _row('org.example.invisible', null, 120000),
      ];
      await _enter(tester, bridge);
      await _tap(tester, 'usage-query');
      await tester.pumpAndSettle();
      expect(bridge.queries, 1);
      expect(find.text('前台时长合计 25 分 0 秒'), findsOneWidget);
      for (final item in const [
        ('相机工具', 'Sample Camera', 'com.android.camera2', 'camera'),
        ('未分类', 'Unknown Tool', 'org.example.unknown', 'unknown'),
      ]) {
        final key = 'usage-category-${item.$4}';
        final group = _byId(key);
        await _toggle(tester, key);
        expect(
          find.descendant(of: group, matching: find.text(item.$1)),
          findsOneWidget,
        );
        expect(
          find.descendant(of: group, matching: find.byType(GlassControl)),
          findsOneWidget,
        );
        expect(
          find.descendant(of: group, matching: find.text(item.$2)),
          findsOneWidget,
        );
        expect(
          find.descendant(of: group, matching: find.text(item.$3)),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: group,
            matching: find.text('org.example.invisible'),
          ),
          findsNothing,
        );
        await _toggle(tester, key);
      }
      await _toggle(tester, 'usage-unmatched-apps');
      final unmatched = _byId('usage-unmatched-apps');
      expect(
        find.descendant(
          of: unmatched,
          matching: find.text('org.example.invisible'),
        ),
        findsOneWidget,
      );
      expect(
        find.descendant(of: unmatched, matching: find.text('2 分 0 秒')),
        findsOneWidget,
      );
      await _tap(tester, 'usage-clear');
      await tester.pumpAndSettle();
      expect(find.text('本次查询'), findsNothing);
      expect(find.textContaining('Sample Camera'), findsNothing);
      expect(find.textContaining('Unknown Tool'), findsNothing);
      expect(find.textContaining('org.example.invisible'), findsNothing);
      expect(bridge.queries, 1);
      await _unmount(tester);
    },
  );

  testWidgets('long app identifiers are readable until access is revoked', (
    tester,
  ) async {
    const label = 'Fixture app name that exceeds the available title width';
    const package = 'org.example.fixture.long.package.name.for.testing';
    final bridge =
        _UsageBridge()
          ..granted = true
          ..rows = [_row(package, label, 60000)];
    await _enter(tester, bridge);
    await _tap(tester, 'usage-query');
    await tester.pumpAndSettle();
    await _toggle(tester, 'usage-visible-apps');
    await tester.ensureVisible(find.text(package));
    await tester.pumpAndSettle();
    await tester.longPress(find.text(package));
    await tester.pumpAndSettle();
    expect(find.text('$label\n$package'), findsOneWidget);
    bridge.granted = false;
    await _resume(tester);
    await tester.pumpAndSettle();
    expect(find.textContaining(package, skipOffstage: false), findsNothing);
    expect(find.textContaining(label, skipOffstage: false), findsNothing);
    expect(bridge.queries, 1);
    await _unmount(tester);
  });

  testWidgets(
    'large text keeps long durations below identifiers on narrow screens',
    (tester) async {
      final bridge =
          _UsageBridge()
            ..granted = true
            ..rows = [
              _row('org.example.longduration', 'Long duration', 604740000),
            ];
      await _enter(tester, bridge);
      tester.view.physicalSize = const Size(340, 915);
      tester.platformDispatcher.textScaleFactorTestValue = 2;
      addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
      await tester.pumpAndSettle();
      await _tap(tester, 'usage-query');
      await tester.pumpAndSettle();
      await _toggle(tester, 'usage-visible-apps');
      final duration = find.descendant(
        of: _byId('usage-visible-apps'),
        matching: find.text('167 小时 59 分', skipOffstage: false),
        skipOffstage: false,
      );
      await tester.ensureVisible(duration);
      await tester.pumpAndSettle();
      expect(
        tester.getRect(duration).top,
        greaterThanOrEqualTo(
          tester.getRect(find.text('org.example.longduration')).bottom,
        ),
      );
      expect(tester.getRect(duration).right, lessThan(340));
      await _unmount(tester);
    },
  );

  testWidgets('revocation erases a displayed result on return from settings', (
    tester,
  ) async {
    final bridge = _UsageBridge()..granted = true;
    bridge.rows = [_row('org.example.revoked', 'Revoked Tool', 180000)];
    await _enter(tester, bridge);
    await _tap(tester, 'usage-query');
    await tester.pumpAndSettle();
    await _toggle(tester, 'usage-visible-apps');
    expect(find.textContaining('Revoked Tool'), findsWidgets);
    bridge.granted = false;
    await _resume(tester);
    await tester.pumpAndSettle();
    expect(bridge.queries, 1);
    expect(_byId('usage-settings'), findsOneWidget);
    expect(_byId('usage-query'), findsNothing);
    expect(find.text('本次查询'), findsNothing);
    expect(find.textContaining('Revoked Tool'), findsNothing);
    await _unmount(tester);
  });

  testWidgets(
    'a foreground permission loss clears visible data without a reread',
    (tester) async {
      final bridge = _UsageBridge()..granted = true;
      bridge.rows = [_row('org.example.demo', 'Test App', 90000)];
      await _enter(tester, bridge);
      await _tap(tester, 'usage-query');
      await tester.pumpAndSettle();
      expect(find.text('本次查询'), findsOneWidget);
      bridge.granted = false;
      await tester.pump(const Duration(seconds: 4));
      await tester.pumpAndSettle();
      expect(find.text('本次查询'), findsNothing);
      expect(find.textContaining('未授权使用情况访问'), findsOneWidget);
      expect(bridge.queries, 1);
      await _unmount(tester);
    },
  );

  testWidgets('clearing a pending read discards its eventual native reply', (
    tester,
  ) async {
    final bridge = _UsageBridge()..granted = true;
    await _enter(tester, bridge);
    final reply = Completer<Object?>();
    bridge.nextQuery = reply;
    await _tap(tester, 'usage-query');
    expect(bridge.queries, 1);
    await _tap(tester, 'usage-clear');
    reply.complete(
      bridge.response([_row('org.example.clear', 'Cleared Tool', 60000)]),
    );
    await tester.pumpAndSettle();
    expect(find.text('本次结果已清空。'), findsOneWidget);
    expect(find.text('本次查询'), findsNothing);
    expect(bridge.queries, 1);
    await _unmount(tester);
  });

  testWidgets(
    'an old native reply cannot overwrite a result after reauthorization',
    (tester) async {
      final bridge = _UsageBridge()..granted = true;
      await _enter(tester, bridge);
      final oldReply = Completer<Object?>();
      bridge.nextQuery = oldReply;
      await _tap(tester, 'usage-query');
      expect(bridge.queries, 1);
      bridge.granted = false;
      await _resume(tester);
      expect(_byId('usage-settings'), findsOneWidget);
      bridge.granted = true;
      await _resume(tester);
      expect(bridge.queries, 1);
      bridge.rows = [_row('org.example.new', 'New Tool', 60000)];
      await _tap(tester, 'usage-query');
      await tester.pumpAndSettle();
      expect(bridge.queries, 2);
      await _toggle(tester, 'usage-visible-apps');
      expect(find.textContaining('New Tool'), findsWidgets);
      oldReply.complete(
        bridge.response([_row('org.example.stale', 'Stale Tool', 420000)]),
      );
      await tester.pumpAndSettle();
      expect(find.textContaining('Stale Tool'), findsNothing);
      expect(find.textContaining('New Tool'), findsWidgets);
      await _unmount(tester);
    },
  );
}
