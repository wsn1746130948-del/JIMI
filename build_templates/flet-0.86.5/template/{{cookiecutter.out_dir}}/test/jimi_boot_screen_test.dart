import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import '../lib/jimi_boot_screen.dart';

void main() {
  Widget screen(
    ValueNotifier<BootStatus> status, {
    bool dark = false,
    bool still = false,
    double scale = 1,
  }) {
    return MaterialApp(
      home: MediaQuery(
        data: MediaQueryData(
          size: const Size(360, 780),
          platformBrightness: dark ? Brightness.dark : Brightness.light,
          disableAnimations: still,
          textScaler: TextScaler.linear(scale),
        ),
        child: JimiBootScreen(
          status: status,
          errorBuilder: (_) => const Text('original error screen'),
        ),
      ),
    );
  }

  testWidgets(
    'minimal content covers startup and preparation without remounting',
    (tester) async {
      final status = ValueNotifier(const BootStatus(BootStage.startingUp));
      await tester.pumpWidget(screen(status));
      expect(find.text('JIMI'), findsOneWidget);
      expect(find.text('正在准备'), findsOneWidget);
      expect(tester.widgetList<Text>(find.byType(Text)).map((text) => text.data),
          ['JIMI', '正在准备']);
      expect(find.byType(Icon), findsNothing);
      final element = tester.element(find.byType(JimiBootScreen));
      await tester.pump(const Duration(seconds: 1));
      status.value = const BootStatus(BootStage.preparing);
      await tester.pump();
      expect(tester.element(find.byType(JimiBootScreen)), same(element));
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump(const Duration(seconds: 8));
      expect(tester.takeException(), isNull);
      status.dispose();
    },
  );

  testWidgets('errors use the existing boot error surface', (tester) async {
    final status = ValueNotifier(const BootStatus(BootStage.startingUp));
    await tester.pumpWidget(screen(status));
    status.value = const BootStatus(BootStage.startingUp, error: 'fixture');
    await tester.pump();
    expect(find.text('original error screen'), findsOneWidget);
    expect(find.text('正在准备'), findsNothing);
    expect(tester.hasRunningAnimations, isFalse);
    await tester.pumpWidget(const SizedBox.shrink());
    status.dispose();
  });

  testWidgets(
    'reduced motion remains static with large text and small viewport',
    (tester) async {
      tester.view.physicalSize = const Size(320, 400);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final status = ValueNotifier(const BootStatus(BootStage.startingUp));
      await tester.pumpWidget(
        screen(status, dark: true, still: true, scale: 2),
      );
      await tester.pumpAndSettle();
      expect(find.byType(CircularProgressIndicator), findsNothing);
      expect(find.text('JIMI'), findsOneWidget);
      expect(tester.hasRunningAnimations, isFalse);
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
      status.dispose();
    },
  );
}
