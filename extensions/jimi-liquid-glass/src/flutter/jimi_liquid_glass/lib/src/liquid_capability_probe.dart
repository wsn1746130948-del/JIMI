import 'dart:async';

const nativeMotionCapabilities = <String, dynamic>{
  'native_page_motion': true,
  'scene_snapshot_motion': true,
  'minimal_tabs': true,
  'function_grid': true,
  'function_viewer': true,
  'chat_avatar_flight': true,
  'primary_motion_scope': true,
  'performance_mode': true,
  'advanced_materials': true,
  'direct_primary_motion': true,
  'floating_chat': true,
  'keyboard_fixed_viewport': true,
  'header_viewport': true,
  'floating_dialog_actions': true,
  'center_tip': true,
};

/// Motion has a one-second bridge budget. Optional browser discovery must fit
/// inside it even when the Android channel is not ready yet.
Future<Map<String, dynamic>> probeMotionCapabilities({
  Future<bool> Function()? browser,
  Future<bool> Function()? nativeBrowser,
}) async {
  Future<bool> optionalBrowser(Future<bool> Function()? probe) async {
    try {
      return probe == null
          ? false
          : await probe().timeout(const Duration(milliseconds: 500));
    } catch (_) {
      return false;
    }
  }

  final readiness = await Future.wait([
    optionalBrowser(browser),
    optionalBrowser(nativeBrowser),
  ]);
  return {
    ...nativeMotionCapabilities,
    'embedded_browser': readiness[0],
    'native_browser': readiness[1],
  };
}

/// Share an in-flight GPU warm-up, retaining only a successful result. A
/// temporary failure must not disable glass for the rest of the app session.
class RecoverableCapabilityWarmup {
  RecoverableCapabilityWarmup(this._warm);

  final Future<Map<String, dynamic>> Function() _warm;
  Future<Map<String, dynamic>>? _pending;

  Future<Map<String, dynamic>> call() => _pending ??= _run();

  Future<Map<String, dynamic>> _run() async {
    // Enter another microtask so _pending has been assigned even when the
    // injected/native warm-up fails synchronously.
    await Future<void>.value();
    try {
      final result = await _warm();
      if (result['available'] != true || result['shader_ready'] != true) {
        _pending = null;
      }
      return result;
    } catch (_) {
      _pending = null;
      rethrow;
    }
  }
}

/// Optional Android probes are independent of the shader gate. In particular,
/// a WebView/activity channel must not hold up or reject a working renderer.
Future<Map<String, dynamic>> probeLiquidCapabilities({
  required Future<Map<String, dynamic>> Function() shader,
  required Future<Map<String, dynamic>> Function() compose,
  Future<bool> Function()? browser,
  Future<bool> Function()? nativeBrowser,
  Duration shaderTimeout = const Duration(seconds: 8),
  Duration optionalTimeout = const Duration(seconds: 2),
}) async {
  Future<Map<String, dynamic>> shaderResult() async {
    try {
      return await shader().timeout(shaderTimeout);
    } on TimeoutException {
      return {
        'available': false,
        'shader_ready': false,
        'retryable': true,
        'reason': '玻璃着色器仍在初始化，请重试',
      };
    } catch (error) {
      return {
        'available': false,
        'shader_ready': false,
        'retryable': true,
        'reason': '玻璃着色器初始化失败：$error',
      };
    }
  }

  Future<Map<String, dynamic>> composeResult() async {
    try {
      return await compose().timeout(optionalTimeout);
    } catch (error) {
      return {'compose_primary': false, 'compose_reason': '$error'};
    }
  }

  Future<Map<String, dynamic>> browserResult(
    Future<bool> Function()? probe,
    String key,
  ) async {
    try {
      return {
        key: probe == null ? false : await probe().timeout(optionalTimeout),
      };
    } catch (error) {
      return {key: false, '${key}_reason': '$error'};
    }
  }

  final results = await Future.wait([
    shaderResult(),
    composeResult(),
    browserResult(browser, 'embedded_browser'),
    browserResult(nativeBrowser, 'native_browser'),
  ]);
  return {...results[0], ...results[1], ...results[2], ...results[3]};
}
