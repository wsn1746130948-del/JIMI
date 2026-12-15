import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:wired_ultra/wired_ultra.dart';

const _channel = MethodChannel('dev.wired.ultra/host');
const _avatar = '0123456789abcdef0123456789abcdef';
const _a = 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa';
const _b = 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb';
const _room = 'cccccccccccccccccccccccccccccccc';
const _message = 'dddddddddddddddddddddddddddddddd';

class _Panels {
  String? session = _a;
  String error = '';
  int avatarReads = 0;
  Completer<String?>? checking;
  final requests = <Map>[];
  final delayed = <String, Completer<Map<String, dynamic>>>{};

  Completer<Map<String, dynamic>> hold(String action) =>
      delayed[action] = Completer<Map<String, dynamic>>();

  Map<String, dynamic> response(String action) => {
        'session': session,
        'items': [
          if (action == 'chats')
            {
              'id': _room,
              'title': session == _a ? '甲的会话' : '乙的会话',
              'avatar': _avatar,
              'text': '会话预览',
            },
          if (action == 'messages')
            {
              'id': _message,
              'title': '朋友',
              'text': session == _a ? '甲的消息' : '乙的消息',
              'avatar': _avatar,
            },
        ],
      };

  Future<Object?> handle(MethodCall call) async {
    switch (call.method) {
      case 'getPreferences':
      case 'snapshot':
        return {};
      case 'apps':
      case 'getPins':
      case 'getTasks':
        return [];
      case 'panelSession':
        final pending = checking;
        if (pending != null) return pending.future;
        return session;
      case 'panelRequest':
        final request = call.arguments as Map;
        requests.add(request);
        final action = request['action'] as String;
        final pending = delayed.remove(action);
        if (pending != null) return pending.future;
        if (error.isNotEmpty) return {'error': error};
        return response(action);
      case 'panelAvatar':
        avatarReads++;
        return base64Decode(
            'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk'
            '+A8AAQUBAScY42YAAAAASUVORK5CYII=');
      case 'panelCancel':
        return true;
      default:
        throw MissingPluginException(call.method);
    }
  }
}

Future<void> _frames(WidgetTester t) async {
  await t.pump();
  await t.pump(const Duration(milliseconds: 300));
  await t.pump();
}

Future<void> _tap(WidgetTester t, Finder target) async {
  await t.tap(target);
  await _frames(t);
}

Future<void> _tab(WidgetTester t, String key) => _tap(t, find.byKey(Key(key)));

void _chatTest(String name, Future<void> Function(WidgetTester, _Panels) run) {
  testWidgets(name, (t) async {
    final panels = _Panels();
    final messenger = t.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(_channel, panels.handle);
    messenger.setMockMethodCallHandler(
        SystemChannels.platform, (_) async => null);
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(432, 864);
    addTearDown(t.view.resetPhysicalSize);
    addTearDown(t.view.resetDevicePixelRatio);
    try {
      await startRigHome();
      await _frames(t);
      await run(t, panels);
    } finally {
      await t.pumpWidget(const SizedBox.shrink());
      await t.pump();
      messenger.setMockMethodCallHandler(_channel, null);
      messenger.setMockMethodCallHandler(SystemChannels.platform, null);
    }
  });
}

