import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';

Future<void> mount(WidgetTester tester, {required bool oxygen}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(390, 640);
  await tester.runAsync(LiquidProgram.capabilities);
  await tester.pumpWidget(MaterialApp(
    home: NativeLiquidContacts(
      edgeToEdgePages: oxygen,
      header: const SizedBox(height: 64),
      friend: ListView(children: const [
        SizedBox(key: ValueKey('friend-card'), height: 72),
      ]),
      group: ListView(children: const [
        SizedBox(key: ValueKey('group-card'), height: 72),
      ]),
      onChange: (_) {},
    ),
  ));
  await tester.pump();
}

void main() {
  testWidgets('Oxygen moves card insets with the full-width contact pages',
      (tester) async {
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    await mount(tester, oxygen: true);
    final pager = find.byType(PageView);
    final pages = tester.widget<PageView>(pager).controller!;
    final restingCard = tester.getRect(find.byKey(const ValueKey('friend-card')));
    expect(tester.getRect(pager), const Rect.fromLTWH(0, 0, 390, 640));
    expect(restingCard.left, 16);
    expect(restingCard.right, 374);
    pages.jumpTo(195);
    await tester.pump();
    final movingCard = tester.getRect(find.byKey(const ValueKey('friend-card')));
    expect(restingCard.left - movingCard.left, 195);
    expect(tester.getRect(pager).left, 0);
    expect(tester.getRect(pager).right, 390);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
    expect(tester.takeException(), isNull);
  });

  testWidgets('Oxygen keeps the live lens with bounded highlight composition',
      (tester) async {
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    await mount(tester, oxygen: true);
    final lens = find.byKey(const ValueKey('contacts-liquid-selector'));
    final base = find.byKey(const ValueKey('contacts-frosted-base'));
    expect(tester.widget<LiquidSurface>(base).settings.highlightBlendMode,
        BlendMode.srcOver);
    final gesture = await tester.startGesture(tester.getCenter(lens));
    await tester.pump(const Duration(milliseconds: 600));
    await tester.pump(const Duration(milliseconds: 300));
    final settings = tester.widget<LiquidSurface>(lens).settings;
    expect(settings.highlightBlendMode, BlendMode.srcOver);
    expect(settings.lensHeight, closeTo(12, .05));
    expect(settings.lensAmount, closeTo(16, .05));
    await gesture.up();
    await tester.pumpAndSettle();
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
    expect(tester.takeException(), isNull);
  });

  testWidgets('Hydrogen retains its original viewport and optical composition',
      (tester) async {
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    await mount(tester, oxygen: false);
    expect(tester.getRect(find.byType(PageView)).left, 16);
    expect(tester.getRect(find.byType(PageView)).right, 374);
    final base = tester.widget<LiquidSurface>(
        find.byKey(const ValueKey('contacts-frosted-base')));
    expect(base.settings.highlightBlendMode, BlendMode.plus);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
    expect(tester.takeException(), isNull);
  });
}
