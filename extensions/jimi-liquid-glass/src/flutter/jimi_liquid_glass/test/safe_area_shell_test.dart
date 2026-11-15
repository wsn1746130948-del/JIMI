// 测试阅读说明：本文件覆盖“安全区和页面背景”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'package:flet/flet.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';

import 'flet_projection_test.dart' show OfflineBackend;

/// Exercise the real Flet layout parser: Python accepts assigning booleans to
/// LayoutControl.left/top, but Dart interprets those fields as coordinates.
class _Shell {
  _Shell(this.backend, {required bool native}) {
    root = node('JimiSceneStack', {
      'platform_primary': native,
      '_internals': {'host_positioned': true},
    });
    final scene = node('Container', {
      'left': 0.0,
      'top': 0.0,
      'right': 0.0,
      'bottom': 0.0,
    }, root);
    final layers = node('Stack', {
      'fit': 'expand',
      '_internals': {'host_positioned': true},
    }, scene);
    safe = node('SafeArea', {'expand': true}, layers);
    final content = node('Stack', {'fit': 'expand'}, safe);
    final host = node('Container', {'expand': true}, content);
    final page = node(native ? 'JimiComposePrimary' : 'Container', {
      'expand': true,
      if (native) 'model': '{"generation":"shell","revision":1}',
      if (!native) 'bgcolor': '#123456',
      'key': 'primary-surface',
    }, host);
    if (native) {
      final legacy = node('Stack', {'expand': true}, page);
      final label = node('Text', {'value': 'retained legacy'}, legacy);
      legacy.properties['controls'] = [label];
      page.properties['legacy_content'] = legacy;
    }
    host.properties['content'] = page;
    content.properties['controls'] = [host];
    safe.properties['content'] = content;
    layers.properties['controls'] = [safe];
    scene.properties['content'] = layers;
    root.properties['controls'] = [scene];
  }

  final OfflineBackend backend;
  late final Control root;
  late final Control safe;
  int _id = 900;

  Control node(
    String type,
    Map<String, dynamic> properties, [
    Control? parent,
  ]) {
    final control = Control(
      id: _id++,
      type: type,
      properties: properties,
      backend: backend,
      parent: parent,
    );
    backend.controlsIndex.set(control.id, control);
    return control;
  }

  void avoid(bool value) => safe.updateProperties(
    {
      for (final side in ['left', 'top', 'right', 'bottom'])
        'avoid_intrusions_$side': value,
    },
    python: false,
    notify: true,
  );

  Widget widget() => ChangeNotifierProvider<FletBackend>.value(
    value: backend,
    child: MaterialApp(
      home: MediaQuery(
        data: const MediaQueryData(
          size: Size(390, 844),
          padding: EdgeInsets.fromLTRB(4, 24, 6, 20),
          viewPadding: EdgeInsets.fromLTRB(4, 24, 6, 20),
        ),
        child: ControlWidget(control: root),
      ),
    ),
  );
}

void main() {
  testWidgets('boolean positional fields reproduce the release blank screen', (
    tester,
  ) async {
    final backend = OfflineBackend();
    final shell = _Shell(backend, native: false);
    // This was the pre-fix Python payload. Even false is an invalid coordinate.
    shell.safe.properties['left'] = false;
    await tester.pumpWidget(shell.widget());
    final error = tester.takeException();
    expect(error, isA<TypeError>());
    expect(
      error.toString(),
      contains("'bool' is not a subtype of type 'double?'"),
    );
    expect(find.byType(ErrorWidget), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    backend.dispose();
  });

  testWidgets(
    'retained native shell changes safe insets without replacing view',
    (tester) async {
      debugDefaultTargetPlatformOverride = TargetPlatform.android;
      addTearDown(() => debugDefaultTargetPlatformOverride = null);
      await tester.binding.setSurfaceSize(const Size(390, 844));
      addTearDown(() => tester.binding.setSurfaceSize(null));
      final messenger = tester.binding.defaultBinaryMessenger;
      final bridges = <MethodChannel>[];
      var creations = 0;
      messenger.setMockMethodCallHandler(SystemChannels.platform_views, (
        call,
      ) async {
        final args = call.arguments as Map;
        if (call.method == 'create') {
          creations++;
          expect(args['viewType'], 'jimi/compose_primary');
          final bridge = MethodChannel('jimi/compose_primary/${args['id']}');
          bridges.add(bridge);
          messenger.setMockMethodCallHandler(bridge, (_) async => null);
          return 1;
        }
        if (call.method == 'resize') {
          return {'width': args['width'], 'height': args['height']};
        }
        return null;
      });
      addTearDown(() {
        messenger.setMockMethodCallHandler(SystemChannels.platform_views, null);
        for (final bridge in bridges) {
          messenger.setMockMethodCallHandler(bridge, null);
        }
      });
      final backend = OfflineBackend();
      final shell = _Shell(backend, native: true);
      shell.avoid(false);
      await tester.pumpWidget(shell.widget());
      await tester.pump();
      await tester.pump();
      expect(tester.takeException(), isNull);
      expect(creations, 1);
      expect(
        tester.getRect(find.byType(PlatformViewLink)),
        const Rect.fromLTWH(0, 0, 390, 844),
      );
      expect(find.text('retained legacy'), findsNothing);
      expect(find.text('retained legacy', skipOffstage: false), findsOneWidget);

      // Same retained SafeArea, switched back to Flutter-owned inset handling.
      for (final avoid in [true, false, true, false]) {
        shell.avoid(avoid);
        await tester.pump();
        await tester.pump();
        expect(tester.takeException(), isNull);
        expect(
          tester.getRect(find.byType(PlatformViewLink)),
          avoid
              ? const Rect.fromLTWH(4, 24, 380, 800)
              : const Rect.fromLTWH(0, 0, 390, 844),
        );
        expect(
          creations,
          1,
          reason: 'A safe-area change must retain the native renderer',
        );
      }
      await tester.pumpWidget(const SizedBox());
      await tester.pump();
      expect(tester.takeException(), isNull);
      backend.dispose();
      debugDefaultTargetPlatformOverride = null;
    },
  );
}
