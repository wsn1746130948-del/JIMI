import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/oxygen_dock.dart';
import 'package:jimi_liquid_glass/src/oxygen_speech_motion.dart';
import 'package:jimi_liquid_glass/src/primary_pages.dart';

void main() {
  const channel = MethodChannel('jimi/update_native');
  late List<bool> calls;
  final binding = TestWidgetsFlutterBinding.ensureInitialized();
  setUp(() {
    calls = [];
    binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, (
      call,
    ) async {
      expect(call.method, 'setOxygenMotionActive');
      calls.add(call.arguments['active'] as bool);
      return true;
    });
  });
  tearDown(
    () =>
        binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, null),
  );

  Widget host(Widget child, {bool enabled = true}) => MaterialApp(
    home: OxygenSpeechMotion(enabled: enabled, child: child),
  );

  Widget list() => ListView.builder(
    itemCount: 150,
    itemExtent: 48,
    itemBuilder: (_, i) => Text('Row $i'),
  );

  testWidgets('only a moving dock asks Android to yield', (tester) async {
    await tester.pumpWidget(
      host(Scaffold(
        bottomNavigationBar: SizedBox(
          height: 64,
          child: OxygenDockView(
            index: 2, liquid: false, dark: false,
            accent: Colors.blue, onChange: (_) {},
          ),
        ),
      )),
    );
    await tester.tap(find.text('首页'));
    await tester.pump();
    expect(calls, isEmpty);
    await tester.tap(find.text('聊天'));
    await tester.pump();
    expect(calls, [true]);
    await tester.pumpAndSettle();
    expect(calls, [true, false]);
  });

  testWidgets(
    'taps stay silent; a vertical fling stays active until it settles',
    (tester) async {
      await tester.pumpWidget(host(list()));
      await tester.tapAt(const Offset(100, 100));
      await tester.pump();
      expect(calls, isEmpty);
      await tester.fling(find.byType(ListView), const Offset(0, -220), 2400);
      await tester.pump(const Duration(milliseconds: 45));
      expect(calls, [true]);
      await tester.pumpAndSettle();
      expect(calls, [true, false]);
    },
  );

  testWidgets(
    'horizontal page scrolling and a concurrent animation share a single lease',
    (tester) async {
      late void Function(Object, bool) report;
      final motion = Object();
      await tester.pumpWidget(
        host(
          Builder(
            builder: (context) {
              report = OxygenSpeechMotion.reporterOf(context)!;
              return PageView(children: const [SizedBox(), SizedBox()]);
            },
          ),
        ),
      );
      await tester.fling(find.byType(PageView), const Offset(-340, 0), 2500);
      await tester.pump();
      expect(calls, [true]);
      report(motion, true);
      await tester.pumpAndSettle();
      expect(calls, [true]);
      report(motion, false);
      await tester.pump();
      expect(calls, [true, false]);
    },
  );

  testWidgets(
    'switching off and detaching a scrolling route release native speech',
    (tester) async {
      await tester.pumpWidget(host(list(), enabled: false));
      await tester.fling(find.byType(ListView), const Offset(0, -240), 3000);
      await tester.pumpAndSettle();
      expect(calls, isEmpty);
      await tester.pumpWidget(host(list()));
      await tester.fling(find.byType(ListView), const Offset(0, -240), 3000);
      expect(calls, [true]);
      await tester.pumpWidget(host(const SizedBox()));
      await tester.pump(const Duration(milliseconds: 360));
      expect(calls, [true, false]);
      await tester.pumpWidget(host(list()));
      await tester.fling(find.byType(ListView), const Offset(0, -240), 3000);
      await tester.pumpWidget(host(list(), enabled: false));
      await tester.pumpAndSettle();
      expect(calls, [true, false, true, false]);
    },
  );

  testWidgets(
    'actual primary navigation reports a single transition; background releases it',
    (tester) async {
      Widget panes(int selected) => host(
        NativePrimaryPages(
          selectedIndex: selected,
          onSettled: (_) {},
          children: const [SizedBox(), SizedBox()],
        ),
      );
      await tester.pumpWidget(panes(0));
      expect(calls, isEmpty);
      await tester.pumpWidget(panes(1));
      await tester.pump(const Duration(milliseconds: 25));
      expect(calls, [true]);
      binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
      await tester.pump();
      expect(calls, [true, false]);
      binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await tester.pumpAndSettle();
      expect(calls, [true, false, true, false]);
    },
  );
}
