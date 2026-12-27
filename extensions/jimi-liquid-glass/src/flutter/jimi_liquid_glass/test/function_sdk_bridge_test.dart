import 'dart:async';
import 'package:flet/flet.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/liquid_capability.dart';
import 'flet_projection_test.dart' show OfflineBackend;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('jimi/liquid_glass/performance');
  const session = '0123456789abcdef0123456789abcdef';

  test('function lease survives polling and is closed when service disposes', () async {
    final backend = OfflineBackend();
    final control = Control(id: 992, type: 'JimiLiquidCapability', backend: backend, properties: {});
    final service = LiquidCapabilityService(control: control)..init();
    final calls = <MethodCall>[];
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      if (call.method == 'openFunction') return {'opened': true, 'session_id': session, 'sdk_version': 1};
      if (call.method == 'functionEvents') return {'active': true, 'events': [], 'granted': []};
      return {'closed': true};
    });
    try {
      await control.invokeMethod('open_function', {'root': '/verified', 'entry': 'index.html', 'session_id': session}, const Duration(seconds: 3));
      expect((await control.invokeMethod('function_events', {'session_id': session}, const Duration(seconds: 3)))['active'], true);
      await expectLater(control.invokeMethod('function_events', {'session_id': '../bad'}, const Duration(seconds: 3)), throwsArgumentError);
      service.dispose();
      await Future<void>.delayed(Duration.zero);
      expect(calls.where((c) => c.method == 'closeFunction').single.arguments, {'session_id': session});
    } finally { messenger.setMockMethodCallHandler(channel, null); backend.dispose(); }
  });

  test('late open reply cannot leak an Activity after service disposal', () async {
    final backend = OfflineBackend();
    final control = Control(id: 993, type: 'JimiLiquidCapability', backend: backend, properties: {});
    final service = LiquidCapabilityService(control: control)..init();
    final opened = Completer<dynamic>();
    final calls = <MethodCall>[];
    final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      if (call.method == 'openFunction') return opened.future;
      return {'closed': true};
    });
    try {
      final result = control.invokeMethod('open_function', {'root': '/verified', 'entry': 'index.html'}, const Duration(seconds: 3));
      await Future<void>.delayed(Duration.zero);
      service.dispose();
      opened.complete({'opened': true, 'session_id': session});
      expect(await result, {'opened': false});
      expect(calls.where((c) => c.method == 'closeFunction').single.arguments, {'session_id': session});
    } finally { messenger.setMockMethodCallHandler(channel, null); backend.dispose(); }
  });
}
