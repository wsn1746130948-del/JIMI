import 'dart:async';
import 'package:engine_core/host.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:wired_ultra/device_brain.dart';
import 'package:wired_ultra/rig_host.dart';

const _channel = MethodChannel('dev.wired.ultra/host');

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('Local recognition requires one complete unique button label', () {
    final menu = ScreenMenu.read({
      'ok': true,
      'app': '设置',
      'token': 'f' * 36,
      'items': [
        {'id': '1', 'label': '电池'},
        {'id': '2', 'label': '电池管理器'},
        {'id': '3', 'label': 'Storage'},
        {'id': '4', 'label': 'STORAGE'}
      ]
    })!;
    expect(menu.local('电池')?.operation, '1');
    expect(menu.local('点击一下电池管理器选项')?.operation, '2');
    for (final phrase in [
      '不要点击电池',
      '电池和电池管理器',
      '电',
      'tap 1',
      '第一个',
      '1',
      'Storage',
      '点一下电池然后返回'
    ]) {
      expect(menu.local(phrase), isNull, reason: phrase);
    }
  });

  test('One allowlisted operation only, with strict bounded integers', () {
    for (final line in [
      'brightness up',
      'brightness down',
      'volume up',
      'volume down',
      'volume set 0',
      'brightness set 100',
      'torch on',
      'torch off',
      'rotation on',
      'rotation off',
      'open wifi',
      'open bluetooth',
      'open display',
      'open sound',
      'open battery',
    ]) {
      expect(DeviceProposal.parse(line)?.description, isNotEmpty, reason: line);
    }
    for (final line in [
      '',
      'none',
      'torch',
      'torch toggle',
      'torch ON',
      'torch on\nopen wifi',
      'torch on; volume up',
      'torch on\u0000',
      'torch on\u200b',
      'torch on!',
      '{"action":"torch on"}',
      'open camera',
      'open contacts',
      'open login',
      'open writeSettings',
      'open com.example',
      'open https://example.com',
      'volume set 101',
      'brightness set -5',
      'volume set +3',
      'volume set 1.0',
      'brightness set 02',
      'volume set １４',
      'brightness set 40\n',
      'volume set 1e2',
      'volume set 5%',
      'volume  up',
      'a' * 10000,
    ]) {
      expect(DeviceProposal.parse(line), isNull, reason: line);
    }
  });

  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  final requests = <Map>[];
  final actions = <Object?>[];
  final reads = <Object?>[];
  late Object answer, permissions, spoken;
  late bool? endpoint;
  int cancelled = 0;

  setUp(() {
    requests.clear();
    actions.clear();
    reads.clear();
    cancelled = 0;
    answer = {'answer': 'torch on'};
    permissions = {'camera': true, 'writeSettings': true};
    spoken = '打开手电筒';
    endpoint = null;
    messenger.setMockMethodCallHandler(_channel, (call) async {
      switch (call.method) {
        case 'aiAsk':
          requests.add(call.arguments as Map);
          return answer;
        case 'aiCancel':
          cancelled++;
          return null;
        case 'snapshot':
          reads.add(call.arguments);
          return permissions;
        case 'control':
          actions.add(call.arguments);
          return {'ok': true, 'message': '成功'};
        case 'action':
          actions.add(call.arguments);
          return true;
        case 'listenStart':
          return true;
        case 'listenEndpoint':
          return endpoint;
        case 'listenStop':
          if (spoken is PlatformException) throw spoken;
          return spoken;
        case 'listenCancel':
          return null;
        default:
          fail('Unexpected method ${call.method}');
      }
    });
  });
  tearDown(() => messenger.setMockMethodCallHandler(_channel, null));

  void check(
      String name, Future<void> Function(DeviceBrain, WidgetTester) run) {
    testWidgets(name, (tester) async {
      final session = await WiredHost<RigHost>.custom(
          modules: [RigHostModule()],
          build: (core) => core.service<RigHost>()).start();
      final brain = DeviceBrain(session.root);
      try {
        await run(brain, tester);
      } finally {
        brain.dispose();
        await session.stop();
      }
    });
  }

  check('Local description, no pre-consent reads, identity and double tap',
      (brain, t) async {
    answer = {'answer': 'brightness set 53'};
    await brain.plan('亮一点');
    final first = brain.proposal!;
    expect(first.description, '将屏幕亮度调到 53%');
    expect(brain.hasCloudHistory, isFalse);
    await brain.plan('亮一点');
    final second = brain.proposal!;
    await brain.confirmProposal(first);
    expect(brain.state, 'confirm');
    expect(reads, isEmpty);
    expect(actions, isEmpty);
    await Future.wait(
        [brain.confirmProposal(second), brain.confirmProposal(second)]);
    expect(reads, ['capabilities']);
    expect(actions, [
      {'target': 'brightness', 'operation': 'set', 'value': 53}
    ]);
    expect(brain.planning, isFalse);
    expect(brain.proposal, isNull);
    expect(brain.answer, '成功');
    answer = {'answer': 'open wifi'};
    await brain.plan('网络设置');
    await brain.confirmProposal(brain.proposal!);
    expect(actions.last, 'wifi');
    expect(reads, hasLength(1));
  });

  check('Chat and one-shot proposals do not share histories or execution paths',
      (brain, t) async {
    await brain.ask('地球有多大');
    expect(brain.answer, 'torch on');
    expect(brain.proposal, isNull);
    await brain.plan('灯');
    brain.cancelPlan();
    await brain.plan('灯');
    final stale = brain.proposal!;
    await brain.ask('月球有多大');
    await brain.confirmProposal(stale);
    expect(actions, isEmpty);
    expect(reads, isEmpty);
    expect(requests[0]['thread'], requests[3]['thread']);
    expect(requests[1]['thread'], isNot(requests[2]['thread']));
    for (final req in requests.sublist(1, 3)) {
      expect(req.keys, unorderedEquals(['text', 'thread']));
      expect(req['thread'], matches(r'^706c616e[0-9a-f]{24}$'));
      expect(req['text'], DeviceProposal.prompt('灯'));
      expect(req['text'], isNot(contains('地球')));
    }
  });

  check('Invalid suggestions never fall back to the local parser',
      (brain, t) async {
    for (final response in [
      {'answer': 'none'},
      {'answer': 'torch on\nopen wifi'},
      {'answer': 'torch on', 'error': 'login'},
      {'answer': 'open contacts'},
      {'answer': 42},
    ]) {
      answer = response;
      await brain.plan('打开手电筒');
      expect(brain.state, 'error');
      expect(brain.planning, isFalse);
      expect(brain.proposal, isNull);
    }
    final count = requests.length;
    await brain.plan(' ');
    await brain.plan('亮' * 2048);
    expect(requests, hasLength(count));
    expect(actions, isEmpty);
  });

  check('Expiry, permission denial and cancellation during local preflight',
      (brain, t) async {
    await brain.plan('灯');
    final first = brain.proposal!;
    await t.pump(const Duration(seconds: 31));
    await brain.confirmProposal(first);
    expect(reads, isEmpty);
    permissions = {'camera': false};
    await brain.plan('灯');
    await brain.confirmProposal(brain.proposal!);
    expect(brain.state, 'error');
    final pending = Completer<Map>();
    permissions = pending.future;
    await brain.plan('灯');
    final check = brain.confirmProposal(brain.proposal!);
    brain.cancelPlan();
    pending.complete({'camera': true});
    await check;
    expect(brain.planning, isFalse);
    expect(brain.proposal, isNull);
    expect(actions, isEmpty);
  });

  check('Cancellation rejects a late response after a newer request',
      (brain, t) async {
    final pending = Completer<Map>();
    answer = pending.future;
    final late = brain.plan('灯');
    brain.cancelPlan();
    expect(cancelled, 1);
    answer = {'answer': 'volume up'};
    await brain.plan('声音');
    pending.complete({'answer': 'torch on'});
    await late;
    expect(brain.proposal!.target, 'volume');
    await brain.confirmProposal(brain.proposal!);
    expect(actions, [
      {'target': 'volume', 'operation': 'up'}
    ]);
  });

  check('Speech is opt-in once and silence, errors and cancellation disarm it',
      (brain, t) async {
    endpoint = false;
    await brain.startListening(forPlan: true);
    await t.pump();
    expect(brain.planning, isFalse);
    endpoint = null;
    for (final outcome in ['', PlatformException(code: 'voice_record')]) {
      spoken = outcome;
      await brain.startListening(forPlan: true);
      await brain.stopListening();
      expect(brain.planning, isFalse);
    }
    final pending = Completer<String>();
    spoken = pending.future;
    await brain.startListening(forPlan: true);
    final late = brain.stopListening();
    brain.cancelPlan();
    pending.complete('打开手电筒');
    await late;
    expect(requests, isEmpty);
    expect(actions, isEmpty);
    spoken = '打开手电筒';
    await brain.startListening(forPlan: true);
    await brain.stopListening();
    expect(brain.proposal!.description, '打开手电筒');
    expect(actions, isEmpty);
    brain.cancelPlan();
    await brain.startListening();
    await brain.stopListening();
    expect(requests, hasLength(1));
    expect(actions, [
      {'target': 'torch', 'operation': 'on'}
    ]);
  });
}
