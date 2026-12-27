import 'dart:async';
import 'dart:typed_data';

import 'package:engine_core/engine_core.dart';
import 'package:engine_vault/engine_vault.dart';
import 'package:test/test.dart';

Future<LoginResult> _ok(Uint8List _) async => LoginResult.success;
Future<LoginResult> _reject(Uint8List _) async => LoginResult.rejected;
Future<LoginResult> _offline(Uint8List _) async => LoginResult.unavailable;
typedef _Key = (String, String, String);
Uint8List _data([int n = 3]) => Uint8List(n)..fillRange(0, n, 37);
Matcher _error(String code) =>
    throwsA(isA<VaultException>().having((e) => e.code, 'code', code));

/// Synthetic adapter. A persistent copy and the temporary transfer buffer
/// deliberately use different allocations.
class _Memory implements VaultAdapter {
  final data = <_Key, Uint8List>{};
  int calls = 0;
  Uint8List? borrowed, returned;
  Object? failure;
  Completer<Uint8List?>? deferredRead;
  Completer<void>? deferredWrite;
  _Key address(VaultRecord key) => (key.account, key.kind, key.record);
  @override
  Future<void> write(VaultRecord key, Uint8List value) async {
    calls++;
    borrowed = value;
    if (failure != null) throw failure!;
    final copy = Uint8List.fromList(value);
    if (deferredWrite != null) await deferredWrite!.future;
    data[address(key)] = copy;
  }

  @override
  Future<Uint8List?> read(VaultRecord key) async {
    calls++;
    if (deferredRead != null) return deferredRead!.future;
    final v = data[address(key)];
    return returned = v == null ? null : Uint8List.fromList(v);
  }

  @override
  Future<void> remove(VaultRecord key) async {
    calls++;
    data.remove(address(key));
  }

  @override
  Future<void> clearCredentials(String account) async {
    calls++;
    data.removeWhere(
      (k, _) => k.$1 == account && (k.$2 == 'credential' || k.$2 == 'password'),
    );
  }

  @override
  Future<void> erase(String account) async {
    calls++;
    data.removeWhere((k, _) => k.$1 == account);
  }
}

