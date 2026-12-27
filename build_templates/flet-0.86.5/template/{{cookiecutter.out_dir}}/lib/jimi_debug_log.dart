// Transport responses carry a call ID but no method name. Redact the envelope
// in both directions before Flutter's debug printer splits long lines.
final _controlMethod = RegExp(r'^[A-Za-z_][A-Za-z0-9_]*(?:\(\d+\))?\.\w+\(');
final _controlPatch = RegExp(r'^Control\(\d+\)\.applyPatch:');

String? jimiDebugSummary(String? message) {
  if (message == null) return null;
  if (message.startsWith('Received message:')) return 'Flet received a message [payload omitted]';
  if (message.startsWith('_send:')) return 'Flet sent a message [payload omitted]';
  if (message.startsWith('Registering web client:')) return 'Registering web client [payload omitted]';
  if (message.startsWith('ErrorControl build:')) return 'ErrorControl build [message omitted]';
  final patch = _controlPatch.matchAsPrefix(message);
  if (patch != null) return '${patch.group(0)} [payload omitted]';
  final call = _controlMethod.matchAsPrefix(message);
  return call == null ? message : '${call.group(0)}[arguments omitted])';
}
