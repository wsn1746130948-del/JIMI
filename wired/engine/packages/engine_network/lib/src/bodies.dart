part of '../engine_network.dart';

const _forbidden = {
  'host',
  'connection',
  'transfer-encoding',
  'content-length',
  'content-type',
  'trailer',
  'upgrade',
  'proxy-authorization',
  'proxy-connection',
  'expect',
  'te',
  'accept-encoding',
};
final _name = RegExp(r'^[A-Za-z0-9_.-]+$');
final _nonPrintable = RegExp(r'[^\x20-\x7e]');

Map<String, String> _headers(Map<String, String> input) {
  final map = <String, String>{};
  for (final entry in input.entries) {
    final key = entry.key.toLowerCase();
    if (_forbidden.contains(key) ||
        map.containsKey(key) ||
        !_name.hasMatch(entry.key) ||
        _nonPrintable.hasMatch(entry.value)) {
      throw const NetworkException(NetworkFailure.invalidRequest);
    }
    map[key] = entry.value;
  }
  return map;
}

final class _Payload {
  _Payload(this.type, this.prefix, this.length,
      {this.open, this.suffix = const []});

  final String type;
  final List<int> prefix;
  final int length;
  final Stream<List<int>> Function()? open;
  final List<int> suffix;

  factory _Payload.json(Object? value) {
    try {
      final bytes = utf8.encode(jsonEncode(value));
      return _Payload('application/json; charset=utf-8', bytes, bytes.length);
    } catch (_) {
      throw const NetworkException(NetworkFailure.invalidRequest);
    }
  }

  factory _Payload.multipart(
      String filename,
      int length,
      Stream<List<int>> Function() open,
      String field,
      String mime,
      Map<String, String> fields,
      int limit) {
    if (length < 0 ||
        !_name.hasMatch(field) ||
        fields.containsKey(field) ||
        !RegExp(r'^[a-zA-Z0-9_+.-]+/[a-zA-Z0-9_+.-]+$').hasMatch(mime)) {
      throw const NetworkException(NetworkFailure.invalidRequest);
    }
    if (length > limit) throw const NetworkException(NetworkFailure.tooLarge);
    final leaf = filename
        .split(RegExp(r'[/\\]'))
        .last
        .replaceAll(RegExp(r'[\x00-\x1f\x7f"]'), '_');
    if (leaf.isEmpty || leaf == '.' || leaf == '..') {
      throw const NetworkException(NetworkFailure.invalidRequest);
    }
    final random = Random.secure();
    final mark = 'wired' +
        base64Url.encode(List.generate(18, (_) => random.nextInt(256)));
    final head = StringBuffer();
    for (final entry in fields.entries) {
      if (!_name.hasMatch(entry.key))
        throw const NetworkException(NetworkFailure.invalidRequest);
      head.write(
          '--$mark\r\nContent-Disposition: form-data; name="${entry.key}"\r\n\r\n${entry.value}\r\n');
      if (head.length > limit - length)
        throw const NetworkException(NetworkFailure.tooLarge);
    }
    head.write(
        '--$mark\r\nContent-Disposition: form-data; name="$field"; filename="$leaf"\r\nContent-Type: $mime\r\n\r\n');
    final start = utf8.encode(head.toString());
    final end = utf8.encode('\r\n--$mark--\r\n');
    return _Payload('multipart/form-data; boundary=$mark', start,
        start.length + length + end.length,
        open: open, suffix: end);
  }
}

Future<Uint8List> _collect(
    Stream<List<int>> stream, void Function() check) async {
  final all = BytesBuilder(copy: false);
  await for (final bytes in stream) {
    check();
    all.add(bytes);
  }
  return all.takeBytes();
}

Future<Object?> _readJson(
    Stream<List<int>> stream, void Function() check) async {
  final data = await _collect(stream, check);
  check();
  if (data.isEmpty) return null;
  try {
    return jsonDecode(utf8.decode(data));
  } catch (_) {
    throw const NetworkException(NetworkFailure.invalidData);
  }
}

Future<void> _deliver<T>(FutureOr<void> Function(T) callback, T data) async {
  try {
    await callback(data);
  } catch (_) {
    throw const NetworkException(NetworkFailure.consumer);
  }
}

/// A blank line dispatches one complete SSE event. Never infer an event from
/// an incomplete tail or reconnect a non-idempotent POST.
Future<void> _events(Stream<List<int>> bytes, void Function() check,
    FutureOr<void> Function(NetworkEvent) onEvent) async {
  var id = '', type = '';
  final data = StringBuffer();
  await for (final line
      in bytes.transform(utf8.decoder).transform(const LineSplitter())) {
    check();
    if (line.isEmpty) {
      if (data.isNotEmpty) {
        final event = NetworkEvent(
            data: data.toString().substring(1),
            type: type.isEmpty ? 'message' : type,
            id: id);
        await _deliver(onEvent, event);
      }
      data.clear();
      type = '';
      continue;
    }
    if (line.startsWith(':')) continue;
    final split = line.indexOf(':');
    final key = split < 0 ? line : line.substring(0, split);
    var value = split < 0 ? '' : line.substring(split + 1);
    if (value.startsWith(' ')) value = value.substring(1);
    switch (key) {
      case 'data':
        data
          ..write('\n')
          ..write(value);
      case 'event':
        type = value;
      case 'id':
        if (!value.contains('\x00')) id = value;
    }
  }
}
