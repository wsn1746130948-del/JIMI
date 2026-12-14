import 'package:engine_usage/engine_usage.dart';
import 'package:engine_usage_android/engine_usage_android.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('test.adapter/usage');
  const adapter = AndroidUsageAdapter(channel: channel);
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  tearDown(() => messenger.setMockMethodCallHandler(channel, null));

  test('accepts a host channel and decodes a successful aggregate', () async {
    final methods = <String>[];
    messenger.setMockMethodCallHandler(channel, (call) async {
      methods.add(call.method);
      return switch (call.method) {
        'hasUsageAccess' || 'openUsageSettings' => true,
        'queryRecentUsage' => {
          'status': 'ok',
          'windowStartMs': 0,
          'windowEndMs': 5,
          'apps': [
            {'packageName': 'example.app', 'label': ' App ', 'foregroundMs': 3},
          ],
        },
        _ => throw UnsupportedError(call.method),
      };
    });
    expect(await adapter.hasAccess(), isTrue);
    expect(await adapter.openSettings(), isTrue);
    final record = (await adapter.readRecent()).apps.single;
    expect(
      [record.packageName, record.label, record.foregroundMs],
      ['example.app', 'App', 3],
    );
    expect(methods, [
      'hasUsageAccess',
      'openUsageSettings',
      'queryRecentUsage',
    ]);
  });

  test(
    'denial, unsupported settings, and invalid wire never return a snapshot',
    () async {
      messenger.setMockMethodCallHandler(
        channel,
        (call) async =>
            call.method == 'queryRecentUsage' ? {'status': 'denied'} : false,
      );
      expect(await adapter.hasAccess(), isFalse);
      expect(await adapter.openSettings(), isFalse);
      await expectLater(
        adapter.readRecent(),
        throwsA(isA<UsageAccessDenied>()),
      );
      messenger.setMockMethodCallHandler(
        channel,
        (_) async => {'status': 'unavailable'},
      );
      await expectLater(adapter.readRecent(), throwsStateError);
      messenger.setMockMethodCallHandler(
        channel,
        (_) async => {'status': 'ok'},
      );
      await expectLater(adapter.readRecent(), throwsFormatException);
      messenger.setMockMethodCallHandler(channel, (_) async => null);
      await expectLater(adapter.hasAccess(), throwsFormatException);
    },
  );
}
