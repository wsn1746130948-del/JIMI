import 'package:engine_usage/engine_usage.dart';
import 'package:flutter/services.dart';

/// Android adapter for the native usage channel implemented by the host. The
/// default channel is the acceptance host's v0.3 protocol, so the Kotlin
/// reader does not need to change during migration. Hosts may supply a channel
/// with a different name and the same methods.
final class AndroidUsageAdapter implements UsagePlatformAdapter {
  const AndroidUsageAdapter({
    this.channel = const MethodChannel('dev.example.engine_acceptance/usage'),
  });
  final MethodChannel channel;

  @override
  Future<bool> hasAccess() async {
    final allowed = await channel.invokeMethod<bool>('hasUsageAccess');
    if (allowed == null) throw const FormatException('Missing access status.');
    return allowed;
  }

  @override
  Future<bool> openSettings() async =>
      await channel.invokeMethod<bool>('openUsageSettings') == true;

  @override
  Future<UsageSnapshot> readRecent() async {
    final reply = await channel.invokeMapMethod<Object?, Object?>(
      'queryRecentUsage',
    );
    if (reply?['status'] == 'denied') throw const UsageAccessDenied();
    if (reply == null || reply['status'] != 'ok') {
      throw StateError('Usage statistics unavailable.');
    }
    return UsageSnapshot.fromMap(reply);
  }
}
