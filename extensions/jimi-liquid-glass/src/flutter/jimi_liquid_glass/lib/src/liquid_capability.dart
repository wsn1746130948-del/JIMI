// 维护说明（职责与约束）
// Flet 服务入口，向 Python 返回当前原生客户端可用的材质、页面和交互能力。
// 能力缺失时返回明确结果，调用方才能保持旧界面可用；不要把探测失败冒充为成功。

import 'dart:async';
import 'package:flet/flet.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';

import 'liquid_frame_metrics.dart';
import 'liquid_surface.dart';
import 'performance_mode.dart';
import 'compose_primary.dart';
import 'embedded_browser.dart';
import 'feed_video.dart';
import 'music/music_session.dart';
import 'liquid_capability_probe.dart';
import 'native_browser.dart';

class LiquidCapabilityService extends FletService {
  LiquidCapabilityService({required super.control});

  final LiquidFrameMetrics _metrics = LiquidFrameMetrics();
  final NativePerformanceMode _performance = NativePerformanceMode();
  final NativeBrowserBridge _browser = NativeBrowserBridge();
  String? _functionSession;
  AppLifecycleListener? _videoLifecycle;
  String? _videoPrefetchScope;
  bool _disposed = false;
  int _activeInvocations = 0;

  @override
  void init() {
    super.init();
    control.addInvokeMethodListener(_invoke);
    _videoLifecycle = AppLifecycleListener(
      onStateChange: (state) {
        if (state != AppLifecycleState.resumed) _stopVideoPrefetch();
      },
    );
  }

  void _stopVideoPrefetch() {
    final scope = _videoPrefetchScope;
    _videoPrefetchScope = null;
    if (scope != null) unawaited(prefetchFeedVideos(scope, const <String>[]));
  }

  Future<dynamic> _invoke(String method, dynamic arguments) async {
    if (_disposed) throw StateError('Capability service is closed');
    _activeInvocations++;
    try {
      return await _dispatch(method, arguments);
    } finally {
      _activeInvocations--;
      if (_disposed && _activeInvocations == 0) {
        // Flet awaits listeners while iterating the live list. Remove after its
        // await continuation, avoiding concurrent modification on a late reply.
        Timer.run(() => control.removeInvokeMethodListener(_invoke));
      }
    }
  }

  Future<dynamic> _dispatch(String method, dynamic arguments) async {
    // 此桥只分派登记的方法；先验证值类型再交原生服务，网络/账号业务仍由 Python 上层控制。
    if (method == 'motion_capabilities') {
      return probeMotionCapabilities(
        browser: embeddedBrowserSupported,
        feedVideo: feedVideoSupported,
        lifeMusic: lifeMusicSupported,
        nativeBrowser: nativeBrowserSupported,
        animePlayer: () async =>
            await const MethodChannel('jimi/liquid_glass/performance')
                .invokeMethod<bool>('animePlayerSupported') == true,
      );
    }
    if (method == 'capabilities') {
      final feedVideo = feedVideoSupported();
      final lifeMusic = lifeMusicSupported();
      final result = await probeLiquidCapabilities(
        shader: LiquidProgram.capabilities,
        compose: originalComposeCapabilities,
        browser: embeddedBrowserSupported,
        nativeBrowser: nativeBrowserSupported,
      );
      return {...result, ...nativeMotionCapabilities, 'feed_video': await feedVideo,
        'life_music': await lifeMusic};
    }
    if (arguments != null && arguments is! Map) {
      throw ArgumentError('Capability arguments must be a map');
    }
    final args = arguments as Map? ?? const {};
    if (method == 'prefetch_feed_videos') {
      final scope = args['cache_scope'];
      final urls = args['urls'];
      if (scope is! String || urls is! List || !urls.every((url) => url is String)) {
        return false;
      }
      final state = WidgetsBinding.instance.lifecycleState;
      if (urls.isNotEmpty && state != null && state != AppLifecycleState.resumed) {
        return false;
      }
      if (urls.isNotEmpty) {
        _videoPrefetchScope = scope;
      } else if (_videoPrefetchScope == scope) {
        _videoPrefetchScope = null;
      }
      return prefetchFeedVideos(scope, urls.cast<String>());
    }
    if (method == 'search_full_animeko') {
      return const MethodChannel('jimi/anime_catalog').invokeMethod<String>('search', args);
    }
    if (method == 'recommended_full_animeko') {
      return const MethodChannel('jimi/anime_catalog').invokeMethod<String>('recommend', args);
    }
    if (method == 'full_animeko_cover') {
      return const MethodChannel('jimi/anime_catalog').invokeMethod<String>('cover', args);
    }
    if (method == 'take_anime_share') {
      return const MethodChannel('jimi/liquid_glass/performance').invokeMapMethod<String, dynamic>('takeAnimeShare', args);
    }
    if (method == 'full_animeko_supported' || method == 'open_full_animeko') {
      return const MethodChannel('jimi/liquid_glass/performance').invokeMethod<bool>(
          method == 'full_animeko_supported' ? 'fullAnimekoSupported' : 'openFullAnimeko', args);
    }
    if (method == 'open_anime_player') {
      return const MethodChannel('jimi/liquid_glass/performance')
          .invokeMethod<bool>('openAnimePlayer', args);
    }
    if (method == 'open_function') {
      if (_disposed) throw StateError('Function service is closed');
      final reply = await const MethodChannel('jimi/liquid_glass/performance').invokeMethod('openFunction', args);
      if (reply is Map && reply['opened'] == true && reply['session_id'] is String) {
        if (_disposed) {
          await const MethodChannel('jimi/liquid_glass/performance').invokeMethod('closeFunction', {'session_id': reply['session_id']});
          return {'opened': false};
        }
        _functionSession = reply['session_id'] as String;
      }
      return reply;
    }
    if (const ['function_events', 'function_result', 'close_function'].contains(method)) {
      final session = args['session_id'];
      if (session is! String || !RegExp(r'^[0-9a-f]{32}$').hasMatch(session)) {
        throw ArgumentError('Invalid function session');
      }
      final nativeMethod = const {'function_events': 'functionEvents',
        'function_result': 'functionResult', 'close_function': 'closeFunction'}[method]!;
      final reply = await const MethodChannel('jimi/liquid_glass/performance').invokeMethod(nativeMethod, args);
      if (method == 'close_function' && _functionSession == session) _functionSession = null;
      return reply;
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
    _disposed = true;
    _videoLifecycle?.dispose();
    _stopVideoPrefetch();
    final function = _functionSession;
    _functionSession = null;
    if (function != null) {
      const MethodChannel('jimi/liquid_glass/performance').invokeMethod('closeFunction',
        {'session_id': function}).catchError((Object _) => null);
    }
    // 释放浏览会话、性能租约和统计订阅后移除 Flet 调用监听，避免页面退出后仍持有原生工作。
    _browser.dispose();
    _performance.dispose();
    _metrics.dispose();
    if (_activeInvocations == 0) control.removeInvokeMethodListener(_invoke);
    super.dispose();
  }
}
