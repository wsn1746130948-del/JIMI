/// Transport-independent, ephemeral capability discovery and signalling.
/// This module never looks up accounts, starts a radio at registration or
/// interprets an opcode. The user-facing feature chooses the protocol.
library;

import 'dart:async';
import 'dart:math';

import 'package:clock/clock.dart';
import 'package:engine_core/engine_core.dart';

enum LinkStatus {
  idle,
  starting,
  active,
  denied,
  unsupported,
  bluetoothOff,
  failed,
  stopped,
  busy,
  expired,
}

/// A capability occupies exactly one bit of the version-one wire mask.
final class LinkCapability {
  LinkCapability(this.bit) {
    if (bit < 1 || bit > 128 || bit & (bit - 1) != 0) {
      throw ArgumentError.value(bit, 'bit', 'Expected one bit in a byte');
    }
  }
  final int bit;
  @override
  bool operator ==(Object other) => other is LinkCapability && bit == other.bit;
  @override
  int get hashCode => bit.hashCode;
}

/// Identity is scoped to one appearance. Never persist or use this handle as
/// proof of who is on the other end.
final class LinkPeer {
  LinkPeer._(this.token, this._mask);
  final String token;
  final int _mask;
  String get code => token.substring(10).toUpperCase();
  bool supports(LinkCapability capability) => _mask & capability.bit != 0;
}

typedef LinkSignal = ({LinkPeer peer, int opcode});

final class LinkState {
  LinkState._(
    this.status,
    this.transport,
    this.session,
    Iterable<LinkPeer> peers,
  ) : peers = List.unmodifiable(peers);
  final LinkStatus status;
  final String? transport;
  final String? session;
  final List<LinkPeer> peers;
  String? get code => session?.substring(10).toUpperCase();
  bool get running =>
      status == LinkStatus.starting || status == LinkStatus.active;
}

/// A host publishes a set of capabilities for a single shared foreground
/// session. Separate features subscribe on their own channel.
abstract interface class Interconnection {
  LinkState get state;
  Stream<LinkState> get changes;
  Stream<LinkSignal> signals(LinkCapability channel);
  Future<LinkStatus> open(
    String transport,
    Set<LinkCapability> channels, {
    Duration lifetime = const Duration(minutes: 10),
  });
  Future<bool> send(LinkPeer peer, LinkCapability channel, int opcode);
  Future<void> close();
}

/// One adapter instance per engine. Callbacks belong to the supplied session.
/// close() is idempotent, including during permission requests.
abstract interface class LinkTransport {
  Future<LinkStatus> open(
    String token,
    int capabilities, {
    required void Function(String peer, int capabilities) onSeen,
    required bool Function(String peer, int capability, int opcode) onReceived,
    required void Function(LinkStatus reason) onEnded,
  });
  Future<bool> send(String token, String peer, int capability, int opcode);
  Future<void> close(String token);
}

final class InteropModule extends EngineModule {
  InteropModule({required Map<String, LinkTransport> transports})
    : _transports = Map.unmodifiable(transports);

  final Map<String, LinkTransport> _transports;
  _Hub? _hub;
  @override
  String get id => 'engine.interop';
  @override
  Version get version => Version(0, 9, 0);
  @override
  VersionConstraint get supportedCore =>
      VersionConstraint.parse('>=0.1.0 <0.2.0');
  @override
  void start(EngineContext context) {
    final hub = _hub = _Hub(_transports);
    context.provide<Interconnection>(hub);
  }

  @override
  Future<void> stop() async {
    final hub = _hub;
    _hub = null;
    await hub?.dispose();
  }
}

class _Contact {
  _Contact(this.peer, this.first) : last = first;
  final LinkPeer peer;
  final Duration first;
  Duration last;
  bool ready = false;
}

class _Hub implements Interconnection {
  _Hub(this.transports);
  final Map<String, LinkTransport> transports;
  final _states = StreamController<LinkState>.broadcast();
  final _messages =
      StreamController<({int bit, LinkSignal signal})>.broadcast();
  final _contacts = <String, _Contact>{};
  final _random = Random.secure();
  static final _valid = RegExp(r'^[0-9a-f]{16}$');
  static const _expiry = Duration(seconds: 12);
  static const _dwell = Duration(seconds: 3);
  Stopwatch? _clock;
  Timer? _deadline, _prune;
  LinkTransport? _port;
  int _mask = 0;
  bool _disposed = false;
  bool _closing = false;
  LinkState _state = LinkState._(LinkStatus.idle, null, null, []);
  @override
  LinkState get state => _state;
  @override
  Stream<LinkState> get changes => _states.stream;
  @override
  Stream<LinkSignal> signals(LinkCapability channel) => _messages.stream
      .where((event) => event.bit == channel.bit && _live(event.signal.peer))
      .map((event) => event.signal);

  void _publish(LinkStatus status, String? name, String? session) {
    _state = LinkState._(
      status,
      name,
      session,
      _contacts.values.where((c) => c.ready).map((c) => c.peer),
    );
    _states.add(_state);
  }

