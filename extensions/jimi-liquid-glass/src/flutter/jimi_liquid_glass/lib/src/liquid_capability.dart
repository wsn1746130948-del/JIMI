// 维护说明（职责与约束）
// Flet 服务入口，向 Python 返回当前原生客户端可用的材质、页面和交互能力。
// 能力缺失时返回明确结果，调用方才能保持旧界面可用；不要把探测失败冒充为成功。

import 'package:flet/flet.dart';
import 'package:flutter/services.dart';

import 'liquid_frame_metrics.dart';
import 'liquid_surface.dart';
import 'performance_mode.dart';
import 'compose_primary.dart';
import 'embedded_browser.dart';
import 'liquid_capability_probe.dart';
import 'native_browser.dart';

class LiquidCapabilityService extends FletService {
  LiquidCapabilityService({required super.control});

  final LiquidFrameMetrics _metrics = LiquidFrameMetrics();
  final NativePerformanceMode _performance = NativePerformanceMode();
  final NativeBrowserBridge _browser = NativeBrowserBridge();

  @override
  void init() {
    super.init();
    control.addInvokeMethodListener(_invoke);
  }

  Future<dynamic> _invoke(String method, dynamic arguments) async {
    // 此桥只分派登记的方法；先验证值类型再交原生服务，网络/账号业务仍由 Python 上层控制。
    if (method == 'motion_capabilities') {
      return probeMotionCapabilities(
        browser: embeddedBrowserSupported,
        nativeBrowser: nativeBrowserSupported,
      );
    }
    if (method == 'capabilities') {
      final result = await probeLiquidCapabilities(
        shader: LiquidProgram.capabilities,
        compose: originalComposeCapabilities,
        browser: embeddedBrowserSupported,
        nativeBrowser: nativeBrowserSupported,
      );
      return {...result, ...nativeMotionCapabilities};
    }
    if (arguments != null && arguments is! Map) {
      throw ArgumentError('Capability arguments must be a map');
    }
    final args = arguments as Map? ?? const {};
    if (method == 'open_function') {
      return const MethodChannel('jimi/liquid_glass/performance').invokeMethod('openFunction', args);
    }
    if (method == 'open_native_browser') return _browser.open(args);
    if (method == 'native_browser_state') return _browser.state(args);
    if (method == 'close_native_browser') return _browser.close(args);
    if (method == 'cancel_native_browser_request')
      return _browser.cancelRequest(args);
    if (method == 'set_performance_mode') {
      final enabled = args['enabled'];
      final warmGlass = args['warm_glass'] ?? false;
      if (enabled is! bool || warmGlass is! bool) {
        throw ArgumentError('enabled and warm_glass must be booleans');
      }
      return _performance.setEnabled(enabled, warmGlass: warmGlass);
    }
    if (method == 'start_frame_metrics') {
      final target = args['target_hz'] ?? 120;
      final capacity = args['max_samples'] ?? 240;
      if (target is! num || capacity is! int) {
        throw ArgumentError(
          'target_hz must be numeric; max_samples an integer',
        );
      }
      return _metrics.start(targetHz: target.toDouble(), maxSamples: capacity);
    }
    if (method == 'frame_metrics') {
      final stop = args['stop'] ?? true;
      if (stop is! bool) throw ArgumentError('stop must be a boolean');
      return _metrics.summary(stopRecording: stop);
    }
    throw StateError('Unknown liquid-glass capability method: $method');
  }

  @override
  void dispose() {
    // 释放浏览会话、性能租约和统计订阅后移除 Flet 调用监听，避免页面退出后仍持有原生工作。
    _browser.dispose();
    _performance.dispose();
    _metrics.dispose();
    control.removeInvokeMethodListener(_invoke);
    super.dispose();
  }
}
