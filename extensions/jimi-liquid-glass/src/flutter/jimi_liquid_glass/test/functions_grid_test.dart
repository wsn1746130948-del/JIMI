// 测试阅读说明：本文件覆盖“功能网格整理排序”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:convert';

import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:jimi_liquid_glass/src/functions_grid.dart';
import 'package:provider/provider.dart';

class FeatureBackend extends FletBackend {
  FeatureBackend()
    : super(
        pageUri: Uri.parse('http://127.0.0.1/offline'),
        assetsDir: '',
        multiView: false,
        extensions: [Extension()],
      );
  final actions = <Map>[];
  @override
  void triggerControlEvent(Control c, String name, [dynamic eventData]) {
    actions.add(jsonDecode(eventData['payload']) as Map);
  }
}

Future<FeatureBackend> mountGrid(
  WidgetTester tester, {
  bool scroll = false,
  bool disabled = false,
}) async {
  final backend = FeatureBackend();
  final control = Control.fromMap({
    '_c': 'JimiFunctionsScene',
    '_i': 9000,
    'content': {
      '_c': 'ListView',
      '_i': 9001,
      'expand': true,
      'controls': [
        {
          '_c': 'JimiFunctionsGrid',
          '_i': 9002,
          'disabled': disabled,
          'on_action': true,
          'items': [
            for (var i = 0; i < (scroll ? 40 : 8); i++)
              {'id': 'tool-$i', 'name': 'Tool $i', 'icon': ''},
          ],
        },
      ],
    },
  }, backend);
  await tester.pumpWidget(
    ChangeNotifierProvider<FletBackend>.value(
      value: backend,
      child: MaterialApp(
        home: Scaffold(
          body: Center(
            child: SizedBox(
              width: 360,
              height: 400,
              child: ControlWidget(control: control),
            ),
          ),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
  addTearDown(() async {
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pumpAndSettle();
    backend.dispose();
  });
  return backend;
}

Finder tile(int id) => find.byKey(ValueKey('tool-$id'));

void main() {
  testWidgets(
    'long press recesses scene, reflows neighbors and commits only on release',
    (tester) async {
      final backend = await mountGrid(tester);
      final origin = tester.getCenter(tile(0));
      final next = tester.getCenter(tile(1));
      final end = tester.getCenter(tile(3));
      final gesture = await tester.startGesture(origin);
      await tester.pump(const Duration(milliseconds: 300));
      expect(find.text('完成'), findsNothing);
      await tester.pump(const Duration(milliseconds: 80));
      await tester.pumpAndSettle();
      expect(find.text('完成'), findsOneWidget);
      expect(
        tester.widget<AnimatedScale>(find.byType(AnimatedScale).first).scale,
        .97,
      );
      await gesture.moveTo(end);
      await tester.pumpAndSettle();
      expect(tester.getCenter(tile(1)).dx, lessThan(next.dx));
      expect(backend.actions, isEmpty);
      await gesture.up();
      await tester.pumpAndSettle();
      expect(backend.actions.single['action'], 'reorder');
      expect(backend.actions.single['order'], [
        'tool-1',
        'tool-2',
        'tool-3',
        'tool-0',
        'tool-4',
        'tool-5',
        'tool-6',
        'tool-7',
      ]);
      await tester.tap(find.text('完成'));
      await tester.pumpAndSettle();
      expect(
        tester.widget<AnimatedScale>(find.byType(AnimatedScale).first).scale,
        1,
      );
      await tester.tap(tile(0));
      expect(backend.actions.last['action'], 'open');
      expect(backend.actions.last['id'], 'tool-0');
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'cancelled drag restores original slots without persisting order',
    (tester) async {
      final backend = await mountGrid(tester);
      final origin = tester.getCenter(tile(0));
      final gesture = await tester.startGesture(origin);
      await tester.pump(const Duration(milliseconds: 400));
      await gesture.moveTo(tester.getCenter(tile(3)));
      await tester.pumpAndSettle();
      await gesture.cancel();
      await tester.pumpAndSettle();
      expect(backend.actions, isEmpty);
      expect(tester.getCenter(tile(0)).dx, closeTo(origin.dx, 10));
      await tester.tap(find.text('完成'));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('edit remove sends the selected id', (tester) async {
    final backend = await mountGrid(tester);
    await tester.longPress(tile(0));
    await tester.pumpAndSettle();
    await tester.tap(find.bySemanticsLabel('移除Tool 2'));
    expect(backend.actions.last['action'], 'remove');
    expect(backend.actions.last['id'], 'tool-2');
    await tester.tap(find.text('完成'));
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
  });

  testWidgets('disabled grids cannot edit or launch', (tester) async {
    final backend = await mountGrid(tester, disabled: true);
    await tester.tap(tile(0));
    await tester.longPress(tile(0));
    await tester.pumpAndSettle();
    expect(backend.actions, isEmpty);
    expect(find.text('完成'), findsNothing);
  });

  testWidgets(
    'catalog updates and order acknowledgements retain the grid identity',
    (tester) async {
      final backend = await mountGrid(tester);
      final grid = tester
          .widget<FunctionsGridControl>(find.byType(FunctionsGridControl))
          .control;
      final gesture = await tester.startGesture(tester.getCenter(tile(0)));
      await tester.pump(const Duration(milliseconds: 400));
      await gesture.moveTo(tester.getCenter(tile(2)));
      await tester.pumpAndSettle();
      await gesture.up();
      await tester.pumpAndSettle();
      final order = List<String>.from(backend.actions.last['order']);
      grid.updateProperties(
        {
          'items': [
            for (final id in order)
              {'id': id, 'name': 'Updated $id', 'icon': ''},
          ],
        },
        python: false,
        notify: true,
      );
      await tester.pumpAndSettle();
      expect(
        tester
            .widget<FunctionsGridControl>(find.byType(FunctionsGridControl))
            .control,
        same(grid),
      );
      expect(find.text('完成'), findsOneWidget);
      expect(
        tester.getCenter(tile(1)).dx,
        lessThan(tester.getCenter(tile(0)).dx),
      );
      grid.updateProperties(
        {
          'items': [
            {'id': 'tool-0', 'name': 'Only one left', 'icon': ''},
          ],
        },
        python: false,
        notify: true,
      );
      await tester.pumpAndSettle();
      expect(find.text('Only one left'), findsOneWidget);
      expect(tile(1), findsNothing);
      await tester.tap(find.text('完成'));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('held icon scrolls its containing page at the viewport edge', (
    tester,
  ) async {
    final backend = await mountGrid(tester, scroll: true);
    final scroll = tester.state<ScrollableState>(find.byType(Scrollable).first);
    final gesture = await tester.startGesture(tester.getCenter(tile(8)));
    await tester.pump(const Duration(milliseconds: 400));
    final viewport = tester.getRect(find.byType(Scrollable).first);
    await gesture.moveTo(Offset(viewport.center.dx, viewport.bottom - 10));
    for (var i = 0; i < 20; i++) {
      await tester.pump(const Duration(milliseconds: 16));
    }
    expect(scroll.position.pixels, greaterThan(0));
    await gesture.up();
    await tester.pumpAndSettle();
    expect(
      backend.actions.where((a) => a['action'] == 'reorder').length,
      lessThanOrEqualTo(1),
    );
    expect(tester.takeException(), isNull);
  });
}
