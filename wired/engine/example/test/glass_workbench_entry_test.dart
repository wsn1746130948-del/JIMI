import 'package:engine_acceptance/main.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

Finder key(String key) => find.byKey(ValueKey(key));

void main() {
  testWidgets('real entry, retained parent state and one back per depth', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(390, 760);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final observed = <LabDestination>[];
    final engine = await startAcceptanceEngine();
    await tester.pumpWidget(
      AcceptanceHost(engine: engine, onSettled: observed.add),
    );
    await tester.pumpAndSettle();
    observed.clear();

    await tester.tap(key('open-optics'));
    await tester.pumpAndSettle();
    await tester.tap(key('fusion-toggle'));
    await tester.pumpAndSettle();
    expect(find.text('合并'), findsOneWidget);
    await tester.tap(key('open-workbench'));
    await tester.pumpAndSettle();
    expect(key('optics-close').hitTestable(), findsNothing);
    expect(key('fusion-toggle').hitTestable(), findsNothing);
    await tester.tap(key('workbench-press'));
    await tester.pumpAndSettle();
    expect(find.text('按压 1 次'), findsOneWidget);
    await tester.timedDrag(
      key('glass-dock-handle').hitTestable(),
      const Offset(-212, 0),
      const Duration(milliseconds: 460),
    );
    await tester.pumpAndSettle();
    expect(find.text('已合并 · 向右拖可拆开'), findsOneWidget);
    await tester.ensureVisible(key('workbench-inspect'));
    await tester.tap(key('workbench-inspect'));
    await tester.pumpAndSettle();
    expect(key('workbench-detail-back').hitTestable(), findsOneWidget);
    expect(key('workbench-back').hitTestable(), findsNothing);
    await tester.tap(key('detail-pattern'));
    await tester.pumpAndSettle();

    await tester.binding.handlePopRoute();
    await tester.pumpAndSettle();
    await tester.ensureVisible(key('workbench-back'));
    await tester.pumpAndSettle();
    expect(key('workbench-back').hitTestable(), findsOneWidget);
    expect(find.text('按压 1 次'), findsOneWidget);
    expect(find.text('已合并 · 向右拖可拆开'), findsOneWidget);
    await tester.tap(key('workbench-back'));
    await tester.pumpAndSettle();
    expect(key('optics-close').hitTestable(), findsOneWidget);
    expect(key('fusion-toggle').hitTestable(), findsOneWidget);
    expect(find.text('合并'), findsOneWidget);
    await tester.tap(key('optics-close'));
    await tester.pumpAndSettle();
    expect(key('open-optics').hitTestable(), findsOneWidget);
    expect(observed, [
      LabDestination.optics,
      LabDestination.workbench,
      LabDestination.materialDetail,
      LabDestination.workbench,
      LabDestination.optics,
      LabDestination.home,
    ]);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
  });
}
