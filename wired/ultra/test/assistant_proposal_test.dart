import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:wired_ultra/wired_ultra.dart';

const _host = MethodChannel('dev.wired.ultra/host');
Finder _key(String name) => find.byKey(Key(name));

void _expectVisiblePortrait(WidgetTester t) {
  final panel = _key('assistant-surface');
  final portrait =
      find.descendant(of: panel, matching: _key('assistant-portrait'));
  expect(portrait, findsOneWidget);
  // The character ignores pointer events. Its layout bounds must stay inside
  // the assistant panel and above the keyboard.
  final view = t.view;
  final visible = Rect.fromLTWH(
      0,
      0,
      view.physicalSize.width / view.devicePixelRatio,
      (view.physicalSize.height - view.viewInsets.bottom) /
          view.devicePixelRatio);
  final bounds = t.getRect(portrait);
  expect(bounds.isEmpty, isFalse);
  expect(bounds.intersect(t.getRect(panel).intersect(visible)), bounds);
  // AnimatedSwitcher gives its children loose constraints. The slot alone
  // can have a size even if the fox or the facial animation paints nothing.
  final painter = find.descendant(
      of: portrait,
      matching:
          find.byWidgetPredicate((w) => w is CustomPaint && w.painter != null));
  expect(painter, findsOneWidget);
  expect(t.getRect(painter).intersect(bounds).isEmpty, isFalse);
}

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
  const token = '01817888-1122-3344-5566-778899aabbcc';
  var valid = true;
  var scans = 0;
  var cleared = 0;
  var speech = '调亮一些';
  late Object response;
  int cancellations = 0;

  setUp(() {
    controls.clear();
    prompts.clear();
    valid = true;
    scans = cleared = 0;
    speech = '调亮一些';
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
        case 'screenScan':
          scans++;
          return {
            'ok': true,
            'token': token,
            'app': '设置',
            'items': [
              {'id': '1', 'label': '电池'},
              {'id': '2', 'label': '显示'},
            ]
          };
        case 'screenClear':
          cleared++;
          return null;
        case 'screenCheck':
          return valid && call.arguments['token'] == token;
        case 'screenClick':
          controls.add(call.arguments);
          return valid;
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
          return speech;
        default:
          return null;
      }
    });
  });
  tearDown(() {
    messenger.setMockMethodCallHandler(_host, null);
    messenger.setMockMethodCallHandler(SystemChannels.platform, null);
  });

  void check(String name, WidgetTesterCallback run,
      {String character = 'fox'}) {
    testWidgets(name, (t) async {
      t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(320, 568);
      addTearDown(t.view.resetPhysicalSize);
      addTearDown(t.view.resetDevicePixelRatio);
      addTearDown(t.view.resetViewInsets);
      try {
        await startRigHome(arguments: [
          'rig-assist-v1',
          'rig-appearance-v1',
          'life',
          character,
          'off',
          ''
        ]);
        for (var i = 0; i < 4; i++) {
          await t.pump(const Duration(milliseconds: 200));
        }
        expect(find.text('设备助手'), findsOneWidget);
        _expectVisiblePortrait(t);
        await _tap(t, 'rig-plan');
        expect(find.text('仅将本条发给 AI，确认后才执行'), findsOneWidget);
        _expectVisiblePortrait(t);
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
    t.view.viewInsets = const FakeViewPadding(bottom: 410);
    await t.pump();
    expect(find.byTooltip('关闭助手'), findsNothing);
    _expectVisiblePortrait(t);
    expect(_key('rig-text').hitTestable(), findsOneWidget);
    t.view.viewInsets = const FakeViewPadding(bottom: 350);
    await t.pump();
    _expectVisiblePortrait(t);
    t.view.viewInsets = const FakeViewPadding(bottom: 280);
    await t.pump();
    await t.enterText(_key('rig-text'), '亮一点');
    _expectVisiblePortrait(t);
    await _tap(t, 'rig-ask');
    expect(prompts.single, contains('亮一点'));
    expect(controls, isEmpty);
    expect(find.text('调亮屏幕一档'), findsOneWidget);
    expect(find.text('brightness up'), findsNothing);
    expect(_key('rig-text'), findsNothing);
    _expectVisiblePortrait(t);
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
    _expectVisiblePortrait(t);
    await _tap(t, 'rig-mic');
    expect(controls, hasLength(2));
    expect(prompts, hasLength(1));
  }, character: 'anime');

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

  check(
      'Preview sends just labels, then resolves a model ID with one local confirmation',
      (t) async {
    expect(scans, 0);
    await _tap(t, 'screen-scan');
    expect(find.text('显示'), findsOneWidget);
    _expectVisiblePortrait(t);
    expect(prompts, isEmpty);
    response = {'answer': 'tap 2'};
    await t.enterText(_key('rig-text'), '打开调屏幕的地方');
    await _tap(t, 'rig-ask');
    expect(prompts.single, contains('显示'));
    expect(prompts.single, isNot(contains(token)));
    expect(find.text('在设置中点击「显示」'), findsOneWidget);
    _expectVisiblePortrait(t);
    expect(controls, isEmpty);
    await _tap(t, 'rig-plan-confirm');
    expect(controls, [
      {'token': token, 'id': '2'}
    ]);
    expect(cleared, 1);
  }, character: 'anime');

  check('Selecting a recognized button locally never uses the model',
      (t) async {
    await _tap(t, 'screen-scan');
    await _tap(t, 'screen-target-1');
    expect(controls, isEmpty);
    expect(find.text('在设置中点击「电池」'), findsOneWidget);
    await _tap(t, 'rig-plan-confirm');
    expect(prompts, isEmpty);
    expect(controls, [
      {'token': token, 'id': '1'}
    ]);
  });

  check('A changed screen or a background transition invalidates preview',
      (t) async {
    await _tap(t, 'screen-scan');
    valid = false;
    await t.enterText(_key('rig-text'), '显示');
    await _tap(t, 'rig-ask');
    expect(prompts, isEmpty);
    expect(cleared, 1);
    expect(controls, isEmpty);
    await _tap(t, 'rig-plan');
    await _tap(t, 'screen-scan');
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await t.pump();
    expect(cleared, 2);
    expect(_key('screen-target-1'), findsNothing);
  });

  check('A voice click waits for a scan, then offers the same request locally',
      (t) async {
    speech = '点击电池';
    await _tap(t, 'rig-mic');
    expect(prompts, isEmpty);
    expect(scans, 0);
    await _tap(t, 'screen-scan');
    expect(scans, 1);
    expect(prompts, isEmpty);
    expect(find.text('在设置中点击「电池」'), findsOneWidget);
    expect(_key('rig-confirmation'), findsOneWidget);
    expect(controls, isEmpty);
    await _tap(t, 'rig-plan-confirm');
    expect(controls, [
      {'token': token, 'id': '1'}
    ]);
  });

  check('The edited request wins over an earlier click transcript', (t) async {
    await t.enterText(_key('rig-text'), '请点一下电池');
    await _tap(t, 'rig-ask');
    expect(scans, 0);
    await t.enterText(_key('rig-text'), '点开显示');
    await _tap(t, 'screen-scan');
    expect(find.text('在设置中点击「显示」'), findsOneWidget);
    expect(prompts, isEmpty);
    await _tap(t, 'rig-plan-cancel');
    expect(controls, isEmpty);
  });

  check('A non-matching first request stays in preview without upload',
      (t) async {
    await t.enterText(_key('rig-text'), '点一下电池再打开显示');
    await _tap(t, 'rig-ask');
    await _tap(t, 'screen-scan');
    expect(_key('screen-target-1'), findsOneWidget);
    expect(_key('rig-confirmation'), findsNothing);
    expect(controls, isEmpty);
    expect(prompts, isEmpty);
  });

  check('A button name spoken in preview takes the local path', (t) async {
    await _tap(t, 'screen-scan');
    speech = '麻烦帮我点一下屏幕上的电池选项';
    await _tap(t, 'rig-mic');
    expect(prompts, isEmpty);
    expect(find.text('在设置中点击「电池」'), findsOneWidget);
    expect(controls, isEmpty);
  });

  for (final phrase in ['别点击电池', '取消操作', '打开电池然后点显示']) {
    check('No outbound request or click for $phrase', (t) async {
      await _tap(t, 'screen-scan');
      await t.enterText(_key('rig-text'), phrase);
      await _tap(t, 'rig-ask');
      expect(_key('rig-confirmation'), findsNothing);
      expect(controls, isEmpty);
      expect(prompts, isEmpty);
      expect(cleared, 1);
    });
  }

  for (final invalid in ['tap 3', 'tap 1\ntap 2', 'open wifi', 'tap 300 400']) {
    check('Screen mode rejects unlisted or mixed output $invalid', (t) async {
      await _tap(t, 'screen-scan');
      response = {'answer': invalid};
      await t.enterText(_key('rig-text'), '随便点一下');
      await _tap(t, 'rig-ask');
      expect(_key('rig-confirmation'), findsNothing);
      expect(controls, isEmpty);
      expect(cleared, 1);
    });
  }

  for (final close in [true, false]) {
    check('A delayed reply is discarded on ${close ? "close" : "back"}',
        (t) async {
      final reply = Completer<Map>();
      response = reply.future;
      await _tap(t, 'rig-mic');
      expect(prompts, hasLength(1));
      _expectVisiblePortrait(t);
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
