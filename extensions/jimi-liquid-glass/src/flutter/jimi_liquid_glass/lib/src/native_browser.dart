import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

const _channel = MethodChannel('jimi/liquid_glass/performance');

/// The browser is an independent API-24 Activity, not a glass/Compose feature.
Future<bool> nativeBrowserSupported() async {
  if (kIsWeb || defaultTargetPlatform != TargetPlatform.android) return false;
  try {
    return await _channel.invokeMethod<bool>('nativeBrowserSupported') == true;
  } on MissingPluginException {
    return false;
  } on PlatformException {
    return false;
  }
}

/// Only ownership/lifecycle crosses Flet. No frame, scroll, page URL or loading
/// progress is copied into Flutter/Python, and no webpage is reconstructed here.
class NativeBrowserBridge {
  String? _session;
  bool _disposed = false;
  final _cancelledRequests = <String>{};
  final _pendingRequests = <String>{};

  static String _requestId(dynamic value) {
    if (value is! String || !RegExp(r'^[0-9a-f]{32}$').hasMatch(value)) {
      throw ArgumentError(
        'client_request_id must contain 32 lowercase hexadecimal characters',
      );
    }
    return value;
  }

  static String _sessionId(dynamic value) {
    if (value is! String ||
        value.isEmpty ||
        value.length > 200 ||
        value.runes.any((character) => character < 32)) {
      throw ArgumentError('session_id must be a nonempty bounded string');
    }
    return value;
  }

  Future<Map<String, dynamic>> open(Map args) async {
    if (_disposed) throw StateError('Browser service has been disposed');
    final url = args['url'];
    final parsed = url is String ? Uri.tryParse(url) : null;
    if (url is! String ||
        url.isEmpty ||
        url.length > 16384 ||
        url.contains('\\') ||
        url.runes.any((character) => character < 32) ||
        parsed == null ||
        !const ['http', 'https'].contains(parsed.scheme) ||
        !parsed.hasAuthority ||
        parsed.host.isEmpty ||
        parsed.userInfo.isNotEmpty) {
      throw ArgumentError('browser URL must be HTTP(S)');
    }
    final query = args['query'] ?? '';
    final dark = args['dark'] ?? false;
    if (query is! String || query.length > 4096 || dark is! bool) {
      throw ArgumentError('query must be bounded text; dark must be a boolean');
    }
    final forwarded = <String, dynamic>{
      'url': url,
      'query': query,
      'dark': dark,
    };
    final request = args['client_request_id'];
    if (request != null) {
      forwarded['client_request_id'] = _requestId(request);
    }
    final colors = {
      'bgcolor': '#FFFFFF',
      'accent': '#0088FF',
      'text_color': '#15171B',
    };
    for (final entry in colors.entries) {
      final color = args[entry.key] ?? entry.value;
      if (color is! String ||
          !RegExp(r'^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$').hasMatch(color)) {
        throw ArgumentError('browser colors must be hexadecimal colors');
      }
      forwarded[entry.key] = color;
    }
    if (!await nativeBrowserSupported()) {
      throw UnsupportedError(
        'This Android client does not contain the native browser',
      );
    }
    if (_disposed) throw StateError('Browser service has been disposed');
    if (request != null && _cancelledRequests.contains(request)) {
      throw StateError('Browser request was cancelled');
    }
    Map<String, dynamic>? result;
    if (request is String) _pendingRequests.add(request);
    try {
      result = await _channel.invokeMapMethod<String, dynamic>(
        'openNativeBrowser',
        forwarded,
      );
    } on PlatformException catch (error) {
      // Flet's generic method error otherwise loses the launch stage. Only
      // forward a fixed code, never an Android exception containing a URL.
      return {
        'opened': false,
        'error_code':
            const {
              'native_browser_activity_missing',
              'native_browser_unavailable',
              'native_browser_launch_failed',
            }.contains(error.code)
            ? error.code
            : 'native_browser_launch_failed',
      };
    } finally {
      if (request is String) _pendingRequests.remove(request);
    }
    if (result == null || result['opened'] != true) {
      throw StateError('Native browser did not open');
    }
    final session = _sessionId(result['session_id']);
    if (_disposed ||
        (request != null && _cancelledRequests.contains(request))) {
      await _close(session);
      throw StateError('Browser request was cancelled during launch');
    }
    _session = session;
    return {'opened': true, 'session_id': session};
  }

  Future<Map<String, dynamic>> state(Map args) async {
    final session = _sessionId(args['session_id']);
    if (_disposed) return {'open': false};
    final result = await _channel.invokeMapMethod<String, dynamic>(
      'nativeBrowserState',
      {'session_id': session},
    );
    if (result == null || result['open'] is! bool) {
      throw StateError('Native browser returned an invalid lifecycle state');
    }
    if (result['open'] == false && _session == session) _session = null;
    return {'open': result['open']};
  }

  Future<void> close(Map args) async {
    final session = _sessionId(args['session_id']);
    await _close(session);
    if (_session == session) _session = null;
  }

  Future<void> cancelRequest(Map args) async {
    final request = _requestId(args['client_request_id']);
    if (_cancelledRequests.length >= 64 &&
        !_cancelledRequests.contains(request)) {
      _cancelledRequests.remove(_cancelledRequests.first);
    }
    _cancelledRequests.add(request);
    try {
      await _channel
          .invokeMethod<void>('cancelNativeBrowserRequest', {
            'client_request_id': request,
          })
          .timeout(const Duration(seconds: 2));
    } on MissingPluginException {
      // Older clients retain exact-session close compatibility.
    } on PlatformException {
      // Android engine/Activity destruction is also a final cleanup owner.
    } on TimeoutException {
      // Bounded cleanup; the native request tombstone handles late launches.
    }
  }

  Future<void> _close(String session) async {
    try {
      await _channel
          .invokeMethod<void>('closeNativeBrowser', {'session_id': session})
          .timeout(const Duration(seconds: 2));
    } on MissingPluginException {
      // Disposing an older preview must not make the whole app fail.
    } on PlatformException {
      // The Android activity/engine lifecycle also owns final WebView disposal.
    } on TimeoutException {
      // No disposal/background task is allowed to wait forever for the engine.
    }
  }

  void dispose() {
    if (_disposed) return;
    _disposed = true;
    for (final request in _pendingRequests.toList()) {
      unawaited(cancelRequest({'client_request_id': request}));
    }
    final session = _session;
    _session = null;
    if (session != null) unawaited(_close(session));
  }
}
