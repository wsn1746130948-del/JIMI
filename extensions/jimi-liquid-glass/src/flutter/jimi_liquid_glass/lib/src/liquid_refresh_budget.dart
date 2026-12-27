// 维护说明（职责与约束）
// 限制材质刷新请求的调度范围，合并重复请求而不改变用户手势产生的目标状态。
// 需要检查进入与退出运动的收尾帧，避免预算限制把最后一次画面更新丢掉。

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

/// One window-scoped request for all visible glass surfaces, not one call per
/// card/frame. Reference counting restores the host preference after leaving.
class LiquidRefreshBudget {
  static const _channel = MethodChannel('jimi/liquid_glass/performance');
  static int _users = 0;
  static bool? _applied = false;
  static Future<void> _pending = Future<void>.value();

  static void acquire() {
    _users++;
    if (_users == 1) _schedule();
  }

  static void release() {
    if (_users == 0) return;
    _users--;
    if (_users == 0) _schedule();
  }

  static void _schedule() {
    // 串行执行时再读取最终引用数，合并 acquire/release 快速波动；只提示 Android，不承诺固定帧率。
    if (kIsWeb || defaultTargetPlatform != TargetPlatform.android) return;
    _pending = _pending.then((_) async {
      final active = _users > 0;
      if (active == _applied) return;
      try {
        await _channel.invokeMethod<void>('setActive', {'active': active});
        _applied = active;
      } on MissingPluginException {
        // Headless/desktop tests and clients without the Android plugin still
        // use the verified shader renderer; only the optional refresh hint fails.
        _applied = null;
      } on PlatformException {
        // OEM policy may deny the preference. Never break navigation for it.
        _applied = null;
      }
    });
  }
}
