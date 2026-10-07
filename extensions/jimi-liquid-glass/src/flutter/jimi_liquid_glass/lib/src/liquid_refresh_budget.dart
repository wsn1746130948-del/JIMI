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
