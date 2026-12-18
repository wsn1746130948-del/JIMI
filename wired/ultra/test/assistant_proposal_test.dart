import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:wired_ultra/wired_ultra.dart';

const _host = MethodChannel('dev.wired.ultra/host');
Finder _key(String name) => find.byKey(Key(name));

Future<void> _tap(WidgetTester t, String key) async {
  await t.tap(_key(key));
  await t.pump();
  await t.pump(const Duration(milliseconds: 200));
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  final controls = <Object?>[];
  final prompts = <String>[];
  late Object response;
  int cancellations = 0;

  setUp(() {
    controls.clear();
    prompts.clear();
    cancellations = 0;
    response = {'answer': 'brightness up'};
    messenger.setMockMethodCallHandler(
        SystemChannels.platform, (_) async => null);
    messenger.setMockMethodCallHandler(_host, (call) async {
      switch (call.method) {
        case 'snapshot':
          return {'writeSettings': true};
        case 'aiStatus':
          return 'ready';
        case 'aiAsk':
          prompts.add(call.arguments['text'] as String);
          return response;
        case 'aiCancel':
          cancellations++;
          return null;
        case 'control':
          controls.add(call.arguments);
          return {'ok': true, 'message': '已调亮。'};
        case 'action':
          controls.add(call.arguments);
          return true;
        case 'consumeAssist':
          return false;
        case 'listenStart':
        case 'listenEndpoint':
          return true;
        case 'listenStop':
          return '调亮一些';
        default:
          return null;
      }
    });
  });
  tearDown(() {
    messenger.setMockMethodCallHandler(_host, null);
    messenger.setMockMethodCallHandler(SystemChannels.platform, null);
  });

  void check(String name, WidgetTesterCallback run) {
    testWidgets(name, (t) async {
      t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(320, 568);
      addTearDown(t.view.resetPhysicalSize);
      addTearDown(t.view.resetDevicePixelRatio);
      addTearDown(t.view.resetViewInsets);
      try {
        await startRigHome(arguments: const [
          'rig-assist-v1',
          'rig-appearance-v1',
          'life',
          'fox',
          'off',
          ''
        ]);
        for (var i = 0; i < 4; i++) {
          await t.pump(const Duration(milliseconds: 200));
        }
        expect(find.text('设备助手'), findsOneWidget);
        await _tap(t, 'rig-plan');
        expect(find.text('仅将本条发给 AI，确认后才执行'), findsOneWidget);
        expect(prompts, isEmpty);
        await run(t);
      } finally {
        await t.pumpWidget(const SizedBox.shrink());
        await t.pump();
      }
    });
  }

  check('Small-screen keyboard, one-shot confirmation and ordinary local mic',
      (t) async {
    t.view.viewInsets = const FakeViewPadding(bottom: 280);
    await t.pump();
    await t.enterText(_key('rig-text'), '亮一点');
    await _tap(t, 'rig-ask');
    expect(prompts.single, contains('亮一点'));
    expect(controls, isEmpty);
    expect(find.text('调亮屏幕一档'), findsOneWidget);
    expect(find.text('brightness up'), findsNothing);
    expect(_key('rig-text'), findsNothing);
    await t.tap(_key('rig-plan-confirm'));
    await t.tap(_key('rig-plan-confirm'));
    await t.pump();
    t.view.resetViewInsets();
    await t.pump(const Duration(milliseconds: 300));
    expect(controls, [
      {'target': 'brightness', 'operation': 'up'}
    ]);
    expect(find.text('设备助手'), findsOneWidget);
    expect(find.text('已调亮。'), findsOneWidget);
    await _tap(t, 'rig-mic');
    expect(controls, hasLength(2));
    expect(prompts, hasLength(1));
  });

  check('Voice plan waits for consent and is revoked on cancel and background',
      (t) async {
    await _tap(t, 'rig-mic');
    expect(prompts.single, contains('调亮一些'));
    expect(controls, isEmpty);
    await _tap(t, 'rig-plan-cancel');
    expect(_key('rig-confirmation'), findsNothing);
    await _tap(t, 'rig-plan');
    await _tap(t, 'rig-mic');
    expect(_key('rig-confirmation'), findsOneWidget);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await t.pump();
    expect(_key('rig-confirmation'), findsNothing);
    expect(find.text('设备助手'), findsOneWidget);
    expect(controls, isEmpty);
  });

  for (final close in [true, false]) {
    check('A delayed reply is discarded on ${close ? "close" : "back"}',
        (t) async {
      final reply = Completer<Map>();
      response = reply.future;
      await _tap(t, 'rig-mic');
      expect(prompts, hasLength(1));
      if (close) {
        await t.tap(find.byTooltip('关闭助手'));
      } else {
        await t.binding.handlePopRoute();
      }
      await t.pump();
      expect(cancellations, 1);
      reply.complete({'answer': 'brightness up'});
      await t.pump(const Duration(milliseconds: 500));
      await t.pump();
      expect(_key('rig-confirmation'), findsNothing);
      expect(controls, isEmpty);
    });
  }
}
