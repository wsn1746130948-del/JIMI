/// Account-scoped secrets. The trusted platform adapter owns encryption,
/// persistent storage and unlocked-device access controls.
library;

import 'dart:async';
import 'dart:typed_data';

import 'package:engine_core/engine_core.dart';

enum LoginResult { success, rejected, unavailable, missing }

/// A trusted host callback. Use the borrowed bytes only during this call.
/// Only a definitive invalid-login response should return rejected.
typedef Authenticate = Future<LoginResult> Function(Uint8List password);

/// Passwords deliberately have no general-purpose kind.
enum VaultKind {
  credential('credential'),
  identityKey('identityKey'),
  privateSession('privateSession'),
  privateMessage('privateMessage'),
  groupKey('groupKey'),
  groupSession('groupSession'),
  groupMessage('groupMessage'),
  attachmentKey('attachmentKey'),
  secret('secret');

  const VaultKind(this._wire);
  final String _wire;
}

/// Only fixed codes cross this boundary. Never retain native messages, details,
/// account IDs, record IDs or untrusted exception text.
final class VaultException implements Exception {
  VaultException(String code)
    : code = _allowed.contains(code) ? code : 'storage_error';

  VaultException.platform(String code)
    : code = _native.contains(code) ? code : 'storage_error';

  static const _native = {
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
  };
  static const _allowed = {
    ..._native,
    'stopped',
    'invalid_account',
    'invalid_record',
    'invalid_value',
    'invalid_response',
  };
  final String code;
  @override
  String toString() => 'VaultException($code)';
}

abstract interface class SecureVault {
  VaultAccount account(String accountId);
}

abstract interface class VaultAccount {
  /// The caller retains its own input. Clear it after use.
  Future<void> write(VaultKind kind, String recordId, Uint8List value);

  /// Returns a fresh caller-owned buffer. Clear it as soon as it is consumed.
  Future<Uint8List?> read(VaultKind kind, String recordId);
  Future<void> remove(VaultKind kind, String recordId);

  /// Verify first. Only a successful manual login replaces the saved password.
  Future<LoginResult> signIn(Uint8List password, Authenticate authenticate);

  /// Provide the saved password once to a trusted authenticator. A definitive
  /// rejection revokes the login, temporary unavailability preserves it.
  Future<LoginResult> autoLogin(Authenticate authenticate);
  Future<void> forgetPassword();

  /// Remove just the saved password and every login credential.
  Future<void> clearCredentials();

  /// Remove all records for this account, including message and key material.
  Future<void> erase();
}

/// A validated address issued by the service to a trusted storage adapter.
/// Neither IDs nor contents should appear in logs or diagnostic output.
final class VaultRecord {
  const VaultRecord._(this.account, this.kind, this.record);
  final String account, kind, record;
  int get _limit => kind == 'password' ? 1024 : 1048576;
}

/// Each field of [VaultRecord] is a separate namespace component.
/// Reads and writes require a foreground app and an unlocked device.
/// Implementations must consume writes synchronously before their first await.
/// Reads transfer an independent, writable scratch buffer for the module to
/// wipe. Never expose the adapter's backing store directly.
abstract interface class VaultAdapter {
  Future<void> write(VaultRecord key, Uint8List value);
  Future<Uint8List?> read(VaultRecord key);
  Future<void> remove(VaultRecord key);
  Future<void> clearCredentials(String account);
  Future<void> erase(String account);
}

final class VaultModule extends EngineModule {
  VaultModule({required VaultAdapter adapter}) : _adapter = adapter;
  final VaultAdapter _adapter;
  _Vault? _vault;
  @override
  String get id => 'engine.vault';
  @override
  Version get version => Version(0, 1, 0);
  @override
  VersionConstraint get supportedCore =>
      VersionConstraint.parse('>=0.1.0 <0.2.0');
  @override
  void start(EngineContext context) {
    final vault = _vault = _Vault(_adapter);
    context.provide<SecureVault>(vault);
  }

  @override
  void stop() {
    _vault?.stop();
    _vault = null;
  }
}

final _invalidId = RegExp(r'[^a-zA-Z0-9._@:-]');
void _checkId(String id, String code) {
  if (id.isEmpty || id.length > 128 || _invalidId.hasMatch(id)) {
    throw VaultException(code);
  }
}

void _wipe(Uint8List bytes) {
  bytes.fillRange(0, bytes.length, 0);
}

/// No password survives a completed, cancelled or superseded login attempt.
class _Attempt {
  Uint8List? source, offered;
  final cancelled = Completer<LoginResult>();

  void cancel() {
    if (!cancelled.isCompleted) cancelled.complete(LoginResult.unavailable);
    wipe();
  }

  void wipe() {
    if (source != null) _wipe(source!);
    if (offered != null) _wipe(offered!);
    source = offered = null;
  }
}

class _Vault implements SecureVault {
  _Vault(this._adapter);
  VaultAdapter? _adapter;
  final _writes = <Uint8List>{};
  final _attempts = <String, _Attempt>{};
  final _tails = <String, Future<void>>{};
  final _pending = <void Function()>{};

  @override
  VaultAccount account(String accountId) {
    if (_adapter == null) throw VaultException('stopped');
    _checkId(accountId, 'invalid_account');
    return _Account(this, accountId);
  }

  /// Finish callers promptly on revocation. Drop late native results.
  Future<T> run<T>(Future<T> Function(VaultAdapter adapter) operation) {
    final adapter = _adapter;
    if (adapter == null) return Future.error(VaultException('stopped'));
    final result = Completer<T>();
    void cancel() {
      // The owner may have disposed its UI before observing cancellation.
      result.future.ignore();
      result.completeError(VaultException('stopped'));
    }

    _pending.add(cancel);
    Future.sync(() => operation(adapter)).then(
      (value) {
        if (_pending.remove(cancel)) {
          result.complete(value);
        } else if (value is Uint8List) {
          _wipe(value);
        }
      },
      onError: (Object error) {
        if (_pending.remove(cancel)) {
          result.completeError(
            error is VaultException ? error : VaultException('storage_error'),
          );
        }
      },
    );
    return result.future;
  }

