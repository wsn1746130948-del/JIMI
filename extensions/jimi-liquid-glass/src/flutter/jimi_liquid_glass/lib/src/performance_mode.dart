import 'dart:async';

import 'package:flutter/widgets.dart';

import 'liquid_motion_budget.dart';
import 'liquid_refresh_budget.dart';
import 'liquid_surface.dart';

/// A user-selected foreground preference, independent of the current theme.
///
/// Retains low-latency scheduling and the supported window refresh preference;
/// it never starts a ticker, repaints hidden scenes or changes animation curves.
/// Backgrounding releases both leases even if Python is temporarily suspended.
class NativePerformanceMode with WidgetsBindingObserver {
  NativePerformanceMode({Future<dynamic> Function()? warmGlass})
    : _warmGlass = warmGlass ?? LiquidProgram.capabilities {
    final state = WidgetsBinding.instance.lifecycleState;
    _foreground = state == null || state == AppLifecycleState.resumed;
    WidgetsBinding.instance.addObserver(this);
  }

  final Future<dynamic> Function() _warmGlass;
  final LiquidMotionBudget _motion = LiquidMotionBudget();
  bool _enabled = false;
  bool _active = false;
  bool _foreground = true;
  bool _warmRequested = false;
  bool _warmStarted = false;
  bool _disposed = false;

  Map<String, dynamic> setEnabled(bool enabled, {bool warmGlass = false}) {
    if (_disposed) throw StateError('Performance mode has been disposed');
    _enabled = enabled;
    _warmRequested = enabled && warmGlass;
    _sync();
    return {
      'supported': true,
      'enabled': _enabled,
      'active': _active,
      'warm_started': _warmStarted,
    };
  }

  void _sync() {
    final active = _enabled && _foreground && !_disposed;
    if (active != _active) {
      _active = active;
      _motion.setActive(active);
      if (active) {
        LiquidRefreshBudget.acquire();
      } else {
        LiquidRefreshBudget.release();
      }
    }
    if (_active && _warmRequested && !_warmStarted) {
      _warmStarted = true;
      // Shader warm-up is bounded and globally cached by LiquidProgram. Do not
      // delay the settings response or repeatedly compile it on each toggle.
      unawaited(_warmSafely());
    }
  }

  Future<void> _warmSafely() async {
    try {
      await _warmGlass();
    } catch (_) {
      // An unavailable shader does not disable performance mode for plain UIs.
      // The normal capability probe remains responsible for glass availability.
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _foreground = state == AppLifecycleState.resumed;
    _sync();
  }

  void dispose() {
    if (_disposed) return;
    _disposed = true;
    _sync();
    WidgetsBinding.instance.removeObserver(this);
  }
}
