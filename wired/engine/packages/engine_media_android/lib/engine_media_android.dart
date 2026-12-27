import 'dart:async';

import 'package:engine_media/engine_media.dart';
import 'package:flutter/services.dart';

/// One owner per Flutter engine. Nothing is opened before a picker or load.
/// A content URI is valid only after selection in this backend's lifetime.
final class AndroidMediaBackend implements MediaBackend, MediaFilePicker {
  static const _channel = MethodChannel('dev.wired.media/local');
  static int _serial = 0;
  static AndroidMediaBackend? _active;
  final _owner = ++_serial;
  final _events = StreamController<MediaEvent>.broadcast();
  final _selected = <String, Uri>{};
  Future<void>? _opening;
  bool _closed = false;
  bool _visible = true;
  int? _token;

  @override
  Stream<MediaEvent> get events => _events.stream;

  Future<void> _open() async {
    if (_active != null && _active != this) {
      throw StateError('Another media session is active');
    }
    _active = this;
    _channel.setMethodCallHandler(_receive);
    try {
      await _channel.invokeMethod<void>('open', {
        'owner': _owner,
        'visible': _visible,
      });
    } catch (_) {
      _detach();
      rethrow;
    }
  }

  void _detach() {
    if (_active != this) return;
    _channel.setMethodCallHandler(null);
    _active = null;
  }

  Future<T?> _call<T>(
    String method, [
    Map<String, Object> args = const {},
  ]) async {
    if (_closed) throw StateError('Media session closed');
    final opening = _opening ??= _open();
    try {
      await opening;
    } catch (_) {
      if (_opening == opening) _opening = null;
      rethrow;
    }
    if (_closed) return null;
    return _channel.invokeMethod<T>(method, {'owner': _owner, ...args});
  }

  Future<void> _receive(MethodCall call) async {
    final data = call.arguments;
    final token = _token;
    if (_closed ||
        token == null ||
        call.method != 'event' ||
        data is! Map ||
        data['owner'] != _owner ||
        data['token'] != token) {
      return;
    }
    final kind =
        MediaEventKind.values.where((k) => k.name == data['kind']).firstOrNull;
    if (kind == null) return;
    Duration? sample(Object? ms) =>
        ms is int && ms >= 0 && ms <= 0x7fffffff
            ? Duration(milliseconds: ms)
            : null;
    _events.add(
      MediaEvent(
        token,
        kind,
        position: sample(data['position']),
        duration: sample(data['duration']),
      ),
    );
  }

  @override
  Future<MediaItem?> pickAudio() async {
    final data = await _call<Object>('pickAudio');
    if (_closed || data == null) return null;
    if (data case {
      'id': String id,
      'title': String title,
      'uri': String value,
    }) {
      final source = Uri.tryParse(value);
      if (source != null &&
          source.scheme == 'content' &&
          source.host.isNotEmpty &&
          id.isNotEmpty &&
          title.trim().isNotEmpty) {
        _selected[id] = source;
        return MediaItem(id: id, title: title, source: source);
      }
    }
    throw const FormatException('Invalid document result');
  }

  @override
  Future<String?> pickTimedText() async {
    final value = await _call<String>('pickTimedText');
    return _closed ? null : value;
  }

  @override
  Future<void> load(MediaItem item, int token) async {
    if (_selected[item.id] != item.source) {
      throw ArgumentError('Select local audio using pickAudio first');
    }
    _token = token;
    await _call<void>('load', {'token': token, 'id': item.id});
  }

  @override
  Future<void> play(int token) => _call<void>('play', {'token': token});

  @override
  Future<void> pause(int token) => _call<void>('pause', {'token': token});

  @override
  Future<void> seek(int token, Duration position) => _call<void>('seek', {
    'token': token,
    'position': position.inMilliseconds.clamp(0, 0x7fffffff),
  });

  @override
  Future<void> setVisible(bool visible) async {
    if (_closed || _visible == visible) return;
    _visible = visible;
    if (_opening != null) await _call<void>('visible', {'visible': visible});
  }

  @override
  Future<void> stop(int token) async {
    if (_closed || _token != token) return;
    _token = null;
    await _call<void>('stop', {'token': token});
  }

  @override
  Future<void> dispose() async {
    if (_closed) return;
    _closed = true;
    _token = null;
    _selected.clear();
    try {
      if (_active == this) {
        _detach();
        await _channel.invokeMethod<void>('close', {'owner': _owner});
      }
    } finally {
      await _events.close();
    }
  }
}
