import 'dart:convert';
import 'package:flet/flet.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:jimi_liquid_glass/src/compose_primary.dart';
import 'package:jimi_liquid_glass/src/scene_stack.dart';
import 'package:jimi_liquid_glass/src/scene_snapshot.dart';
import 'flet_projection_test.dart' show OfflineBackend;

void main() {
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

  testWidgets('native model and actions cross a single per-view channel', (
    tester,
  ) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    final backend = OfflineBackend();
    final sent = <String>[];
    MethodChannel? bridge;
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(SystemChannels.platform_views, (
      call,
    ) async {
      if (call.method == 'create') {
        final args = call.arguments as Map;
        expect(args['viewType'], 'jimi/compose_primary');
        bridge = MethodChannel('jimi/compose_primary/${args['id']}');
        messenger.setMockMethodCallHandler(bridge!, (call) async {
          if (call.method == 'model') sent.add(call.arguments as String);
          return null;
        });
        return 1;
      }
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
    expect(tester.takeException(), isNull);
    debugDefaultTargetPlatformOverride = null;
  });
}
