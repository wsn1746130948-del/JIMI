import 'dart:async';

import 'package:engine_interop/engine_interop.dart';
import 'package:engine_interop/nearby_friends.dart';

/// Only used after explicitly selecting the labelled, radio-free rehearsal.
/// In normal BLE mode callers never see these callbacks or this address.
class PracticeLink implements LinkTransport {
  static const _visitor = '0000000000abc123';
  Timer? _beacon, _reply;
  void Function(String, int, int)? _receive;
  @override
  Future<LinkStatus> open(
    String token,
    int capabilities, {
    required void Function(String peer, int capabilities) onSeen,
    required bool Function(String peer, int capability, int opcode) onReceived,
    required void Function(LinkStatus reason) onEnded,
  }) async {
    _receive = onReceived;
    _beacon = Timer.periodic(
      const Duration(seconds: 1),
      (_) => onSeen(_visitor, NearbyFriends.channel.bit),
    );
    return LinkStatus.active;
  }

  @override
  Future<bool> send(
    String token,
    String peer,
    int capability,
    int opcode,
  ) async {
    if (peer != _visitor ||
        opcode != 1 ||
        capability != NearbyFriends.channel.bit)
      return false;
    _reply = Timer(
      const Duration(milliseconds: 1500),
      () => _receive?.call(_visitor, capability, 2),
    );
    return true;
  }

  @override
  Future<void> close(String token) async {
    _beacon?.cancel();
    _reply?.cancel();
    _receive = null;
  }
}
