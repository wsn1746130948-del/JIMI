import 'package:engine_vault/engine_vault.dart';
import 'package:flutter/services.dart';

/// The embedding Android Activity provides the matching vault v1 channel.
/// No fallback to plaintext preferences, in-memory storage or an unverified
/// password path is performed.
final class AndroidVaultAdapter implements VaultAdapter {
  const AndroidVaultAdapter({
    this.channel = const MethodChannel('wired/vault/v1'),
  });

  final MethodChannel channel;

  Map<String, Object> _address(VaultRecord key) => {
    'account': key.account,
    'kind': key.kind,
    'record': key.record,
  };

  Future<Uint8List?> _invoke(String method, Map<String, Object> args) async {
    Object? reply;
    try {
      reply = await channel.invokeMethod<Object?>(method, args);
    } on MissingPluginException {
      throw VaultException('unavailable');
    } on PlatformException catch (e) {
      throw VaultException.platform(e.code);
    } catch (_) {
      throw VaultException('storage_error');
    }
    if (reply == null) return null;
    if (method == 'read' && reply is Uint8List) {
      // Flutter may return an unmodifiable view into the platform envelope.
      // The vault needs an owned, writable buffer to wipe after consumption.
      return Uint8List.fromList(reply);
    }
    throw VaultException('invalid_response');
  }

  @override
  Future<void> write(VaultRecord key, Uint8List value) async {
    await _invoke('write', _address(key)..['value'] = value);
  }

  @override
  Future<Uint8List?> read(VaultRecord key) => _invoke('read', _address(key));

  @override
  Future<void> remove(VaultRecord key) async {
    await _invoke('remove', _address(key));
  }

  @override
  Future<void> clearCredentials(String account) async {
    await _invoke('clearCredentials', {'account': account});
  }

  @override
  Future<void> erase(String account) async {
    await _invoke('erase', {'account': account});
  }
}
