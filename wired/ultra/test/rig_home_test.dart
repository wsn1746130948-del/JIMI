import 'dart:async';
import 'dart:ui' as ui;

import 'package:engine_core/host.dart';
import 'package:engine_motion/glass.dart' show GlassBottomTabs, GlassScene;
import 'package:flutter/foundation.dart' show listEquals;
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart' show ClipRectLayer;
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:wired_ultra/anime_companion.dart' show AnimeCompanion;
import 'package:wired_ultra/rig_host.dart';
import 'package:wired_ultra/system_bars.dart';
import 'package:wired_ultra/device_brain.dart';
import 'package:wired_ultra/wired_ultra.dart';

const _channel = MethodChannel('dev.wired.ultra/host');
const _dialer = 'org.test.dialer/.Call';
const _notes = 'org.test.notes/.Notes';
const _avatarId = 'c72142d69bf447d59ae1bb6a5678a119';

// Make an actual PNG entirely in the test engine. No file or remote avatar.
Future<Uint8List> _avatarPng(WidgetTester t) async {
  final png = await t.runAsync(() async {
    final recorder = ui.PictureRecorder();
    final canvas = Canvas(recorder);
    canvas.drawCircle(const Offset(16, 16), 16, Paint()..color = Colors.indigo);
    final face = Paint()..color = Colors.amber;
    canvas.drawCircle(const Offset(16, 12), 6, face);
    canvas.drawOval(const Rect.fromLTWH(6, 19, 20, 10), face);
    final picture = recorder.endRecording();
    final image = await picture.toImage(32, 32);
    final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
    image.dispose();
    picture.dispose();
    return bytes!.buffer.asUint8List();
  });
  return png!;
}

Finder _avatarImages(Uint8List png) => find.byWidgetPredicate((widget) {
      if (widget is! Image) return false;
      final provider = widget.image;
      final source =
          provider is ResizeImage ? provider.imageProvider : provider;
      return source is MemoryImage && listEquals(source.bytes, png);
    });

Map<String, dynamic> _message(String id, String text, {String? avatar}) => {
      'id': id,
      'mine': false,
      'text': text,
      'time': '08:00',
      if (avatar != null) 'avatar': avatar,
    };

Map<String, dynamic> _page(
  List<Map<String, dynamic>> rows, {
  int before = 0,
  bool offline = false,
}) =>
    {
      'items': rows,
      'before': before,
      'hasMore': before > 0,
      'offline': offline,
      'error': '',
    };

/// Only the platform boundary is substituted. The launcher, module registration,
/// channel codec, gesture recognizers and native event handler are exercised.
class _Device {
  final calls = <MethodCall>[];
  final systemUiModes = <Object?>[];
  final mess =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  bool inventoryReady = true;
  int extraApps = 0;
  Uint8List? appIcon;
  final Map<String, String> preferences = {'left': 'life', 'character': 'fox'};
  Completer<void>? pendingPreferences;
  Completer<Map<String, dynamic>>? pendingSnapshot;
  String spoken = '设备状态';
  bool powerPress = false;
  Completer<bool>? assistGrant;
  String? listenStartFailure, listenStopFailure;
  String profile = 'normal', policy = 'idle';
  Completer<bool>? endpoint;
  Map<String, Object> controlReply = {'ok': true, 'message': '系统已确认操作。'};
  int systemPops = 0;
  String answer = '潮汐受月球和太阳引力的影响。';
  String aiError = '';
  String status = 'ready';
  Completer<Map<String, String>>? reply;
  bool? validated;
  final shade = <String, Object>{};
  bool global = false;
  bool canLaunch = true;
  bool signedIn = false;
  String? mediaSession;
  Completer<void>? pendingLibrary;
  Completer<void>? pendingFavorites;
  String mediaError = '';
  final tasks = <String, Map<String, dynamic>>{};
  Completer<List<Map<String, dynamic>>>? delayedTasks;
  Completer<bool>? delayedSave;
  final avatars = <String, Uint8List>{};
  final chats = <Map<String, dynamic>>[
    {'id': 'local-1', 'title': '测试会话', 'unread': 3}
  ];
  final pages = <(String, int), FutureOr<Map<String, dynamic>>>{};
  final history = <Map<String, dynamic>>[_message('msg-a', '一条未读的测试消息')];
  Completer<void>? pendingSend;
  List<Map> get panels => args('panelRequest').cast<Map>();
  List<String> pins = [_dialer, 'removed/.Old'];

  Future<Object?> handle(MethodCall call) async {
    calls.add(call);
    switch (call.method) {
      case 'getPreferences':
        if (pendingPreferences != null) await pendingPreferences!.future;
        return preferences;
      case 'control':
        return controlReply;
      case 'preference':
        final values = call.arguments as Map;
        preferences[values['key'] as String] = values['value'] as String;
        return true;
      case 'customLock':
        preferences['customLock'] = (call.arguments as bool) ? 'on' : 'off';
        return true;
      case 'previewLock':
        return true;
      case 'sharedArt':
        return preferences['sharedArt'] ?? '';
      case 'route':
        return true;
      case 'copyAnswer':
        return true;
      case 'getTasks':
        if (delayedTasks != null) return delayedTasks!.future;
        return tasks.values.toList();
      case 'saveTask':
        if (delayedSave != null) return delayedSave!.future;
        final item = Map<String, dynamic>.from(call.arguments as Map);
        if (item['id'] == '') item['id'] = 'task-${tasks.length}';
        tasks[item['id']] = item;
        return true;
      case 'removeTask':
        return tasks.remove(call.arguments) != null;
      case 'panelAvatar':
        return avatars[call.arguments];
      case 'panelSession':
        return signedIn ? mediaSession : null;
      case 'panelRequest':
        if (!signedIn) return {'error': 'login', 'items': []};
        final request = call.arguments as Map;
        switch (request['action']) {
          case 'anime':
          case 'playVideo':
            if (request['action'] == 'anime') await pendingLibrary?.future;
            return {
              'session': mediaSession,
              'error': mediaError,
              'opened': mediaError.isEmpty
            };
          case 'videos':
            final next = request['before'] == 42;
            return {
              'session': mediaSession,
              'error': mediaError,
              'items': [
                {
                  'id': '11111111111111111111111111111111',
                  'title': '短片一',
                  'text': '工作室'
                },
                if (next)
                  {'id': '22222222222222222222222222222222', 'title': '短片二'}
              ],
              'before': next ? 0 : 42,
              'hasMore': !next,
            };
          case 'favorites':
            if (pendingFavorites != null) await pendingFavorites!.future;
            return {
              'items': [
                {'title': '测试收藏', 'text': '仅在模拟设备上可用'}
              ]
            };
          case 'chats':
            return {'items': chats};
          case 'messages':
            final key =
                (request['thread'] as String, request['before'] as int? ?? 0);
            if (pages.containsKey(key)) return pages[key]!;
            return _page(history);
          case 'send':
            if (pendingSend != null) await pendingSend!.future;
            final row = {
              'id': 'msg-${history.length}',
              'mine': true,
              'text': request['text'],
              'time': '08:01'
            };
            history.add(row);
            return {
              'items': [row]
            };
          default:
            throw MissingPluginException(request['action']);
        }
      case 'panelCancel':
        return true;
      case 'apps':
        if (!inventoryReady) throw PlatformException(code: 'android');
        return [
          {'id': _dialer, 'name': '拨号测试', 'packageName': 'org.test.dialer'},
          {'id': _notes, 'name': '笔记测试', 'packageName': 'org.test.notes'},
          {'id': 'invalid'},
          for (var i = 0; i < extraApps; i++)
            {
              'id': 'org.demo.app$i/.Main',
              'name': '示例$i',
              'packageName': 'org.demo.app$i'
            },
        ];
      case 'snapshot':
        final pending = pendingSnapshot;
        if (pending != null) return pending.future;
        return {
          'model': 'Mi MIX 2',
          'profile': profile,
          'policy': policy,
          if (validated != null) 'online': validated,
          if (call.arguments == 'shade') ...shade,
          'autoTime': true,
          'assistant': true,
          'writeSettings': false,
          'microphone': true,
          'camera': true,
          'android': '13',
          'battery': 71,
          'temp': 28.5,
          'hz': 60.0,
          'ramFree': 3 << 30,
          'ramTotal': 6 << 30,
          'global': global,
          'home': false,
        };
      case 'getPins':
        return pins;
      case 'setPins':
        pins = List<String>.from(call.arguments);
        return true;
      case 'icon':
        return appIcon;
      case 'consumeAssist':
        final grant = powerPress;
        powerPress = false;
        if (assistGrant != null) return assistGrant!.future;
        return grant;
      case 'listenEndpoint':
        return endpoint?.future;
      case 'listenStart':
        if (listenStartFailure case final String code) {
          throw PlatformException(code: code);
        }
        return canLaunch;
      case 'aiStatus':
        return status;
      case 'aiAsk':
        final waiting = reply;
        if (waiting != null) return waiting.future;
        return {'answer': aiError.isEmpty ? answer : '', 'error': aiError};
      case 'aiCancel':
        return null;
      case 'listenStop':
        if (listenStopFailure case final String code) {
          throw PlatformException(code: code);
        }
        return spoken;
      case 'listenCancel':
        return null;
      case 'jimi':
      case 'launch':
      case 'action':
        final value = call.arguments;
        if (value is String && value.startsWith('profile.')) {
          profile = value.substring(8);
          policy = profile == 'normal' ? 'idle' : 'running';
          await emit('profileChanged');
        }
        return canLaunch;
      default:
        throw MissingPluginException(call.method);
    }
  }

  List<Object?> args(String method) => [
        for (final c in calls)
          if (c.method == method) c.arguments
      ];

  Future<void> emit(String method) => mess.handlePlatformMessage(
        _channel.name,
        _channel.codec.encodeMethodCall(MethodCall(method)),
        (_) {},
      );
}

Future<void> _frames(WidgetTester t) async {
  await t.pump();
  await t.pump(const Duration(milliseconds: 500));
  await t.pump();
}

Future<void> _tab(WidgetTester t, String key) async {
  await t.tap(find.byKey(Key(key)));
  await _frames(t);
}

// The standing desktop figure can remain mounted behind the modal barrier.
// Only a real half-body illustration inside the assistant counts here.
Rect _expectAssistantIllustration(WidgetTester t, {bool initial = false}) {
  final surface = find.byKey(const Key('assistant-surface'));
  final inset = find.descendant(
      of: surface, matching: find.byKey(const Key('assistant-portrait')));
  final face =
      find.descendant(of: inset, matching: find.byKey(const Key('frieren')));
  expect(inset, findsOneWidget);
  expect(face, findsOneWidget);
  expect(t.widget<AnimeCompanion>(face).fullBody, isFalse);
  final image = find.descendant(of: face, matching: find.byType(Image));
  expect(image, findsOneWidget);
  final provider = t.widget<Image>(image).image;
  final source = provider is ResizeImage ? provider.imageProvider : provider;
  expect(
      source,
      isA<AssetImage>().having(
          (asset) => asset.assetName, 'assetName', 'assets/frieren.png'));

  final view = t.view;
  final screen = Rect.fromLTWH(
      0,
      0,
      view.physicalSize.width / view.devicePixelRatio,
      (view.physicalSize.height - view.viewInsets.bottom) /
          view.devicePixelRatio);
  final panel = t.getRect(surface).intersect(screen);
  final artwork = t.getRect(image);
  for (final bounds in [t.getRect(inset), t.getRect(face), artwork]) {
    expect(bounds.isEmpty, isFalse);
    expect(bounds.intersect(panel), bounds);
  }
  expect(artwork.size.aspectRatio, closeTo(2 / 3, .01));
  if (initial) expect(artwork.height, closeTo(226, 2));
  return artwork;
}

Future<void> _checkLocalPanels(WidgetTester t, _Device device) async {
  final opened = device.args('jimi').length;
  void checkNavigation() {
    for (final key in ['left', 'desktop', 'chat']) {
      expect(find.byKey(Key(key)), findsOneWidget);
    }
    expect(device.args('jimi'), hasLength(opened));
    expect(device.args('route'), isEmpty);
    expect(device.args('aiAsk'), isEmpty);
  }

  await _tab(t, 'left');
  expect(find.text('今日待办'), findsOneWidget);
  expect(device.args('getTasks'), isNotEmpty);
  checkNavigation();
  await _tab(t, 'chat');
  expect(find.text('登录 Jimi'), findsOneWidget);
  expect(device.args('panelRequest'), isNotEmpty);
  expect(
      device
          .args('panelRequest')
          .cast<Map>()
          .every((m) => !m.containsKey('text')),
      isTrue);
  checkNavigation();
  await _tab(t, 'desktop');
  expect(find.byKey(const Key('companion')), findsOneWidget);
  checkNavigation();
}

