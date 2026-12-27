import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_core/engine_core.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

const _channel = MethodChannel('wired/vault/v1');
const _password = ('password', 'login');
const _proof = ('credential', 'demo-verifier');
final _open = find.byKey(const ValueKey('open-vault'));
final _action = find.byKey(const ValueKey('login-action'));

/// Retain only simulated Android storage across fresh application trees.
/// Logs contain operation names, never the generated password or verifier.
class _DemoStorage {
  final records = <(String, String), Uint8List>{};
  final operations = <String>[];
  final accounts = <String>{};

  Future<Object?> handle(MethodCall call) async {
    final args = call.arguments as Map;
    accounts.add(args['account'] as String);
    if (call.method == 'clearCredentials') {
      operations.add(call.method);
      records.clear();
      return null;
    }
    final key = (args['kind'] as String, args['record'] as String);
    operations.add('${call.method} ${key.$1}');
    if (call.method == 'write') {
      records[key] = Uint8List.fromList(args['value'] as Uint8List);
      return null;
    }
    if (call.method != 'read') throw MissingPluginException();
    final bytes = records[key];
    return bytes == null ? null : Uint8List.fromList(bytes);
  }
}

Future<void> _boot(WidgetTester t) async {
  // A widget harness has no Android Activity to dispatch the foreground event.
  t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
  await app.main();
  await t.pumpAndSettle();
  expect(_open.hitTestable(), findsOneWidget);
  expect(_action, findsNothing);
}

Future<void> _unmount(WidgetTester t) async {
  final engine =
      t.widget<app.AcceptanceHost>(find.byType(app.AcceptanceHost)).engine;
  await t.pumpWidget(const SizedBox.shrink());
  await t.pumpAndSettle();
  expect(engine.state, EngineState.idle);
}

Future<void> _viewStatus(WidgetTester t, String status) async {
  await t.tap(_open);
  await t.pumpAndSettle();
  await t.ensureVisible(_action);
  await t.pumpAndSettle();
  expect(_action.hitTestable(), findsOneWidget);
  expect(
    t.widget<Text>(find.byKey(const ValueKey('login-status'))).data,
    status,
  );
}

void main() {
  for (final invalid in [false, true]) {
    testWidgets(
      invalid
          ? 'rejected verifier clears the saved demo login on boot'
          : 'real entry restores before navigation and honors logout on the next boot',
      (t) async {
        t.view.devicePixelRatio = 1;
        t.view.physicalSize =
            invalid ? const Size(320, 604) : const Size(390, 820);
        t.view.viewPadding = const FakeViewPadding(top: 28, bottom: 20);
        t.view.padding = const FakeViewPadding(top: 28, bottom: 20);
        addTearDown(t.view.reset);
        final store = _DemoStorage();
        final messenger = t.binding.defaultBinaryMessenger;
        messenger.setMockMethodCallHandler(_channel, store.handle);
        addTearDown(() => messenger.setMockMethodCallHandler(_channel, null));
        await _boot(t);
        await _viewStatus(t, '未登录');
        expect(store.operations, ['read password']);
        expect(store.records, isEmpty);
        expect(find.byType(EditableText), findsNothing);
        await t.tap(_action);
        await t.pumpAndSettle();
        expect(find.text('已登录 · 密码已自动加密保存'), findsOneWidget);
        expect(store.operations, [
          'read password',
          'write password',
          'write credential',
        ]);
        expect(store.records.keys.toSet(), {_password, _proof});
        await _unmount(t);

        if (invalid) store.records[_proof]![0] ^= 1;
        store.operations.clear();
        await _boot(t);
        // Both reads and verification are complete without any input on this boot.
        expect(store.operations, [
          'read password',
          'read credential',
          if (invalid) 'clearCredentials',
        ]);
        if (invalid) {
          await _viewStatus(t, '未登录');
        } else {
          await _viewStatus(t, '本次启动已自动登录');
          expect(find.text('退出模拟账号'), findsOneWidget);
          await t.tap(_action);
          await t.pumpAndSettle();
          expect(find.text('未登录'), findsOneWidget);
        }
        expect(store.operations, [
          'read password',
          'read credential',
          'clearCredentials',
        ]);
        expect(store.records, isEmpty);
        await _unmount(t);

        store.operations.clear();
        await _boot(t);
        await _viewStatus(t, '未登录');
        expect(store.operations, ['read password']);
        expect(store.accounts, {'wired-demo-restart'});
        expect(store.records, isEmpty);
        await _unmount(t);
        expect(t.takeException(), isNull);
      },
    );
  }
}
