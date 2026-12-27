import 'dart:async';

import 'package:engine_acceptance/vault_panel.dart';
import 'package:engine_core/engine_core.dart';
import 'package:engine_vault/engine_vault.dart';
import 'package:engine_vault_android/engine_vault_android.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

const _channel = MethodChannel('wired/vault/v1');
const _a = 'wired-demo-a';
const _b = 'wired-demo-b';
const _success = '自检通过，两个演示账号已清理。';
final _run = find.byKey(const ValueKey('vault-run'));

enum _Fault {
  none,
  accountCollision,
  clearMessages,
  corruptPassword,
  skipPassword,
  keepPassword,
  writeFailure,
  eraseFailure,
  ignoreErase,
}

/// Simulate storage semantics at the platform boundary only. Never a
/// substitute for testing encryption and key management on Android.
class _Storage {
  _Storage([this.fault = _Fault.none]);
  final _Fault fault;
  final calls = <(String, String, String?)>[];
  final records = <(String, String, String), Uint8List>{};
  final erased = <String>[];
  final lengths = <int>[];
  Completer<void>? hold;

  Future<Object?> handle(MethodCall call) async {
    final args = call.arguments as Map;
    final account = args['account'] as String;
    final kind = args['kind'] as String?;
    calls.add((call.method, account, kind));
    final key = (
      fault == _Fault.accountCollision ? _a : account,
      kind ?? '',
      args['record'] as String? ?? '',
    );
    switch (call.method) {
      case 'write':
        final value = args['value'] as Uint8List;
        lengths.add(value.length);
        if (hold != null) await hold!.future;
        if (fault == _Fault.writeFailure && account == _b) {
          throw PlatformException(
            code: 'storage_error',
            message: 'never render this',
          );
        }
        if (kind == 'password' && key.$3 != 'login')
          throw PlatformException(code: 'invalid');
        if (kind == 'password' && fault == _Fault.skipPassword) return null;
        records[key] = Uint8List.fromList(value);
        if (kind == 'password' && fault == _Fault.corruptPassword) {
          records[key]![0] ^= 1;
        }
      case 'read':
        final bytes = records[key];
        return bytes == null ? null : Uint8List.fromList(bytes);
      case 'remove':
        records.remove(key);
      case 'clearCredentials':
        records.removeWhere(
          (k, _) =>
              k.$1 == account &&
              (k.$2 == 'credential' ||
                  (k.$2 == 'password' && fault != _Fault.keepPassword) ||
                  fault == _Fault.clearMessages),
        );
      case 'erase':
        erased.add(account);
        if (fault == _Fault.eraseFailure && account == _a) {
          throw PlatformException(
            code: 'storage_error',
            message: 'never render this',
          );
        }
        if (fault != _Fault.ignoreErase)
          records.removeWhere((k, _) => k.$1 == account);
      default:
        throw MissingPluginException();
    }
    return null;
  }
}

Future<SecureVault> _start(WidgetTester t, _Storage? store) async {
  t.view.devicePixelRatio = 1;
  t.view.physicalSize = const Size(320, 604);
  t.view.viewPadding = const FakeViewPadding(top: 28, bottom: 20);
  t.view.padding = const FakeViewPadding(top: 28, bottom: 20);
  addTearDown(t.view.reset);
  final messenger = t.binding.defaultBinaryMessenger;
  messenger.setMockMethodCallHandler(
    _channel,
    store?.handle ?? (_) async => throw MissingPluginException(),
  );
  addTearDown(() => messenger.setMockMethodCallHandler(_channel, null));
  final engine =
      EngineCore()..register(VaultModule(adapter: const AndroidVaultAdapter()));
  await engine.start();
  addTearDown(engine.stop);
  final vault = engine.service<SecureVault>();
  await _mount(t, vault);
  return vault;
}

Future<void> _mount(WidgetTester t, SecureVault vault) async {
  await t.pumpWidget(
    MaterialApp(home: Scaffold(body: VaultPanel(vault: vault, onBack: () {}))),
  );
  await t.pumpAndSettle();
  expect(_run.hitTestable(), findsOneWidget);
  expect(find.text('尚未运行'), findsOneWidget);
}

void main() {
  testWidgets('manual run touches only two reserved accounts and purges them', (
    t,
  ) async {
    final store = _Storage();
    await _start(t, store);
    expect(store.calls, isEmpty);
    expect(find.byType(EditableText), findsNothing);
    expect(find.byType(Checkbox), findsNothing);
    expect(find.textContaining('本机模拟登录'), findsOneWidget);
    await t.tap(_run);
    await t.pumpAndSettle();
    expect(find.text(_success), findsOneWidget);
    expect(store.calls.map((c) => c.$2).toSet(), {_a, _b});
    expect(store.calls.map((c) => c.$3).whereType<String>().toSet(), {
      'credential',
      'privateMessage',
      'groupMessage',
      'password',
    });
    expect(store.lengths, [...List.filled(6, 32), 24]);
    expect(
      store.calls.where(
        (c) => c.$3 == 'password' || c.$1 == 'clearCredentials',
      ),
      [
        ('write', _a, 'password'),
        ('read', _a, 'password'),
        ('clearCredentials', _a, null),
        ('read', _a, 'password'),
      ],
    );
    expect(store.erased, [_a, _b]);
    expect(store.records, isEmpty);
    expect(t.takeException(), isNull);
    expect(t.binding.transientCallbackCount, 0);
  });

  for (final fault in _Fault.values.skip(1)) {
    testWidgets('rejects ${fault.name} and attempts both cleanups', (t) async {
      final store = _Storage(fault);
      await _start(t, store);
      await t.tap(_run);
      await t.pumpAndSettle();
      expect(find.text(_success), findsNothing);
      expect(find.textContaining('never render this'), findsNothing);
      expect(store.erased, [_a, _b]);
      if (fault == _Fault.eraseFailure || fault == _Fault.ignoreErase) {
        expect(find.textContaining('无法确认'), findsOneWidget);
      } else {
        expect(find.textContaining('自检失败'), findsOneWidget);
        expect(store.records, isEmpty);
      }
      expect(t.takeException(), isNull);
    });
  }

  testWidgets('missing platform never falls back to a successful self-test', (
    t,
  ) async {
    await _start(t, null);
    await t.tap(_run);
    await t.pumpAndSettle();
    expect(find.textContaining('暂不可用'), findsOneWidget);
    expect(find.text(_success), findsNothing);
  });

  testWidgets('rapid taps and a reopened route share one run until cleanup', (
    t,
  ) async {
    final store = _Storage()..hold = Completer<void>();
    final vault = await _start(t, store);
    await t.tap(_run);
    await t.tap(_run);
    await t.pumpAndSettle();
    expect(find.text('自检中…'), findsOneWidget);
    expect(store.lengths, [32]);
    await t.pumpWidget(const SizedBox.shrink());
    await _mount(t, vault);
    await t.tap(_run);
    await t.pumpAndSettle();
    expect(store.lengths, [32]);
    store.hold!.complete();
    await t.pumpAndSettle();
    expect(store.erased, [_a, _b]);
    expect(store.records, isEmpty);
    expect(find.text(_success), findsOneWidget);
    expect(t.takeException(), isNull);
  });
}