// Unmount the continuously animated root inside each test's fake clock.
void _homeTest(String description, WidgetTesterCallback check) {
  testWidgets(description, (t) async {
    try {
      await check(t);
    } finally {
      await t.pumpWidget(const SizedBox.shrink());
      await t.pump();
    }
  });
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late _Device device;
  setUp(() {
    device = _Device();
    device.mess.setMockMethodCallHandler(_channel, device.handle);
    // Simulate the Android embedder's acknowledgement before runApp.
    device.mess.setMockMethodCallHandler(SystemChannels.platform, (call) async {
      if (call.method == 'SystemNavigator.pop') device.systemPops++;
      if (call.method == 'SystemChrome.setEnabledSystemUIMode') {
        device.systemUiModes.add(call.arguments);
      }
      return null;
    });
  });
  tearDown(() {
    device.mess.setMockMethodCallHandler(_channel, null);
    device.mess.setMockMethodCallHandler(SystemChannels.platform, null);
  });

  Future<void> configureViewport(WidgetTester t, Size size) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = size;
    addTearDown(t.view.resetPhysicalSize);
    addTearDown(t.view.resetDevicePixelRatio);
    await t.pump();
  }

  Future<void> mount(WidgetTester t, {Size size = const Size(432, 864)}) async {
    await configureViewport(t, size);
    await startRigHome();
    await _frames(t);
  }

  Finder guide(String id) => find.byKey(Key('guide-$id'));

  Future<void> guideTap(WidgetTester t, String id) async {
    final button = guide(id);
    await t.ensureVisible(button);
    await t.pump();
    expect(button.hitTestable(), findsOneWidget);
    await t.tap(button);
    await _frames(t);
    await _frames(t);
  }

  Future<void> coldGuide(WidgetTester t, String launch) async {
    await configureViewport(t, const Size(432, 864));
    if (launch == 'ultra') device.profile = 'ultra';
    await startRigHome(arguments: [
      if (launch == 'assistant') 'rig-assist-v1',
      'rig-appearance-v4',
      'video',
      'fox',
      'off',
      '',
      device.profile,
      const {'shade', 'power'}.contains(launch) ? launch : 'home',
      'android',
      '0',
    ]);
    await _frames(t);
    await _frames(t);
    expect(device.args('getPreferences'), isEmpty);
    final saved = t.widget<RigHome>(find.byType(RigHome)).appearance;
    expect(saved['guide'], '0');
    expect(saved['left'], 'video');
    expect(saved['controlCenter'], 'android');
  }

  _homeTest('Guide resumes from the last page and remembers a skip', (t) async {
    await coldGuide(t, 'home');
    expect(guide('page-0'), findsOneWidget);
    await guideTap(t, 'next');
    await guideTap(t, 'next');
    expect(device.preferences['guide'], '2');
    await guideTap(t, 'back');
    expect(device.preferences['guide'], '1');
    await t.pumpWidget(const SizedBox.shrink());
    await t.pump();
    await mount(t);
    await _frames(t);
    expect(guide('page-1'), findsOneWidget);
    await guideTap(t, 'skip');
    expect(device.preferences['guide'], 'off');
    expect(
        find.byKey(const Key('home-settings')).hitTestable(), findsOneWidget);
    await device.emit('home');
    await _frames(t);
    expect(guide('page-0'), findsNothing);
    expect(guide('page-1'), findsNothing);
    expect(device.args('action'), isEmpty);
  });

  for (final launch in ['assistant', 'power', 'shade', 'ultra']) {
    _homeTest('Guide leaves a cold $launch entry alone', (t) async {
      await coldGuide(t, launch);
      final target = switch (launch) {
        'assistant' => 'assistant-surface',
        'power' => 'profile-apply',
        'shade' => 'shade-grip',
        _ => 'essential-home',
      };
      expect(find.byKey(Key(target)), findsOneWidget);
      expect(guide('page-0'), findsNothing);
      expect(device.args('preference'), isEmpty);
      expect(device.args('listenStart'), isEmpty);
      if (launch == 'power' || launch == 'shade') {
        await device.emit('home');
        await _frames(t);
        await _frames(t);
        expect(guide('page-0'), findsOneWidget);
      }
    });
  }

  _homeTest('Guide on a compact screen finishes with local practice only',
      (t) async {
    device.preferences.addAll({'guide': '0', 'controlCenter': 'android'});
    final original = Map.of(device.preferences);
    await mount(t, size: const Size(320, 568));
    await _frames(t);
    for (var page = 0; page < 6; page++) {
      expect(guide('page-$page'), findsOneWidget);
      await guideTap(t, 'next');
      expect(device.preferences['guide'], '${page + 1}');
    }
    for (final dy in [-110.0, 110.0]) {
      final page = dy < 0 ? 6 : 7;
      expect(guide('page-$page'), findsOneWidget);
      await t.drag(guide('swipe'), Offset(0, dy));
      await _frames(t);
      await _frames(t);
      await _frames(t);
    }
    expect(guide('page-8'), findsOneWidget);
    final hold = await t.startGesture(t.getCenter(guide('hold')));
    await t.pump(const Duration(milliseconds: 800));
    await hold.up();
    await _frames(t);
    await _frames(t);
    await _frames(t);
    expect(guide('page-9'), findsOneWidget);
    await guideTap(t, 'next');
    expect(
        find.byKey(const Key('home-settings')).hitTestable(), findsOneWidget);
    expect(device.preferences, {...original, 'guide': 'off'});
    for (final op in [
      'action',
      'control',
      'listenStart',
      'aiAsk',
      'jimi',
      'panelRequest',
      'customLock',
      'applyWallpaper'
    ]) {
      expect(device.args(op), isEmpty, reason: op);
    }
    expect(t.takeException(), isNull);
  });

  _homeTest('Guide delegates optional setup to explicit actions', (t) async {
    device.preferences['guide'] = '1';
    await mount(t);
    await _frames(t);
    for (final id in ['language', 'wifi']) {
      await guideTap(t, id);
      expect(device.args('action').last, id);
    }
    await guideTap(t, 'next');
    for (final id in ['security', 'fingerprint', 'privacy']) {
      await guideTap(t, id);
      expect(device.args('action').last, id);
    }
    await guideTap(t, 'next');
    expect(device.args('jimi'), isEmpty);
    await guideTap(t, 'jimi');
    expect(device.args('jimi'), hasLength(1));
    await guideTap(t, 'next');
    await guideTap(t, 'desktopChoice');
    expect(device.args('action').last, 'desktopChoice');
    await guideTap(t, 'next');
    await guideTap(t, 'profile');
    expect(find.byKey(const Key('profile-apply')), findsOneWidget);
    await t.binding.handlePopRoute();
    await _frames(t);
    expect(guide('page-5'), findsOneWidget);
    expect(device.args('action'), hasLength(6));
    expect(device.args('control'), isEmpty);
    expect(device.args('customLock'), isEmpty);
  });

  _homeTest(
      'Guide keeps an explicit character choice across interrupted practice',
      (t) async {
    t.platformDispatcher.accessibilityFeaturesTestValue =
        const FakeAccessibilityFeatures(disableAnimations: true);
    addTearDown(t.platformDispatcher.clearAccessibilityFeaturesTestValue);
    device.preferences.addAll({'guide': '5', 'left': 'video'});
    await mount(t);
    await _frames(t);
    await guideTap(t, 'character-anime');
    expect(device.preferences['character'], 'anime');
    await guideTap(t, 'next');
    await t.drag(guide('swipe'), const Offset(0, -110));
    await t.pump();
    // Back wins even if the practice success animation already started.
    await t.binding.handlePopRoute();
    await _frames(t);
    await _frames(t);
    expect(guide('page-5'), findsOneWidget);
    expect(device.preferences['guide'], '5');
    await guideTap(t, 'next');
    await guideTap(t, 'pass');
    expect(guide('page-7'), findsOneWidget);
    await guideTap(t, 'skip');
    expect(device.preferences,
        {'guide': 'off', 'left': 'video', 'character': 'anime'});
    expect(find.byKey(const Key('frieren')), findsOneWidget);
    expect(device.args('applyWallpaper'), isEmpty);
    expect(device.args('action'), isEmpty);
  });

  for (final saved in [null, 'off']) {
    _homeTest('Guide replays from Settings without writes (saved $saved)',
        (t) async {
      device.preferences.addAll({
        'character': 'anime',
        'left': 'video',
        if (saved != null) 'guide': saved,
      });
      final original = Map.of(device.preferences);
      await mount(t);
      expect(guide('page-0'), findsNothing);
      await _tab(t, 'home-settings');
      final row = find.text('使用指南');
      await t.scrollUntilVisible(row, 230,
          scrollable: find
              .descendant(
                  of: find.byKey(const PageStorageKey('system-osSettings')),
                  matching: find.byType(Scrollable))
              .first);
      await _frames(t);
      await t.tap(row);
      await _frames(t);
      await _frames(t);
      expect(guide('page-0'), findsOneWidget);
      await guideTap(t, 'next');
      expect(guide('page-1'), findsOneWidget);
      await guideTap(t, 'skip');
      expect(guide('page-1'), findsNothing);
      expect(device.preferences, original);
      expect(device.args('preference'), isEmpty);
      expect(device.args('action'), isEmpty);
    });
  }

  _homeTest('Android starts with the saved scene even on a cold channel',
      (t) async {
    await configureViewport(t, const Size(432, 864));
    const frame = 'v1/anime/432.0/864.0/1.0/0.0/0.0/16.0';
    await startRigHome(arguments: const [
      'rig-appearance-v1',
      'anime',
      'anime',
      'on',
      frame,
    ]);
    await t.pump();
    expect(device.args('getPreferences'), isEmpty);
    expect(find.byKey(const Key('frieren')), findsOneWidget);
    expect(find.text('动漫'), findsOneWidget);
    final saved = t.widget<RigHome>(find.byType(RigHome)).appearance;
    expect(saved['sharedArt'], frame);
    expect(saved['customLock'], 'on');
  });

  _homeTest('The first HOME frame uses the saved character and left tab',
      (t) async {
    await configureViewport(t, const Size(432, 864));
    device.preferences.addAll({'character': 'anime', 'left': 'anime'});
    final pending = device.pendingPreferences = Completer<void>();
    final starting = startRigHome();
    await t.pump();
    await t.pump(const Duration(milliseconds: 750));
    expect(device.args('getPreferences'), hasLength(1));
    expect(find.byType(RigHome), findsNothing);
    expect(find.text('和我说话'), findsNothing);
    pending.complete();
    await starting;
    await t.pump(Duration.zero);
    expect(find.byKey(const Key('frieren')), findsOneWidget);
    expect(find.text('动漫'), findsOneWidget);
    expect(find.text('和我说话'), findsNothing);
  });

  _homeTest('Only the wallpaper extends behind the Android navigation area',
      (t) async {
    addTearDown(t.view.resetPadding);
    addTearDown(t.view.resetViewPadding);
    const size = Size(432, 864);
    await mount(t, size: size);
    expect(device.systemUiModes, ['SystemUiMode.edgeToEdge']);
    final scene = find.byType(GlassScene);
    final region = t.widget<AnnotatedRegion<SystemUiOverlayStyle>>(find
        .ancestor(
            of: scene,
            matching: find.byType(AnnotatedRegion<SystemUiOverlayStyle>))
        .first);
    expect(region.value.systemNavigationBarColor, Colors.transparent);
    expect(region.value.statusBarColor, Colors.transparent);
    expect(region.value.statusBarIconBrightness, Brightness.light);
    expect(region.value.systemStatusBarContrastEnforced, isFalse);
    expect(region.value.systemNavigationBarDividerColor, Colors.transparent);
    expect(region.value.systemNavigationBarContrastEnforced, isFalse);
    for (final bottom in [24.0, 48.0]) {
      final bars = FakeViewPadding(top: 24, bottom: bottom);
      t.view.viewPadding = bars;
      t.view.padding = bars;
      await _frames(t);
      for (final tab in ['desktop', 'left', 'chat', 'desktop']) {
        await _tab(t, tab);
        final background = t.widget<GlassScene>(scene).backdrop;
        expect(t.getRect(find.byWidget(background)), Offset.zero & size);
        final dock = t.getRect(find.byType(GlassBottomTabs));
        expect(dock.bottom, closeTo(size.height - bottom - 10, .1));
      }
    }
  });

  testWidgets('The full client startup icons adapt to the boot background',
      (t) async {
    for (final light in [true, false]) {
      final background = light ? Brightness.light : Brightness.dark;
      await t.pumpWidget(MediaQuery(
        data: MediaQueryData(platformBrightness: background),
        child: const JimiSystemBars(child: SizedBox.expand()),
      ));
      final style = t
          .widget<AnnotatedRegion<SystemUiOverlayStyle>>(
              find.byType(AnnotatedRegion<SystemUiOverlayStyle>))
          .value;
      expect(style.statusBarIconBrightness,
          light ? Brightness.dark : Brightness.light);
      expect(style.statusBarBrightness, background);
      expect(style.statusBarColor, Colors.transparent);
      expect(style.systemStatusBarContrastEnforced, isFalse);
      expect(style.systemNavigationBarColor, isNull);
    }
  });

  _homeTest('The page tint covers system insets and tracks the vertical swipe',
      (t) async {
    const bars = FakeViewPadding(top: 28, bottom: 24);
    t.view.viewPadding = bars;
    t.view.padding = bars;
    addTearDown(t.view.resetPadding);
    addTearDown(t.view.resetViewPadding);
    await mount(t);
    final tint = find.byKey(const Key('page-tint'));
    List<Color> colors() {
      expect(t.getRect(tint), const Rect.fromLTWH(0, 0, 432, 864));
      final paint = t.widget<DecoratedBox>(tint).decoration as BoxDecoration;
      return paint.gradient!.colors;
    }

    final home = colors();
    expect(home.first.a, greaterThan(home.last.a));
    await _tab(t, 'left');
    final life = colors();
    expect(life.first.a, greaterThan(home.first.a));
    await _tab(t, 'chat');
    expect(colors(), life);
    await _tab(t, 'desktop');
    expect(colors(), home);
    final finger = await t.startGesture(const Offset(60, 206));
    await finger.moveBy(const Offset(0, 36));
    await finger.moveBy(const Offset(0, 150));
    await t.pump();
    final midway = colors();
    expect(midway.first.a, greaterThan(home.first.a));
    await finger.moveBy(const Offset(0, 252));
    await finger.up();
    await _frames(t);
    expect(find.byKey(const Key('shade-grip')), findsOneWidget);
    final controls = colors();
    expect(controls.first.a, greaterThan(midway.first.a));
    expect(controls.first, controls.last);
    await _tab(t, 'shade-grip');
    expect(colors(), home);
    await t.flingFrom(const Offset(68, 610), const Offset(0, -390), 1200);
    await _frames(t);
    expect(find.byKey(const Key('search')), findsOneWidget);
    expect(colors().first, colors().last);
    expect(colors().first.a, 1,
        reason: 'The app list has its own opaque system surface.');
    expect(colors().first.a, greaterThan(home.first.a));
  });

  _homeTest('Shade defers offscreen groups and keeps a single frost layer',
      (t) async {
    await mount(t);
    expect(MediaQuery.highContrastOf(t.element(find.byType(GlassBottomTabs))),
        isFalse);
    expect(find.byKey(const Key('dock-ink')), findsOneWidget);
    expect(
        MediaQuery.highContrastOf(
            t.element(find.byKey(const Key('home-settings')))),
        isFalse);
    final filter = find.byKey(const Key('shade-frost'));
    final lower = find.byKey(const Key('shade-profile'));
    expect(filter, findsNothing);
    final finger = await t.startGesture(const Offset(54, 100));
    await finger.moveBy(const Offset(0, 26));
    await finger.moveBy(const Offset(0, 42));
    await t.pump();
    expect(filter, findsOneWidget);
    expect(lower, findsNothing);
    await finger.moveBy(const Offset(0, 312));
    await t.pump();
    expect(lower, findsOneWidget);
    await finger.up();
    await _frames(t);
    expect(filter, findsOneWidget);
    await _tab(t, 'shade-grip');
    expect(filter, findsNothing);
    device.profile = 'save';
    await device.emit('profileChanged');
    await _frames(t);
    await t.dragFrom(const Offset(120, 145), const Offset(0, 438));
    await _frames(t);
    expect(lower, findsOneWidget);
    expect(filter, findsNothing);
  });

  _homeTest('Glass samples the visible dock while dragging the artwork up',
      (t) async {
    device.preferences['character'] = 'anime';
    const bars = FakeViewPadding(top: 28, bottom: 24);
    t.view.viewPadding = bars;
    t.view.padding = bars;
    addTearDown(t.view.resetPadding);
    addTearDown(t.view.resetViewPadding);
    await mount(t);
    final tabs = find.byType(GlassBottomTabs);
    final resting = t.getRect(tabs);
    final finger = await t.startGesture(const Offset(68, 610));
    await finger.moveBy(const Offset(0, -36));
    await finger.moveBy(const Offset(0, -145));
    await t.pump();
    final moving = t.getRect(tabs);
    expect(moving.top, lessThan(resting.top));
    final visible = moving.intersect(const Rect.fromLTWH(0, 0, 432, 864));
    expect(visible.isEmpty, isFalse);
    final region = t.widget<GlassScene>(find.byType(GlassScene)).captureRegion;
    expect(region, isNotNull);
    expect(region!.intersect(visible), visible);
    expect(region.height, lessThan(864));
    await finger.up();
    await _frames(t);
  });

  _homeTest('Flutter paints the complete foreground with or without shared art',
      (t) async {
    device.preferences.addAll({
      'character': 'anime',
      'sharedArt': 'v1/anime/432.0/864.0/1.0/0.0/0.0/16.0',
    });
    await mount(t);
    final figure = find.byKey(const Key('rig-full-body'));
    final bounds = t.getRect(figure);
    final pose = find.byKey(const Key('figure-pose'));
    double angle() =>
        t.widget<ValueListenableBuilder<double>>(pose).valueListenable.value;

    // Only a system swipe over matching art may retire the duplicate layers.
    t.view.systemGestureInsets = const FakeViewPadding(bottom: 24);
    addTearDown(t.view.resetSystemGestureInsets);
    int dockClips() {
      final scene = t.widget<GlassScene>(find.byType(GlassScene));
      final sample = scene.captureRegion!;
      expect(
          sample.contains(t.getRect(find.byType(GlassBottomTabs)).bottomCenter),
          isTrue);
      return t
          .layerListOf(find.byWidget(scene.backdrop))
          .whereType<ClipRectLayer>()
          .where((layer) => layer.clipRect?.size == sample.size)
          .length;
    }

    expect(dockClips(), 0);
    final drag = await t.startGesture(bounds.center);
    await drag.moveBy(const Offset(26, 0));
    await t.pump();
    await drag.moveBy(const Offset(45, 2));
    await t.pump(const Duration(milliseconds: 34));
    expect(angle().abs(), greaterThan(0));
    expect(dockClips(), 0);
    await drag.up();
    await t.pump();
    expect(dockClips(), 0);
    await t.pump(const Duration(milliseconds: 1800));
    await t.pump();
    expect(angle(), closeTo(0, .01));
    expect(dockClips(), 0);

    final edge = await t.startGesture(const Offset(210, 855));
    await edge.moveBy(const Offset(0, -60));
    await t.pump();
    expect(dockClips(), greaterThan(0));
    await edge.cancel();
    await t.pump(const Duration(milliseconds: 240));
    expect(dockClips(), greaterThan(0));
    await t.pump(const Duration(milliseconds: 980));
    expect(dockClips(), greaterThan(0));
    await device.emit('homeEdge');
    await t.pump(const Duration(milliseconds: 835));
    expect(dockClips(), greaterThan(0));
    await t.pump(const Duration(milliseconds: 960));
    expect(dockClips(), 0);

    // Quickstep may consume the pointer before Flutter sees the first down.
    await device.emit('homeEdge');
    await t.pump();
    expect(dockClips(), greaterThan(0));
    final ordinary = await t.startGesture(bounds.center);
    await t.pump();
    expect(dockClips(), 0);
    await ordinary.cancel();
    await _tab(t, 'home-settings');
    await device.emit('homeEdge');
    await _tab(t, 'os-back');
    expect(dockClips(), 0);

    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    device.preferences.remove('sharedArt');
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await _frames(t);
    expect(device.args('sharedArt'), isNotEmpty);
    await device.emit('homeEdge');
    await t.pump();
    expect(dockClips(), 0);
    final unmatched = await t.startGesture(const Offset(210, 855));
    await unmatched.moveBy(const Offset(0, -60));
    await t.pump();
    expect(dockClips(), 0);
    await unmatched.cancel();
    expect(dockClips(), 0);
    expect(t.getRect(figure), bounds);
    expect(find.byKey(const Key('rig-text')), findsNothing);
    expect(device.args('applyWallpaper'), isEmpty);
  });

  _homeTest('The Android search keyboard keeps the portrait scale and bounds',
      (t) async {
    device.preferences['character'] = 'anime';
    const bars = FakeViewPadding(top: 28, bottom: 24);
    t.view.viewPadding = bars;
    t.view.padding = bars;
    addTearDown(t.view.resetPadding);
    addTearDown(t.view.resetViewPadding);
    addTearDown(t.view.resetViewInsets);
    await mount(t);
    await t.dragFrom(const Offset(160, 635), const Offset(0, -440));
    await _frames(t);
    final figure = find.byKey(const Key('rig-full-body'));
    final portrait = find.byKey(const Key('frieren'));
    final back = find.byKey(const Key('drawer-return'));
    double extension() => t.widget<AnimeCompanion>(portrait).bottomExtension;
    final bounds = t.getRect(figure);
    final extra = extension();
    expect(extra, greaterThan(bars.bottom));
    expect(back, findsOneWidget);

    // Android keeps the system bar in viewPadding but removes it from
    // padding when the keyboard covers the bottom of the screen.
    await t.showKeyboard(find.byKey(const Key('search')));
    t.view.viewInsets = const FakeViewPadding(bottom: 300);
    t.view.padding = const FakeViewPadding(top: 28);
    await _frames(t);
    expect(back, findsNothing);
    expect(t.getRect(figure), bounds);
    expect(extension(), extra);

    t.view.resetViewInsets();
    t.view.padding = bars;
    await _frames(t);
    expect(back, findsOneWidget);
    expect(t.getRect(figure), bounds);
    expect(extension(), extra);
  });

  _homeTest('A downward drag from the first app row takes the drawer home',
      (t) async {
    device.extraApps = 45;
    await mount(t);
    await t.dragFrom(const Offset(160, 635), const Offset(0, -420));
    await _frames(t);
    final grid = t.widget<GridView>(find.byType(GridView));
    expect(
        (grid.gridDelegate as SliverGridDelegateWithFixedCrossAxisCount)
            .crossAxisCount,
        5);
    final field = find.byKey(const Key('search'));
    final start = t.getTopLeft(field).dy;
    final drag = await t.startGesture(const Offset(135, 202));
    await drag.moveBy(const Offset(0, 34));
    await drag.moveBy(const Offset(0, 135));
    await t.pump();
    expect(t.getTopLeft(field).dy - start, inInclusiveRange(110, 190));
    await drag.moveBy(const Offset(0, 200));
    await t.pump();
    expect(field, findsOneWidget);
    await drag.up();
    await _frames(t);
    expect(field, findsNothing);
    expect(find.text('氢模式  ·  氧模式'), findsNothing);
  });

  _homeTest(
      'Wallpaper confirmation appears only on demand and cancel leaves it unchanged',
      (t) async {
    device.preferences['character'] = 'anime';
    await mount(t);
    await t.tap(find.byTooltip('桌面偏好'));
    await _frames(t);
    final sync = find.byKey(const Key('sync-wallpaper'));
    final warning = find.text('替换主屏和锁屏壁纸？');
    await t.ensureVisible(sync);
    expect(warning, findsNothing);
    await t.tap(sync);
    await _frames(t);
    expect(warning, findsOneWidget);
    await t.tap(find.text('取消'));
    await _frames(t);
    expect(warning, findsNothing);
    expect(device.args('applyWallpaper'), isEmpty);
  });

  for (final drawer in [true, false]) {
    _homeTest(
        'The portrait stays fixed and ignores touches behind the '
        '${drawer ? "app drawer" : "control center"}', (t) async {
      device.preferences['character'] = 'anime';
      await mount(t);
      final figure = find.byKey(const Key('rig-full-body'));
      final bounds = t.getRect(figure);
      final assistant = find.byKey(const Key('rig-text'));
      final panel = find.byKey(Key(drawer ? 'search' : 'shade-grip'));
      // The drawer has an empty side margin. Check that it cannot pass
      // taps through to the portrait even where no control covers it.
      const edge = Alignment(-.98, 0);
      final target = find.byKey(const Key('companion')).hitTestable(at: edge);
      expect(target, findsOneWidget);

      void checkPanel() {
        expect(panel, findsOneWidget);
        expect(t.getRect(figure), bounds);
        expect(target, findsNothing);
        expect(assistant, findsNothing);
      }

      final direction = drawer ? -1.0 : 1.0;
      final finger = await t.startGesture(bounds.center);
      await finger.moveBy(Offset(0, 36 * direction));
      await finger.moveBy(Offset(0, 120 * direction));
      await t.pump();
      checkPanel();
      await finger.moveBy(Offset(0, 190 * direction));
      await finger.up();
      await _frames(t);
      checkPanel();
      await t.tapAt(edge.withinRect(bounds));
      await _frames(t);
      checkPanel();

      await _tab(t, drawer ? 'drawer-return' : 'shade-grip');
      expect(panel, findsNothing);
      expect(t.getRect(figure), bounds);
      expect(target, findsOneWidget);
      await t.tapAt(bounds.center);
      await _frames(t);
      expect(assistant, findsOneWidget);
      expect(device.args('launch'), isEmpty);
      expect(device.args('action'), isEmpty);
    });
  }

  _homeTest('Home opens Jimi and sends the pressed activity bounds', (t) async {
    await mount(t);
    expect(find.text('拨号测试'), findsOneWidget);
    expect(find.text('笔记测试'), findsNothing);
    expect(device.args('icon'), [_dialer]);
    expect(device.args('action'), isEmpty);
    expect(device.args('jimi'), isEmpty);
    for (final item in {'jimi': 'jimi', 'launch': 'app-$_dialer'}.entries) {
      final target = find.byKey(Key(item.value));
      final box = t.getRect(target);
      await t.tap(target);
      await _frames(t);
      final sent = device.args(item.key).single as Map;
      if (item.key == 'launch') {
        expect(sent['id'], _dialer);
        expect(sent['w'], 52);
        expect(sent['h'], 52);
        final icon = Rect.fromLTWH(sent['x'], sent['y'], sent['w'], sent['h']);
        expect(box.intersect(icon), icon);
        expect(icon.center.dx, closeTo(box.center.dx, 1));
        expect(icon.center.dy, lessThan(box.center.dy));
        continue;
      }
      expect(sent['x'], closeTo(box.left, 1));
      expect(sent['y'], closeTo(box.top, 1));
      expect(sent['w'], closeTo(box.width, 1));
      expect(sent['h'], closeTo(box.height, 1));
    }
  });

  _homeTest('Swipe up, search by package, pin, return HOME and refresh',
      (t) async {
    await mount(t);
    await t.dragFrom(const Offset(160, 635), const Offset(0, -440));
    await _frames(t);
    final field = find.byKey(const Key('search'));
    await t.enterText(field, 'absent');
    await t.pump();
    expect(find.text('未找到应用'), findsOneWidget);
    await t.enterText(field, '  ORG.TEST.NOTES ');
    await t.pump();
    expect(find.text('拨号测试'), findsNothing);
    await t.longPress(find.text('笔记测试'));
    await _frames(t);
    expect(device.pins, [_dialer, _notes]);
    expect(device.args('launch'), isEmpty);
    await device.emit('home');
    await t.pump();
    expect(t.widget<TextField>(field).controller!.text, '  ORG.TEST.NOTES ');
    await _frames(t);
    expect(field, findsNothing);
    expect(find.text('笔记测试'), findsOneWidget);
    device.pins = [];
    await device.emit('appsChanged');
    await _frames(t);
    expect(find.text('笔记测试'), findsNothing);
    expect(device.args('apps'), hasLength(2));
  });

  _homeTest('Power menu applies only after approval and ultra is reversible',
      (t) async {
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await mount(t);
    await t.dragFrom(const Offset(200, 115), const Offset(0, 405));
    await _frames(t);
    await t.tap(find.byTooltip('系统设置'));
    await _frames(t);
    await _tab(t, 'os-wifi');
    expect(device.args('action'), ['wifi']);
    await _tab(t, 'os-back');
    await _tab(t, 'shade-privacy');
    expect(device.args('action'), ['wifi', 'privacy']);
    for (final name in ['save', 'performance', 'boost', 'normal', 'ultra']) {
      await _tab(t, 'shade-profile');
      await _tab(t, 'profile-$name');
      expect(device.args('action').last, isNot('profile.$name'));
      await _tab(t, 'profile-apply');
      await _frames(t);
      expect(device.args('action').last, 'profile.$name');
      if (name == 'save') {
        expect(t.widget<GlassScene>(find.byType(GlassScene)).theme!.sampleScale,
            .30);
      }
    }
    expect(find.byKey(const Key('essential-home')), findsOneWidget);
    expect(find.byType(GlassScene), findsNothing);
    expect(find.byKey(const Key('chat')), findsNothing);
    await _tab(t, 'essential-phone');
    expect(device.args('action').last, 'phone');
    await _tab(t, 'essential-exit');
    expect(device.args('action').last, 'profile.normal');
    expect(find.byKey(const Key('chat')), findsOneWidget);
    expect(device.args('aiAsk'), isEmpty);
  });

  _homeTest('Quick settings opens the power picker without applying a profile',
      (t) async {
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await configureViewport(t, const Size(432, 864));
    await startRigHome(arguments: const [
      'rig-appearance-v3',
      'life',
      'anime',
      'off',
      '',
      'normal',
      'power',
      'android'
    ]);
    await _frames(t);
    final apply = find.byKey(const Key('profile-apply'));
    expect(apply.hitTestable(), findsOneWidget);
    expect(find.byKey(const Key('shade-grip')), findsNothing);
    await _tab(t, 'profile-save');
    await device.emit('home');
    await _frames(t);
    expect(apply, findsNothing);
    expect(device.args('action'), isEmpty);
    await device.emit('openPower');
    await t.pump(); // Deliver the tile event before the route animation starts.
    await _frames(t);
    expect(apply.hitTestable(), findsOneWidget);
    expect(device.args('action'), isEmpty);
    await _tab(t, 'profile-save');
    await _tab(t, 'profile-apply');
    await _frames(t);
    expect(device.args('action'), ['profile.save']);
    expect(device.args('listenStart'), isEmpty);
    expect(device.args('aiAsk'), isEmpty);
  });

  for (final brightness in Brightness.values) {
    _homeTest('Quick settings mode colors on a small screen in $brightness',
        (t) async {
      t.platformDispatcher.platformBrightnessTestValue = brightness;
      addTearDown(t.platformDispatcher.clearPlatformBrightnessTestValue);
      await mount(t, size: const Size(320, 568));
      await device.emit('openPower');
      await t.pump();
      await _frames(t);
      final dark = brightness == Brightness.dark;
      final selected = Color(dark ? 0xffa7c8ff : 0xff19578c);
      final idle = Color(dark ? 0xff1a222f : 0xfff9f9fc);
      Color? tile(String name) => t
          .element(find.byKey(Key('profile-$name')))
          .findAncestorWidgetOfExactType<Material>()!
          .color;
      expect(tile('normal'), selected);
      expect(tile('save'), idle);
      await _tab(t, 'profile-save');
      expect(tile('normal'), idle);
      expect(tile('save'), selected);
      expect(
          find.byKey(const Key('profile-apply')).hitTestable(), findsOneWidget);
      await t.binding.handlePopRoute();
      await _frames(t);
      expect(device.args('action'), isEmpty);
    });
  }

  _homeTest('Classic desktop opens local controls on warm and cold launches',
      (t) async {
    await configureViewport(t, const Size(432, 864));
    await startRigHome(arguments: const [
      'rig-appearance-v2',
      'life',
      'anime',
      'off',
      '',
      'normal',
      'shade'
    ]);
    await _frames(t);
    expect(find.byKey(const Key('shade-grip')), findsOneWidget);
    await device.emit('home');
    await _frames(t);
    expect(find.byKey(const Key('shade-grip')), findsNothing);
    await device.emit('openShade');
    await _frames(t);
    await t.tap(find.byTooltip('系统设置'));
    await _frames(t);
    await _tab(t, 'os-desktopChoice');
    expect(device.args('action'), ['desktopChoice']);
    expect(device.args('aiAsk'), isEmpty);
  });

  _homeTest('Ultra cold start skips inventory, character and assistant',
      (t) async {
    device.profile = 'ultra';
    device.policy = 'local';
    await configureViewport(t, const Size(320, 568));
    await startRigHome(arguments: const [
      'rig-appearance-v2',
      'anime',
      'anime',
      'on',
      '',
      'ultra'
    ]);
    await _frames(t);
    expect(find.text('仅桌面节能'), findsOneWidget);
    await device.emit('appsChanged');
    await t.dragFrom(const Offset(120, 110), const Offset(0, 350));
    await _frames(t);
    for (final op in ['apps', 'icon', 'aiAsk', 'listenStart', 'panelRequest']) {
      expect(device.args(op), isEmpty);
    }
    await _tab(t, 'essential-exit');
    expect(device.args('apps'), hasLength(1));
  });

  _homeTest('Settings keep page controls local and reverse to the source',
      (t) async {
    device.controlReply = {
      'ok': true,
      'message': '已读取',
      'value': 60,
      'enabled': true
    };
    await mount(t);
    await t.tap(find.byKey(const Key('home-settings')));
    await t.pump();
    await t.pump(const Duration(milliseconds: 90));
    final origin = t.getCenter(find.byKey(const Key('home-settings')));
    final back = find.byKey(const Key('os-back'));
    final inFlight = t.getCenter(back);
    await _frames(t);
    expect((origin - inFlight).distance,
        lessThan((origin - t.getCenter(back)).distance));
    await _tab(t, 'os-display');
    expect(find.text('1 分钟'), findsOneWidget);
    await _tab(t, 'os-sleepAfter');
    await _tab(t, 'timeout-120');
    await _frames(t);
    expect(
        device.args('control'),
        contains(equals(
            {'target': 'sleepAfter', 'operation': 'set', 'value': 120})));
    expect(find.text('1 分钟'), findsOneWidget,
        reason: 'A readback overrides an unconfirmed request.');
    await t.binding.handlePopRoute();
    await _frames(t);
    await _tab(t, 'os-sound');
    for (final key in [
      'volume',
      'ringVolume',
      'alarmVolume',
      'haptics',
      'touchSounds'
    ]) {
      expect(find.byKey(Key('os-$key')), findsOneWidget);
    }
    await _tab(t, 'os-haptics');
    expect(device.args('control'),
        contains(equals({'target': 'haptics', 'operation': 'off'})));
    await device.emit('home');
    await _frames(t);
    expect(back, findsNothing);
    expect(device.args('action'), isEmpty);
    expect(device.args('aiAsk'), isEmpty);
  });

  _homeTest('Settings motion keeps text opaque and reverses during entry',
      (t) async {
    await mount(t);
    await _tab(t, 'home-settings');
    final row = find.byKey(const Key('os-appearance'));
    final resting = t.getCenter(row);
    await t.tap(row);
    await t.pump();
    await t.pump(const Duration(milliseconds: 93));
    final detail = find.byKey(const Key('os-detail-surface'));
    final split = t.getTopLeft(detail).dx;
    expect(split, inExclusiveRange(1, 431));
    expect(t.getCenter(row).dx, lessThan(resting.dx));
    for (final surface in [detail, find.byKey(const Key('os-root-surface'))]) {
      final fades = t.widgetList<Opacity>(
          find.ancestor(of: surface, matching: find.byType(Opacity)));
      expect(fades.every((w) => w.opacity == 1), isTrue);
    }
    await t.binding.handlePopRoute();
    await t.pump();
    await t.pump(const Duration(milliseconds: 50));
    expect(t.getTopLeft(detail).dx, greaterThan(split));
    await _frames(t);
    expect(detail, findsNothing);
    expect(t.getCenter(row), resting);
    expect(device.args('preference'), isEmpty);
  });

  _homeTest('Settings motion tracks a title swipe and cancels without writes',
      (t) async {
    await mount(t);
    await _tab(t, 'home-settings');
    await _tab(t, 'os-sound');
    final detail = find.byKey(const Key('os-detail-surface'));
    final title = t.getCenter(find.byKey(const Key('os-pull-back')));
    final touch = await t.startGesture(title);
    await touch.moveBy(const Offset(30, 1));
    await touch.moveBy(const Offset(64, 2));
    await t.pump();
    expect(t.getTopLeft(detail).dx, closeTo(94, 1));
    await touch.moveBy(const Offset(85, 0));
    await t.pump();
    await touch.cancel();
    await _frames(t);
    expect(t.getTopLeft(detail).dx, 0);
    await t.dragFrom(title, const Offset(181, 0));
    await _frames(t);
    expect(detail, findsNothing);
    expect(
        device
            .args('control')
            .cast<Map>()
            .every((m) => m['operation'] == 'query'),
        isTrue);
    expect(device.args('action'), isEmpty);
  });

  for (final still in [false, true]) {
    _homeTest(
        'Settings motion trims layers on save and respects disabled animations ($still)',
        (t) async {
      t.platformDispatcher.accessibilityFeaturesTestValue =
          FakeAccessibilityFeatures(disableAnimations: still);
      addTearDown(t.platformDispatcher.clearAccessibilityFeaturesTestValue);
      if (!still) device.profile = 'save';
      await mount(t);
      await _tab(t, 'home-settings');
      await t.tap(find.byKey(const Key('os-appearance')));
      await t.pump();
      final detail = find.byKey(const Key('os-detail-surface'));
      expect(find.byKey(const Key('os-detail-edge')), findsNothing);
      if (still) {
        expect(find.byKey(const Key('os-pull-back')), findsNothing);
      } else {
        await t.pump(const Duration(milliseconds: 90));
        expect(t.getTopLeft(detail).dx, greaterThan(0));
        expect(t.getTopLeft(find.byKey(const Key('os-root-surface'))).dx, 0);
        await t.pump(const Duration(milliseconds: 125));
      }
      expect(t.getTopLeft(detail).dx, 0);
      await t.binding.handlePopRoute();
      await _frames(t);
      expect(detail, findsNothing);
    });
  }

  _homeTest('Appearance switches pull-down between Android and JIMI controls',
      (t) async {
    await mount(t);
    Future<void> choose(String name) async {
      await _tab(t, 'home-settings');
      await _tab(t, 'os-appearance');
      await _tab(t, 'center-$name');
      expect(device.args('preference').last,
          {'key': 'controlCenter', 'value': name});
      expect(device.preferences['controlCenter'], name);
      await _tab(t, 'os-back');
      await _tab(t, 'os-back');
      expect(find.byKey(const Key('home-settings')), findsOneWidget);
    }

    await choose('android');
    await t.dragFrom(const Offset(200, 115), const Offset(0, 405));
    await _frames(t);
    expect(device.args('action'), ['quickSettings']);
    expect(find.byKey(const Key('shade-grip')), findsNothing);
    expect(device.args('snapshot'), isNot(contains('shade')));

    await choose('jimi');
    await t.dragFrom(const Offset(200, 115), const Offset(0, 405));
    await _frames(t);
    expect(device.args('action'), ['quickSettings']);
    expect(find.byKey(const Key('shade-grip')), findsOneWidget);
    expect(device.args('snapshot').last, 'shade');
  });

  _homeTest('Cold v3 appearance restores Android pull-down with local fallback',
      (t) async {
    await configureViewport(t, const Size(432, 864));
    await startRigHome(arguments: const [
      'rig-appearance-v3',
      'life',
      'fox',
      'off',
      '',
      'normal',
      'home',
      'android',
    ]);
    await _frames(t);
    expect(device.args('getPreferences'), isEmpty);
    final saved = t.widget<RigHome>(find.byType(RigHome)).appearance;
    expect(saved['controlCenter'], 'android');
    expect(saved['entry'], 'home');
    expect(device.args('action'), isEmpty);
    await t.dragFrom(const Offset(200, 115), const Offset(0, 405));
    await _frames(t);
    expect(device.args('action'), ['quickSettings']);
    expect(find.byKey(const Key('shade-grip')), findsNothing);
    device.canLaunch = false;
    await t.dragFrom(const Offset(200, 115), const Offset(0, 405));
    await _frames(t);
    expect(device.args('action'), ['quickSettings', 'quickSettings']);
    expect(find.byKey(const Key('shade-grip')), findsOneWidget);
    expect(device.args('preference'), isEmpty);
  });

  _homeTest('Shade prioritizes controls and keeps diagnostics off the surface',
      (t) async {
    await mount(t);
    expect(device.args('snapshot').last, 'home');
    await t.dragFrom(const Offset(200, 115), const Offset(0, 405));
    await _frames(t);
    expect(device.args('snapshot').last, 'shade');
    for (final value in [
      'Mi MIX 2',
      '28.5°C',
      '60 Hz',
      '3.0 GiB 可用',
      '全局侧栏',
      '应用权限',
      '默认桌面',
      '最近任务'
    ]) {
      expect(find.text(value), findsNothing);
    }
    expect(find.text('71%'), findsOneWidget);
    await t.tap(find.text('无线网络'));
    await _frames(t);
    expect(device.args('action'), ['wifi']);
    for (final title in ['全局侧栏', '应用权限', '自动校时']) {
      await _tab(t, 'shade-more');
      await t.tap(find.text(title));
      await _frames(t);
    }
    expect(device.args('action'),
        ['wifi', 'accessibility', 'permissions', 'dateSettings']);
    device.global = true;
    await t.pump(const Duration(seconds: 31));
    await _frames(t);
    await t.ensureVisible(find.text('最近任务'));
    await t.tap(find.text('最近任务'));
    await t.pump();
    expect(device.args('action').last, 'recents');
  });

  _homeTest('Shade colors follow system switches, events and settings return',
      (t) async {
    const on = Color(0xffbbd9ff);
    final off = Colors.white.withAlpha(25);
    int reads() => device.args('snapshot').where((s) => s == 'shade').length;
    Color? tile(String name) {
      final root = find.byKey(Key('shade-$name'));
      if (name == 'wifi' || name == 'bluetooth') {
        return t
            .widget<Material>(
                find.descendant(of: root, matching: find.byType(Material)))
            .color;
      }
      final circle = t.widget<AnimatedContainer>(
          find.descendant(of: root, matching: find.byType(AnimatedContainer)));
      return (circle.decoration as BoxDecoration).color;
    }

    device.validated = false;
    device.shade.addAll({'wifi': true, 'bluetooth': false, 'hotspot': true});
    await mount(t);
    await device.emit('shadeChanged');
    await _frames(t);
    expect(reads(), 0);
    await t.dragFrom(const Offset(200, 115), const Offset(0, 405));
    await _frames(t);
    expect(tile('wifi'), on);
    expect(tile('bluetooth'), off);
    expect(tile('hotspot'), on);
    expect(tile('camera'), off); // Permission does not mean the camera is on.
    expect(tile('dnd'), off);
    await _tab(t, 'shade-bluetooth');
    expect(device.args('action'), ['bluetooth']);
    expect(tile('bluetooth'), off);

    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    final before = reads();
    device.validated = true;
    device.shade
      ..clear()
      ..addAll({'wifi': false, 'bluetooth': true, 'dnd': true});
    await device.emit('shadeChanged');
    await _frames(t);
    expect(reads(), before);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await _frames(t);
    expect(tile('wifi'), off);
    expect(tile('bluetooth'), on);
    expect(tile('hotspot'), off); // Missing reading clears a stale highlight.
    expect(tile('dnd'), on);
    await _tab(t, 'shade-wifi');
    expect(device.args('action'), ['bluetooth', 'wifi']);
    expect(tile('wifi'), off);

    device.shade
      ..clear()
      ..addAll({'wifi': true, 'powerSave': true, 'dnd': false});
    await device.emit('shadeChanged');
    await _frames(t);
    expect(tile('wifi'), on);
    expect(tile('bluetooth'), off);
    expect(tile('dnd'), off);
    expect(tile('battery'), on);
    expect(tile('display'), off);
  });

  _homeTest('SSID follows the Wi-Fi link, not public Internet validation',
      (t) async {
    const first = 'Test-LAN-01234567890123456789012';
    const second = '测试网络 B';
    final label = find.byKey(const Key('shade-wifi-ssid'));
    device.validated = false;
    device.shade.addAll({'wifi': true, 'wifiSsid': first});
    await mount(t, size: const Size(320, 568));
    expect(label, findsNothing);
    await t.dragFrom(const Offset(150, 115), const Offset(0, 338));
    await _frames(t);
    final text = t.widget<Text>(label);
    expect(text.data, first);
    expect(text.maxLines, 1);
    expect(text.overflow, TextOverflow.ellipsis);
    await _tab(t, 'shade-wifi');
    expect(device.args('action'), ['wifi']);

    Future<void> update(Map<String, Object> status) async {
      device.shade
        ..clear()
        ..addAll(status);
      await device.emit('shadeChanged');
      await _frames(t);
    }

    await update({'wifi': true, 'wifiChanging': true, 'wifiSsid': first});
    expect(label, findsNothing);
    await update({'wifi': true, 'wifiSsid': second});
    expect(find.text(first), findsNothing);
    expect(t.widget<Text>(label).data, second);
    await update({'wifi': true});
    expect(label, findsNothing);
    expect(find.text('无线网络'), findsOneWidget);
    await update({'wifi': false, 'wifiSsid': first});
    expect(label, findsNothing);
    expect(device.args('aiAsk'), isEmpty);
    expect(device.args('preference'), isEmpty);
  });

  _homeTest('SSID is cleared on background and cannot return from a stale read',
      (t) async {
    const name = 'Test-Private-LAN';
    device.shade.addAll({'wifi': true, 'wifiSsid': name});
    await mount(t);
    await t.dragFrom(const Offset(200, 115), const Offset(0, 405));
    await _frames(t);
    expect(find.text(name), findsOneWidget);
    final late = device.pendingSnapshot = Completer<Map<String, dynamic>>();
    await device.emit('shadeChanged');
    await t.pump();
    // Inactive is the last frame before Android stops drawing the window.
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    await t.pump();
    expect(find.text(name), findsNothing);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    device.pendingSnapshot = null;
    device.shade.remove('wifiSsid');
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await _frames(t);
    late.complete({'wifi': true, 'wifiSsid': name});
    await _frames(t);
    expect(find.text(name), findsNothing);

    device.shade['wifiSsid'] = name;
    await device.emit('shadeChanged');
    await _frames(t);
    expect(find.text(name), findsOneWidget);
    await _tab(t, 'shade-grip');
    final fresh = device.pendingSnapshot = Completer<Map<String, dynamic>>();
    await t.dragFrom(const Offset(200, 115), const Offset(0, 405));
    await _frames(t);
    expect(find.byKey(const Key('shade-grip')), findsOneWidget);
    expect(find.text(name), findsNothing);
    device.pendingSnapshot = null;
    fresh.complete({'wifi': true, 'wifiSsid': 'Test-New-LAN'});
    await _frames(t);
    expect(find.text('Test-New-LAN'), findsOneWidget);
  });

  _homeTest('Radio transitions settle without a broadcast and stop retrying',
      (t) async {
    final wifi = find.byKey(const Key('shade-wifi'));
    final progress = find.descendant(
        of: wifi, matching: find.byType(CircularProgressIndicator));
    device.shade['wifiChanging'] = true;
    await mount(t);
    await t.dragFrom(const Offset(200, 115), const Offset(0, 405));
    await _frames(t);
    expect(progress, findsOneWidget);
    expect(t.widget<Semantics>(wifi).properties.toggled, isNull);
    device.shade
      ..clear()
      ..addAll({'wifi': true});
    await _frames(t);
    expect(progress, findsNothing);
    expect(t.widget<Semantics>(wifi).properties.toggled, isTrue);

    device.shade
      ..clear()
      ..addAll({'wifiChanging': true});
    await device.emit('shadeChanged');
    for (int i = 0; i < 9; i++) {
      await _frames(t);
    }
    expect(progress, findsNothing);
    expect(t.widget<Semantics>(wifi).properties.toggled, isNull);
    await device.emit('home');
    await _frames(t);
    final reads = device.args('snapshot').where((s) => s == 'shade').length;
    await _frames(t);
    expect(
        device.args('snapshot').where((s) => s == 'shade'), hasLength(reads));
  });

  for (final target in ['volume', 'brightness']) {
    for (final vertical in [true, false]) {
      _homeTest('A cancelled slider never writes $target (vertical $vertical)',
          (t) async {
        device.controlReply = {
          'ok': true,
          'value': 88,
          'enabled': true,
          'message': '已读取'
        };
        await mount(t);
        await t.dragFrom(const Offset(200, 115), const Offset(0, 405));
        await _frames(t);
        final box = t.getRect(find.byKey(Key('shade-$target')));
        final finger = await t.startGesture(box.center);
        await t.pump(const Duration(milliseconds: 150));
        if (vertical) {
          await finger.moveBy(const Offset(0, -42));
          await finger.moveBy(const Offset(0, -160));
          await finger.up();
        } else {
          await finger.moveBy(const Offset(-31, 0));
          await finger.moveBy(const Offset(-43, 0));
          await t.pump();
          await finger.cancel();
        }
        await _frames(t);
        expect(
            device
                .args('control')
                .cast<Map>()
                .where((m) => m['operation'] != 'query'),
            isEmpty);
      });
    }
  }

  _homeTest('Settings slider scrolls and interruptions preserve all levels',
      (t) async {
    device.controlReply = {
      'ok': true,
      'value': 83,
      'enabled': true,
      'message': '已读取'
    };
    await mount(t);
    await _tab(t, 'home-settings');
    for (final target in [
      'brightness',
      'volume',
      'ringVolume',
      'alarmVolume'
    ]) {
      await _tab(t, target == 'brightness' ? 'os-display' : 'os-sound');
      final slider = find.byKey(Key('os-$target'));
      final pressed = await t.startGesture(t.getCenter(slider));
      await t.pump(const Duration(milliseconds: 175));
      await pressed.cancel();
      await _frames(t);
      await t.drag(slider, const Offset(3, -120));
      await _frames(t);
      expect(
          device
              .args('control')
              .cast<Map>()
              .where((m) => m['operation'] != 'query'),
          isEmpty,
          reason: target);
      await _tab(t, 'os-back');
    }
    expect(device.args('action'), isEmpty);
  });

  _homeTest('A slider tap and an accessibility increase still commit once',
      (t) async {
    device.controlReply = {
      'ok': true,
      'value': 50,
      'enabled': true,
      'message': '已读取'
    };
    await mount(t);
    await t.dragFrom(const Offset(200, 115), const Offset(0, 405));
    await _frames(t);
    final box = t.getRect(find.byKey(const Key('shade-volume')));
    Iterable<Map> writes() => device
        .args('control')
        .cast<Map>()
        .where((m) => m['operation'] == 'set');
    await t.tapAt(box.center);
    await _frames(t);
    expect(writes(), isEmpty);
    await t.tapAt(box.centerLeft + Offset(box.width * .75, 0));
    await _frames(t);
    expect(writes().single['value'], 75);
    for (final name in ['亮度', '媒体音量']) {
      final data =
          find.semantics.byLabel(name).evaluate().single.getSemanticsData();
      expect(data.hasAction(ui.SemanticsAction.increase), isTrue);
      expect(data.hasAction(ui.SemanticsAction.decrease), isTrue);
    }
    t.semantics.performAction(
        find.semantics.byLabel('媒体音量'), ui.SemanticsAction.increase);
    await _frames(t);
    expect(writes(), hasLength(2));
    expect(writes().last['target'], 'volume');
    expect(writes().last['value'], greaterThan(50));
  });

  _homeTest('Shade previews the drag and commits one local write per slider',
      (t) async {
    device.controlReply = {
      'ok': true,
      'value': 50,
      'enabled': true,
      'message': '确认'
    };
    await mount(t);
    await t.dragFrom(const Offset(200, 115), const Offset(0, 405));
    await _frames(t);
    for (final target in ['volume', 'brightness']) {
      final slider = find.byKey(Key('shade-$target'));
      final box = t.getRect(slider);
      final drag = await t.startGesture(box.center);
      await drag.moveBy(Offset(box.width * .1, 0));
      await drag.moveBy(Offset(box.width * .15, 0));
      await t.pump();
      Iterable<Map> writes() => device
          .args('control')
          .cast<Map>()
          .where((m) => m['target'] == target && m['operation'] == 'set');
      expect(writes(), isEmpty);
      await drag.up();
      await _frames(t);
      expect(writes(), hasLength(1));
      expect(writes().single['value'], inInclusiveRange(60, 80));
    }
    expect(device.args('aiAsk'), isEmpty);
    await _tab(t, 'shade-auto');
    expect(device.args('control').last,
        {'target': 'brightness', 'operation': 'manual'});
    await t.pump(const Duration(seconds: 1));
    expect(device.args('control').last,
        {'target': 'brightness', 'operation': 'query'});
  });

  _homeTest(
      'The assistant paints through the gesture inset, keeps input clear and hides tips',
      (t) async {
    addTearDown(t.view.resetPadding);
    addTearDown(t.view.resetViewPadding);
    const bars = FakeViewPadding(top: 24, bottom: 24);
    t.view.viewPadding = bars;
    t.view.padding = bars;
    await mount(t);
    await _tab(t, 'companion');
    final surface = find.byKey(const Key('assistant-surface'));
    expect(t.getRect(surface).bottom, 864);
    expect((t.widget<Container>(surface).decoration as BoxDecoration).border,
        isNull);
    expect(t.getRect(find.byKey(const Key('rig-text'))).bottom,
        lessThanOrEqualTo(840));
    expect(find.textContaining('可以说'), findsNothing);
    expect(find.textContaining('设备指令在本机处理'), findsNothing);
    expect(find.byType(ActionChip), findsNothing);
    expect(find.text('设备状态'), findsNothing);
    await _tab(t, 'assistant-menu');
    expect(find.text('设备状态'), findsOneWidget);
  });

  _homeTest(
      'Desktop assistant shows its own portrait through planning, typing, scroll and reset',
      (t) async {
    device.preferences['character'] = 'anime';
    await mount(t);
    await _tab(t, 'companion');
    final surface = find.byKey(const Key('assistant-surface'));
    final inset = find.descendant(
        of: surface, matching: find.byKey(const Key('assistant-portrait')));
    _expectAssistantIllustration(t, initial: true);
    await _tab(t, 'rig-plan');
    _expectAssistantIllustration(t);
    await t.tap(find.text('取消'));
    await _frames(t);
    _expectAssistantIllustration(t, initial: true);

    addTearDown(t.view.resetViewInsets);
    t.view.viewInsets = const FakeViewPadding(bottom: 372);
    await _frames(t);
    await t.enterText(find.byKey(const Key('rig-text')), '为什么会有潮汐？');
    expect(_expectAssistantIllustration(t).height, greaterThan(160));
    device.answer = List.filled(32, '月球和太阳的引力会引起潮汐。').join();
    await _tab(t, 'rig-ask');
    expect(_expectAssistantIllustration(t).height, greaterThan(100));
    expect(t.getRect(inset).bottom,
        lessThan(t.getTopLeft(find.text(device.answer)).dy));
    t.view.viewInsets = const FakeViewPadding(bottom: 520);
    await _frames(t);
    _expectAssistantIllustration(t);
    expect(t.getSize(inset).shortestSide, greaterThanOrEqualTo(40));
    t.view.resetViewInsets();
    await _frames(t);
    expect(_expectAssistantIllustration(t).height, greaterThanOrEqualTo(200));
    final frame = t.getRect(inset);
    final transcript =
        find.descendant(of: surface, matching: find.byType(ListView));
    expect(t.getRect(transcript).height, greaterThan(180));
    final answer = find.text(device.answer);
    final before = t.getTopLeft(answer);
    await t.drag(transcript, const Offset(0, -260));
    await _frames(t);
    expect(t.getTopLeft(answer).dy, lessThan(before.dy));
    _expectAssistantIllustration(t);
    expect(t.getRect(inset), frame);
    await t.tap(find.text('新对话'));
    await _frames(t);
    _expectAssistantIllustration(t, initial: true);
    expect(answer, findsNothing);
    expect(device.args('preference'), isEmpty);
  });

  _homeTest('Reduced motion keeps the companion static and tappable',
      (t) async {
    t.platformDispatcher.accessibilityFeaturesTestValue =
        const FakeAccessibilityFeatures(disableAnimations: true);
    addTearDown(t.platformDispatcher.clearAccessibilityFeaturesTestValue);
    await mount(t);
    await t.pumpAndSettle(const Duration(milliseconds: 50),
        EnginePhase.sendSemanticsUpdate, const Duration(seconds: 2));
    await t.tap(find.byKey(const Key('companion')));
    await _frames(t);
    expect(find.byKey(const Key('rig-text')), findsOneWidget);
    expect(device.args('listenStart'), isEmpty);
  });

  for (final size in [const Size(432, 864), const Size(320, 568)]) {
    _homeTest(
        'Illustrated desktop keeps all controls usable at '
        '${size.width.toInt()} × ${size.height.toInt()}', (t) async {
      await mount(t, size: size);
      final prefs = find.byTooltip('桌面偏好');
      final companion = find.byKey(const Key('companion'));
      final portrait = find.byKey(const Key('frieren'));

      Future<void> choose(String key) async {
        await t.tap(prefs);
        await _frames(t);
        expect(find.text('芙莉莲'), findsOneWidget);
        expect(find.text('小助手'), findsOneWidget);
        for (final choice in ['fox', 'anime']) {
          expect(find.byKey(Key('character-$choice')), findsOneWidget);
        }
        final option = find.byKey(Key('character-$key'));
        await t.ensureVisible(option);
        await t.tap(option);
        await _frames(t);
        expect(device.preferences['character'], key);
        await t.ensureVisible(find.text('完成'));
        await t.tap(find.text('完成'));
        await _frames(t);
        expect(t.takeException(), isNull);
      }

      await choose('anime');
      expect(portrait, findsOneWidget);
      expect(find.bySemanticsLabel('和芙莉莲说话'), findsOneWidget);
      expect(find.text('和芙莉莲说话'), findsNothing);
      final clock = find.textContaining(RegExp(r'^\d{2}:\d{2}$'));
      final jimi = find.text('Jimi');
      final home = find.byKey(const Key('desktop'));
      expect(t.getCenter(jimi).dx, lessThan(size.width / 2));
      expect(t.getCenter(jimi).dy, lessThan(t.getCenter(clock).dy));
      expect(t.getBottomLeft(companion).dy, size.height);
      expect(t.getBottomLeft(home).dy, lessThan(size.height));
      final scene = t.widget<GlassScene>(find.byType(GlassScene));
      final source = find.byWidget(scene.backdrop);
      expect(find.descendant(of: source, matching: portrait), findsOneWidget);
      expect(find.descendant(of: source, matching: home), findsNothing);
      expect(scene.captureRegion!.contains(t.getCenter(home)), isTrue);
      await t.tap(clock);
      await _frames(t);
      expect(device.args('action'), ['clock']);
      await t.tap(jimi);
      await _frames(t);
      expect(device.args('jimi'), hasLength(1));
      await _checkLocalPanels(t, device);
      final fade = find.byKey(const Key('desktop-character-fade'));
      expect(t.widget<AnimatedOpacity>(fade).opacity, 1);
      await t.tap(companion);
      await _frames(t);
      _expectAssistantIllustration(t, initial: true);
      expect(t.widget<AnimatedOpacity>(fade).opacity, 0);
      expect(
          find.byKey(const Key('rig-control-0')).hitTestable(), findsOneWidget);
      expect(find.byKey(const Key('rig-plan')).hitTestable(), findsOneWidget);
      expect(find.byKey(const Key('rig-text')), findsOneWidget);
      expect(device.args('aiAsk'), isEmpty);
      await t.tap(find.byTooltip('关闭助手'));
      await _frames(t);
      expect(find.byKey(const Key('assistant-surface')), findsNothing);
      expect(portrait, findsOneWidget);
      expect(t.widget<AnimatedOpacity>(fade).opacity, 1);
      await choose('fox');
      expect(portrait, findsNothing);
      expect(find.text('和我说话'), findsNothing);
      expect(find.byKey(const Key('companion')), findsOneWidget);
      expect(device.args('preference'), [
        {'key': 'character', 'value': 'anime'},
        {'key': 'character', 'value': 'fox'},
      ]);
      expect(device.args('aiAsk'), isEmpty);
    });

    _homeTest(
        'Face drags use the body pose and desktop vertical gestures at '
        '${size.width.toInt()} × ${size.height.toInt()}', (t) async {
      device.preferences['character'] = 'anime';
      await mount(t, size: size);
      expect(find.byKey(const Key('head-touch')), findsNothing);
      expect(find.byKey(const Key('head-response')), findsNothing);
      final figure = find.byKey(const Key('rig-full-body'));
      final bounds = t.getRect(figure);
      // Start at the face, in the upper fifth of the portrait. The separate
      // torso test below starts at 40% of the same height.
      final face = Offset(bounds.center.dx, bounds.top + bounds.height * .2);
      final pose = find.byKey(const Key('figure-pose'));
      double angle() =>
          t.widget<ValueListenableBuilder<double>>(pose).valueListenable.value;
      expect(angle(), closeTo(0, 1e-6));
      final drag = await t.startGesture(face);
      await drag.moveBy(const Offset(26, 0));
      await t.pump();
      await drag.moveBy(const Offset(45, 2));
      await t.pump(const Duration(milliseconds: 34));
      expect(angle().abs(), greaterThan(0));
      await drag.up();
      await t.pump();
      await t.pump(const Duration(milliseconds: 1800));
      expect(angle(), closeTo(0, .01));
      expect(find.byKey(const Key('rig-text')), findsNothing);

      await t.dragFrom(face, Offset(0, size.height * .43));
      await _frames(t);
      expect(find.byKey(const Key('shade-grip')), findsOneWidget);
      await _tab(t, 'shade-grip');
      // Use a fling so the gesture ends inside the display even on short
      // screens, where the face is close to the top.
      await t.flingFrom(face, Offset(0, -face.dy * .8), 1200);
      await _frames(t);
      expect(find.byKey(const Key('search')), findsOneWidget);
      await _tab(t, 'drawer-return');
      expect(figure, findsOneWidget);
      expect(find.byKey(const Key('rig-text')), findsNothing);
      expect(device.args('launch'), isEmpty);
      expect(device.args('action'), isEmpty);
      expect(device.args('aiAsk'), isEmpty);
    });

    _homeTest(
        'Full-body desktop separates drag, tap and pinned apps at '
        '${size.width.toInt()} × ${size.height.toInt()}', (t) async {
      device.preferences['character'] = 'anime';
      await mount(t, size: size);
      final figure = find.byKey(const Key('rig-full-body'));
      final pose = find.byKey(const Key('figure-pose'));
      final assistant = find.byKey(const Key('rig-text'));
      final dialer = find.byKey(const Key('app-$_dialer'));
      final icon = find.descendant(
          of: dialer, matching: find.byIcon(Icons.apps_rounded));
      final bounds = t.getRect(figure);
      final pinned = t.getCenter(icon);
      // Use the icon center rather than the tile's bottom or its caption.
      // A separate app row below the figure would fail this assertion.
      final dock = t.getRect(find.byType(GlassBottomTabs));
      expect(bounds.bottom, size.height);
      expect(pinned.dy, inInclusiveRange(dock.top - 107, dock.top - 11));
      expect(bounds.contains(pinned), isTrue);
      expect(bounds.contains(dock.center), isTrue);
      final torso = Offset(bounds.center.dx, bounds.top + bounds.height * .4);
      double angle() =>
          t.widget<ValueListenableBuilder<double>>(pose).valueListenable.value;
      expect(angle(), closeTo(0, 1e-6));
      final drag = await t.startGesture(torso);
      await drag.moveBy(const Offset(26, 0));
      await t.pump();
      await drag.moveBy(const Offset(45, 2));
      await t.pump(const Duration(milliseconds: 34));
      expect(angle().abs(), greaterThan(0));
      expect(t.getCenter(icon), pinned);
      await drag.up();
      await _frames(t);
      expect(assistant, findsNothing);
      expect(device.args('launch'), isEmpty);
      expect(device.args('aiAsk'), isEmpty);
      await t.pump(const Duration(seconds: 2));
      expect(angle(), closeTo(0, .01));

      await t.tapAt(torso);
      await _frames(t);
      expect(assistant, findsOneWidget);
      await t.tap(find.byTooltip('关闭助手'));
      await _frames(t);
      expect(assistant, findsNothing);

      // Start both vertical drags on the portrait, never on an empty margin.
      await t.dragFrom(torso, Offset(0, size.height * .43));
      await _frames(t);
      expect(find.byKey(const Key('shade-grip')), findsOneWidget);
      await _tab(t, 'shade-grip');
      await t.dragFrom(torso, Offset(0, -size.height * .43));
      await _frames(t);
      expect(find.byKey(const Key('search')), findsOneWidget);
      await _tab(t, 'drawer-return');
      expect(assistant, findsNothing);

      await t.tapAt(pinned);
      await _frames(t);
      expect((device.args('launch').single as Map)['id'], _dialer);
      await t.longPressAt(pinned);
      await _frames(t);
      expect(dialer, findsNothing);
      expect(device.pins, isEmpty);
      expect(device.args('launch'), hasLength(1));
      expect(assistant, findsNothing);
      expect(device.args('listenStart'), isEmpty);
      expect(device.args('aiAsk'), isEmpty);
      expect(t.takeException(), isNull);
    });
  }

  for (final reduced in [true, false]) {
    _homeTest(
        'Illustrated companion does not keep scheduling frames '
        '${reduced ? "with reduced motion" : "while backgrounded"}', (t) async {
      device.preferences['character'] = 'anime';
      t.platformDispatcher.accessibilityFeaturesTestValue =
          FakeAccessibilityFeatures(disableAnimations: reduced);
      addTearDown(t.platformDispatcher.clearAccessibilityFeaturesTestValue);
      await mount(t);
      await t.pumpAndSettle(const Duration(milliseconds: 50),
          EnginePhase.sendSemanticsUpdate, const Duration(seconds: 2));

      // Observe the actual rendered frame source as well as Flutter's queue.
      // A background app cannot submit frames but an uncancelled timer could
      // still mutate the model, work that the scheduler alone would miss.
      final frames = t
          .widget<ValueListenableBuilder<int>>(find.descendant(
            of: find.byKey(const Key('frieren')),
            matching: find.byType(ValueListenableBuilder<int>),
          ))
          .valueListenable;
      var changes = 0;
      void changed() => changes++;
      frames.addListener(changed);
      try {
        if (!reduced) {
          // Normal idle holds a still frame for a while before blinking.
          await t.pump(const Duration(seconds: 1));
          expect(changes, 0);
          expect(t.binding.hasScheduledFrame, isFalse);
          await t.pump(const Duration(seconds: 3));
          expect(changes, greaterThan(0));
          for (final state in [
            AppLifecycleState.inactive,
            AppLifecycleState.hidden,
            AppLifecycleState.paused
          ]) {
            t.binding.handleAppLifecycleStateChanged(state);
          }
          await t.pump();
        }
        changes = 0;
        await t.pump(const Duration(seconds: 8));
        expect(changes, 0);
        expect(t.binding.transientCallbackCount, 0);
        expect(t.binding.hasScheduledFrame, isFalse);
      } finally {
        frames.removeListener(changed);
        if (!reduced) {
          for (final state in [
            AppLifecycleState.hidden,
            AppLifecycleState.inactive,
            AppLifecycleState.resumed
          ]) {
            t.binding.handleAppLifecycleStateChanged(state);
          }
          await _frames(t);
        }
      }
    });
  }

  _homeTest('Small phone handles inventory retry and a denied launch',
      (t) async {
    device.inventoryReady = false;
    await mount(t, size: const Size(320, 568));
    await t.dragFrom(const Offset(151, 326), const Offset(0, -265));
    await _frames(t);
    device.inventoryReady = true;
    await t.tap(find.text('重新读取应用'));
    await _frames(t);
    device.canLaunch = false;
    await t.tap(find.text('笔记测试'));
    await _frames(t);
    expect(find.text('无法打开 笔记测试'), findsOneWidget);
    // The drawer exits independently of the desktop tab strip.
    await _tab(t, 'drawer-return');
    expect(find.text('打开 Jimi'), findsOneWidget);
    await t.pump(const Duration(seconds: 3));
    await _frames(t);
    expect(find.text('无法打开 笔记测试'), findsNothing);
  });

  testWidgets('Telemetry pauses in background and refreshes on resume',
      (t) async {
    await mount(t);
    final initial = device.args('snapshot').length;
    expect(initial, greaterThan(0));
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    await t.pump(const Duration(seconds: 31));
    expect(device.args('snapshot'), hasLength(initial));
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    // Test the immediate resume callback. Advancing simulated time can
    // legitimately include the next wall-clock minute refresh as well.
    await t.pump();
    expect(device.args('snapshot'), hasLength(initial + 1));
    await t.pumpWidget(const SizedBox.shrink());
    await t.pump(const Duration(seconds: 11));
    expect(device.args('snapshot'), hasLength(initial + 1));
  });

  _homeTest('A power change while unfocused waits for the next foreground',
      (t) async {
    await mount(t);
    final count = device.args('snapshot').length;
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    device.profile = 'ultra';
    await device.emit('profileChanged');
    await t.pump();
    expect(device.args('snapshot'), hasLength(count));
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await t.pump();
    await t.pump();
    expect(find.byKey(const Key('essential-home')), findsOneWidget);
    expect(device.args('snapshot'), hasLength(count + 1));
  });

  _homeTest('The launcher keeps pinned and warm icons across backgrounding',
      (t) async {
    device.extraApps = 18;
    device.appIcon = await _avatarPng(t);
    await mount(t);
    Future<void> open() async {
      await t.dragFrom(const Offset(170, 633), const Offset(0, -395));
      await _frames(t);
    }

    int count(String id) => device.args('icon').where((v) => v == id).length;
    const cold = 'org.demo.app15/.Main';
    await open();
    expect(count(cold), 1);
    await _tab(t, 'drawer-return');
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await _frames(t);
    await open();
    expect(count(_dialer), 1);
    expect(count(_notes), 1);
    expect(count(cold), 2);
  });

  _homeTest('Resume ignores a snapshot completed while backgrounded',
      (t) async {
    await mount(t);
    final stale = device.pendingSnapshot = Completer<Map<String, dynamic>>();
    final before = device.args('snapshot').length;
    await t.dragFrom(const Offset(200, 115), const Offset(0, 405));
    await _frames(t);
    expect(device.args('snapshot').length, greaterThan(before));
    expect(find.text('71%'), findsOneWidget);

    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    stale.complete({'battery': 12});
    await t.idle();
    final fresh = device.pendingSnapshot = Completer<Map<String, dynamic>>();
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await t.pump();
    expect(find.text('12%'), findsNothing);
    expect(find.text('71%'), findsOneWidget);
    fresh.complete({'battery': 83});
    await _frames(t);
    expect(find.text('83%'), findsOneWidget);
  });

  _homeTest('Interrupted transition returns cleanly to HOME', (t) async {
    await mount(t);
    await t.flingFrom(const Offset(175, 125), const Offset(0, 230), 1200);
    await t.pump();
    await t.pump(const Duration(milliseconds: 85));
    expect(find.byKey(const Key('shade-grip')), findsOneWidget);
    await device.emit('home');
    await t.pump();
    expect(find.byKey(const Key('shade-grip')), findsOneWidget);
    await _frames(t);
    expect(find.byKey(const Key('shade-grip')), findsNothing);
    expect(find.text('打开 Jimi'), findsOneWidget);
    expect(find.text('全局侧栏'), findsNothing);
    expect(device.args('action'), isEmpty);
  });

  _homeTest('MIX 2 system swipes from a visible shade never adjust sliders',
      (t) async {
    device.controlReply = {
      'ok': true,
      'value': 83,
      'enabled': true,
      'message': '已读取'
    };
    t.view.systemGestureInsets = const FakeViewPadding(bottom: 24);
    addTearDown(t.view.resetSystemGestureInsets);
    await mount(t);
    for (final interrupt in [false, true]) {
      await t.dragFrom(const Offset(200, 115), const Offset(0, 405));
      await _frames(t);
      expect(find.byKey(const Key('shade-volume')), findsOneWidget);
      for (final ms in [295, 180, 330]) {
        await device.emit('homeEdge');
        final finger = await t.startGesture(const Offset(215.6, 861.6));
        for (var i = 1; i <= 12; i++) {
          await finger.moveTo(Offset(215.6 - .2 * i, 861.6 - 415.6 * i / 12));
          await t.pump(Duration(milliseconds: ms ~/ 12));
          if (interrupt && i == 4) await device.emit('home');
        }
        await finger.up();
        await device.emit('home');
        await _frames(t);
      }
      expect(find.byKey(const Key('shade-volume')), findsNothing);
      expect(find.byKey(const Key('search')), findsNothing);
    }
    expect(
        device
            .args('control')
            .cast<Map>()
            .where((m) => m['operation'] != 'query'),
        isEmpty);
    expect(device.args('action'), isEmpty);
    expect(device.args('aiAsk'), isEmpty);
  });

  _homeTest('System edge and repeated HOME cannot flash the drawer', (t) async {
    device.preferences['character'] = 'anime';
    t.view.systemGestureInsets = const FakeViewPadding(bottom: 24);
    addTearDown(t.view.resetSystemGestureInsets);
    await mount(t);
    final bounds = t.getRect(find.byKey(const Key('rig-full-body')));
    final before = device.args('snapshot').length;
    final drawer = find.byKey(const Key('search'));
    final drag = await t.startGesture(const Offset(201, 850));
    await drag.moveBy(const Offset(0, -40));
    await drag.moveBy(const Offset(0, -126));
    await t.pump();
    expect(drawer, findsNothing);
    await device.emit('home');
    await drag.moveBy(const Offset(0, -243));
    await drag.up();
    await device.emit('home');
    await t.pump();
    expect(drawer, findsNothing);
    expect(t.getRect(find.byKey(const Key('rig-full-body'))), bounds);
    expect(device.args('snapshot'), hasLength(before));
    await t.dragFrom(const Offset(205, 640), const Offset(0, -360));
    await _frames(t);
    expect(drawer, findsOneWidget);
  });

  _homeTest('An interrupted drag holds the portrait and resumes the same beat',
      (t) async {
    device.preferences['character'] = 'anime';
    await mount(t);
    final frames = t
        .widget<ValueListenableBuilder<int>>(find.descendant(
            of: find.byKey(const Key('frieren')),
            matching: find.byType(ValueListenableBuilder<int>)))
        .valueListenable;
    await t.pump(const Duration(milliseconds: 2500));
    final held = frames.value;
    expect(held, greaterThan(0));
    final gesture = await t.startGesture(const Offset(175, 500));
    await gesture.moveBy(const Offset(0, -36));
    await gesture.moveBy(const Offset(0, -68));
    await t.pump();
    await t.pump(const Duration(milliseconds: 200));
    expect(frames.value, held);
    await device.emit('home');
    await gesture.moveBy(const Offset(0, -260));
    await gesture.up();
    await _frames(t);
    expect(find.byKey(const Key('search')), findsNothing);
    expect(frames.value, held);
    await t.pump(const Duration(milliseconds: 55));
    expect(frames.value, held + 1);
  });

  _homeTest('Focus-only HOME freezes animation without a telemetry reload',
      (t) async {
    device.preferences['character'] = 'anime';
    await mount(t);
    final frames = t
        .widget<ValueListenableBuilder<int>>(find.descendant(
            of: find.byKey(const Key('frieren')),
            matching: find.byType(ValueListenableBuilder<int>)))
        .valueListenable;
    await t.pump(const Duration(milliseconds: 2450));
    final held = frames.value;
    final before = device.args('snapshot').length;
    final minute = DateTime.now().minute;
    expect(held, greaterThan(0));
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    await device.emit('home');
    await t.pump(const Duration(milliseconds: 220));
    expect(frames.value, held);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await t.pump();
    expect(frames.value, held);
    if (minute == DateTime.now().minute) {
      expect(device.args('snapshot'), hasLength(before));
    }
    await t.pump(const Duration(milliseconds: 60));
    expect(frames.value, held + 1);
  });

  _homeTest('Previewing and toggling the Jimi lock screen preserve wallpapers',
      (t) async {
    device.global = true;
    device.preferences['customLock'] = 'on';
    await mount(t);
    await t.tap(find.byTooltip('桌面偏好'));
    await _frames(t);
    final toggle = find.byKey(const Key('custom-lock'));
    final preview = find.byKey(const Key('preview-lock'));
    bool enabled() => t.widget<SwitchListTile>(toggle).value;
    expect(enabled(), isTrue);
    await t.ensureVisible(preview);
    await t.tap(preview);
    await _frames(t);
    expect(device.args('previewLock'), hasLength(1));
    expect(device.args('customLock'), isEmpty);
    expect(enabled(), isTrue);

    for (final value in [false, true]) {
      await t.ensureVisible(toggle);
      await t.tap(toggle);
      await _frames(t);
      expect(enabled(), value);
      expect(device.preferences['customLock'], value ? 'on' : 'off');
    }
    expect(device.args('customLock'), [false, true]);
    expect(device.args('previewLock'), hasLength(1));
    expect(device.args('applyWallpaper'), isEmpty);
  });

  _homeTest('Desktop routes, personalization and hidden pull-down controls',
      (t) async {
    await mount(t);
    expect(find.text('Jimi'), findsOneWidget);
    expect(find.textContaining('wired Ultra'), findsNothing);
    expect(find.text('控制'), findsNothing);
    expect(find.text('应用'), findsNothing);
    expect(find.text('生活'), findsOneWidget);
    expect(find.text('聊天'), findsOneWidget);
    await _checkLocalPanels(t, device);
    await t.tap(find.byTooltip('桌面偏好'));
    await _frames(t);
    await t.tap(find.byKey(const Key('choose-anime')).first);
    await _frames(t);
    await t.tap(find.text('完成'));
    await _frames(t);
    expect(find.text('动漫'), findsOneWidget);
    device.signedIn = true;
    await _tab(t, 'left');
    expect(device.panels.last['action'], 'anime');
    expect(device.args('route'), isEmpty);
    await t.dragFrom(const Offset(200, 115), const Offset(0, 405));
    await _frames(t);
    expect(find.text('控制中心'), findsOneWidget);
    expect(find.text('聊天'), findsNothing);
    await t.drag(find.byKey(const Key('shade-grip')), const Offset(0, -410));
    await _frames(t);
    expect(find.text('动漫'), findsOneWidget);
  });

  _homeTest('A delayed task read cannot repopulate the paused desktop',
      (t) async {
    final read = device.delayedTasks = Completer<List<Map<String, dynamic>>>();
    await mount(t);
    await _tab(t, 'left');
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    read.complete([
      {'id': 'old', 'text': '过期待办', 'done': false}
    ]);
    await _frames(t);
    expect(find.text('过期待办'), findsNothing);
    device.delayedTasks = null;
    device.tasks['new'] = {'id': 'new', 'text': '当前待办', 'done': false};
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await _frames(t);
    expect(find.text('当前待办'), findsOneWidget);
  });

  _homeTest('A late save cannot erase a new foreground draft', (t) async {
    final save = device.delayedSave = Completer<bool>();
    await mount(t);
    await _tab(t, 'left');
    final input = find.byKey(const Key('task-input'));
    expect(t.widget<TextField>(input).enableIMEPersonalizedLearning, isFalse);
    await t.enterText(input, '第一次');
    await _tab(t, 'add-task');
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await _frames(t);
    await t.enterText(input, '第二次');
    save.complete(true);
    await _frames(t);
    expect(t.widget<TextField>(input).controller!.text, '第二次');
  });

  _homeTest('Life persists local tasks without uploading them to favorites',
      (t) async {
    device.signedIn = true;
    await mount(t);
    await _tab(t, 'left');
    expect(find.text('测试收藏'), findsOneWidget);
    final input = find.byKey(const Key('task-input'));
    await t.enterText(input, '  整理测试用例  ');
    await _frames(t);
    expect(device.tasks, isEmpty);
    await _tab(t, 'add-task');
    expect(device.tasks.values.single['text'], '整理测试用例');
    expect(find.text('0 / 1'), findsOneWidget);
    await t.tap(find.text('整理测试用例'));
    await _frames(t);
    expect(device.tasks.values.single['done'], isTrue);
    expect(find.text('1 / 1'), findsOneWidget);
    await _tab(t, 'desktop');
    device.signedIn = false;
    await _tab(t, 'left');
    expect(find.text('测试收藏'), findsNothing);
    expect(find.text('整理测试用例'), findsOneWidget);
    expect(find.text('1 / 1'), findsOneWidget);
    await t.tap(find.byTooltip('删除待办'));
    await _frames(t);
    expect(device.args('removeTask'), ['task-0']);
    expect(device.tasks, isEmpty);
    expect(find.text('0 / 0'), findsNothing);
    expect(device.panels,
        everyElement(equals({'action': 'favorites', 'thread': ''})));
    expect(device.args('aiAsk'), isEmpty);
    expect(device.args('route'), isEmpty);
  });

  _homeTest('Browsing chats and drafts is read only until explicit send',
      (t) async {
    device.signedIn = true;
    device.chats.first['time'] = '07:55';
    await mount(t);
    expect(device.panels, isEmpty);
    await _tab(t, 'chat');
    expect(find.text('3'), findsOneWidget);
    expect(find.text('07:55'), findsNothing);
    await t.tap(find.text('测试会话'));
    await _frames(t);
    expect(find.text('一条未读的测试消息'), findsOneWidget);
    expect(find.text('08:00'), findsNothing);
    await t.tap(find.text('一条未读的测试消息'));
    await _frames(t);
    expect(find.text('08:00'), findsOneWidget);
    await t.tap(find.text('一条未读的测试消息'));
    await _frames(t);
    expect(find.text('08:00'), findsNothing);
    // An explicitly revealed time should collapse once a reply is sent.
    await t.tap(find.text('一条未读的测试消息'));
    await _frames(t);
    expect(find.text('08:00'), findsOneWidget);
    final compose = find.byKey(const Key('chat-compose'));
    await t.enterText(compose, '  模拟发送内容  ');
    await t.testTextInput.receiveAction(TextInputAction.newline);
    await t.pump(const Duration(seconds: 16));
    await _frames(t);
    expect(device.panels, [
      {'action': 'chats', 'thread': ''},
      {'action': 'messages', 'thread': 'local-1'},
    ]);
    expect(device.history, hasLength(1));
    final ack = device.pendingSend = Completer<void>();
    await _tab(t, 'send-message');
    await _tab(t, 'send-message');
    expect(device.panels.last,
        {'action': 'send', 'thread': 'local-1', 'text': '模拟发送内容'});
    ack.complete();
    await _frames(t);
    expect(device.history, hasLength(2));
    expect(find.text('08:01'), findsNothing);
    expect(find.text('08:00'), findsNothing);
    expect(find.text('模拟发送内容'), findsOneWidget);
    expect(t.widget<TextField>(compose).controller!.text, isEmpty);
    await t.pump(const Duration(seconds: 16));
    await _frames(t);
    expect(find.text('模拟发送内容'), findsOneWidget);
    expect(device.panels.where((m) => m['action'] == 'messages'), hasLength(1));
    expect(device.panels.where((m) => m['action'] == 'send'), hasLength(1));
    expect(device.panels.where((m) => m.containsKey('text')), hasLength(1));
    expect(device.args('jimi'), isEmpty);
    expect(device.args('route'), isEmpty);
    expect(device.args('aiAsk'), isEmpty);
  });

  _homeTest(
      'Avatar bytes reach the list, title and incoming bubble, '
      'and the no-avatar friend never inherits the previous photo', (t) async {
    final png = await _avatarPng(t);
    device.signedIn = true;
    device.avatars[_avatarId] = png;
    device.chats.first['avatar'] = _avatarId;
    device.chats.add({'id': 'friend-2', 'title': '林同学', 'unread': 0});
    device.pages[('local-1', 0)] = _page([
      _message('cached-A', '缓存消息', avatar: _avatarId),
    ]);
    final remote = Completer<Map<String, dynamic>>();
    device.pages[('friend-2', 0)] = remote.future;
    await mount(t);
    await _tab(t, 'chat');
    expect(device.args('panelAvatar'), isNotEmpty);
    expect(_avatarImages(png), findsOneWidget);
    expect(find.text('林'), findsOneWidget);
    await t.tap(find.text('测试会话'));
    await _frames(t);
    expect(find.text('缓存消息'), findsOneWidget);
    expect(_avatarImages(png), findsNWidgets(2));
    expect(device.panels.last, {'action': 'messages', 'thread': 'local-1'});
    await t.tap(find.byTooltip('会话列表'));
    await _frames(t);
    await t.tap(find.text('林同学'));
    await _frames(t);
    expect(_avatarImages(png), findsNothing);
    expect(find.text('缓存消息'), findsNothing);
    expect(find.text('还没有聊天记录'), findsNothing);
    expect(device.panels.last, {'action': 'messages', 'thread': 'friend-2'});
    remote.complete(_page([_message('server-X', '首次获取的历史记录')]));
    await _frames(t);
    expect(find.text('首次获取的历史记录'), findsOneWidget);
    expect(find.text('林'), findsWidgets);
    expect(_avatarImages(png), findsNothing);
    expect(device.args('panelAvatar'), everyElement(_avatarId));
    expect(device.panels.where((m) => m['action'] == 'messages'), hasLength(2));
    expect(device.panels.every((m) => !m.containsKey('text')), isTrue);
  });

  _homeTest(
      'An older page uses its numeric cursor and drops only duplicate '
      'message identifiers, keeping chronological order', (t) async {
    device.signedIn = true;
    final boundary = _message('opaque-zz', '分页交界处');
    device.pages[('local-1', 0)] = _page(
      [boundary, _message('opaque-b', '当前最新一条')],
      before: 731,
    );
    device.pages[('local-1', 731)] = _page([
      _message('opaque-x', '更早的同一内容'),
      _message('opaque-y', '更早的同一内容'),
      boundary,
    ]);
    await mount(t);
    await _tab(t, 'chat');
    await t.tap(find.text('测试会话'));
    await _frames(t);
    expect(find.text('当前最新一条'), findsOneWidget);
    expect(find.text('分页交界处'), findsOneWidget);
    final older = find.byKey(const Key('chat-older'));
    await t.ensureVisible(older);
    await _tab(t, 'chat-older');
    expect(device.panels.last,
        {'action': 'messages', 'thread': 'local-1', 'before': 731});
    expect(older, findsNothing);
    final previous = find.text('更早的同一内容');
    final unique = find.text('分页交界处');
    final latest = find.text('当前最新一条');
    expect(previous, findsNWidgets(2));
    expect(unique, findsOneWidget);
    expect(latest, findsOneWidget);
    for (final item in [previous.first, previous.last]) {
      expect(t.getCenter(item).dy, lessThan(t.getCenter(unique).dy));
    }
    expect(t.getCenter(unique).dy, lessThan(t.getCenter(latest).dy));
    await t.pump(const Duration(seconds: 35));
    await _frames(t);
    expect(previous, findsNWidgets(2));
    expect(device.panels.where((m) => m['action'] == 'messages'), hasLength(2));
  });

  _homeTest('An older page removes recalls without losing unrelated messages',
      (t) async {
    device.signedIn = true;
    device.pages[('local-1', 0)] = _page([
      _message('withdrawn', '另一台设备撤回的消息'),
      _message('keep', '仍然可见的消息'),
    ], before: 9);
    device.pages[('local-1', 9)] = {
      ..._page([_message('older', '最初的消息')]),
      'recalled': ['withdrawn'],
    };
    await mount(t);
    await _tab(t, 'chat');
    await t.tap(find.text('测试会话'));
    await _frames(t);
    expect(find.text('另一台设备撤回的消息'), findsOneWidget);
    await _tab(t, 'chat-older');
    expect(find.text('另一台设备撤回的消息'), findsNothing);
    expect(find.text('仍然可见的消息'), findsOneWidget);
    expect(find.text('最初的消息'), findsOneWidget);
    expect(device.panels.where((m) => m['action'] == 'send'), isEmpty);
  });

  _homeTest('An expired account clears the thread, draft and portrait',
      (t) async {
    final png = await _avatarPng(t);
    device.signedIn = true;
    device.avatars[_avatarId] = png;
    device.chats.first['avatar'] = _avatarId;
    await mount(t);
    await _tab(t, 'chat');
    await t.tap(find.text('测试会话'));
    await _frames(t);
    final compose = find.byKey(const Key('chat-compose'));
    await t.enterText(compose, '临时草稿');
    expect(_avatarImages(png), findsWidgets);
    device.signedIn = false;
    await t.tap(find.byTooltip('刷新'));
    await _frames(t);
    expect(find.text('登录 Jimi'), findsOneWidget);
    expect(find.text('一条未读的测试消息'), findsNothing);
    expect(find.text('临时草稿'), findsNothing);
    expect(compose, findsNothing);
    expect(_avatarImages(png), findsNothing);
    expect(device.panels.where((m) => m['action'] == 'send'), isEmpty);
  });

  _homeTest('Offline history preserves local rows and refresh is explicit',
      (t) async {
    device.signedIn = true;
    const page = ('local-1', 0);
    final cached = _message('cached-only', '保留的本机记录');
    device.pages[page] = _page([cached], offline: true);
    await mount(t);
    await _tab(t, 'chat');
    await t.tap(find.text('测试会话'));
    await _frames(t);
    expect(find.text('保留的本机记录'), findsOneWidget);
    expect(find.textContaining('离线'), findsWidgets);
    expect(find.text('还没有聊天记录'), findsNothing);
    device.pages[page] = _page([cached, _message('remote-only', '连接恢复后的消息')]);
    await t.pump(const Duration(seconds: 35));
    await _frames(t);
    expect(find.text('连接恢复后的消息'), findsNothing);
    expect(device.panels.where((m) => m['action'] == 'messages'), hasLength(1));
    await t.tap(find.byTooltip('刷新'));
    await _frames(t);
    expect(find.text('连接恢复后的消息'), findsOneWidget);
    expect(find.text('保留的本机记录'), findsOneWidget);
    expect(find.textContaining('离线'), findsNothing);
    expect(device.panels.where((m) => m['action'] == 'messages'), hasLength(2));
    expect(device.panels.every((m) => !m.containsKey('text')), isTrue);
  });

  _homeTest('A successful empty history has its own empty state', (t) async {
    device.signedIn = true;
    device.pages[('local-1', 0)] = _page([]);
    await mount(t);
    await _tab(t, 'chat');
    await t.tap(find.text('测试会话'));
    await _frames(t);
    expect(find.text('还没有聊天记录'), findsOneWidget);
    expect(find.textContaining('离线'), findsNothing);
    expect(find.byKey(const Key('chat-older')), findsNothing);
    expect(find.byKey(const Key('chat-compose')), findsOneWidget);
  });

  _homeTest(
      'Spoken appearance request persists and returns to the original robot',
      (t) async {
    await mount(t);
    await t.tap(find.byKey(const Key('companion')));
    await _frames(t);
    expect(find.text('换成芙莉莲'), findsNothing);
    await _tab(t, 'assistant-menu');
    expect(find.text('换成芙莉莲'), findsOneWidget);
    await t.tapAt(const Offset(15, 20));
    await _frames(t);
    for (final command in {'换成芙莉莲': 'anime', '换回小助手': 'fox'}.entries) {
      device.spoken = command.key;
      await _tab(t, 'rig-mic');
      await _tab(t, 'rig-mic');
      expect(device.preferences['character'], command.value);
      expect(device.args('aiAsk'), isEmpty);
    }
  });

  _homeTest(
      'Login entry is manual and returning from Jimi refreshes access '
      'without sending the draft', (t) async {
    device.status = 'login';
    await mount(t);
    await _tab(t, 'companion');
    expect(find.text('登录 Jimi'), findsOneWidget);
    expect(device.args('jimi'), isEmpty);
    await t.enterText(find.byKey(const Key('rig-text')), '仅输入，不发送');
    await t.pump();
    await _tab(t, 'rig-account');
    expect(device.args('jimi'), hasLength(1));
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    device.status = 'ready';
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await _frames(t);
    expect(find.byKey(const Key('rig-account')), findsNothing);
    expect(find.text('仅输入，不发送'), findsOneWidget);
    expect(device.args('aiAsk'), isEmpty);
  });

  testWidgets('Host rejects malformed rows and closes its native event stream',
      (t) async {
    final session = await WiredHost<RigHost>.custom(
        modules: [RigHostModule()],
        build: (core) => core.service<RigHost>()).start();
    expect((await session.root.apps()).map((a) => a.id), [_dialer, _notes]);
    final events = session.root.events.toList();
    await device.emit('home');
    await session.stop();
    await session.stop();
    expect(await events, ['home']);
  });

  _homeTest(
      'Life shortcuts target weather, video and anime without changing edition',
      (t) async {
    device.signedIn = true;
    await mount(t);
    await _tab(t, 'left');
    for (final name in ['life', 'anime', 'video']) {
      await _tab(t, 'quick-$name');
    }
    expect(device.args('route'), ['life']);
    expect(device.panels.map((p) => p['action']),
        ['favorites', 'anime', 'videos']);
    expect(find.byKey(const Key('video-shelf')), findsOneWidget);
    await t.binding.handlePopRoute();
    await _frames(t);
    expect(find.text('今日待办'), findsOneWidget);
    expect(device.args('preference'), isEmpty);
    expect(device.args('jimi'), isEmpty);
    expect(device.args('aiAsk'), isEmpty);
  });

  _homeTest('Spoken media and weather commands are local routes', (t) async {
    device.signedIn = true;
    device.mediaSession = _avatarId;
    await mount(t);
    for (final name in ['打开天气', '打开番剧', '打开视频']) {
      if (find.byKey(const Key('rig-mic')).evaluate().isEmpty)
        await _tab(t, 'companion');
      device.spoken = name;
      await _tab(t, 'rig-mic');
      await _tab(t, 'rig-mic');
    }
    expect(device.args('route'), ['life']);
    expect(device.panels.map((p) => p['action']), ['anime', 'videos']);
    expect(device.args('preference'), isEmpty);
    expect(device.args('jimi'), isEmpty);
    expect(device.args('aiAsk'), isEmpty);
  });

  _homeTest(
      'The video shelf uses one scoped feed, returns from the player and revalidates',
      (t) async {
    device.preferences['left'] = 'video';
    device.signedIn = true;
    device.mediaSession = _avatarId;
    await mount(t);
    await _tab(t, 'left');
    expect(find.text('短片一'), findsOneWidget);
    await _tab(t, 'video-more');
    expect(find.text('短片一'), findsOneWidget);
    expect(find.text('短片二'), findsOneWidget);
    expect(device.panels.last['before'], 42);
    await _tab(t, 'video-22222222222222222222222222222222');
    expect(device.panels.last, {
      'action': 'playVideo',
      'session': _avatarId,
      'thread': '22222222222222222222222222222222'
    });
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    await t.pump();
    expect(find.text('短片一'), findsNothing);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await _frames(t);
    expect(find.text('短片二'), findsOneWidget);
    await _tab(t, 'desktop');
    await _tab(t, 'left');
    expect(device.panels, hasLength(3));
    expect(find.text('短片二'), findsOneWidget);
    await _tab(t, 'desktop');
    device.signedIn = false;
    await _tab(t, 'left');
    expect(find.text('短片二'), findsNothing);
    expect(find.text('登录'), findsOneWidget);
    expect(device.args('route'), isEmpty);
    expect(device.args('jimi'), isEmpty);
  });

  _homeTest(
      'Animeko requests coalesce, cancel on HOME and do not fall through on denial',
      (t) async {
    device.preferences['left'] = 'anime';
    device.signedIn = true;
    final pending = device.pendingLibrary = Completer<void>();
    await mount(t);
    await _tab(t, 'left');
    await _tab(t, 'left');
    expect(device.panels, hasLength(1));
    await device.emit('home');
    await _frames(t);
    expect(device.args('panelCancel'), hasLength(1));
    pending.complete();
    await _frames(t);
    device.mediaError = 'denied';
    await _tab(t, 'left');
    expect(find.text('当前账号无法访问这项内容。'), findsOneWidget);
    expect(device.args('route'), isEmpty);
    expect(device.args('jimi'), isEmpty);
    expect(device.args('preference'), isEmpty);
  });

  _homeTest(
      'An explicit library selection takes priority over a cold favorites read',
      (t) async {
    device.signedIn = true;
    final pending = device.pendingFavorites = Completer<void>();
    await mount(t);
    await _tab(t, 'left');
    await _tab(t, 'quick-anime');
    expect(device.args('panelCancel'), hasLength(1));
    expect(device.panels.map((p) => p['action']), ['favorites', 'anime']);
    pending.complete();
    await _frames(t);
    expect(find.text('测试收藏'), findsNothing);
    expect(device.args('route'), isEmpty);
    expect(device.args('jimi'), isEmpty);
  });

  _homeTest(
      'A cold client does not put a launch prompt in front of local commands',
      (t) async {
    device.status = 'start';
    await mount(t);
    await _tab(t, 'companion');
    expect(find.byKey(const Key('rig-account')), findsNothing);
    await _tab(t, 'assistant-menu');
    await t.tap(find.text('蓝牙设置'));
    await _frames(t);
    expect(device.args('action'), ['bluetooth']);
    expect(device.args('jimi'), isEmpty);
    expect(device.args('aiAsk'), isEmpty);
  });

  Future<void> withBrain(Future<void> Function(DeviceBrain) check) async {
    final session = await WiredHost<RigHost>.custom(
        modules: [RigHostModule()],
        build: (core) => core.service<RigHost>()).start();
    final brain = DeviceBrain(session.root);
    try {
      await check(brain);
    } finally {
      brain.dispose();
      await session.stop();
    }
  }

  testWidgets('Controls are local, scoped to one conversation and expire',
      (t) async {
    await withBrain((brain) async {
      await brain.ask('几米，能不能帮我把手电打开一下？');
      await brain.ask('关掉他');
      await brain.ask('音量调到五成');
      await brain.ask('再小一点');
      await brain.ask('帮我把屏幕调亮点');
      await brain.ask('开启自动旋转');
      await brain.ask('手电筒开着吗');
      expect(device.args('control'), [
        {'target': 'torch', 'operation': 'on'},
        {'target': 'torch', 'operation': 'off'},
        {'target': 'volume', 'operation': 'set', 'value': 50},
        {'target': 'volume', 'operation': 'down'},
        {'target': 'brightness', 'operation': 'up'},
        {'target': 'rotation', 'operation': 'on'},
        {'target': 'torch', 'operation': 'query'},
      ]);
      await t.pump(const Duration(seconds: 31));
      await brain.ask('关掉它');
      expect(device.args('control'), hasLength(7));
      await brain.ask('开灯');
      brain.clearConversation();
      await brain.ask('把它关了');
      await brain.ask('别开手电筒');
      await brain.ask('音量调到200%');
      await brain.ask('手电筒打开再关上');
      expect(device.args('control'), hasLength(8));
      expect(device.args('aiAsk'), isEmpty);
      expect(device.args('apps'), isEmpty);
      await brain.ask('为什么手电筒会发热？');
      expect(device.args('control'), hasLength(8));
      expect(device.args('aiAsk'), hasLength(1));
    });
  });

  testWidgets('Settings navigation is distinct from confirmed hardware changes',
      (t) async {
    await withBrain((brain) async {
      await brain.ask('权限状态');
      expect(brain.answer, contains('默认助手 · 已启用'));
      expect(brain.answer, contains('修改系统设置 · 未启用'));
      await brain.ask('麻烦你把热点打开一下');
      expect(brain.answer, contains('手动确认'));
      await brain.ask('关蓝牙');
      await brain.ask('能帮我打开声音设置吗');
      await brain.ask('锁屏');
      expect(device.args('action'), ['hotspot', 'bluetooth', 'sound', 'lock']);
      expect(device.args('control'), isEmpty);
      device.controlReply = {'ok': false, 'message': '请允许修改系统设置。'};
      await brain.ask('屏幕暗一点');
      expect(brain.state, 'error');
      expect(brain.answer, '请允许修改系统设置。');
      await brain.ask('再低一点');
      expect(device.args('control'), hasLength(1));
      expect(device.args('aiAsk'), isEmpty);
    });
  });

  _homeTest(
      'Both companions use the same press-to-talk, keyboard and torch buttons offline',
      (t) async {
    device.status = 'login';
    await mount(t);
    await _tab(t, 'companion');
    await _tab(t, 'rig-control-0');
    expect(find.text('系统已确认操作。'), findsOneWidget);
    device.spoken = '换成芙莉莲';
    await _tab(t, 'rig-mic');
    await _tab(t, 'rig-mic');
    device.spoken = '帮我关掉手电筒';
    await _tab(t, 'rig-mic');
    await _tab(t, 'rig-mic');
    await t.enterText(find.byKey(const Key('rig-text')), '把音量调到百分之四十');
    await _tab(t, 'rig-ask');
    await _tab(t, 'rig-control-1');
    expect(device.args('control'), [
      {'target': 'torch', 'operation': 'toggle'},
      {'target': 'torch', 'operation': 'off'},
      {'target': 'volume', 'operation': 'set', 'value': 40},
      {'target': 'volume', 'operation': 'down'},
    ]);
    expect(device.args('jimi'), isEmpty);
    expect(device.args('aiAsk'), isEmpty);
  });

  Future<void> openAssist(WidgetTester t, {bool legacy = false}) async {
    await configureViewport(t, const Size(360, 720));
    await startRigHome(arguments: [
      'rig-assist-v1',
      legacy ? 'rig-appearance-v1' : 'rig-appearance-v4',
      'life',
      'anime',
      'off',
      '',
      if (!legacy) ...['normal', 'home', 'android', '0'],
    ]);
    await _frames(t);
    await _frames(t);
    expect(find.byKey(const Key('guide-page-0')), findsNothing);
  }

  for (final system in [false, true]) {
    _homeTest(
        'Voice feedback on ${system ? "power" : "desktop"} entry preserves history without retrying',
        (t) async {
      device.endpoint = Completer<bool>();
      if (system) {
        device.powerPress = true;
        await openAssist(t);
      } else {
        await mount(t);
        await _tab(t, 'companion');
        expect(device.args('listenStart'), isEmpty);
        await _tab(t, 'rig-mic');
      }
      expect(find.text('正在聆听'), findsOneWidget);
      device.endpoint!.complete(false);
      await _frames(t);
      expect(find.text('没听清，点麦克风再试。'), findsOneWidget);
      await t.pump(const Duration(seconds: 12));
      expect(device.args('listenStart'), hasLength(1));
      expect(device.args('listenStop'), isEmpty);

      await _tab(t, 'rig-control-0');
      final previous = find.text('系统已确认操作。');
      expect(previous, findsOneWidget);
      device.endpoint = Completer<bool>();
      await _tab(t, 'rig-mic');
      device.endpoint!
          .completeError(PlatformException(code: 'voice_no_signal'));
      await _frames(t);
      expect(find.text('麦克风没有拾到声音。'), findsOneWidget);
      expect(previous, findsOneWidget);

      device.listenStartFailure = 'voice_muted';
      await _tab(t, 'rig-mic');
      expect(find.text('麦克风已静音或被占用。'), findsOneWidget);
      expect(previous, findsOneWidget);
      device.listenStartFailure = null;
      device.listenStopFailure = 'voice_silent';
      device.endpoint = Completer<bool>();
      await _tab(t, 'rig-mic');
      await _tab(t, 'rig-mic');
      expect(find.text('没听清，点麦克风再试。'), findsOneWidget);
      expect(previous, findsOneWidget);
      await t.pump(const Duration(seconds: 12));
      expect(device.args('listenStart'), hasLength(4));
      expect(device.args('listenStop'), hasLength(1));
      expect(device.args('aiAsk'), isEmpty);
    });
  }

  _homeTest('Fresh power press respects edits to a failed voice transcript',
      (t) async {
    device.powerPress = true;
    device.spoken = '为什么会有潮汐？';
    device.aiError = 'unavailable';
    device.endpoint = Completer<bool>();
    await openAssist(t);
    device.endpoint!.complete(true);
    await _frames(t);
    final input = find.byKey(const Key('rig-text'));
    String draft() => t.widget<TextField>(input).controller!.text;
    expect(draft(), device.spoken);
    expect(device.args('listenStart'), hasLength(1));

    device.endpoint = Completer<bool>();
    device.powerPress = true;
    await device.emit('assist');
    await _frames(t);
    expect(find.text('正在聆听'), findsOneWidget);
    expect(draft(), isEmpty);
    device.endpoint!.complete(true);
    await _frames(t);
    expect(draft(), device.spoken);
    // Even editing back to the same wording is an intentional draft.
    await t.enterText(input, '草稿');
    await t.enterText(input, device.spoken);
    device.powerPress = true;
    await device.emit('assist');
    await _frames(t);
    expect(device.args('listenStart'), hasLength(2));
    expect(device.args('aiAsk'), hasLength(2));
    expect(draft(), device.spoken);
  });

  _homeTest('A late power grant cannot overwrite a new keyboard draft',
      (t) async {
    final grant = device.assistGrant = Completer<bool>();
    await openAssist(t);
    expect(device.args('consumeAssist'), hasLength(1));
    final input = find.byKey(const Key('rig-text'));
    await t.enterText(input, '手动输入');
    grant.complete(true);
    await _frames(t);
    expect(t.widget<TextField>(input).controller!.text, '手动输入');
    expect(device.args('listenStart'), isEmpty);
    expect(device.args('aiAsk'), isEmpty);
  });

  _homeTest(
      'A power invocation listens once and dispatches one local utterance',
      (t) async {
    device.powerPress = true;
    device.spoken = '调亮一些';
    final end = device.endpoint = Completer<bool>();
    await openAssist(t);
    expect(find.text('正在聆听'), findsOneWidget);
    expect(device.args('listenStart'), hasLength(1));
    expect(device.args('listenStop'), isEmpty);
    end.complete(true);
    await _frames(t);
    expect(device.args('listenStop'), hasLength(1));
    expect(device.args('control'), [
      {'target': 'brightness', 'operation': 'up'}
    ]);
    expect(find.text('系统已确认操作。'), findsOneWidget);
    await device.emit('assist');
    await t.pump(const Duration(seconds: 11));
    await _frames(t);
    expect(device.args('listenStart'), hasLength(1));
    expect(device.args('listenStop'), hasLength(1));
    expect(device.args('aiAsk'), isEmpty);
  });

  _homeTest('Silence closes the mic, only a fresh power invocation reopens it',
      (t) async {
    device.powerPress = true;
    final silence = device.endpoint = Completer<bool>();
    await openAssist(t);
    silence.complete(false);
    await _frames(t);
    expect(find.text('设备助手'), findsOneWidget);
    expect(device.args('listenStop'), isEmpty);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await _frames(t);
    expect(device.args('listenStart'), hasLength(1));
    device.powerPress = true;
    final lateEnd = device.endpoint = Completer<bool>();
    await device.emit('assist');
    await _frames(t);
    expect(device.args('listenStart'), hasLength(2));
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
    lateEnd.complete(true);
    await _frames(t);
    expect(device.args('listenCancel'), hasLength(1));
    expect(device.args('listenStop'), isEmpty);
    expect(device.args('aiAsk'), isEmpty);
    t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await _frames(t);
    expect(device.args('listenStart'), hasLength(2));
  });

  _homeTest('Manual end and a late speech boundary cannot dispatch twice',
      (t) async {
    device.powerPress = true;
    device.spoken = '调暗一些';
    final end = device.endpoint = Completer<bool>();
    await openAssist(t);
    await _tab(t, 'rig-mic');
    end.complete(true);
    await _frames(t);
    expect(device.args('listenStop'), hasLength(1));
    expect(device.args('control'), hasLength(1));
    expect(device.args('aiAsk'), isEmpty);
  });

  _homeTest('Dismissing a listening sheet does not process buffered speech',
      (t) async {
    device.powerPress = true;
    final end = device.endpoint = Completer<bool>();
    await openAssist(t);
    await t.tap(find.byTooltip('关闭助手'));
    await t.pump();
    end.complete(true);
    await _frames(t);
    expect(device.args('listenCancel'), hasLength(1));
    expect(device.args('listenStop'), isEmpty);
    expect(device.args('aiAsk'), isEmpty);
  });

  _homeTest(
      'ASSIST opens only a conversation, dismisses back to the previous app',
      (t) async {
    await openAssist(t, legacy: true);
    expect(find.text('设备助手'), findsOneWidget);
    expect(find.byKey(const Key('desktop')), findsNothing);
    expect(device.args('apps'), isEmpty);
    expect(device.args('listenStart'), isEmpty);
    expect(device.args('control'), isEmpty);
    final off = find.byKey(const Key('rig-control-1'));
    final before = t.getCenter(off);
    await _tab(t, 'rig-control-0');
    expect(t.getCenter(off), before);
    await _tab(t, 'rig-control-1');
    expect(device.args('control'), hasLength(2));
    await t.tap(find.byTooltip('关闭助手'));
    await _frames(t);
    expect(device.systemPops, 1);
    expect(device.args('aiAsk'), isEmpty);
  });

  _homeTest(
      'Pull-down torch and special access shortcuts work without the AI panel',
      (t) async {
    await mount(t);
    await t.dragFrom(const Offset(200, 115), const Offset(0, 405));
    await _frames(t);
    expect(
        device
            .args('control')
            .cast<Map>()
            .every((m) => m['operation'] == 'query'),
        isTrue);
    await t.tap(find.text('手电筒'));
    await _frames(t);
    expect(device.args('control').last,
        {'target': 'torch', 'operation': 'toggle'});
    expect(find.text('系统已确认操作。'), findsNothing);
    for (final page in ['默认助手', '修改系统设置']) {
      await _tab(t, 'shade-more');
      await t.tap(find.text(page));
      await _frames(t);
    }
    expect(device.args('action'), ['assistantSettings', 'writeSettings']);
    expect(device.args('aiAsk'), isEmpty);
  });

  testWidgets(
      'Unvalidated network still permits explicit questions, never '
      'sends device commands or silence to AI', (t) async {
    device.validated = false;
    await withBrain((brain) async {
      await brain.ask('网络状态');
      expect(brain.answer, contains('尚未确认'));
      expect(brain.answer, isNot(contains('没有可用网络')));
      await brain.ask('校时');
      expect(brain.answer, contains('已开启自动校时'));
      await brain.ask('打开 JimiRig');
      expect(device.args('jimi'), hasLength(1));
      await brain.ask('打开笔记测试');
      expect((device.args('launch').single as Map)['id'], _notes);
      await brain.ask('打开聊天');
      expect(device.args('route'), ['chat']);
      await brain.ask('  ');
      device.spoken = ' ';
      await brain.startListening();
      await brain.stopListening();
      expect(device.args('aiAsk'), isEmpty);
      await brain.ask('为什么会有潮汐？');
      expect(brain.answer, device.answer);
      expect((device.args('aiAsk').single as Map)['text'], '为什么会有潮汐？');
    });
  });

  _homeTest('Desktop sends only on submit and shows AI replies in one thread',
      (t) async {
    await mount(t);
    await t.tap(find.byKey(const Key('companion')));
    await _frames(t);
    expect(device.args('listenStart'), isEmpty);
    await _tab(t, 'assistant-menu');
    await t.tap(find.text('蓝牙设置'));
    await _frames(t);
    expect(device.args('action'), ['bluetooth']);
    final mic = find.byKey(const Key('rig-mic'));
    await t.tap(mic);
    await _frames(t);
    expect(find.byTooltip('结束录音'), findsOneWidget);
    await t.tap(mic);
    await _frames(t);
    expect(find.textContaining('电量 71%'), findsOneWidget);
    expect(find.text('交给 Jimi'), findsNothing);
    expect(find.byKey(const Key('rig-handoff')), findsNothing);
    await t.enterText(find.byKey(const Key('rig-text')), ' 为什么会有潮汐？ ');
    await t.pump(const Duration(seconds: 12));
    expect(device.args('aiAsk'), isEmpty);
    await _tab(t, 'rig-ask');
    expect(find.textContaining(device.answer), findsOneWidget);
    final first = device.args('aiAsk').single as Map;
    expect(first.keys, unorderedEquals(['thread', 'text']));
    expect(first['text'], '为什么会有潮汐？');
    expect(first['thread'],
        isA<String>().having((s) => s.length, 'length', greaterThan(0)));
    device.answer = '月球离地球更近。';
    device.spoken = '哪个影响更大？';
    await _tab(t, 'rig-mic');
    await _tab(t, 'rig-mic');
    expect(find.textContaining(device.answer), findsOneWidget);
    expect(device.args('aiAsk'), [
      first,
      {'thread': first['thread'], 'text': device.spoken},
    ]);
    expect(device.args('jimi'), isEmpty);
    expect(device.args('route'), isEmpty);
    expect(device.args('askJimi'), isEmpty);
    await t.pump(const Duration(seconds: 15));
    await _frames(t);
    expect(device.args('aiAsk'), hasLength(2));
    await t.tap(find.text('新对话'));
    await _frames(t);
    expect(find.textContaining(device.answer), findsNothing);
    expect(find.textContaining('为什么会有潮汐'), findsNothing);
    expect(device.args('aiAsk'), hasLength(2));
    final cancelled = device.args('listenCancel').length;
    await t.tap(mic);
    await _frames(t);
    await device.emit('home');
    await _frames(t);
    await _frames(t);
    expect(mic, findsNothing);
    expect(device.args('listenCancel'), hasLength(cancelled + 1));
    expect(device.args('aiAsk'), hasLength(2));
  });

  testWidgets(
      'Cancelling a pending answer rejects stale data after a local '
      'command', (t) async {
    await withBrain((brain) async {
      final reply = device.reply = Completer<Map<String, String>>();
      final slow = brain.ask('写一首诗');
      await t.pump();
      expect(device.args('aiAsk'), hasLength(1));
      expect(brain.state, 'thinking');
      brain.cancel();
      await t.pump();
      expect(device.args('aiCancel'), hasLength(1));
      expect(brain.state, isNot('thinking'));
      await brain.ask('电量');
      final local = brain.answer;
      expect(local, contains('71%'));
      reply.complete({'answer': '迟到的回答', 'error': ''});
      await slow;
      expect(brain.answer, local);
      expect(device.args('aiAsk'), hasLength(1));
    });
  });

  testWidgets(
      'Clearing a conversation rotates the thread, but a follow-up '
      'after a local command stays in the previous thread', (t) async {
    await withBrain((brain) async {
      await brain.ask('为什么高海拔地区的水沸腾温度更低？');
      final first = device.args('aiAsk').single as Map;
      expect(first['text'], '为什么高海拔地区的水沸腾温度更低？');
      await brain.ask('手机还有多少电');
      expect(brain.answer, contains('71%'));
      await brain.ask('换个更简单的说法');
      expect((device.args('aiAsk')[1] as Map)['thread'], first['thread']);
      brain.clearConversation();
      expect(brain.transcript, isEmpty);
      expect(brain.answer, isEmpty);
      expect(device.args('aiAsk'), hasLength(2));
      await brain.ask('新的问题');
      expect(
          (device.args('aiAsk').last as Map)['thread'], isNot(first['thread']));
    });
  });

  testWidgets(
      'A stalled native call times out once and stale completion '
      'does not replace the error', (t) async {
    final reply = device.reply = Completer<Map<String, String>>();
    await withBrain((brain) async {
      await brain.ask('字' * 2049);
      expect(device.args('aiAsk'), isEmpty);
      expect(brain.state, 'error');
      final asked = brain.ask('雨后为什么会有彩虹？');
      await t.pump();
      expect(brain.state, 'thinking');
      await t.pump(const Duration(seconds: 111));
      await asked;
      expect(brain.answer, contains('超时'));
      expect(device.args('aiCancel'), hasLength(1));
      reply.complete({'answer': '迟到的回答', 'error': ''});
      await t.pump(const Duration(minutes: 1));
      expect(brain.answer, contains('超时'));
      expect(device.args('aiAsk'), hasLength(1));
    });
  });

  _homeTest('Copying requires a tap and Android owns its confirmation',
      (t) async {
    await mount(t);
    await _tab(t, 'companion');
    final input = find.byKey(const Key('rig-text'));
    expect(t.widget<TextField>(input).enableIMEPersonalizedLearning, isFalse);
    await t.enterText(input, '海边的潮汐是什么？');
    await _tab(t, 'rig-ask');
    expect(device.args('copyAnswer'), isEmpty);
    await t.tap(find.byTooltip('复制回答'));
    await _frames(t);
    expect(device.args('copyAnswer'), [device.answer]);
    expect(find.text('已复制回答'), findsNothing);
  });

  _homeTest('Returning HOME cancels an unfinished desktop question', (t) async {
    final reply = device.reply = Completer<Map<String, String>>();
    await mount(t);
    await _tab(t, 'companion');
    await t.enterText(find.byKey(const Key('rig-text')), '写一首诗');
    await t.pump();
    await _tab(t, 'rig-ask');
    expect(device.args('aiAsk'), hasLength(1));
    await device.emit('home');
    await t.pump();
    expect(find.byKey(const Key('rig-text')), findsNothing);
    await _frames(t);
    expect(device.args('aiCancel'), hasLength(1));
    reply.complete({'answer': '不应再次显示的内容', 'error': ''});
    await _frames(t);
    await _tab(t, 'companion');
    expect(find.textContaining('不应再次显示的内容'), findsNothing);
    expect(device.args('aiAsk'), hasLength(1));
  });

  testWidgets(
      'Login, start and timeout failures do not retry or launch Jimi '
      'and an explicit retry still works', (t) async {
    await withBrain((brain) async {
      var sent = 0;
      for (final error in ['login', 'start', 'timeout']) {
        device.aiError = error;
        await brain.ask('为什么会有潮汐？');
        expect(brain.state, anyOf('error', 'offline'));
        expect(brain.answer, isNotEmpty);
        expect(brain.problem, error);
        if (error == 'login') expect(brain.answer, contains('登录'));
        if (error == 'start') expect(brain.answer, contains('启动'));
        if (error == 'timeout') expect(brain.answer, contains('超时'));
        await t.pump(const Duration(minutes: 2));
        expect(device.args('aiAsk'), hasLength(++sent));
        expect(device.args('jimi'), isEmpty);
        expect(device.args('route'), isEmpty);
      }
      device.aiError = '';
      await brain.ask('为什么会有潮汐？');
      expect(brain.answer, device.answer);
      expect(device.args('aiAsk'), hasLength(sent + 1));
    });
  });

  _homeTest(
      'Compact companion keeps typed queries available when microphone fails',
      (t) async {
    device.canLaunch = false;
    await mount(t, size: const Size(320, 568));
    await t.tap(find.byKey(const Key('companion')));
    await _frames(t);
    await t.tap(find.byKey(const Key('rig-mic')));
    await _frames(t);
    expect(find.textContaining('麦克风权限'), findsOneWidget);
    t.view.viewInsets = const FakeViewPadding(bottom: 225);
    addTearDown(t.view.resetViewInsets);
    await t.enterText(find.byKey(const Key('rig-text')), '电量');
    await t.pump();
    await t.tap(find.byKey(const Key('rig-ask')));
    await _frames(t);
    expect(find.textContaining('电量 71%'), findsOneWidget);
    expect(device.args('aiAsk'), isEmpty);
  });
}
