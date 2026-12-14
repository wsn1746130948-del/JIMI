/// Optional first consumer of the independent interconnection protocol.
/// The host supplies its own relation policy. No account mutations here.
library;

import 'dart:async';
import 'engine_interop.dart';

enum PeerRelation { self, unknown, blocked, friend, pending, stranger }

typedef RelationLookup = PeerRelation Function(LinkPeer peer);

enum InviteStep {
  available,
  sending,
  waiting,
  incoming,
  accepting,
  linked,
  acknowledged,
  sendFailed,
  acceptFailed,
}

typedef Invite = ({LinkPeer peer, InviteStep step});

/// Local invitations last for one shared session. Confirmations are a test of
/// mutual intent only. A real account API must authenticate both participants.
final class NearbyFriends {
  NearbyFriends(this.link, {required this.relationFor}) {
    _stateSubscription = link.changes.listen((_) => refreshRelations());
    _signalSubscription = link.signals(channel).listen(_receive);
    refreshRelations();
  }

  static final channel = LinkCapability(1);
  static const _invite = 1, _confirm = 2;
  final Interconnection link;
  final RelationLookup relationFor;
  late final StreamSubscription<LinkState> _stateSubscription;
  late final StreamSubscription<LinkSignal> _signalSubscription;
  final _events = StreamController<List<Invite>>.broadcast();
  final _byPeer = <LinkPeer, InviteStep>{};
  final _muted = <String>{};
  final _done = <String, InviteStep>{};
  String? _session;
  bool _disposed = false;
  List<Invite> _entries = const [];
  List<Invite> get entries => _entries;
  Stream<List<Invite>> get changes => _events.stream;

  bool _eligible(LinkPeer peer) {
    if (_disposed || !peer.supports(channel) || _muted.contains(peer.token))
      return false;
    try {
      return relationFor(peer) == PeerRelation.stranger;
    } catch (_) {
      return false;
    }
  }

  /// Call when the host's account/relationship snapshot changes. Unknown and
  /// unavailable records fail closed and never receive invitations.
  void refreshRelations() {
    if (_disposed) return;
    final state = link.state;
    if (state.session != _session) {
      _session = state.session;
      _muted.clear();
      _done.clear();
      _byPeer.clear();
    }
    _byPeer.removeWhere(
      (peer, _) => !state.peers.contains(peer) || !_eligible(peer),
    );
    for (final peer in state.peers) {
      if (_eligible(peer)) {
        _byPeer.putIfAbsent(
          peer,
          () => _done[peer.token] ?? InviteStep.available,
        );
      }
    }
    _publish();
  }

  void _publish() {
    if (_disposed) return;
    final current = _byPeer.entries;
    if (_entries.length == current.length &&
        _entries.every((entry) => _byPeer[entry.peer] == entry.step))
      return;
    _entries = List.unmodifiable(
      _byPeer.entries.map((e) => (peer: e.key, step: e.value)),
    );
    _events.add(_entries);
  }

  /// Dismissing does not identify the user or notify the sender.
  void dismiss(LinkPeer peer) {
    if (_byPeer[peer] == InviteStep.linked) {
      _set(peer, InviteStep.acknowledged);
    } else if (_byPeer.remove(peer) != null) {
      _muted.add(peer.token);
      _publish();
    }
  }

  void _set(LinkPeer peer, InviteStep step) {
    _byPeer[peer] = step;
    if (step == InviteStep.linked ||
        step == InviteStep.acknowledged ||
        step == InviteStep.waiting)
      _done[peer.token] = step;
    _publish();
  }

  void _receive(LinkSignal event) {
    refreshRelations();
    final peer = event.peer;
    final step = _byPeer[peer];
    if (step == null) return;
    if (event.opcode == _invite &&
        const {
          InviteStep.available,
          InviteStep.sendFailed,
          InviteStep.waiting,
          InviteStep.sending,
        }.contains(step)) {
      _set(peer, InviteStep.incoming);
    } else if (event.opcode == _confirm &&
        (step == InviteStep.waiting || step == InviteStep.sending)) {
      _set(peer, InviteStep.linked);
    }
  }

  Future<void> request(LinkPeer peer) => _send(peer, confirm: false);
  Future<void> accept(LinkPeer peer) => _send(peer, confirm: true);

  Future<void> _send(LinkPeer peer, {required bool confirm}) async {
    refreshRelations();
    final step = _byPeer[peer];
    if (confirm
        ? step != InviteStep.incoming && step != InviteStep.acceptFailed
        : step != InviteStep.available && step != InviteStep.sendFailed)
      return;
    final progress = confirm ? InviteStep.accepting : InviteStep.sending;
    _set(peer, progress);
    final ok = await link.send(peer, channel, confirm ? _confirm : _invite);
    if (_disposed || _byPeer[peer] != progress) return;
    refreshRelations();
    if (_byPeer[peer] != progress) return;
    _set(
      peer,
      confirm
          ? (ok ? InviteStep.linked : InviteStep.acceptFailed)
          : (ok ? InviteStep.waiting : InviteStep.sendFailed),
    );
  }

  Future<void> dispose() async {
    _disposed = true;
    _byPeer.clear();
    _entries = const [];
    _muted.clear();
    _done.clear();
    await Future.wait([
      _signalSubscription.cancel(),
      _stateSubscription.cancel(),
    ]);
    unawaited(_events.close());
  }
}
