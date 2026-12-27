import 'dart:async';
import 'package:engine_core/engine_core.dart';
import 'package:engine_interop/engine_interop.dart';
import 'package:engine_interop/nearby_friends.dart';
import 'package:fake_async/fake_async.dart';
import 'package:test/test.dart';

class _Radio implements LinkTransport {
  late void Function(String, int) see;
  late bool Function(String, int, int) deliver;
  late void Function(LinkStatus) end;
  String? me;
  int mask = 0, transmissions = 0, stops = 0;
  _Radio? remote;
  Completer<LinkStatus>? delayed;
  @override
  Future<LinkStatus> open(
    String token,
    int capabilities, {
    required void Function(String peer, int capabilities) onSeen,
    required bool Function(String peer, int capability, int opcode) onReceived,
    required void Function(LinkStatus reason) onEnded,
  }) async {
    see = onSeen;
    deliver = onReceived;
    end = onEnded;
    me = token;
    mask = capabilities;
    return await (delayed?.future ?? Future.value(LinkStatus.active));
  }

  @override
  Future<bool> send(
    String token,
    String peer,
    int capability,
    int opcode,
  ) async {
    transmissions++;
    if (token != me || remote?.me != peer) return false;
    return remote!.deliver(token, capability, opcode);
  }

  @override
  Future<void> close(String token) async {
    if (me == token) {
      stops++;
      me = null;
    }
  }
}

final friend = NearbyFriends.channel;
final extra = LinkCapability(2);
const id = 'deadbeef11223344';
const beat = Duration(seconds: 1);

class _Rig {
  _Rig(this.time) {
    core.register(InteropModule(transports: {'local': radio}));
    core.start();
    time.flushMicrotasks();
    link = core.service<Interconnection>();
  }
  final FakeAsync time;
  final core = EngineCore();
  final radio = _Radio();
  late final Interconnection link;
  void open({Set<LinkCapability>? channels}) {
    link.open('local', channels ?? {friend});
    time.flushMicrotasks();
  }

  void finish() {
    core.stop();
    time.flushMicrotasks();
    expect(core.state, EngineState.idle);
  }

  void detect(String token, {int mask = 1}) {
    radio.see(token, mask);
    time.elapse(beat * 3);
    radio.see(token, mask);
    time.flushMicrotasks();
  }
}

