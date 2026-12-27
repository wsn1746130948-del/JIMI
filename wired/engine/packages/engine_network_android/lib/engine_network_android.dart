/// Optional Android observer. No channel calls occur for an offline policy.
library;

import 'package:engine_core/engine_core.dart';
import 'package:engine_network/engine_network.dart';
import 'package:flutter/services.dart';

enum AndroidNetworkState {
  offline,
  permissionMissing,
  unavailable,
  monitoring,
  stopped,
}

/// Observation status only. It says nothing about Internet reachability.
final class AndroidNetworkStatus {
  AndroidNetworkStatus._();
  AndroidNetworkState _state = AndroidNetworkState.offline;
  int _revision = 0;

  AndroidNetworkState get state => _state;

  /// Latest source revision, ignoring duplicates and stale callbacks.
  int get revision => _revision;
}

final class AndroidNetworkModule extends EngineModule {
  static const _channel = MethodChannel('dev.wired.network/default_route');
  static int _last = 0;
  static AndroidNetworkStatus? _owner;
  AndroidNetworkStatus? _status;
  int _session = 0;

  @override
  String get id => 'engine_network_android';
  @override
  Version get version => Version(0, 1, 0);
  @override
  VersionConstraint get supportedCore => VersionConstraint.parse('^0.1.0');
  @override
  Map<String, VersionConstraint> get dependencies => {
    'engine_network': VersionConstraint.parse('^0.1.0'),
  };

  @override
  Future<void> start(EngineContext context) async {
    final client = context.service<NetworkClient>();
    final status = _status = AndroidNetworkStatus._();
    context.provide<AndroidNetworkStatus>(status);
    if (client.allowedOrigins.isEmpty) return;
    if (_owner != null) {
      throw StateError('This Flutter engine already has a route observer');
    }
    final session = _session = ++_last;
    _owner = status;
    _channel.setMethodCallHandler((call) async {
      final fields = call.arguments;
      if (_owner != status ||
          call.method != 'changed' ||
          fields is! Map ||
          fields['owner'] != session) {
        return;
      }
      final revision = fields['revision'];
      if (revision is! int || revision <= status._revision) return;
      status._revision = revision;
      client.networkChanged();
    });
    try {
      final result = await _channel.invokeMethod<String>('start', {
        'owner': session,
      });
      status._state = switch (result) {
        'monitoring' => AndroidNetworkState.monitoring,
        'permissionMissing' => AndroidNetworkState.permissionMissing,
        _ => AndroidNetworkState.unavailable,
      };
    } on MissingPluginException {
      status._state = AndroidNetworkState.unavailable;
    } on PlatformException {
      status._state = AndroidNetworkState.unavailable;
    }
    if (status.state != AndroidNetworkState.monitoring) _unbind();
  }

  void _unbind() {
    _owner = null;
    _channel.setMethodCallHandler(null);
  }

  @override
  Future<void> stop() async {
    final status = _status;
    if (status == null) return;
    _status = null;
    status._state = AndroidNetworkState.stopped;
    if (_owner != status) return;
    _unbind();
    try {
      await _channel.invokeMethod<void>('stop', {'owner': _session});
    } on MissingPluginException {
      // The native engine already detached and removed its callback.
    }
  }
}
