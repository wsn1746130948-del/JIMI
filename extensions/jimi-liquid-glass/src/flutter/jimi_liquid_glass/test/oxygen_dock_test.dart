import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/oxygen_dock.dart';
import 'package:jimi_liquid_glass/src/liquid_tabs.dart';

void main() {
  testWidgets('dock drops interrupted taps and accepts input once landed', (
    tester,
  ) async {
    final changes = <int>[];
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          bottomNavigationBar: SizedBox(
            height: 64,
            child: OxygenDockView(
              index: 2,
              liquid: false,
              dark: false,
              accent: Colors.blue,
              onChange: changes.add,
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('聊天'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 90));
    await tester.tap(find.text('我的'), warnIfMissed: false);
    expect(changes, [3]);
    await tester.pumpAndSettle();
    await tester.tap(find.text('我的'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('首页'));
    await tester.pumpAndSettle();
    expect(changes, [3, 4, 2]);
  });

  testWidgets('liquid morph retains track and real-size glyph layout', (
    tester,
  ) async {
    final changes = <int>[];
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          bottomNavigationBar: SizedBox(
            height: 64,
            child: OxygenDockView(
              index: 2,
              liquid: true,
              dark: false,
              accent: Colors.blue,
              onChange: changes.add,
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    final track = find.byType(NativeLiquidTabs);
    final dynamic state = tester.state(track);
    final originalSize = tester.getSize(track);
    expect(originalSize.height, 50);
    expect(tester.widget<NativeLiquidTabs>(track).iconSize, 21);
    expect(find.byType(FittedBox), findsNothing);
    final box = tester.getRect(track);
    await tester.tapAt(Offset(box.left + box.width * .7, box.center.dy));
    expect(changes, isEmpty); // Destination work waits for the response frame.
    await tester.pump();
    expect(changes, [3]);
    final layouts = state.debugTrackLayoutCount as int;
    for (var frame = 0; frame < 28; frame++) {
      await tester.pump(const Duration(microseconds: 8333));
      expect(identical(tester.state(track), state), isTrue);
      expect(tester.getSize(track), originalSize);
      expect(state.debugTrackLayoutCount, layouts);
    }
    await tester.pumpAndSettle();
    final raised = tester.getRect(track);
    await tester.tapAt(
      Offset(raised.left + raised.width * .5, raised.center.dy),
    );
    await tester.pumpAndSettle();
    expect(changes, [3, 2]);
    expect(identical(tester.state(track), state), isTrue);
    expect(tester.getSize(track), originalSize);
  });
}