void main() {
  _chatTest('Verified list, thumbnail and tail survive desktop and life',
      (t, panels) async {
    final first = panels.hold('chats');
    await _tab(t, 'chat');
    expect(find.text('正在读取会话…'), findsNothing);
    first.complete(panels.response('chats'));
    await _frames(t);
    await _tap(t, find.text('甲的会话'));
    expect(find.text('甲的消息'), findsOneWidget);
    expect(panels.avatarReads, 1);
    await _tab(t, 'desktop');
    await _tab(t, 'left');

    final checking = panels.checking = Completer<String?>();
    final list = panels.hold('chats');
    await _tab(t, 'chat');
    expect(find.text('甲的会话'), findsNothing);
    panels.checking = null;
    checking.complete(_a);
    await _frames(t);
    expect(find.text('甲的会话'), findsOneWidget);
    expect(find.byType(LinearProgressIndicator), findsNothing);

    final history = panels.hold('messages');
    await _tap(t, find.text('甲的会话'));
    list.complete(panels.response('chats'));
    await _frames(t);
    expect(find.text('甲的消息'), findsOneWidget);
    expect(panels.avatarReads, 1);
    final send = find.byKey(const Key('send-message'));
    await t.enterText(find.byKey(const Key('chat-compose')), '不能自动发送');
    expect(t.widget<IconButton>(send).onPressed, isNull);
    history.complete(panels.response('messages'));
    await _frames(t);
    expect(t.widget<IconButton>(send).onPressed, isNotNull);
    expect(panels.requests.every((r) => r['session'] == _a), isTrue);
    expect(panels.requests.where((r) => r['action'] == 'send'), isEmpty);
  });

  _chatTest(
      'Account changes invalidate messages, drafts and identical avatar IDs',
      (t, panels) async {
    await _tab(t, 'chat');
    await _tap(t, find.text('甲的会话'));
    await t.enterText(find.byKey(const Key('chat-compose')), '私有草稿');
    panels.session = _b;
    await _tab(t, 'send-message');
    expect(panels.requests.where((r) => r['action'] == 'send'), isEmpty);
    expect(find.text('甲的消息'), findsNothing);
    expect(find.text('私有草稿'), findsNothing);
    await _tap(t, find.byTooltip('刷新'));
    expect(find.text('乙的会话'), findsOneWidget);
    expect(panels.avatarReads, 2);
    final history = panels.hold('messages');
    await _tap(t, find.text('乙的会话'));
    expect(find.text('甲的消息'), findsNothing);
    panels.session = _a;
    history.complete(panels.response('messages'));
    await _frames(t);
    expect(find.text('甲的消息'), findsNothing);
    expect(find.text('乙的会话'), findsNothing);
    expect(find.byKey(const Key('chat-compose')), findsNothing);
  });

  _chatTest('A recall clears the preview and a backgrounded reply stays stale',
      (t, panels) async {
    await _tab(t, 'chat');
    await _tap(t, find.text('甲的会话'));
    final refresh = panels.hold('messages');
    await _tap(t, find.byTooltip('刷新'));
    refresh.complete({
      ...panels.response('messages'),
      'recalled': [_message],
    });
    await _frames(t);
    expect(find.text('甲的消息'), findsNothing);
    final list = panels.hold('chats');
    await _tap(t, find.byTooltip('会话列表'));
    expect(find.text('会话预览'), findsNothing);
    list.complete(panels.response('chats'));
    await _frames(t);
    expect(find.text('甲的会话'), findsOneWidget);

    final stale = panels.hold('messages');
    await _tap(t, find.text('甲的会话'));
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    stale.complete(panels.response('messages'));
    await t.pump();
    final fresh = panels.hold('chats');
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await _frames(t);
    expect(find.text('甲的会话'), findsNothing);
    expect(find.text('甲的消息'), findsNothing);
    fresh.complete({'error': 'login'});
    await _frames(t);
    expect(find.text('登录 JimiRig'), findsOneWidget);
  });

  _chatTest('Warmup retries are bounded and never replay a send',
      (t, panels) async {
    panels.error = 'warming';
    await _tab(t, 'chat');
    expect(find.textContaining('正在连接本机服务'), findsOneWidget);
    await t.pump(const Duration(seconds: 12));
    final reads = panels.requests.length;
    expect(reads, greaterThan(1));
    await t.pump(const Duration(seconds: 30));
    expect(panels.requests, hasLength(reads));
    expect(find.textContaining('连接本机服务超时'), findsOneWidget);
    panels.error = '';
    await _tap(t, find.byTooltip('刷新'));
    await _tap(t, find.text('甲的会话'));
    await t.enterText(find.byKey(const Key('chat-compose')), '仅发送一次');
    panels.error = 'warming';
    await _tab(t, 'send-message');
    await t.pump(const Duration(seconds: 12));
    expect(panels.requests.where((r) => r['action'] == 'send'), hasLength(1));
    expect(panels.requests.last['action'], 'send');
  });

  _chatTest('A first list may bind only after the local host becomes ready',
      (t, panels) async {
    panels.session = null;
    final ready = panels.hold('chats');
    await _tab(t, 'chat');
    expect(find.textContaining('正在连接本机服务'), findsOneWidget);
    expect(panels.requests.single.containsKey('session'), isFalse);
    panels.session = _a;
    ready.complete(panels.response('chats'));
    await _frames(t);
    expect(find.text('甲的会话'), findsOneWidget);
    await _tap(t, find.text('甲的会话'));
    expect(panels.requests.last['session'], _a);
    expect(find.text('甲的消息'), findsOneWidget);

    // Losing authorization while reading removes the draft and cached
    // content, without polling the message endpoint in the background.
    await t.enterText(find.byKey(const Key('chat-compose')), '临时草稿');
    panels.session = null;
    await t.pump(const Duration(seconds: 16));
    await t.pump();
    expect(panels.requests, hasLength(2));
    expect(find.text('甲的消息'), findsNothing);
    expect(find.text('临时草稿'), findsNothing);
    expect(find.byKey(const Key('chat-compose')), findsNothing);
    panels.session = _a;
    final fresh = panels.hold('chats');
    await _tap(t, find.byTooltip('刷新'));
    expect(find.text('甲的会话'), findsNothing);
    fresh.complete(panels.response('chats'));
    await _frames(t);
    expect(panels.avatarReads, 2);
  });
}
