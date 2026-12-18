import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:wired_ultra/system_bars.dart';
import 'package:wired_ultra/wired_ultra.dart';

const _host = MethodChannel('dev.wired.ultra/host');
Finder _key(String key) => find.byKey(Key(key));
Future<void> _rest(WidgetTester t) async {
  await t.pump();
  await t.pump(const Duration(milliseconds: 500));
  await t.pump();
}

Future<void> _open(WidgetTester t, String key) async {
  await t.tap(_key(key));
  await _rest(t);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  final actions = <Object?>[];
  final writes = <Object?>[];
  final security = <String, dynamic>{};
  var securityReads = 0;
  setUp(() {
    actions.clear();
    writes.clear();
    security.clear();
    securityReads = 0;
    messenger.setMockMethodCallHandler(
        SystemChannels.platform, (_) async => null);
    messenger.setMockMethodCallHandler(_host, (call) async {
      switch (call.method) {
        case 'snapshot':
          if (call.arguments == 'dataProtection') {
            securityReads++;
            return {...security};
          }
          return {'profile': 'normal', 'writeSettings': true};
        case 'apps':
          return <dynamic>[];
        case 'getPins':
          return <String>[];
        case 'control':
          if (call.arguments['operation'] != 'query')
            writes.add(call.arguments);
          return {'ok': true, 'message': '已读取', 'value': 60, 'enabled': true};
        case 'action':
          actions.add(call.arguments);
          return true;
        case 'preference':
          writes.add(call.arguments);
          return true;
        default:
          return null;
      }
    });
  });
  tearDown(() {
    messenger.setMockMethodCallHandler(_host, null);
    messenger.setMockMethodCallHandler(SystemChannels.platform, null);
  });
  void check(String description, WidgetTesterCallback verify,
      {Size size = const Size(432, 864), bool reduced = false}) {
    testWidgets(description, (t) async {
      t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = size;
      t.platformDispatcher.platformBrightnessTestValue = Brightness.light;
      t.platformDispatcher.accessibilityFeaturesTestValue =
          FakeAccessibilityFeatures(disableAnimations: reduced);
      addTearDown(t.view.resetPhysicalSize);
      addTearDown(t.view.resetDevicePixelRatio);
      addTearDown(t.platformDispatcher.clearPlatformBrightnessTestValue);
      addTearDown(t.platformDispatcher.clearAccessibilityFeaturesTestValue);
      try {
        await startRigHome(arguments: const [
          'rig-appearance-v3',
          'life',
          'fox',
          'off',
          '',
          'normal',
          'home',
          'jimi'
        ]);
        await _rest(t);
        await verify(t);
        expect(writes, isEmpty,
            reason:
                'Browsing settings must never change the current device configuration.');
      } finally {
        await t.pumpWidget(const SizedBox.shrink());
        await t.pump();
      }
    });
  }

  check(
      'The settings window grows from the actual launcher button and returns on the same path',
      (t) async {
    final button = _key('home-settings');
    final source = t.getRect(button);
    final surface = Offset.zero & t.view.physicalSize;
    RRect crop() =>
        t.widget<ClipRRect>(_key('os-window')).clipper!.getClip(surface.size);
    await t.tap(button);
    // The first offstage pre-layout is full size. Sample the visible t=0 frame.
    await t.pump();
    await t.pump();
    expect(crop().outerRect, source);
    await t.pump(const Duration(milliseconds: 100));
    final opening = crop();
    expect(opening.width, inExclusiveRange(source.width, surface.width));
    expect(opening.height, inExclusiveRange(source.height, surface.height));
    expect(opening.contains(source.center), isTrue);
    await _rest(t);
    expect(crop().outerRect, surface);
    await t.binding.handlePopRoute();
    await t.pump();
    await t.pump(const Duration(milliseconds: 225));
    expect(crop().outerRect, opening.outerRect);
    await _rest(t);
    expect(button, findsOneWidget);
    expect(_key('os-window'), findsNothing);
  });

  check(
      'A subpage may be reversed mid-flight and external pages keep the previous scroll position',
      (t) async {
    await _open(t, 'home-settings');
    expect(
        find.descendant(of: _key('os-appearance'), matching: find.byType(Text)),
        findsOneWidget);
    await t.tap(_key('os-appearance'));
    await t.pump();
    await t.pump(const Duration(milliseconds: 105));
    expect(_key('center-jimi'), findsOneWidget);
    await t.binding.handlePopRoute();
    await _rest(t);
    expect(_key('center-jimi'), findsNothing);
    final row = _key('os-system');
    await t.drag(_key('os-wifi'), const Offset(0, -360));
    await _rest(t);
    final before = t.getRect(row);
    await _open(t, 'os-system');
    await _open(t, 'os-appsSettings');
    expect(actions, ['appsSettings']);
    expect(_key('os-appsSettings'), findsOneWidget);
    await t.binding.handlePopRoute();
    await _rest(t);
    expect(t.getRect(row), before);
    expect(_key('os-back'), findsOneWidget);
  });

  check(
      'Settings follow the system palette and system bars without changing the chosen home theme',
      (t) async {
    await _open(t, 'home-settings');
    void expectTheme(Brightness brightness) {
      final context = t.element(_key('os-appearance'));
      expect(Theme.of(context).brightness, brightness);
      final bars = context.findAncestorWidgetOfExactType<JimiSystemBars>()!;
      expect(bars.backgroundBrightness, brightness);
      expect(bars.transparentNavigation, isTrue);
    }

    expectTheme(Brightness.light);
    t.platformDispatcher.platformBrightnessTestValue = Brightness.dark;
    await _rest(t);
    expectTheme(Brightness.dark);
    await _open(t, 'os-appearance');
    expect(Theme.of(t.element(_key('center-android'))).brightness,
        Brightness.dark);
    await _open(t, 'os-back');
    await _open(t, 'os-back');
    expect(_key('home-settings'), findsOneWidget);
  }, size: const Size(320, 568));

  check('Security checks run on demand and refresh without changing settings',
      (t) async {
    security.addAll({
      'credential': false,
      'patch': '2024-01-05',
      'disk': 'perUser',
      'key': 'tee',
      'tasks': 'legacy',
      'screen': true
    });
    await _open(t, 'home-settings');
    expect(securityReads, 0);
    await t.ensureVisible(_key('os-dataProtection'));
    await _open(t, 'os-dataProtection');
    expect(securityReads, 1);
    expect(find.text('未设置'), findsOneWidget);
    expect(find.text('2024-01-05'), findsOneWidget);
    expect(find.text('按用户加密'), findsOneWidget);
    expect(find.text('下次保存时加密'), findsOneWidget);
    expect(find.text('可信执行环境'), findsOneWidget);
    expect(find.text('服务已连接'), findsOneWidget);
    await _open(t, 'os-disk');
    expect(actions, isEmpty);
    await _open(t, 'os-security');
    expect(actions, ['security']);
    security.addAll({'credential': true, 'tasks': 'sealed', 'screen': false});
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await _rest(t);
    expect(securityReads, 2);
    expect(find.text('已设置'), findsOneWidget);
    expect(find.text('已加密'), findsOneWidget);
    expect(find.text('未连接'), findsOneWidget);
    await _open(t, 'os-back');
    expect(_key('os-localTasks'), findsNothing);
  });

  check('Unknown security states never display a successful result', (t) async {
    await _open(t, 'home-settings');
    await t.drag(_key('os-wifi'), const Offset(0, -420));
    await _rest(t);
    await _open(t, 'os-dataProtection');
    expect(find.text('无法确认'), findsWidgets);
    expect(find.text('已加密'), findsNothing);
    security.addAll({'tasks': 'empty', 'key': 'software'});
    await _open(t, 'security-retry');
    expect(find.text('写入时加密'), findsOneWidget);
    expect(find.text('软件保护'), findsOneWidget);
    expect(actions, isEmpty);
  }, size: const Size(320, 620));

  check('With motion reduced both pages can be opened and dismissed in place',
      (t) async {
    await t.tap(_key('home-settings'));
    await t.pump();
    await t.pump();
    expect(_key('os-window'), findsNothing);
    await t.tap(_key('os-appearance'));
    await t.pump();
    expect(_key('center-jimi'), findsOneWidget);
    await t.binding.handlePopRoute();
    await t.pump();
    expect(_key('center-jimi'), findsNothing);
    expect(_key('os-appearance'), findsOneWidget);
    await t.binding.handlePopRoute();
    await _rest(t);
    expect(_key('home-settings'), findsOneWidget);
  }, reduced: true);
}