void main() {
  test(
    'module startup is inert, supports transport replacement and shutdown',
    () {
      fakeAsync((time) {
        final r = _Rig(time);
        expect(r.radio.me, isNull);
        expect(r.link.state.status, LinkStatus.idle);
        r.link.open('missing', {extra});
        time.flushMicrotasks();
        expect(r.link.state.status, LinkStatus.unsupported);
        r.open(channels: {friend, extra});
        expect(r.radio.mask, 3);
        final token = r.radio.me;
        expect(token, matches(RegExp(r'^[a-f0-9]{16}$')));
        r.open();
        expect(r.radio.me, token);
        r.finish();
        expect(r.radio.stops, 1);
        r.open();
        expect(r.link.state.status, LinkStatus.stopped);
        expect(time.pendingTimers, isEmpty);
      });
    },
  );
  test(
    'two live capabilities share discovery and route only compatible signals',
    () {
      fakeAsync((time) {
        final a = _Rig(time), b = _Rig(time);
        a.radio.remote = b.radio;
        b.radio.remote = a.radio;
        a.open(channels: {friend, extra});
        b.open(channels: {friend, extra});
        final messages = <LinkSignal>[], invitations = <LinkSignal>[];
        b.link.signals(extra).listen(messages.add);
        b.link.signals(friend).listen(invitations.add);
        a.detect(b.radio.me!, mask: 3);
        final peer = a.link.state.peers.single;
        final results = <bool>[];
        a.link.send(peer, extra, 33).then(results.add);
        time.flushMicrotasks();
        expect(results, [
          false,
        ], reason: 'the receiving device has not discovered A yet');
        b.detect(a.radio.me!, mask: 3);
        a.link.send(peer, extra, 33).then(results.add);
        a.link.send(peer, LinkCapability(4), 33).then(results.add);
        time.flushMicrotasks();
        expect(results.where((v) => v), hasLength(1));
        expect(messages.single.opcode, 33);
        expect(invitations, isEmpty);
        expect(a.radio.transmissions, 2);
        expect(b.radio.deliver(a.radio.me!, 3, 7), isFalse);
        expect(b.radio.deliver(a.radio.me!, 2, 0), isFalse);
        expect(() => LinkCapability(3), throwsArgumentError);
        expect(() => LinkCapability(256), throwsArgumentError);
        expect(() => a.link.state.peers.clear(), throwsUnsupportedError);
        a.finish();
        b.finish();
      });
    },
  );
  test(
    'two engines discover, invite only once, wait for explicit peer consent, stop',
    () {
      fakeAsync((time) {
        final a = _Rig(time), b = _Rig(time);
        a.radio.remote = b.radio;
        b.radio.remote = a.radio;
        const relation = PeerRelation.stranger;
        final left = NearbyFriends(a.link, relationFor: (_) => relation);
        final right = NearbyFriends(b.link, relationFor: (_) => relation);
        a.open();
        b.open();
        a.detect(b.radio.me!);
        b.detect(a.radio.me!);
        final peer = left.entries.single.peer;
        expect(a.radio.transmissions + b.radio.transmissions, 0);
        expect(left.entries.single.step, InviteStep.available);
        left.request(peer);
        left.request(peer);
        time.flushMicrotasks();
        expect(a.radio.transmissions, 1);
        expect(left.entries.single.step, InviteStep.waiting);
        expect(right.entries.single.step, InviteStep.incoming);
        right.accept(right.entries.single.peer);
        time.flushMicrotasks();
        expect(left.entries.single.step, InviteStep.linked);
        expect(right.entries.single.step, InviteStep.linked);
        expect(b.radio.transmissions, 1);
        a.link.close();
        b.link.close();
        time.flushMicrotasks();
        expect(left.entries, isEmpty);
        expect(right.entries, isEmpty);
        left.dispose();
        right.dispose();
        a.finish();
        b.finish();
      });
    },
  );
  test(
    'unknown, self, blocked, existing, pending and dismissed relationships fail closed',
    () {
      fakeAsync((time) {
        final r = _Rig(time);
        PeerRelation? state;
        final friends = NearbyFriends(r.link, relationFor: (_) => state!);
        r.open();
        r.detect(id);
        expect(friends.entries, isEmpty);
        final peer = r.link.state.peers.single;
        for (final value in PeerRelation.values.where(
          (r) => r != PeerRelation.stranger,
        )) {
          state = value;
          friends.refreshRelations();
          friends.request(peer);
          r.radio.deliver(id, 1, 1);
          time.flushMicrotasks();
          expect(friends.entries, isEmpty);
        }
        state = PeerRelation.stranger;
        friends.refreshRelations();
        expect(friends.entries.single.step, InviteStep.available);
        r.radio.deliver(id, 1, 2);
        time.flushMicrotasks();
        expect(friends.entries.single.step, InviteStep.available);
        state = PeerRelation.blocked;
        friends.request(peer);
        expect(friends.entries, isEmpty);
        state = PeerRelation.stranger;
        friends.refreshRelations();
        friends.dismiss(peer);
        r.radio.deliver(id, 1, 1);
        time.elapse(beat * 15);
        r.detect(id);
        expect(friends.entries, isEmpty);
        expect(r.radio.transmissions, 0);
        friends.dispose();
        r.finish();
      });
    },
  );
  test(
    'beacon bursts do not rebuild lists, stale handles and stale sessions are rejected',
    () {
      fakeAsync((time) {
        final r = _Rig(time);
        r.open();
        final updates = <LinkState>[];
        r.link.changes.listen(updates.add);
        for (final token in [r.radio.me!, id, 'bad', 'DEADBEEF11223344']) {
          r.radio.see(token, 1);
        }
        r.radio.see('1111111111111111', 2);
        time.elapse(beat * 2);
        r.radio.see(id, 1);
        expect(r.link.state.peers, isEmpty);
        time.elapse(beat);
        for (var i = 0; i < 500; i++) {
          r.radio.see(id, 1);
        }
        time.flushMicrotasks();
        expect(updates, hasLength(1));
        final old = r.link.state.peers.single;
        final staleSeen = r.radio.see,
            staleDeliver = r.radio.deliver,
            staleEnd = r.radio.end,
            token = r.radio.me!;
        time.elapse(beat * 14);
        expect(r.link.state.peers, isEmpty);
        r.link.close();
        time.flushMicrotasks();
        r.open();
        expect(r.radio.me, isNot(token));
        staleSeen(id, 1);
        staleEnd(LinkStatus.denied);
        expect(staleDeliver(id, 1, 1), isFalse);
        r.detect(id);
        r.link.send(old, friend, 1);
        time.flushMicrotasks();
        expect(r.radio.transmissions, 0);
        r.finish();
      });
    },
  );
  test(
    'permission race, radio switch and hard expiry clear the current session',
    () {
      fakeAsync((time) {
        final r = _Rig(time);
        r.radio.delayed = Completer<LinkStatus>();
        r.open();
        expect(r.link.state.status, LinkStatus.starting);
        r.link.close();
        r.radio.delayed!.complete(LinkStatus.active);
        time.flushMicrotasks();
        expect(r.link.state.status, LinkStatus.stopped);
        r.open();
        r.detect(id);
        r.radio.end(LinkStatus.bluetoothOff);
        time.flushMicrotasks();
        expect(r.link.state.peers, isEmpty);
        expect(r.link.state.status, LinkStatus.bluetoothOff);
        r.open();
        time.elapse(const Duration(minutes: 10));
        expect(r.radio.stops, 3);
        expect(r.link.state.status, LinkStatus.expired);
        expect(r.link.state.session, isNull);
        expect(time.pendingTimers, isEmpty);
        r.finish();
      });
    },
  );

  test(
    'confirmation retained after closing card and rediscovery, no invitation spam',
    () {
      fakeAsync((time) {
        final a = _Rig(time), b = _Rig(time);
        a.radio.remote = b.radio;
        b.radio.remote = a.radio;
        final left = NearbyFriends(
          a.link,
          relationFor: (_) => PeerRelation.stranger,
        );
        final right = NearbyFriends(
          b.link,
          relationFor: (_) => PeerRelation.stranger,
        );
        a.open();
        b.open();
        a.detect(b.radio.me!);
        b.detect(a.radio.me!);
        left.request(left.entries.single.peer);
        time.flushMicrotasks();
        right.accept(right.entries.single.peer);
        time.flushMicrotasks();
        left.dismiss(left.entries.single.peer);
        time.flushMicrotasks();
        expect(left.entries.single.step, InviteStep.acknowledged);
        time.elapse(const Duration(seconds: 16));
        expect(left.entries, isEmpty);
        a.detect(b.radio.me!);
        expect(left.entries.single.step, InviteStep.acknowledged);
        left.request(left.entries.single.peer);
        expect(a.radio.transmissions, 1);
        final updates = <List<Invite>>[];
        left.changes.listen(updates.add);
        left.refreshRelations();
        a.radio.deliver(b.radio.me!, 1, 1);
        time.flushMicrotasks();
        expect(updates, isEmpty);
        left.dispose();
        right.dispose();
        a.finish();
        b.finish();
      });
    },
  );
}
