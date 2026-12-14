import 'package:engine_interop/engine_interop.dart';
import 'package:flutter/services.dart';

/// The matching Kotlin adapter is supplied by the embedding Activity. A single
/// handler handles all capabilities, and is detached at the end of a session.
final class AndroidInteropAdapter implements LinkTransport {
  AndroidInteropAdapter({
    this.channel = const MethodChannel('dev.example.engine_acceptance/interop'),
  });
  final MethodChannel channel;
  String? _current;

  static LinkStatus _decode(Object? value) =>
      LinkStatus.values.where((status) => status.name == value).firstOrNull ??
      LinkStatus.failed;

  @override
  Future<LinkStatus> open(
    String token,
    int capabilities, {
    required void Function(String peer, int capabilities) onSeen,
    required bool Function(String peer, int capability, int opcode) onReceived,
    required void Function(LinkStatus reason) onEnded,
  }) async {
    if (_current != null) return LinkStatus.busy;
    _current = token;
    channel.setMethodCallHandler((call) async {
      final fields = call.arguments;
      if (_current != token || fields is! Map || fields['token'] != token)
        return null;
      switch (call.method) {
        case 'seen':
          if (fields case {'peer': String id, 'capabilities': int mask})
            onSeen(id, mask);
        case 'received':
          if (fields case {
            'peer': String id,
            'capability': int bit,
            'opcode': int op,
          })
            return onReceived(id, bit, op);
          return false;
        case 'ended':
          onEnded(_decode(fields['reason']));
      }
    });
    try {
      final result = _decode(
        await channel.invokeMethod<String>('start', {
          'token': token,
          'capabilities': capabilities,
        }),
      );
      return _current == token ? result : LinkStatus.stopped;
    } on MissingPluginException {
      return LinkStatus.unsupported;
    } on PlatformException {
      return LinkStatus.failed;
    }
  }

  @override
  Future<bool> send(
    String token,
    String peer,
    int capability,
    int opcode,
  ) async {
    if (token != _current) return false;
    final ok =
        await channel.invokeMethod<bool>('send', {
          'token': token,
          'peer': peer,
          'capability': capability,
          'opcode': opcode,
        }) ??
        false;
    return ok && token == _current;
  }

  @override
  Future<void> close(String token) async {
    if (_current != token) return;
    _current = null;
    channel.setMethodCallHandler(null);
    await channel.invokeMethod<void>('stop', {'token': token});
  }
}
