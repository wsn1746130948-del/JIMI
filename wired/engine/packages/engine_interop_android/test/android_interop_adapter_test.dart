import 'dart:async';

import 'package:engine_interop/engine_interop.dart';
import 'package:engine_interop_android/engine_interop_android.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

const _first = '89abcdef01234567';
const _next = 'fedcba9876543210';
const _peer = '0123456789abcdef';
const _seen = {'token': _first, 'peer': _peer, 'capabilities': 5};
const _packet = {
  'token': _first,
  'peer': _peer,
  'capability': 4,
  'opcode': 255,
};

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  const channel = MethodChannel('test/interop');

  final detached = Object();
  late AndroidInteropAdapter adapter;
  final calls = <MethodCall>[];
  final events = <Object>[];
  late Future<Object?> Function(MethodCall) reply;

  Future<LinkStatus> open([String token = _first]) => adapter.open(
    token,
    5,
    onSeen: (id, mask) => events.add((token, id, mask)),
    onReceived: (id, bit, op) {
      events.add((token, id, bit, op));
      return bit == 4;
    },
    onEnded: (reason) => events.add((token, reason)),
  );

  // Exercise the inbound StandardMethodCodec and check actual detachment:
  // a detached channel returns no envelope, a bound handler may ignore a call.
  Future<Object?> emit(String method, Object? args) async {
    final envelope = await messenger.handlePlatformMessage(
      channel.name,
      channel.codec.encodeMethodCall(MethodCall(method, args)),
      null,
    );
    if (envelope == null) return detached;
    return channel.codec.decodeEnvelope(envelope);
  }

  setUp(() {
    calls.clear();
    events.clear();
    adapter = AndroidInteropAdapter(channel: channel);
    reply = (call) async => call.method == 'start' ? 'active' : null;
    messenger.setMockMethodCallHandler(channel, (call) {
      calls.add(call);
      return reply(call);
    });
  });
  tearDown(() {
    channel.setMethodCallHandler(null);
    messenger.setMockMethodCallHandler(channel, null);
  });

  test(
    'registration is passive, requests contain only session and mask',
    () async {
      expect(
        AndroidInteropAdapter().channel.name,
        'dev.example.engine_acceptance/interop',
      );
      expect(calls, isEmpty);
      expect(await emit('seen', _seen), same(detached));
      expect(await open(), LinkStatus.active);
      expect(await open(_next), LinkStatus.busy);
      expect(calls.single.method, 'start');
      expect(calls.single.arguments, {'token': _first, 'capabilities': 5});
      await adapter.close(_next);
      expect(await emit('seen', _seen), isNot(same(detached)));
      expect(events, [(_first, _peer, 5)]);
      await adapter.close(_first);
      await adapter.close(_first);
      expect(calls.map((c) => c.method), ['start', 'stop']);
      expect(calls.last.arguments, {'token': _first});
    },
  );

  test(
    'denial, unavailable radios and unexpected start replies fail closed',
    () async {
      for (final entry
          in <String?, LinkStatus>{
            'denied': LinkStatus.denied,
            'unsupported': LinkStatus.unsupported,
            'bluetoothOff': LinkStatus.bluetoothOff,
            'busy': LinkStatus.busy,
            'failed': LinkStatus.failed,
            'stopped': LinkStatus.stopped,
            'unexpected': LinkStatus.failed,
            null: LinkStatus.failed,
          }.entries) {
        reply = (_) async => entry.key;
        expect(await open(), entry.value, reason: entry.key);
        // The hub closes unsuccessful attempts, including permission denial.
        await adapter.close(_first);
        expect(await emit('received', _packet), same(detached));
      }
      expect(events, isEmpty);
    },
  );

  test('missing plugin and native start exception are distinct', () async {
    for (final failure in [
      MissingPluginException(),
      PlatformException(code: 'radio'),
    ]) {
      reply = (call) async {
        if (call.method == 'start') throw failure;
        return null;
      };
      expect(
        await open(),
        failure is MissingPluginException
            ? LinkStatus.unsupported
            : LinkStatus.failed,
      );
      await adapter.close(_first);
    }
    expect(events, isEmpty);
  });

  test(
    'token and argument type gate inbound callbacks before delivery',
    () async {
      await open();
      await emit('seen', null);
      await emit('seen', {'peer': _peer, 'capabilities': 5});
      await emit('seen', {..._seen, 'capabilities': '5'});
      await emit('received', {..._packet, 'peer': 8});
      expect(
        await emit('received', {..._packet, 'opcode': false}),
        anyOf(isNull, isFalse),
      );
      await emit('received', {..._packet, 'capability': 4.0});
      await emit('unknown', _packet);
      expect(events, isEmpty);
      await emit('seen', _seen);
      await emit('received', _packet);
      await emit('ended', {'token': _first, 'reason': 'bluetoothOff'});
      expect(events, [
        (_first, _peer, 5),
        (_first, _peer, 4, 255),
        (_first, LinkStatus.bluetoothOff),
      ]);
      await adapter.close(_first);
    },
  );

  test(
    'received echoes the hub decision, including a negative acknowledgement',
    () async {
      await open();
      expect(await emit('received', _packet), isTrue);
      expect(await emit('received', {..._packet, 'capability': 1}), isFalse);
      expect(events, [(_first, _peer, 4, 255), (_first, _peer, 1, 255)]);
      await adapter.close(_first);
    },
  );

  test(
    'send requires a live token and a positive native acknowledgement',
    () async {
      Future<bool> send(String token) => adapter.send(token, _peer, 4, 255);
      expect(await send(_first), isFalse);
      await open();
      expect(await send(_next), isFalse);
      expect(calls, hasLength(1));
      for (final ack in [true, false, null]) {
        reply = (_) async => ack;
        expect(await send(_first), ack == true);
        expect(calls.last.method, 'send');
        expect(calls.last.arguments, _packet);
      }
      await adapter.close(_first);
      expect(await send(_first), isFalse);
      expect(calls.last.method, 'stop');
    },
  );

  test('a late permission grant cannot reopen a cancelled session', () async {
    final grant = Completer<String>();
    reply = (call) async => call.method == 'start' ? grant.future : null;
    final starting = open();
    await adapter.close(_first);
    reply = (call) async => call.method == 'start' ? 'active' : null;
    expect(await open(_next), LinkStatus.active);
    grant.complete('active');
    expect(await starting, LinkStatus.stopped);
    expect(await emit('received', _packet), anyOf(isFalse, isNull));
    expect(await emit('received', {..._packet, 'token': _next}), isTrue);
    await adapter.close(_next);
  });

  test(
    'a late native write acknowledgement cannot outlive the sender',
    () async {
      await open();
      final ack = Completer<bool>();
      reply = (call) async => call.method == 'send' ? ack.future : null;
      final writing = adapter.send(_first, _peer, 4, 255);
      await adapter.close(_first);
      ack.complete(true);
      expect(await writing, isFalse);
    },
  );

  test(
    'stop detaches before its reply and late messages cannot cross sessions',
    () async {
      await open();
      final stopped = Completer<void>();
      reply = (call) async {
        if (call.method == 'stop') await stopped.future;
        return null;
      };
      final closing = adapter.close(_first);
      expect(await emit('seen', _seen), same(detached));
      expect(await emit('received', _packet), same(detached));
      stopped.complete();
      await closing;

      reply = (_) async => 'active';
      expect(await open(_next), LinkStatus.active);
      await emit('seen', _seen);
      expect(await emit('received', _packet), anyOf(isNull, isFalse));
      await emit('ended', {'token': _first, 'reason': 'failed'});
      await adapter.close(_first);
      expect(events, isEmpty);
      await emit('seen', {..._seen, 'token': _next});
      expect(await emit('received', {..._packet, 'token': _next}), isTrue);
      await emit('ended', {'token': _next, 'reason': 'unexpected'});
      expect(events, [
        (_next, _peer, 5),
        (_next, _peer, 4, 255),
        (_next, LinkStatus.failed),
      ]);
      await adapter.close(_next);
    },
  );
}
