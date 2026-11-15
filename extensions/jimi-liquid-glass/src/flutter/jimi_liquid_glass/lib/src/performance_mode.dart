// 维护说明（职责与约束）
// 原生性能模式资源协调，包括预热、生命周期和显示刷新偏好。
// 预热必须有边界，关闭或后台化时应撤销相关工作；持续占满 CPU/GPU 不能视为流畅保证。

import 'dart:async';
import 'dart:ui' as ui;

import 'package:flutter/scheduler.dart';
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
  NativePerformanceMode({
    Future<dynamic> Function()? warmGlass,
    Future<void> Function(bool Function())? warmMaterials,
  }) : _warmGlass = warmGlass ?? LiquidProgram.capabilities,
       _warmMaterials = warmMaterials ?? warmLiquidMaterialPipelines {
    final state = WidgetsBinding.instance.lifecycleState;
    _foreground = state == null || state == AppLifecycleState.resumed;
    WidgetsBinding.instance.addObserver(this);
  }

  final Future<dynamic> Function() _warmGlass;
  final Future<void> Function(bool Function()) _warmMaterials;
  final LiquidMotionBudget _motion = LiquidMotionBudget();
  bool _enabled = false;
  bool _active = false;
  bool _foreground = true;
  bool _warmRequested = false;
  bool _warmStarted = false;
  bool _warmComplete = false;
  bool _warmRunning = false;
  bool _glassReady = false;
  int _warmEpoch = 0;
  int _warmAttempt = -1;
  bool _disposed = false;

  Map<String, dynamic> setEnabled(bool enabled, {bool warmGlass = false}) {
    if (_disposed) throw StateError('Performance mode has been disposed');
    _enabled = enabled;
    if (_warmRequested && !(enabled && warmGlass)) _warmEpoch++;
    _warmRequested = enabled && warmGlass;
    _sync();
    return {
      'supported': true,
      'enabled': _enabled,
      'active': _active,
      'warm_started': _warmStarted,
      'warm_complete': _warmComplete,
    };
  }

  void _sync() {
    // 用户偏好只有在前台才持有延迟/刷新率租约；后台立即撤销，即使 Python 端暂时没有响应。
    final active = _enabled && _foreground && !_disposed;
    if (active != _active) {
      _active = active;
      _motion.setActive(active);
      if (active) {
        LiquidRefreshBudget.acquire();
      } else {
        _warmEpoch++;
        LiquidRefreshBudget.release();
      }
    }
    _startWarmup();
  }

  void _startWarmup() {
    if (_active &&
        _warmRequested &&
        !_warmComplete &&
        !_warmRunning &&
        _warmAttempt != _warmEpoch) {
      _warmStarted = true;
      _warmRunning = true;
      _warmAttempt = _warmEpoch;
      unawaited(_warmSafely(_warmEpoch));
    }
  }

  Future<void> _warmSafely(int epoch) async {
    // epoch 使关闭/后台后的异步预热失效；同一失败代次不循环重试，重新启用才创建新的有限尝试。
    bool current() =>
        !_disposed && _active && _warmRequested && epoch == _warmEpoch;
    try {
      if (!_glassReady) {
        final result = await _warmGlass();
        _glassReady = result is! Map || result['available'] == true;
      }
      if (!_glassReady || !current()) return;
      // The capability probe draws an 8x8 identity lens. Real panels also use
      // blur, rounded clipping and highlights: submit those finite pipelines
      // during idle slots, before the user first opens a heavier panel.
      await _warmMaterials(current);
      if (current()) _warmComplete = true;
    } catch (_) {
      // An unavailable shader does not disable performance mode for plain UIs.
      // The normal capability probe remains responsible for glass availability.
    } finally {
      _warmRunning = false;
      // A background/disable can invalidate an asynchronous GPU submission.
      // Resume only the latest request; never spin/retry a failing active epoch.
      if (epoch != _warmEpoch) _startWarmup();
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

/// Finite synthetic draws, not a hidden continuously animated app. Each draw is
/// at most 160x96 pixels and all temporary GPU handles are released immediately.
/// These warm the driver pipelines used by actual glass without taking a screen
/// capture, changing a visible widget, or retaining a second page texture.
Future<void> warmLiquidMaterialPipelines(bool Function() current) async {
  // 仅两种 160x96 合成材质，空闲槽间检查取消；没有隐藏页面录制或持续满负荷渲染。
  if (!current() || !ui.ImageFilter.isShaderFilterSupported) return;
  final programs = await Future.wait([
    LiquidProgram.load(),
    LiquidProgram.loadHighlight(),
  ]);
  for (final selector in [false, true]) {
    if (!current()) return;
    await SchedulerBinding.instance.scheduleTask<void>(
      () {},
      Priority.idle,
      debugLabel: 'JIMI material pipeline warmup',
    );
    if (!current()) return;
    ui.FragmentShader? lens;
    ui.FragmentShader? highlight;
    ui.Picture? background;
    ui.Picture? shell;
    ui.Scene? scene;
    ui.Image? image;
    try {
      lens = programs[0].fragmentShader();
      highlight = programs[1].fragmentShader();
      const width = 160;
      const height = 96;
      const bounds = Rect.fromLTWH(0, 0, 160, 96);
      const panel = Rect.fromLTWH(8, 8, 144, 80);
      const radii = BorderRadius.all(Radius.circular(24));
      LiquidProgram.setUniforms(
        lens,
        rect: panel,
        radii: radii,
        pixelScale: 1,
        settings: LiquidSettings(
          blurRadius: selector ? 0 : 8,
          saturation: selector ? 1 : 1.5,
          lensHeight: 24,
          lensAmount: 24,
        ),
      );
      var filter = ui.ImageFilter.shader(lens);
      if (!selector) {
        filter = ui.ImageFilter.compose(
          outer: filter,
          inner: ui.ImageFilter.blur(
            sigmaX: 5.12,
            sigmaY: 5.12,
            tileMode: ui.TileMode.clamp,
          ),
        );
      }
      final backdropRecorder = ui.PictureRecorder();
      Canvas(backdropRecorder).drawRect(
        bounds,
        Paint()
          ..shader = ui.Gradient.linear(
            bounds.topLeft,
            bounds.bottomRight,
            const [Color(0xffdceeff), Color(0xffe9e4fa), Color(0xfff3fbfc)],
            const [0, .5, 1],
          ),
      );
      background = backdropRecorder.endRecording();
      final recorder = ui.PictureRecorder();
      final canvas = Canvas(recorder)..translate(panel.left, panel.top);
      final local = Rect.fromLTWH(0, 0, panel.width, panel.height);
      final rounded = radii.toRRect(local);
      canvas.drawRRect(rounded, Paint()..color = const Color(0x33ffffff));
      final uniforms = <double>[
        panel.width,
        panel.height,
        24,
        24,
        24,
        24,
        .35,
        .35,
        .35,
        .35,
        .785398,
        1,
        72,
        40,
        120,
        selector ? 1 : 0,
        selector ? 1 : 0,
      ];
      for (var i = 0; i < uniforms.length; i++) {
        highlight.setFloat(i, uniforms[i]);
      }
      canvas.drawRRect(
        rounded,
        Paint()
          ..shader = highlight
          ..style = selector ? PaintingStyle.fill : PaintingStyle.stroke
          ..strokeWidth = 2
          ..blendMode = selector ? ui.BlendMode.srcOver : ui.BlendMode.plus,
      );
      shell = recorder.endRecording();
      final builder = ui.SceneBuilder()
        ..addPicture(Offset.zero, background)
        ..pushClipRRect(radii.toRRect(panel))
        ..pushBackdropFilter(filter)
        ..addPicture(Offset.zero, shell)
        ..pop()
        ..pop();
      scene = builder.build();
      image = await scene.toImage(width, height);
      // toImage waits for this synthetic raster, without a CPU readback.
      // Check cancellation before submitting any additional variant.
    } finally {
      // toImage 返回后所有临时资源按持有关系释放，预热缓存仅在程序层，不保留背景纹理。
      image?.dispose();
      scene?.dispose();
      shell?.dispose();
      background?.dispose();
      highlight?.dispose();
      lens?.dispose();
    }
  }
}
