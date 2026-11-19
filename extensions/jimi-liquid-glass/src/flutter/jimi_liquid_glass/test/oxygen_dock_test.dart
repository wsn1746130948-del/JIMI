import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/oxygen_dock.dart';

void main() {
  testWidgets('dock drops interrupted taps and accepts input once landed', (tester) async {
    final changes = <int>[];
    await tester.pumpWidget(MaterialApp(home: Scaffold(bottomNavigationBar:
      SizedBox(height: 64, child: OxygenDockView(index: 2, liquid: false,
        dark: false, accent: Colors.blue, onChange: changes.add)))));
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
}
