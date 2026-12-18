import 'dart:async';
import 'package:engine_core/host.dart';
import 'package:flutter/services.dart';

/// One activity, not a package: Android may publish several launcher entries.
typedef RigApp = ({String id, String name, String packageName});
typedef RigControlResult = ({
  bool ok,
  String message,
  bool? enabled,
  int? value
});

abstract interface class RigHost {
  Stream<String> get events;
  Future<List<RigApp>> apps();
  Future<Uint8List?> icon(String id);
  Future<Map<String, dynamic>> snapshot({String? scope});
  Future<List<String>?> getPins();
  Future<bool> setPins(List<String> ids);
  Future<bool> launch(String id, Rect bounds);
  Future<bool> jimi(Rect bounds);
  Future<bool> action(String name);
  Future<RigControlResult> control(String target, String operation,
      {int? value});
  Future<bool> route(String destination);

  /// Returns whether Android owns the copy confirmation. Errors throw.
  Future<bool> copyAnswer(String text);
  Future<List<Map<String, dynamic>>> tasks();
  Future<bool> saveTask(String id, String text, bool done);
  Future<bool> removeTask(String id);
  Future<String?> panelSession();
  Future<Map<String, dynamic>> panel(String action,
      {String thread = '', String? text, int? before, String? session});
  Future<Uint8List?> panelAvatar(String id);
  Future<void> cancelPanel();
  Future<Map<String, String>> preferences();
  Future<bool> preference(String key, String value);
  Future<bool> customLock(bool enabled);
  Future<bool> previewLock();
  Future<double> wallpaperScale();
  Future<String> sharedArt();
  Future<String> applyWallpaper(Uint8List image, String frame);
}

/// This module is only mounted in the Ultra Android host. The JIMI Python
/// process, its sessions and the general-purpose wired core are independent.
class RigHostModule extends EngineModule {
  @override
  String get id => 'ultra_android';
  @override
  Version get version => Version(0, 4, 0);
  _AndroidHost? _service;
  @override
  void start(EngineContext context) {
    final service = _AndroidHost();
    _service = service;
    context.provide<RigHost>(service);
  }

  @override
  void stop() {
    _service?.dispose();
    _service = null;
  }
}

class _AndroidHost implements RigHost {
  static const _channel = MethodChannel('dev.wired.ultra/host');
  final _events = StreamController<String>.broadcast();
  _AndroidHost() {
    _channel.setMethodCallHandler((call) async {
      _events.add(call.method);
    });
  }
  @override
  Stream<String> get events => _events.stream;

  void dispose() {
    _channel.setMethodCallHandler(null);
    _events.close();
  }

  @override
  Future<List<RigApp>> apps() async {
    final rows = await _channel.invokeListMethod<dynamic>('apps');
    return [
      for (final row in rows ?? const [])
        if (row
            case {
              'id': String id,
              'name': String name,
              'packageName': String packageName
            })
          (id: id, name: name, packageName: packageName),
    ];
  }

  @override
  Future<Uint8List?> icon(String id) =>
      _channel.invokeMethod<Uint8List>('icon', id);
  @override
  Future<Map<String, dynamic>> snapshot({String? scope}) async =>
      await _channel.invokeMapMethod<String, dynamic>('snapshot', scope) ?? {};
  @override
  Future<List<String>?> getPins() =>
      _channel.invokeListMethod<String>('getPins');
  @override
  Future<bool> setPins(List<String> ids) => _call('setPins', ids);
  @override
  Future<bool> launch(String id, Rect bounds) =>
      _call('launch', {'id': id, ..._from(bounds)});
  @override
  Future<bool> jimi(Rect bounds) => _call('jimi', _from(bounds));
  Map<String, double> _from(Rect bounds) => {
        'x': bounds.left,
        'y': bounds.top,
        'w': bounds.width,
        'h': bounds.height,
      };
  @override
  Future<bool> action(String name) => _call('action', name);
  @override
  Future<RigControlResult> control(String target, String operation,
      {int? value}) async {
    final response =
        await _channel.invokeMapMethod<String, dynamic>('control', {
      'target': target,
      'operation': operation,
      if (value != null) 'value': value,
    }).timeout(const Duration(seconds: 5));
    if (response case {'ok': bool ok, 'message': String message}
        when message.isNotEmpty) {
      return (
        ok: ok,
        message: message,
        enabled: response['enabled'] as bool?,
        value: response['value'] as int?
      );
    }
    return (ok: false, message: '系统没有返回操作结果。', enabled: null, value: null);
  }

  @override
  Future<bool> route(String destination) => _call('route', destination);
  @override
  Future<bool> copyAnswer(String text) async {
    final feedback = await _channel.invokeMethod<bool>('copyAnswer', text);
    if (feedback == null) throw PlatformException(code: 'copy');
    return feedback;
  }

  @override
  Future<List<Map<String, dynamic>>> tasks() async => [
        for (final item
            in await _channel.invokeListMethod<dynamic>('getTasks') ?? [])
          if (item is Map) Map<String, dynamic>.from(item),
      ];
  @override
  Future<bool> saveTask(String id, String text, bool done) =>
      _call('saveTask', {'id': id, 'text': text, 'done': done});
  @override
  Future<bool> removeTask(String id) => _call('removeTask', id);
  @override
  Future<String?> panelSession() =>
      _channel.invokeMethod<String>('panelSession');
  @override
  Future<Map<String, dynamic>> panel(String action,
          {String thread = '',
          String? text,
          int? before,
          String? session}) async =>
      await _channel.invokeMapMethod<String, dynamic>('panelRequest', {
        'action': action,
        'thread': thread,
        if (session != null && session.isNotEmpty) 'session': session,
        if (text != null) 'text': text,
        if (before != null && before > 0) 'before': before,
      }) ??
      {'error': 'unavailable'};
  @override
  Future<Uint8List?> panelAvatar(String id) =>
      _channel.invokeMethod<Uint8List>('panelAvatar', id);
  @override
  Future<void> cancelPanel() async {
    try {
      await _channel.invokeMethod<bool>('panelCancel');
    } on PlatformException {
      // The host also cancels outstanding requests when the activity pauses.
    } on MissingPluginException {
      return;
    }
  }

  @override
  Future<Map<String, String>> preferences() async =>
      await _channel.invokeMapMethod<String, String>('getPreferences') ?? {};
  @override
  Future<bool> preference(String key, String value) =>
      _call('preference', {'key': key, 'value': value});
  @override
  Future<bool> customLock(bool enabled) => _call('customLock', enabled);
  @override
  Future<bool> previewLock() => _call('previewLock');
  @override
  Future<double> wallpaperScale() async =>
      await _channel.invokeMethod<double>('wallpaperScale') ?? 1.0;
  @override
  Future<String> sharedArt() async =>
      await _channel.invokeMethod<String>('sharedArt') ?? '';
  @override
  Future<String> applyWallpaper(Uint8List image, String frame) async =>
      await _channel.invokeMethod<String>(
          'applyWallpaper', {'image': image, 'frame': frame}) ??
      'failed';

  Future<bool> _call(String method, [Object? arg]) async =>
      await _channel.invokeMethod<bool>(method, arg) ?? false;
}
