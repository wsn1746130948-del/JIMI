// 测试阅读说明：本文件覆盖“内嵌浏览器打开关闭与搜索”的回归场景。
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
import 'package:jimi_liquid_glass/src/embedded_browser.dart';
import 'flet_projection_test.dart' show OfflineBackend;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('optional WebView support is bounded and independent of glass', (
    tester,
  ) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    addTearDown(() => debugDefaultTargetPlatformOverride = null);
    const channel = MethodChannel('jimi/liquid_glass/performance');
    final messenger = tester.binding.defaultBinaryMessenger;
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
    messenger.setMockMethodCallHandler(channel, (_) async => true);
    expect(await embeddedBrowserSupported(), isTrue);
    messenger.setMockMethodCallHandler(
      channel,
      (_) async => throw MissingPluginException(),
    );
    expect(await embeddedBrowserSupported(), isFalse);
    messenger.setMockMethodCallHandler(
      channel,
      (_) => Completer<dynamic>().future,
    );
    final support = embeddedBrowserSupported();
    await tester.pump(const Duration(milliseconds: 501));
    expect(await support, isFalse);
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    expect(await embeddedBrowserSupported(), isFalse);
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets(
    'browser sends configuration and forwards only valid native state',
    (tester) async {
      final fixture = BrowserFixture(tester);
      await fixture.mount();
      expect(
        fixture.calls.where((call) => call.method == 'configure').length,
        1,
      );
      final config = fixture.calls.first.arguments as Map;
      expect(config['url'], fixture.url);
      expect(config['active'], true);
      expect(config['bgcolor'], '#FFFFFF');
      await fixture.incoming('not-json');
      await fixture.incoming('{"url":"https://example.com"}');
      expect(fixture.backend.events, isEmpty);
      await fixture.incoming(
        jsonEncode({
          'url': fixture.url,
          'title': '搜索',
          'progress': .5,
          'can_go_back': false,
          'error': '',
        }),
      );
      expect(fixture.backend.events, ['930:state']);
      expect(jsonDecode(fixture.backend.data.single['payload'])['title'], '搜索');
      await fixture.incoming(
        jsonEncode({
          'url': fixture.url,
          'title': '搜索',
          'progress': 1.0,
          'can_go_back': false,
          'error': '',
          'toolbar_hidden': true,
        }),
      );
      expect(
        jsonDecode(fixture.backend.data.last['payload'])['toolbar_hidden'],
        true,
      );
      await fixture.incoming(
        jsonEncode({
          'url': fixture.url,
          'title': '搜索',
          'progress': 1.0,
          'can_go_back': false,
          'error': '',
          'toolbar_hidden': 'unsafe',
        }),
      );
      expect(fixture.backend.events.length, 2);
      await fixture.dispose();
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'history back and explicit navigation use their per-view native channel',
    (tester) async {
      final fixture = BrowserFixture(tester);
      await fixture.mount();
      expect(
        await fixture.control.invokeMethod(
          'go_back',
          {},
          const Duration(seconds: 6),
        ),
        true,
      );
      await fixture.control.invokeMethod('navigate', {
        'url': 'https://example.com/next',
      }, const Duration(seconds: 6));
      expect(fixture.calls.last.method, 'navigate');
      expect(
        (fixture.calls.last.arguments as Map)['url'],
        'https://example.com/next',
      );
      await expectLater(
        fixture.control.invokeMethod('navigate', {
          'url': 42,
        }, const Duration(seconds: 6)),
        throwsArgumentError,
      );
      await fixture.control.invokeMethod(
        'reload',
        {},
        const Duration(seconds: 6),
      );
      await fixture.control.invokeMethod(
        'stop',
        {},
        const Duration(seconds: 6),
      );
      await fixture.control.invokeMethod(
        'show_toolbar',
        {},
        const Duration(seconds: 6),
      );
      expect(fixture.calls.map((call) => call.method), [
        'configure',
        'go_back',
        'navigate',
        'reload',
        'stop',
        'show_toolbar',
      ]);
      await fixture.dispose();
    },
  );

  testWidgets(
    'background and hidden secondary pages pause without replaying navigation',
    (tester) async {
      final fixture = BrowserFixture(tester);
      await fixture.mount();
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      await tester.pump();
      expect((fixture.calls.last.arguments as Map)['active'], false);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await tester.pump();
      expect((fixture.calls.last.arguments as Map)['active'], true);
      await fixture.draw(visible: false);
      expect((fixture.calls.last.arguments as Map)['active'], false);
      await fixture.draw();
      expect((fixture.calls.last.arguments as Map)['active'], true);
      // Configure changes state only; the native layer preserves its own history.
      expect(fixture.calls.every((call) => call.method == 'configure'), true);
      expect(
        fixture.calls.map((call) => (call.arguments as Map)['url']).toSet(),
        {fixture.url},
      );
      await fixture.dispose();
    },
  );

  testWidgets(
    'a stalled configure becomes a recoverable error instead of holding the view forever',
    (tester) async {
      final fixture = BrowserFixture(tester, stallConfigure: true);
      await fixture.mount();
      await tester.pump(const Duration(seconds: 4));
      expect(fixture.backend.events, ['930:state']);
      expect(
        jsonDecode(fixture.backend.data.single['payload'])['error'],
        contains('重试'),
      );
      fixture.stallConfigure = false;
      expect(
        await fixture.control.invokeMethod(
          'go_back',
          {},
          const Duration(seconds: 6),
        ),
        true,
      );
      fixture.control.updateProperties(
        {'dark': true},
        python: false,
        notify: true,
      );
      await tester.pump();
      await tester.pump();
      expect((fixture.calls.last.arguments as Map)['dark'], true);
      await fixture.dispose();
      expect(tester.takeException(), isNull);
    },
  );
}

class BrowserFixture {
  BrowserFixture(this.tester, {this.stallConfigure = false}) {
    control = Control(
      id: 930,
      type: 'JimiEmbeddedBrowser',
      backend: backend,
      properties: {
        'url': url,
        'dark': false,
        'bgcolor': '#FFFFFF',
        'on_state': true,
      },
    );
    backend.controlsIndex.set(control.id, control);
  }
  final WidgetTester tester;
  final backend = OfflineBackend();
  late final Control control;
  final calls = <MethodCall>[];
  final url = 'https://www.baidu.com/s?wd=JIMI';
  MethodChannel? bridge;
  bool stallConfigure;

  Future<void> mount() async {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    final messenger = tester.binding.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(SystemChannels.platform_views, (
      call,
    ) async {
      if (call.method == 'create') {
        final args = call.arguments as Map;
        expect(args['viewType'], 'jimi/embedded_browser');
        bridge = MethodChannel('jimi/embedded_browser/${args['id']}');
        messenger.setMockMethodCallHandler(bridge!, (call) async {
          calls.add(call);
          if (call.method == 'configure' && stallConfigure)
            return Completer<dynamic>().future;
          return call.method == 'go_back' ? true : null;
        });
        return 1;
      }
      if (call.method == 'resize') return {'width': 390.0, 'height': 700.0};
      return null;
    });
    addTearDown(() {
      messenger.setMockMethodCallHandler(SystemChannels.platform_views, null);
      if (bridge != null) messenger.setMockMethodCallHandler(bridge!, null);
      debugDefaultTargetPlatformOverride = null;
      backend.dispose();
    });
    await draw();
    expect(bridge, isNotNull);
  }

  Future<void> draw({bool visible = true}) async {
    await tester.pumpWidget(
      ChangeNotifierProvider<FletBackend>.value(
        value: backend,
        child: MaterialApp(
          home: TickerMode(
            enabled: visible,
            child: ControlWidget(control: control),
          ),
        ),
      ),
    );
    await tester.pump();
    await tester.pump();
  }

  Future<void> incoming(String data) async {
    await tester.binding.defaultBinaryMessenger.handlePlatformMessage(
      bridge!.name,
      const StandardMethodCodec().encodeMethodCall(MethodCall('state', data)),
      (_) {},
    );
  }

  Future<void> dispose() async {
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
    debugDefaultTargetPlatformOverride = null;
  }
}
