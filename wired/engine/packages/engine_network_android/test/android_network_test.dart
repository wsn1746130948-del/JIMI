import 'package:engine_core/engine_core.dart';
import 'package:engine_network/engine_network.dart';
import 'package:engine_network_android/engine_network_android.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  final messenger =
      TestWidgetsFlutterBinding.ensureInitialized().defaultBinaryMessenger;
  const channel = MethodChannel('dev.wired.network/default_route');
  final origin = Uri.parse('https://example.invalid');
  late EngineCore core;
  late List<MethodCall> calls;
  late String response;

  Future<void> changed(Object? session, Object? revision) async {
    final bytes = channel.codec.encodeMethodCall(
      MethodCall('changed', {'owner': session, 'revision': revision}),
    );
    await messenger.handlePlatformMessage(channel.name, bytes, (_) {});
  }

  setUp(() async {
    response = 'monitoring';
    calls = [];
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return call.method == 'start' ? response : null;
    });
    core = EngineCore()..register(NetworkModule(allowedOrigins: [origin]));
    await core.start();
  });

  tearDown(() async {
    await core.stop();
    messenger.setMockMethodCallHandler(channel, null);
  });

  test(
    'no registration is implicit and the optional module requires network',
    () async {
      expect(core.optional<AndroidNetworkStatus>(), isNull);
      expect(calls, isEmpty);
      final empty = EngineCore()..register(AndroidNetworkModule());
      await expectLater(empty.start(), throwsA(isA<EngineException>()));
      expect(calls, isEmpty);
    },
  );

  test(
    'offline policy does not touch the channel even when opted in',
    () async {
      final offline =
          EngineCore()
            ..register(AndroidNetworkModule())
            ..register(NetworkModule());
      await offline.start();
      final status = offline.service<AndroidNetworkStatus>();
      expect(status.state, AndroidNetworkState.offline);
      await offline.stop();
      expect(status.state, AndroidNetworkState.stopped);
      expect(calls, isEmpty);
    },
  );

  test(
    'missing permission leaves the network service intact and supports reattachment',
    () async {
      final network = core.service<NetworkClient>();
      response = 'permissionMissing';
      await core.attach(AndroidNetworkModule());
      expect(
        core.service<AndroidNetworkStatus>().state,
        AndroidNetworkState.permissionMissing,
      );
      await core.detach('engine_network_android');
      expect(calls.map((c) => c.method), ['start']);
      response = 'monitoring';
      await core.attach(AndroidNetworkModule());
      expect(
        core.service<AndroidNetworkStatus>().state,
        AndroidNetworkState.monitoring,
      );
      expect(core.service<NetworkClient>(), same(network));
      await expectLater(
        core.detach('engine_network'),
        throwsA(isA<EngineException>()),
      );
    },
  );

  test(
    'missing plugin is surfaced as unavailable without stopping HTTP',
    () async {
      messenger.setMockMethodCallHandler(channel, null);
      await core.attach(AndroidNetworkModule());
      expect(
        core.service<AndroidNetworkStatus>().state,
        AndroidNetworkState.unavailable,
      );
      expect(core.service<NetworkClient>().permits(origin), isTrue);
    },
  );

  test(
    'owner and monotonically increasing revision filter stale events',
    () async {
      final module = AndroidNetworkModule();
      await core.attach(module);
      final old = core.service<AndroidNetworkStatus>();
      final session = calls.single.arguments['owner'] as int;
      expect(old.revision, 0);
      await changed(session, 1);
      await changed(session, 3);
      await changed(session, 3);
      await changed(session, 2);
      await changed(session, '4');
      await changed(session + 1, 7);
      expect(old.revision, 3);
      await core.detach('engine_network_android');
      expect(old.state, AndroidNetworkState.stopped);
      expect(calls.last.arguments, {'owner': session});
      await core.attach(module);
      final fresh = core.service<AndroidNetworkStatus>();
      final next = calls.last.arguments['owner'];
      expect(next, isNot(session));
      await changed(session, 12);
      expect(fresh.revision, 0);
      await changed(next, 1);
      expect(fresh.revision, 1);
      await core.stop();
      expect(fresh.state, AndroidNetworkState.stopped);
      expect(calls.map((c) => c.method), ['start', 'stop', 'start', 'stop']);
    },
  );

  test('a second owner cannot replace the live handler', () async {
    await core.attach(AndroidNetworkModule());
    final other =
        EngineCore()
          ..register(NetworkModule(allowedOrigins: [origin]))
          ..register(AndroidNetworkModule());
    await expectLater(other.start(), throwsA(isA<EngineException>()));
    await changed(calls.single.arguments['owner'], 1);
    expect(core.service<AndroidNetworkStatus>().revision, 1);
    expect(core.service<NetworkClient>().activeCount, 0);
  });
}
