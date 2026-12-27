// 测试阅读说明：本文件覆盖“native_browser_test”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/native_browser.dart';

const channel = MethodChannel('jimi/liquid_glass/performance');
const arguments = {
  'url': 'https://example.invalid/?q=test',
  'query': 'test',
  'dark': false,
  'bgcolor': '#FFFFFF',
  'accent': '#0088FF',
  'text_color': '#15171B',
};

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final calls = <MethodCall>[];
  setUp(() {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    calls.clear();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, (call) async {
          calls.add(call);
          return switch (call.method) {
            'nativeBrowserSupported' => true,
            'openNativeBrowser' => {'opened': true, 'session_id': 'session-1'},
            'nativeBrowserState' => {'open': true},
            _ => null,
          };
        });
  });
  tearDown(() {
    debugDefaultTargetPlatformOverride = null;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(channel, null);
  });

  test(
    'launch/state/close carries only matching lifecycle session information',
    () async {
      final bridge = NativeBrowserBridge();
      expect(await bridge.open(arguments), {
        'opened': true,
        'session_id': 'session-1',
      });
      expect(calls[1].arguments, arguments);
      expect(await bridge.state({'session_id': 'session-1'}), {'open': true});
      await bridge.close({'session_id': 'session-1'});
      expect(calls.last.method, 'closeNativeBrowser');
      expect(calls.last.arguments, {'session_id': 'session-1'});
      final before = calls.length;
      bridge.dispose();
      expect(calls.length, before);
    },
  );

  test(
    'unsupported legacy/desktop clients never report native Activity support',
    () async {
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      expect(await nativeBrowserSupported(), false);
      expect(calls, isEmpty);
      debugDefaultTargetPlatformOverride = TargetPlatform.android;
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(
            channel,
            (_) async => throw MissingPluginException(),
          );
      expect(await nativeBrowserSupported(), false);
      await expectLater(
        NativeBrowserBridge().open(arguments),
        throwsUnsupportedError,
      );
    },
  );

  test(
    'launch errors cross Flet as fixed codes without native private data',
    () async {
      final messenger =
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      for (final code in [
        'native_browser_activity_missing',
        'unknown_private_reason',
      ]) {
        messenger.setMockMethodCallHandler(channel, (call) async {
          calls.add(call);
          if (call.method == 'nativeBrowserSupported') return true;
          throw PlatformException(
            code: code,
            message: 'private query',
            details: 'private URL',
          );
        });
        final bridge = NativeBrowserBridge();
        expect(await bridge.open(arguments), {
          'opened': false,
          'error_code': code == 'native_browser_activity_missing'
              ? code
              : 'native_browser_launch_failed',
        });
        final before = calls.length;
        bridge.dispose();
        expect(calls.length, before);
      }
    },
  );

  test(
    'new logical launch forwards a validated client request token',
    () async {
      final bridge = NativeBrowserBridge();
      final token = 'a' * 32;
      await bridge.open({...arguments, 'client_request_id': token});
      expect(calls[1].arguments['client_request_id'], token);
      for (final invalid in ['', 'A' * 32, 'x' * 32, 12]) {
        final before = calls.length;
        await expectLater(
          bridge.open({...arguments, 'client_request_id': invalid}),
          throwsArgumentError,
        );
        expect(calls.length, before);
      }
      await bridge.close({'session_id': 'session-1'});
      bridge.dispose();
    },
  );

  test('a cancelled token cannot dispatch a later native open', () async {
    final bridge = NativeBrowserBridge();
    final request = 'b' * 32;
    await bridge.cancelRequest({'client_request_id': request});
    expect(calls.single.method, 'cancelNativeBrowserRequest');
    expect(calls.single.arguments, {'client_request_id': request});
    await expectLater(
      bridge.open({...arguments, 'client_request_id': request}),
      throwsStateError,
    );
    expect(calls.any((call) => call.method == 'openNativeBrowser'), false);
    await expectLater(
      bridge.cancelRequest({'client_request_id': ''}),
      throwsArgumentError,
    );
    bridge.dispose();
  });

  test(
    'cancel during launch closes only its late session, not a newer session',
    () async {
      final late = Completer<dynamic>();
      final oldRequest = 'c' * 32;
      final newRequest = 'd' * 32;
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(channel, (call) async {
            calls.add(call);
            if (call.method == 'nativeBrowserSupported') return true;
            if (call.method == 'openNativeBrowser') {
              return call.arguments['client_request_id'] == oldRequest
                  ? late.future
                  : {'opened': true, 'session_id': 'new-session'};
            }
            return null;
          });
      final bridge = NativeBrowserBridge();
      final old = bridge.open({...arguments, 'client_request_id': oldRequest});
      final expected = expectLater(old, throwsStateError);
      while (!calls.any((call) => call.method == 'openNativeBrowser')) {
        await Future<void>.delayed(Duration.zero);
      }
      await bridge.cancelRequest({'client_request_id': oldRequest});
      await bridge.open({...arguments, 'client_request_id': newRequest});
      late.complete({'opened': true, 'session_id': 'old-session'});
      await expected;
      expect(calls.last.method, 'closeNativeBrowser');
      expect(calls.last.arguments, {'session_id': 'old-session'});
      bridge.dispose();
      await Future<void>.delayed(Duration.zero);
      expect(calls.last.arguments, {'session_id': 'new-session'});
    },
  );

  test(
    'disposing while a token launch is pending cancels that request too',
    () async {
      final late = Completer<dynamic>();
      final request = 'e' * 32;
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(channel, (call) async {
            calls.add(call);
            if (call.method == 'nativeBrowserSupported') return true;
            if (call.method == 'openNativeBrowser') return late.future;
            return null;
          });
      final bridge = NativeBrowserBridge();
      final opening = bridge.open({...arguments, 'client_request_id': request});
      final expected = expectLater(opening, throwsStateError);
      while (!calls.any((call) => call.method == 'openNativeBrowser')) {
        await Future<void>.delayed(Duration.zero);
      }
      bridge.dispose();
      await Future<void>.delayed(Duration.zero);
      expect(calls.last.method, 'cancelNativeBrowserRequest');
      expect(calls.last.arguments, {'client_request_id': request});
      late.complete({'opened': true, 'session_id': 'late-owned'});
      await expected;
      expect(calls.last.arguments, {'session_id': 'late-owned'});
    },
  );

  test(
    'rejects unsafe URLs and untyped arguments before any native call',
    () async {
      final bridge = NativeBrowserBridge();
      for (final url in [
        'javascript:alert(1)',
        'file:///private',
        'https://u:p@example.invalid',
        'https://example.invalid\\@evil.invalid',
        'https://example.invalid\n',
      ]) {
        await expectLater(
          bridge.open({...arguments, 'url': url}),
          throwsArgumentError,
        );
      }
      for (final invalid in [
        {'dark': 1},
        {'query': false},
        {'accent': 'blue'},
      ]) {
        await expectLater(
          bridge.open({...arguments, ...invalid}),
          throwsArgumentError,
        );
      }
      await expectLater(bridge.state({'session_id': ''}), throwsArgumentError);
      await expectLater(bridge.close({'session_id': 10}), throwsArgumentError);
      expect(calls, isEmpty);
    },
  );

  test(
    'disposing while launch is in flight closes precisely the late session',
    () async {
      final launched = Completer<dynamic>();
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(channel, (call) async {
            calls.add(call);
            if (call.method == 'nativeBrowserSupported') return true;
            if (call.method == 'openNativeBrowser') return launched.future;
            return null;
          });
      final bridge = NativeBrowserBridge();
      final opening = bridge.open(arguments);
      final expected = expectLater(opening, throwsStateError);
      while (!calls.any((call) => call.method == 'openNativeBrowser')) {
        await Future<void>.delayed(Duration.zero);
      }
      bridge.dispose();
      launched.complete({'opened': true, 'session_id': 'late-session'});
      await expected;
      expect(calls.last.method, 'closeNativeBrowser');
      expect(calls.last.arguments, {'session_id': 'late-session'});
    },
  );

  test(
    'malformed lifecycle is rejected and dispose releases the owned session',
    () async {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(channel, (call) async {
            calls.add(call);
            if (call.method == 'nativeBrowserSupported') return true;
            if (call.method == 'openNativeBrowser')
              return {'opened': true, 'session_id': 'owned'};
            if (call.method == 'nativeBrowserState') return {'open': 'yes'};
            return null;
          });
      final bridge = NativeBrowserBridge();
      await bridge.open(arguments);
      await expectLater(
        bridge.state({'session_id': 'owned'}),
        throwsStateError,
      );
      bridge.dispose();
      await Future<void>.delayed(Duration.zero);
      expect(calls.last.method, 'closeNativeBrowser');
      expect(calls.last.arguments, {'session_id': 'owned'});
      expect(await bridge.state({'session_id': 'owned'}), {'open': false});
    },
  );
}
