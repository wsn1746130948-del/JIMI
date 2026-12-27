import '../../build_templates/flet-0.86.5/template/%7B%7Bcookiecutter.out_dir%7D%7D/lib/jimi_debug_log.dart';

void main() {
  const canary = 'private-fixture-0523\nsecond-line-private';
  for (final logged in [
    'Received message: [8, {name: minimind_generate, args: {prompt: $canary}}]',
    '_send: MessageAction.invokeMethod {call_id: test, result: $canary}',
    'JimiUpdateNative(8).minimind_generate({prompt: $canary})',
    'JimiUpdateNative(8).background_messages_configure({grant: $canary})',
    'JimiUpdateNative(8).private_chat_configure({grant: $canary})',
    'Control(8).applyPatch: [0, {value: $canary}], shouldNotify = true',
    'TextField(6).on_change($canary)',
    'Registering web client: $canary',
  ]) {
    final safe = jimiDebugSummary(logged)!;
    if (safe.contains('private-fixture') || safe.contains('second-line') || safe == logged) {
      throw StateError('Private fixture was not stripped from a Flutter diagnostic');
    }
  }
  if (jimiDebugSummary('Reconnect in 1000 milliseconds') != 'Reconnect in 1000 milliseconds' ||
      jimiDebugSummary(null) != null) throw StateError('Unrelated diagnostics were lost');
}
