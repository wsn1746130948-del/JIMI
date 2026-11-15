// 测试阅读说明：本文件覆盖“原生三个主页面的数据投影”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:async';
import 'dart:convert';
import 'package:flet/flet.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:jimi_liquid_glass/src/compose_primary.dart';
import 'package:jimi_liquid_glass/src/chat_avatar_flight.dart';
import 'package:jimi_liquid_glass/src/scene_stack.dart';
import 'package:jimi_liquid_glass/src/scene_snapshot.dart';
import 'flet_projection_test.dart' show OfflineBackend;

void main() {
  testWidgets('replacement platform view receives full model and shell despite late old reply', (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    final backend = OfflineBackend();
    final messenger = tester.binding.defaultBinaryMessenger;
    final delayed = Completer<void>();
    final oldMethods = <String>[];
    messenger.setMockMethodCallHandler(SystemChannels.platform_views, (call) async {
      if (call.method == 'create') {
        final old = MethodChannel('jimi/compose_primary/${(call.arguments as Map)['id']}');
        messenger.setMockMethodCallHandler(old, (call) async {
          oldMethods.add(call.method);
          if (call.method == 'model') await delayed.future;
          return null;
        });
        return 0;
      }
      return null;
    });
    const model = '{"generation":"s","revision":1,"friends":["A"]}';
    const shell = '{"generation":"s","revision":2,"nav_ack":1,"tab":2}';
    final node = Control.fromMap({'_c':'JimiComposePrimary', '_i':100, 'model':model,
      'shell_model':shell}, backend);
    await tester.pumpWidget(ChangeNotifierProvider<FletBackend>.value(value: backend,
        child: MaterialApp(home: Scaffold(body: ComposePrimaryControl(control: node)))));
    await tester.pump();
    expect(oldMethods, ['model']);
    final calls = <MethodCall>[];
    messenger.setMockMethodCallHandler(const MethodChannel('jimi/compose_primary/987'), (call) async {
      calls.add(call);
      return null;
    });
    final dynamic state = tester.state(find.byType(ComposePrimaryControl));
    await state.attachPlatformView(987);
    expect(calls.map((call) => [call.method, call.arguments]), [['model', model], ['shell', shell]]);
    delayed.complete();
    await tester.pump();
    expect(oldMethods, ['model']);
    expect(calls, hasLength(2));
    await tester.pumpWidget(const SizedBox());
    backend.dispose();
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('platform primary is live, never a black Flutter snapshot', (
    tester,
  ) async {
    await tester.pumpWidget(
      const MaterialApp(
        home: NativeSceneStack(
          platformPrimary: true,
          ids: [1, 2],
          children: [Text('native'), Text('detail')],
        ),
      ),
    );
    expect(
      tester.widgetList<SceneSnapshot>(find.byType(SceneSnapshot)).first.frozen,
      isFalse,
    );
    await tester.pumpWidget(
      const MaterialApp(
        home: NativeSceneStack(
          platformPrimary: false,
          ids: [1, 2],
          children: [Text('native'), Text('detail')],
        ),
      ),
    );
    expect(
      tester.widgetList<SceneSnapshot>(find.byType(SceneSnapshot)).first.frozen,
      isTrue,
    );
  });

  test('older Android plugins do not advertise Compose', () async {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    const channel = MethodChannel('jimi/liquid_glass/performance');
    final messenger =
        TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(
      channel,
      (call) async => throw MissingPluginException(),
    );
    expect(await originalComposeCapabilities(), isEmpty);
    messenger.setMockMethodCallHandler(
      channel,
      (call) async => {'compose_primary': true, 'compose_protocol': 1},
    );
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    expect((await originalComposeCapabilities())['compose_protocol'], 1);
  });

  testWidgets(
    'Compose portrait is painted before chat opens, invalid captures fall back',
    (tester) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.android;
      addTearDown(() => debugDefaultTargetPlatformOverride = null);
      final backend = OfflineBackend();
      final messenger = tester.binding.defaultBinaryMessenger;
      MethodChannel? bridge;
      const id = 'group:13';
      const bounds = [10.0, 82.0, 50.0, 50.0];
      final masks = <String>[];
      final forwarded = <Map>[];
      late bool paintReady, actionPending;
      Rect? maskRect;
      messenger.setMockMethodCallHandler(SystemChannels.platform_views, (
        call,
      ) async {
        if (call.method == 'create') {
          bridge = MethodChannel(
            'jimi/compose_primary/${(call.arguments as Map)['id']}',
          );
          messenger.setMockMethodCallHandler(bridge!, (call) async {
            if (call.method != 'avatarMask') return null;
            masks.add(call.arguments as String);
            if (call.arguments != '') {
              final avatar = find.byType(ChatAvatarAnchor);
              actionPending = backend.data.length == forwarded.length;
              final element = avatar.evaluate().singleOrNull;
              final box = element?.findRenderObject() as RenderBox?;
              paintReady =
                  element != null &&
                  (element.widget as ChatAvatarAnchor).flightId == id &&
                  box != null &&
                  !box.debugNeedsPaint &&
                  box.debugLayer != null &&
                  find
                          .descendant(
                            of: avatar,
                            matching: find.byType(RawImage),
                          )
                          .evaluate()
                          .length ==
                      1;
              if (box != null)
                maskRect = box.localToGlobal(Offset.zero) & box.size;
            }
            return call.arguments == '' ? null : bounds;
          });
        }
        return null;
      });
      addTearDown(() {
        messenger.setMockMethodCallHandler(SystemChannels.platform_views, null);
        if (bridge != null) messenger.setMockMethodCallHandler(bridge!, null);
        backend.dispose();
      });
      final control = Control(
        id: 706,
        type: 'JimiComposePrimary',
        backend: backend,
        properties: {
          'model': '{"generation":"g","revision":1}',
          'on_action': true,
        },
      );
      backend.controlsIndex.set(control.id, control);
      await tester.pumpWidget(
        ChangeNotifierProvider<FletBackend>.value(
          value: backend,
          child: MaterialApp(
            home: NativeSceneStack(
              platformPrimary: true,
              ids: const [1],
              children: [ControlWidget(control: control)],
            ),
          ),
        ),
      );
      await tester.pump();
      await tester.pump();
      expect(bridge, isNotNull);

      Future<Map> send(
        String method, {
        String generation = 'g',
        bool malformed = false,
      }) async {
        final event = jsonEncode({
          'generation': generation,
          'name': 'chat',
          'payload': {'flight_id': id, 'key': '13'},
        });
        final payload = method == 'action'
            ? event
            : {
                'event': event,
                'width': 2,
                'height': 2,
                'bounds': bounds,
                'rgba': Uint8List(malformed ? 0 : 16)
                  ..fillRange(0, malformed ? 0 : 16, 255),
              };
        final sending = messenger.handlePlatformMessage(
          bridge!.name,
          const StandardMethodCodec().encodeMethodCall(
            MethodCall(method, payload),
          ),
          (_) {},
        );
        for (
          var i = 0;
          i < 45 && backend.data.length == forwarded.length;
          ++i
        ) {
          // Let the engine decode the tiny real RGBA image and then paint a frame.
          await tester.runAsync(
            () => Future<void>.delayed(const Duration(milliseconds: 4)),
          );
          await tester.pump();
        }
        expect(backend.data.length, forwarded.length + 1);
        await sending;
        final action = jsonDecode(backend.data.last['payload']) as Map;
        forwarded.add(action);
        expect(action['name'], 'chat');
        expect(action['payload']['key'], '13');
        return action['payload'] as Map;
      }

      expect((await send('action')).containsKey('flight_id'), false);
      expect(
        (await send('chatAvatar', malformed: true)).containsKey('flight_id'),
        false,
      );
      expect(
        (await send('chatAvatar', generation: 'old')).containsKey('flight_id'),
        false,
      );
      expect(masks, isEmpty);
      expect(
        (await send('chatAvatar'))['flight_id'],
        id,
        reason: 'mask history $masks',
      );
      expect(masks, [id]);
      expect(actionPending, true);
      expect(maskRect, const Rect.fromLTWH(10, 82, 50, 50));
      expect(paintReady, true);
      expect(find.byType(ChatAvatarAnchor), findsOneWidget);
      await tester.pump(const Duration(seconds: 2));
      await tester.pump();
      expect(masks, [id, '']);
      expect(find.byType(ChatAvatarAnchor), findsNothing);
      expect(backend.events.length, 4);
      await tester.pumpWidget(const SizedBox());
      await tester.pump();
      debugDefaultTargetPlatformOverride = null;
    },
  );

  testWidgets('native model and actions cross a single per-view channel', (
    tester,
  ) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    final backend = OfflineBackend();
    final sent = <String>[];
    var creations = 0;
    var disposals = 0;
    int? nativeId;
    MethodChannel? bridge;
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(SystemChannels.platform_views, (
      call,
    ) async {
      if (call.method == 'create') {
        final args = call.arguments as Map;
        creations++;
        nativeId = args['id'] as int;
        expect(args['viewType'], 'jimi/compose_primary');
        // A full native scene must not become a texture that Flutter queues
        // behind its own raster frames during each native spring / IME frame.
        expect(args['hybrid'], isTrue);
        expect(args.containsKey('width'), isFalse);
        expect(args.containsKey('height'), isFalse);
        bridge = MethodChannel('jimi/compose_primary/${args['id']}');
        messenger.setMockMethodCallHandler(bridge!, (call) async {
          if (call.method == 'model') sent.add(call.arguments as String);
          return null;
        });
        return 1;
      }
      if (call.method == 'dispose') disposals++;
      if (call.method == 'resize') return {'width': 390.0, 'height': 700.0};
      return null;
    });
    addTearDown(() {
      messenger.setMockMethodCallHandler(SystemChannels.platform_views, null);
      if (bridge != null) messenger.setMockMethodCallHandler(bridge!, null);
      backend.dispose();
    });
    final control = Control(
      id: 700,
      type: 'JimiComposePrimary',
      backend: backend,
      properties: {
        'model': '{"generation":"g","revision":1}',
        'on_action': true,
      },
    );
    backend.controlsIndex.set(control.id, control);
    await tester.pumpWidget(
      ChangeNotifierProvider<FletBackend>.value(
        value: backend,
        child: MaterialApp(home: ControlWidget(control: control)),
      ),
    );
    await tester.pump();
    await tester.pump();
    expect(bridge, isNotNull);
    expect(sent.last, contains('"revision":1'));
    control.updateProperties(
      {'model': '{"generation":"g","revision":2}'},
      python: false,
      notify: true,
    );
    await tester.pump();
    await tester.pump();
    expect(sent.last, contains('"revision":2'));
    expect(creations, 1);
    expect(find.byType(AndroidView), findsNothing);
    expect(find.byType(AndroidViewSurface), findsOneWidget);
    await messenger.handlePlatformMessage(
      SystemChannels.platform_views.name,
      const StandardMethodCodec().encodeMethodCall(
        MethodCall('viewFocused', nativeId),
      ),
      (_) {},
    );
    await tester.pump();
    expect(
      FocusManager.instance.primaryFocus?.debugLabel,
      startsWith('PlatformView(id:'),
    );
    await messenger.handlePlatformMessage(
      bridge!.name,
      const StandardMethodCodec().encodeMethodCall(
        MethodCall(
          'action',
          jsonEncode({
            'generation': 'g',
            'name': 'tab',
            'payload': {'index': 2, 'serial': 1},
          }),
        ),
      ),
      (_) {},
    );
    expect(backend.events, ['700:action']);
    expect(jsonDecode(backend.data.single['payload'])['payload']['index'], 2);
    await tester.pumpWidget(const SizedBox());
    await tester.pump();
    expect(disposals, 1);
    expect(tester.takeException(), isNull);
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets(
    'native primary keeps Flutter overlays interactive and survives IME resize',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(390, 700);
      addTearDown(tester.view.reset);
      debugDefaultTargetPlatformOverride = TargetPlatform.android;
      addTearDown(() => debugDefaultTargetPlatformOverride = null);
      final backend = OfflineBackend();
      var creations = 0;
      var nativeTouches = 0;
      var overlayTaps = 0;
      final messenger = tester.binding.defaultBinaryMessenger;
      MethodChannel? bridge;
      messenger.setMockMethodCallHandler(SystemChannels.platform_views, (
        call,
      ) async {
        if (call.method == 'create') {
          creations++;
          final args = call.arguments as Map;
          expect(args['hybrid'], isTrue);
          bridge = MethodChannel('jimi/compose_primary/${args['id']}');
          messenger.setMockMethodCallHandler(bridge!, (_) async => null);
        }
        if (call.method == 'touch') nativeTouches++;
        // HC never requests the serial texture-resize round trips used by TLHC.
        expect(call.method, isNot('resize'));
        return null;
      });
      addTearDown(() {
        messenger.setMockMethodCallHandler(SystemChannels.platform_views, null);
        if (bridge != null) messenger.setMockMethodCallHandler(bridge!, null);
        backend.dispose();
      });
      final control = Control(
        id: 701,
        type: 'JimiComposePrimary',
        backend: backend,
        properties: {'model': '{"generation":"g","revision":1}'},
      );
      backend.controlsIndex.set(control.id, control);
      Widget host(double height, {required bool overlay}) =>
          ChangeNotifierProvider<FletBackend>.value(
            value: backend,
            child: MaterialApp(
              home: Align(
                alignment: Alignment.topLeft,
                child: SizedBox(
                  width: 390,
                  height: height,
                  child: Stack(
                    fit: StackFit.expand,
                    children: [
                      ControlWidget(control: control),
                      if (overlay)
                        Positioned(
                          left: 20,
                          top: 40,
                          width: 120,
                          height: 60,
                          child: GestureDetector(
                            behavior: HitTestBehavior.opaque,
                            onTap: () => overlayTaps++,
                            child: const Text('detail action'),
                          ),
                        ),
                    ],
                  ),
                ),
              ),
            ),
          );
      await tester.pumpWidget(host(700, overlay: true));
      await tester.pump();
      await tester.pump();
      await tester.tap(find.text('detail action'));
      expect(overlayTaps, 1);
      expect(nativeTouches, 0);
      // Keyboard/Flutter overlays may alter constraints, but must neither create
      // a second native tree nor send asynchronous texture resizes every frame.
      for (final height in [670.0, 620.0, 570.0, 500.0, 700.0]) {
        tester.view.viewInsets = FakeViewPadding(bottom: 700 - height);
        await tester.pumpWidget(host(height, overlay: false));
        await tester.pump();
        expect(
          tester.getSize(find.byType(AndroidViewSurface)),
          const Size(390, 700),
        );
        expect(tester.getTopLeft(find.byType(AndroidViewSurface)), Offset.zero);
      }
      expect(creations, 1);
      expect(find.byType(AndroidViewSurface), findsOneWidget);
      await tester.tapAt(const Offset(200, 200));
      await tester.pump();
      expect(nativeTouches, greaterThan(0));
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox());
      await tester.pump();
      debugDefaultTargetPlatformOverride = null;
    },
  );
}