  @override
  Future<LinkStatus> open(
    String transport,
    Set<LinkCapability> channels, {
    Duration lifetime = const Duration(minutes: 10),
  }) async {
    if (_disposed) return LinkStatus.stopped;
    if (_closing || state.running) return LinkStatus.busy;
    if (channels.isEmpty ||
        lifetime <= Duration.zero ||
        lifetime > const Duration(minutes: 10)) {
      throw ArgumentError(
        'Choose at least one capability and a lifetime in (0, 10 min]',
      );
    }
    final port = transports[transport];
    if (port == null) {
      _publish(LinkStatus.unsupported, transport, null);
      return LinkStatus.unsupported;
    }
    final token =
        List.generate(
          8,
          (_) => _random.nextInt(256).toRadixString(16).padLeft(2, '0'),
        ).join();
    _port = port;
    _mask = channels.fold(0, (bits, channel) => bits | channel.bit);
    _publish(LinkStatus.starting, transport, token);
    _deadline = Timer(lifetime, () => _finish(LinkStatus.expired));
    LinkStatus result;
    try {
      result = await port
          .open(
            token,
            _mask,
            onSeen: (peer, mask) {
              if (state.session == token && state.status == LinkStatus.active)
                _seen(peer, mask);
            },
            onReceived: (peer, bit, op) {
              return state.session == token && _received(peer, bit, op);
            },
            onEnded: (reason) {
              if (state.session == token) unawaited(_finish(_failure(reason)));
            },
          )
          .timeout(const Duration(seconds: 60));
    } catch (_) {
      result = LinkStatus.failed;
    }
    if (state.session != token) return LinkStatus.stopped;
    if (result != LinkStatus.active) {
      await _finish(_failure(result));
      return _failure(result);
    }
    _clock = clock.stopwatch()..start();
    _publish(LinkStatus.active, transport, token);
    return LinkStatus.active;
  }

  static LinkStatus _failure(LinkStatus status) => switch (status) {
    LinkStatus.active ||
    LinkStatus.starting ||
    LinkStatus.idle => LinkStatus.failed,
    _ => status,
  };

  void _seen(String id, int mask) {
    if (id == state.session ||
        !_valid.hasMatch(id) ||
        mask < 1 ||
        mask > 255 ||
        mask & _mask == 0)
      return;
    final now = _clock!.elapsed;
    final previous = _contacts[id];
    if (previous == null || now - previous.last >= _expiry) {
      if (_contacts.length >= 32 && previous == null) return;
      _contacts[id] = _Contact(LinkPeer._(id, mask & _mask), now);
      if (previous?.ready == true) _refresh();
      _prune ??= Timer.periodic(
        const Duration(seconds: 2),
        (_) => _expirePeers(),
      );
      return;
    }
    if (previous.peer._mask != (mask & _mask)) return;
    if (!previous.ready && now - previous.last > const Duration(seconds: 5)) {
      _contacts[id] = _Contact(LinkPeer._(id, mask & _mask), now);
      return;
    }
    previous.last = now;
    if (!previous.ready && now - previous.first >= _dwell) {
      previous.ready = true;
      _refresh();
    }
  }

  void _refresh() =>
      _publish(LinkStatus.active, state.transport, state.session);

  void _expirePeers() {
    final now = _clock!.elapsed;
    final before = _contacts.length;
    _contacts.removeWhere((_, c) => now - c.last >= _expiry);
    if (_contacts.length != before &&
        state.peers.any((p) => !_contacts.containsKey(p.token)))
      _refresh();
    if (_contacts.isEmpty) {
      _prune?.cancel();
      _prune = null;
    }
  }

  bool _live(LinkPeer peer) {
    final contact = _contacts[peer.token];
    return contact != null &&
        contact.ready &&
        contact.peer == peer &&
        _clock!.elapsed - contact.last < _expiry;
  }

  bool _received(String id, int bit, int op) {
    final peer = _contacts[id]?.peer;
    if (peer == null ||
        !_live(peer) ||
        bit <= 0 ||
        bit & (bit - 1) != 0 ||
        peer._mask & bit == 0 ||
        op < 1 ||
        op > 255)
      return false;
    _messages.add((bit: bit, signal: (peer: peer, opcode: op)));
    return true;
  }

  @override
  Future<bool> send(LinkPeer peer, LinkCapability channel, int opcode) async {
    if (!_live(peer) || !peer.supports(channel) || opcode < 1 || opcode > 255)
      return false;
    try {
      final ok = await _port!
          .send(state.session!, peer.token, channel.bit, opcode)
          .timeout(const Duration(seconds: 12));
      return ok && _live(peer);
    } catch (_) {
      return false;
    }
  }

  @override
  Future<void> close() => _finish(LinkStatus.stopped);

  Future<void> _finish(LinkStatus reason) async {
    final port = _port;
    final session = state.session;
    if (port == null || session == null) return;
    _closing = true;
    _port = null;
    _clock?.stop();
    _clock = null;
    _deadline?.cancel();
    _prune?.cancel();
    _prune = null;
    _contacts.clear();
    _publish(reason, state.transport, null);
    try {
      await port.close(session).timeout(const Duration(seconds: 3));
    } catch (_) {
      // A detached platform channel cannot acknowledge teardown. All previous
      // callbacks are already invalid, the platform has a hard timeout too.
    } finally {
      _closing = false;
    }
  }

  Future<void> dispose() async {
    _disposed = true;
    await close();
    unawaited(_states.close());
    unawaited(_messages.close());
  }
}
