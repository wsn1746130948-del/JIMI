import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_update_native/src/oxygen_search.dart';

void main() {
  testWidgets('assistant actions only accept taps on the assistant pane', (
    tester,
  ) async {
    final page = ValueNotifier<double>(2);
    var taps = 0;
    const key = ValueKey('assistant-actions-test');
    await tester.pumpWidget(
      MaterialApp(
        home: OxygenSearchHeader(
          position: page,
          page: () => page.value,
          ink: Colors.black,
          muted: Colors.grey,
          history: true,
          onAssistant: () {},
          onHistory: () {},
          assistantActions: IconButton(
            key: key,
            onPressed: () => taps++,
            icon: const Icon(Icons.add),
          ),
        ),
      ),
    );
    expect(find.byKey(key), findsNothing);
    page.value = 1.4;
    await tester.pump();
    expect(find.byKey(key), findsOneWidget);
    await tester.tap(find.byKey(key), warnIfMissed: false);
    expect(taps, 0);
    page.value = 1;
    await tester.pump();
    await tester.tap(find.byKey(key));
    expect(taps, 1);
    page.value = 0;
    await tester.pump();
    expect(find.byKey(key), findsNothing);
    await tester.pumpWidget(const SizedBox());
    page.dispose();
  });

  testWidgets(
    'Oxygen titles keep full stable glyphs along the whole moving path',
    (tester) async {
      final page = ValueNotifier<double>(2);
      await tester.pumpWidget(
        MaterialApp(
          home: Align(
            alignment: Alignment.topLeft,
            child: SizedBox(
              width: 390,
              child: OxygenSearchHeader(
                position: page,
                page: () => page.value,
                ink: Colors.black,
                muted: Colors.grey,
                history: true,
                onAssistant: () {},
                onHistory: () {},
              ),
            ),
          ),
        ),
      );
      final search = find.byKey(const ValueKey('oxygen-title-search'));
      final assistant = find.byKey(const ValueKey('oxygen-title-assistant'));
      final searchElement = tester.element(search);
      final assistantElement = tester.element(assistant);
      var searchX = -double.infinity;
      var assistantX = -double.infinity;
      for (var frame = 0; frame <= 40; frame++) {
        page.value = 2 - frame / 40;
        await tester.pump();
        final searchPosition = tester.getTopLeft(find.text('搜索'));
        final assistantPosition = tester.getTopLeft(find.text('小基米'));
        expect(searchPosition.dx, greaterThanOrEqualTo(searchX));
        expect(assistantPosition.dx, greaterThanOrEqualTo(assistantX));
        searchX = searchPosition.dx;
        assistantX = assistantPosition.dx;
        expect(tester.element(search), same(searchElement));
        expect(tester.element(assistant), same(assistantElement));
        for (final title in [search, assistant]) {
          expect(
            find.descendant(of: title, matching: find.byType(ClipRect)),
            findsNothing,
          );
          expect(
            find.descendant(of: title, matching: find.byType(Text)),
            findsOneWidget,
          );
        }
        expect(tester.widget<Text>(find.text('搜索')).style!.fontSize, 28);
        expect(tester.widget<Text>(find.text('小基米')).style!.fontSize, 23);
      }
      expect(
        tester.getTopLeft(find.text('小基米')).dy,
        lessThan(tester.getTopLeft(find.text('搜索')).dy),
      );
      expect(tester.widget<Text>(find.text('小基米')).style!.color, Colors.black);
      page.value = 0;
      await tester.pump();
      expect(find.text('最近'), findsOneWidget);
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox());
      page.dispose();
    },
  );
}