void main() {
  late EngineCore core;
  late SecureVault vault;
  late VaultAccount a, b;
  late _Memory store;
  setUp(() async {
    store = _Memory();
    core = EngineCore()..register(VaultModule(adapter: store));
    await core.start();
    vault = core.service<SecureVault>();
    a = vault.account('alpha');
    b = vault.account('beta');
  });
  tearDown(() => core.stop());

  test(
    'registration is inert, all kinds, records and accounts are isolated',
    () async {
      expect(store.calls, 0);
      for (final kind in VaultKind.values) {
        await a.write(kind, 'r', Uint8List.fromList([kind.index + 1]));
        await b.write(kind, 'r', _data());
      }
      for (final kind in VaultKind.values) {
        expect(await a.read(kind, 'r'), [kind.index + 1]);
        expect(await a.read(kind, 'other'), isNull);
      }
      await a.remove(VaultKind.groupKey, 'r');
      expect(await a.read(VaultKind.groupKey, 'r'), isNull);
      expect(await a.read(VaultKind.identityKey, 'r'), isNotNull);
      await a.erase();
      expect(store.data, hasLength(VaultKind.values.length));
      for (final kind in VaultKind.values) {
        expect(await a.read(kind, 'r'), isNull);
        expect(await b.read(kind, 'r'), _data());
      }
    },
  );

  test('only a verified manual login saves an isolated snapshot', () async {
    expect(VaultKind.values.map((k) => k.name), isNot(contains('password')));
    expect(await a.signIn(_data(), _reject), LoginResult.rejected);
    expect(await a.signIn(_data(), _offline), LoginResult.unavailable);
    expect(
      await a.signIn(_data(), (_) => throw StateError('not for logs')),
      LoginResult.unavailable,
    );
    expect(store.calls, 0);
    final gate = Completer<LoginResult>();
    final input = _data(1024);
    late Uint8List transient;
    final login = a.signIn(input, (value) {
      transient = value;
      value[0] = 1;
      return gate.future;
    });
    expect(store.calls, 0);
    input.fillRange(0, input.length, 0);
    gate.complete(LoginResult.success);
    expect(await login, LoginResult.success);
    expect(transient, everyElement(0));
    expect(store.borrowed, everyElement(0));
    expect(await a.signIn(_data(), _reject), LoginResult.rejected);
    expect(store.data[('alpha', 'password', 'login')], _data(1024));
  });

  test(
    'a new engine can auto-login once and dispose the callback buffer',
    () async {
      await a.signIn(_data(), _ok);
      await core.stop();
      core = EngineCore()..register(VaultModule(adapter: store));
      await core.start();
      vault = core.service<SecureVault>();
      var calls = 0;
      late Uint8List transient;
      Future<LoginResult> auth(Uint8List value) async {
        calls++;
        transient = value;
        return LoginResult.success;
      }

      expect(await vault.account('beta').autoLogin(auth), LoginResult.missing);
      expect(calls, 0);
      expect(await vault.account('alpha').autoLogin(auth), LoginResult.success);
      expect(calls, 1);
      expect(transient, everyElement(0));
      expect(store.returned, everyElement(0));
      expect(store.data[('alpha', 'password', 'login')], _data());
    },
  );

  test(
    'offline preserves the password, definitive rejection clears login only',
    () async {
      for (final account in [a, b]) {
        await account.signIn(_data(), _ok);
        await account.write(VaultKind.credential, 'login', _data());
        await account.write(VaultKind.credential, 'refresh', _data());
        await account.write(VaultKind.privateMessage, 'login', _data());
      }
      expect(await a.autoLogin(_offline), LoginResult.unavailable);
      expect(
        await a.autoLogin((_) async => throw StateError('redact')),
        LoginResult.unavailable,
      );
      expect(await a.autoLogin(_ok), LoginResult.success);
      expect(await a.read(VaultKind.credential, 'refresh'), _data());
      expect(await a.autoLogin(_reject), LoginResult.rejected);
      expect(await a.autoLogin(_ok), LoginResult.missing);
      expect(await a.read(VaultKind.credential, 'login'), isNull);
      expect(await a.read(VaultKind.credential, 'refresh'), isNull);
      expect(await a.read(VaultKind.privateMessage, 'login'), _data());
      expect(await b.autoLogin(_ok), LoginResult.success);
      await b.forgetPassword();
      expect(await b.autoLogin(_ok), LoginResult.missing);
      expect(await b.read(VaultKind.credential, 'login'), _data());
      await b.erase();
      expect(store.data.keys.single, ('alpha', 'privateMessage', 'login'));
    },
  );

  test(
    'logout and erase revoke late callbacks across handles, never other accounts',
    () async {
      final otherHandle = vault.account('alpha');
      await b.signIn(_data(), _ok);
      for (final revoke in [
        otherHandle.clearCredentials,
        otherHandle.erase,
        otherHandle.forgetPassword,
      ]) {
        final gate = Completer<LoginResult>();
        late Uint8List offered;
        final pending = a.signIn(_data(), (bytes) {
          offered = bytes;
          return gate.future;
        });
        await revoke();
        expect(offered, everyElement(0));
        gate.complete(LoginResult.success);
        expect(await pending, LoginResult.unavailable);
        expect(await a.autoLogin(_ok), LoginResult.missing);
        expect(await b.autoLogin(_ok), LoginResult.success);
      }
    },
  );

  test('a late rejection cannot invalidate a newer successful login', () async {
    await a.signIn(_data(), _ok);
    final started = Completer<void>(), result = Completer<LoginResult>();
    final old = a.autoLogin((_) {
      started.complete();
      return result.future;
    });
    await started.future;
    await vault.account('alpha').signIn(_data(4), _ok);
    result.complete(LoginResult.rejected);
    expect(await old, LoginResult.unavailable);
    expect(store.data[('alpha', 'password', 'login')], _data(4));
  });

  test('a pending adapter write cannot overwrite a later logout', () async {
    final gate = store.deferredWrite = Completer<void>();
    final login = a.signIn(_data(), _ok);
    await Future<void>.delayed(Duration.zero);
    expect(store.borrowed, _data());
    final logout = vault.account('alpha').clearCredentials();
    final later = a.autoLogin(_ok);
    gate.complete();
    await logout;
    expect(await login, LoginResult.unavailable);
    expect(await later, LoginResult.missing);
    expect(store.data, isEmpty);
  });

  test(
    'stop invalidates authentication and wipes pending callback buffers',
    () async {
      final gate = Completer<LoginResult>();
      late Uint8List offered;
      final login = a.signIn(_data(), (bytes) {
        offered = bytes;
        return gate.future;
      });
      await core.stop();
      expect(offered, everyElement(0));
      await expectLater(login, _error('stopped'));
      gate.complete(LoginResult.success);
      await Future<void>.delayed(Duration.zero);
      expect(store.calls, 0);
    },
  );

  test(
    'ASCII allowlist and byte limits are enforced before dispatch',
    () async {
      for (final id in [
        '',
        'a' * 129,
        'bad/name',
        'a b',
        '中文',
        'a\n',
        'a\x00',
      ]) {
        expect(() => vault.account(id), _error('invalid_account'));
        await expectLater(
          a.read(VaultKind.secret, id),
          _error('invalid_record'),
        );
        await expectLater(
          a.write(VaultKind.secret, id, _data()),
          _error('invalid_record'),
        );
        await expectLater(
          a.remove(VaultKind.secret, id),
          _error('invalid_record'),
        );
      }
      await expectLater(
        a.write(VaultKind.secret, 'r', _data(0)),
        _error('invalid_value'),
      );
      await expectLater(
        a.write(VaultKind.secret, 'r', _data(1048577)),
        _error('too_large'),
      );
      await expectLater(a.signIn(_data(0), _ok), _error('invalid_value'));
      await expectLater(a.signIn(_data(1025), _ok), _error('too_large'));
      expect(store.calls, 0);
      final id = 'Ab09._@:-'.padRight(128, 'a');
      final valid = vault.account(id);
      await valid.write(VaultKind.privateMessage, id, _data(1048576));
      expect((await valid.read(VaultKind.privateMessage, id))?.length, 1048576);
    },
  );

  test('caller owns input and result, module wipes transfer buffers', () async {
    final input = _data();
    final write = a.write(VaultKind.secret, 'r', input);
    input[0] = 1;
    await write;
    expect(input, [1, 37, 37]);
    expect(store.borrowed, everyElement(0));
    final result = (await a.read(VaultKind.secret, 'r'))!;
    expect(result, _data());
    expect(store.returned, everyElement(0));
    result[0] = 0;
    expect(await a.read(VaultKind.secret, 'r'), _data());
  });

  test('bad replies and exceptions never echo adapter contents', () async {
    store.data[('alpha', 'password', 'login')] = _data(1025);
    await expectLater(a.autoLogin(_ok), _error('invalid_response'));
    expect(store.returned, everyElement(0));
    store.failure = StateError('synthetic detail to redact');
    await expectLater(a.signIn(_data(), _ok), _error('storage_error'));
    expect(store.borrowed, everyElement(0));
    store.failure = VaultException('synthetic detail to redact');
    expect(store.failure.toString(), 'VaultException(storage_error)');
    await expectLater(
      a.write(VaultKind.secret, 'r', _data()),
      _error('storage_error'),
    );
    store.failure = VaultException('locked');
    await expectLater(a.signIn(_data(), _ok), _error('locked'));
  });

  test('stop revokes in-flight and old handles even after a restart', () async {
    final read = store.deferredRead = Completer<Uint8List?>();
    final write = store.deferredWrite = Completer<void>();
    final pendingRead = a.read(VaultKind.secret, 'r');
    final pendingWrite = a.write(VaultKind.credential, 'r', _data());
    expect(store.borrowed, _data());
    await core.stop();
    expect(store.borrowed, everyElement(0));
    await expectLater(pendingRead, _error('stopped'));
    await expectLater(pendingWrite, _error('stopped'));
    await core.start();
    final late = _data();
    read.complete(late);
    write.complete();
    await Future<void>.delayed(Duration.zero);
    expect(late, everyElement(0));
    expect(() => vault.account('old'), _error('stopped'));
    await expectLater(a.autoLogin(_ok), _error('stopped'));
    await expectLater(a.erase(), _error('stopped'));
    await expectLater(a.clearCredentials(), _error('stopped'));
    await expectLater(a.forgetPassword(), _error('stopped'));
    await expectLater(
      a.write(VaultKind.secret, 'r', _data()),
      _error('stopped'),
    );
    expect(store.calls, 2);
    store.deferredRead = null;
    final live = core.service<SecureVault>().account('alpha');
    expect(await live.read(VaultKind.secret, 'r'), isNull);
  });
}