  // Order account mutations, including a logout racing a dispatched write.
  // Never hold this queue while waiting for the host's authenticator.
  Future<T> _ordered<T>(String id, Future<T> Function() action) async {
    final previous = _tails[id];
    final done = Completer<void>();
    _tails[id] = done.future;
    try {
      if (previous != null) await previous;
      if (_adapter == null) throw VaultException('stopped');
      return await action();
    } finally {
      done.complete();
      if (_tails[id] == done.future) _tails.remove(id);
    }
  }

  void _checkValue(VaultRecord key, Uint8List value) {
    if (value.isEmpty) throw VaultException('invalid_value');
    if (value.length > key._limit) throw VaultException('too_large');
  }

  Future<void> write(VaultRecord key, Uint8List bytes) => run((adapter) async {
    _checkId(key.record, 'invalid_record');
    _checkValue(key, bytes);
    final copy = Uint8List.fromList(bytes);
    _writes.add(copy);
    try {
      await _ordered(key.account, () => adapter.write(key, copy));
    } finally {
      _writes.remove(copy);
      _wipe(copy);
    }
  });

  Future<void> revoke(String id, Future<void> Function(VaultAdapter) action) =>
      run((adapter) {
        _attempts.remove(id)?.cancel();
        return _ordered(id, () => action(adapter));
      });

  Future<LoginResult> login(
    VaultRecord key,
    Uint8List? password,
    Authenticate authenticate,
  ) => run((adapter) async {
    final id = key.account;
    if (password != null) _checkValue(key, password);
    _attempts.remove(id)?.cancel();
    final attempt = _attempts[id] = _Attempt();
    bool current() => _attempts[id] == attempt;
    try {
      if (password != null) {
        // Snapshot before yielding or exposing a mutable callback buffer.
        attempt.source = Uint8List.fromList(password);
      } else {
        attempt.source = await _ordered(id, () async {
          if (!current()) return null;
          return adapter.read(key);
        });
        if (!current()) return LoginResult.unavailable;
        final bytes = attempt.source;
        if (bytes == null) return LoginResult.missing;
        if (bytes.isEmpty || bytes.length > key._limit) {
          throw VaultException('invalid_response');
        }
      }
      final offered = attempt.offered = Uint8List.fromList(attempt.source!);
      LoginResult result;
      try {
        result = await Future.any([
          authenticate(offered),
          attempt.cancelled.future,
        ]);
      } catch (_) {
        return LoginResult.unavailable;
      } finally {
        _wipe(offered);
        attempt.offered = null;
      }
      if (!current()) return LoginResult.unavailable;
      if (password != null && result == LoginResult.success) {
        await _ordered(id, () async {
          if (current()) await adapter.write(key, attempt.source!);
        });
      } else if (password == null && result == LoginResult.rejected) {
        await _ordered(id, () async {
          if (current()) await adapter.clearCredentials(id);
        });
      }
      return current() ? result : LoginResult.unavailable;
    } finally {
      if (current()) _attempts.remove(id);
      attempt.wipe();
    }
  });

  Future<Uint8List?> read(VaultRecord key) => run((adapter) async {
    _checkId(key.record, 'invalid_record');
    final scratch = await adapter.read(key);
    if (scratch == null) return null;
    try {
      if (_adapter == null) throw VaultException('stopped');
      if (scratch.isEmpty || scratch.length > key._limit) {
        throw VaultException('invalid_response');
      }
      return Uint8List.fromList(scratch);
    } finally {
      _wipe(scratch);
    }
  });

  Future<void> remove(VaultRecord key) => run((adapter) {
    _checkId(key.record, 'invalid_record');
    return _ordered(key.account, () => adapter.remove(key));
  });

  void stop() {
    _adapter = null;
    for (final attempt in _attempts.values) {
      attempt.cancel();
    }
    _attempts.clear();
    for (final bytes in _writes) {
      _wipe(bytes);
    }
    _writes.clear();
    for (final cancel in _pending) {
      cancel();
    }
    _pending.clear();
  }
}

final class _Account implements VaultAccount {
  _Account(this._vault, this._id);
  final _Vault _vault;
  final String _id;
  VaultRecord get _password => VaultRecord._(_id, 'password', 'login');

  @override
  Future<void> write(VaultKind kind, String recordId, Uint8List value) =>
      _vault.write(VaultRecord._(_id, kind._wire, recordId), value);
  @override
  Future<Uint8List?> read(VaultKind kind, String recordId) =>
      _vault.read(VaultRecord._(_id, kind._wire, recordId));
  @override
  Future<void> remove(VaultKind kind, String recordId) =>
      _vault.remove(VaultRecord._(_id, kind._wire, recordId));
  @override
  Future<LoginResult> signIn(Uint8List password, Authenticate authenticate) =>
      _vault.login(_password, password, authenticate);
  @override
  Future<LoginResult> autoLogin(Authenticate authenticate) =>
      _vault.login(_password, null, authenticate);
  @override
  Future<void> forgetPassword() =>
      _vault.revoke(_id, (adapter) => adapter.remove(_password));
  @override
  Future<void> clearCredentials() =>
      _vault.revoke(_id, (adapter) => adapter.clearCredentials(_id));
  @override
  Future<void> erase() => _vault.revoke(_id, (adapter) => adapter.erase(_id));
}
