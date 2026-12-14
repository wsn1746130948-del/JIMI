import 'dart:async';

import 'package:engine_core/engine_core.dart';
import 'package:engine_vault/engine_vault.dart';
import 'package:engine_vault_android/engine_vault_android.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

Future<LoginResult> _ok(Uint8List _) async => LoginResult.success;

Matcher _error(String code) =>
    throwsA(isA<VaultException>().having((e) => e.code, 'code', code));

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  const adapter = AndroidVaultAdapter();
  const accountId = 'synthetic.a';
  const address = {'account': accountId, 'kind': 'password', 'record': 'login'};
  final bytes = Uint8List.fromList([2, 5, 8]);
  final calls = <MethodCall>[];
  late EngineCore core;
  late VaultAccount account;
  late Future<Object?> Function(MethodCall) handle;

  setUp(() async {
    calls.clear();
    handle = (call) async => call.method == 'read' ? bytes : null;
    messenger.setMockMethodCallHandler(adapter.channel, (call) {
      calls.add(call);
      return handle(call);
    });
    core = EngineCore()..register(VaultModule(adapter: adapter));
    await core.start();
    account = core.service<SecureVault>().account(accountId);
  });
  tearDown(() async {
    await core.stop();
    messenger.setMockMethodCallHandler(adapter.channel, null);
  });

  // Engine replies arrive as unmodifiable ByteData. A mock method handler
  // re-encodes mutable envelopes, so inject a raw native-shaped reply instead.
  void useReadOnlyEnvelope() {
    messenger.setMockMessageHandler(adapter.channel.name, (message) async {
      final call = adapter.channel.codec.decodeMethodCall(message);
      expect(call.method, 'read');
      return adapter.channel.codec
          .encodeSuccessEnvelope(bytes)
          .asUnmodifiableView();
    });
  }

  test(
    'read accepts a read-only native envelope and returns owned bytes',
    () async {
      useReadOnlyEnvelope();
      final value = await account.read(VaultKind.privateMessage, 'r1');
      expect(value, bytes);
      value!.fillRange(0, value.length, 0);
      expect(value, everyElement(0));
    },
  );

  test('autoLogin wipes its own copy of a read-only native envelope', () async {
    useReadOnlyEnvelope();
    late Uint8List offered;
    final result = await account.autoLogin((value) async {
      offered = value;
      expect(value, bytes);
      return LoginResult.success;
    });
    expect(result, LoginResult.success);
    expect(offered, everyElement(0));
  });

  test('v1 uses exact type names and delivers only required fields', () async {
    expect(adapter.channel.name, 'wired/vault/v1');
    expect(calls, isEmpty);
    const wire = [
      'credential',
      'identityKey',
      'privateSession',
      'privateMessage',
      'groupKey',
      'groupSession',
      'groupMessage',
      'attachmentKey',
      'secret',
    ];
    expect(VaultKind.values, hasLength(wire.length));
    for (final kind in VaultKind.values) {
      final args = {
        'account': accountId,
        'kind': wire[kind.index],
        'record': 'r1',
      };
      await account.write(kind, 'r1', bytes);
      expect(calls.last.method, 'write');
      expect(calls.last.arguments, {...args, 'value': bytes});
      expect(calls.last.arguments['value'], isA<Uint8List>());
      expect(await account.read(kind, 'r1'), bytes);
      expect(calls.last.method, 'read');
      expect(calls.last.arguments, args);
      await account.remove(kind, 'r1');
      expect(calls.last.method, 'remove');
      expect(calls.last.arguments, args);
    }
    await account.clearCredentials();
    expect(calls.last.method, 'clearCredentials');
    expect(calls.last.arguments, {'account': accountId});
    await account.erase();
    expect(calls.last.method, 'erase');
    expect(calls.last.arguments, {'account': accountId});
  });

  test(
    'verified login automatically saves, subsequent attempts use the password slot',
    () async {
      expect(
        await account.signIn(bytes, (_) async => LoginResult.rejected),
        LoginResult.rejected,
      );
      expect(calls, isEmpty);
      expect(await account.signIn(bytes, _ok), LoginResult.success);
      expect(calls.single.arguments, {...address, 'value': bytes});
      late Uint8List observed;
      expect(
        await account.autoLogin((input) async {
          observed = input;
          return LoginResult.success;
        }),
        LoginResult.success,
      );
      expect(observed, everyElement(0));
      expect(await account.autoLogin(_ok), LoginResult.success);
      await account.forgetPassword();
      expect(calls.map((c) => c.method), ['write', 'read', 'read', 'remove']);
      for (final call in calls.skip(1)) {
        expect(call.arguments, address);
      }
    },
  );

  test(
    'rejection clears all login records, callback errors leave them intact',
    () async {
      expect(
        await account.autoLogin((_) => throw StateError('redact')),
        LoginResult.unavailable,
      );
      expect(
        await account.autoLogin((_) async => LoginResult.rejected),
        LoginResult.rejected,
      );
      expect(calls.map((c) => c.method), ['read', 'read', 'clearCredentials']);
      expect(calls.last.arguments, {'account': accountId});
    },
  );

  test(
    'authentication and storage errors preserve only allowlisted codes',
    () async {
      const native = [
        'invalid',
        'too_large',
        'key_lost',
        'corrupt',
        'storage_error',
        'unavailable',
        'locked',
        'auth_required',
        'auth_cancelled',
        'no_screen_lock',
        'busy',
        'not_foreground',
      ];
      for (final code in [...native, 'stopped', 'unexpected:synthetic-data']) {
        handle =
            (_) async =>
                throw PlatformException(
                  code: code,
                  message: 'synthetic-detail',
                  details: {'data': bytes},
                );
        final expected = native.contains(code) ? code : 'storage_error';
        await expectLater(
          account.autoLogin(_ok),
          throwsA(
            isA<VaultException>().having(
              (e) => e.toString(),
              'sanitized',
              'VaultException($expected)',
            ),
          ),
        );
      }
      messenger.setMockMethodCallHandler(adapter.channel, null);
      await expectLater(account.autoLogin(_ok), _error('unavailable'));
      await expectLater(account.signIn(bytes, _ok), _error('unavailable'));
    },
  );

  test(
    'a missing record is distinct from malformed platform replies',
    () async {
      handle = (_) async => null;
      expect(await account.autoLogin(_ok), LoginResult.missing);
      for (final malformed in <Object>[
        'synthetic',
        [1, 2],
        Uint8List(0),
        Uint8List(1025),
      ]) {
        handle = (_) async => malformed;
        await expectLater(account.autoLogin(_ok), _error('invalid_response'));
      }
      handle = (_) async => bytes;
      await expectLater(account.erase(), _error('invalid_response'));
    },
  );

  test(
    'late platform read cannot restart automatic login after teardown',
    () async {
      final read = Completer<Object?>();
      handle = (_) => read.future;
      final pending = account.autoLogin(_ok);
      expect(calls.single.method, 'read');
      await core.stop();
      await expectLater(pending, _error('stopped'));
      read.complete(bytes);
      await Future<void>.delayed(Duration.zero);
      await expectLater(account.autoLogin(_ok), _error('stopped'));
      expect(calls, hasLength(1));
    },
  );
}
