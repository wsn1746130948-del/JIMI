// 维护说明（职责与约束）
// 液态玻璃采样、折射和高光的核心绘制层，持有着色器与相关图像资源。
// 几何边界与采样范围必须匹配；缩放、滚动和越界弹性都会影响采样坐标。
// 图像、动画和监听有明确生命周期；替换资源时释放旧对象，不能将整页截图无限保存在缓存。

// Copyright 2025 Kyant; JIMI Flutter adaptation 2026. Apache-2.0.
import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/rendering.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter/widgets.dart';
import 'liquid_motion_budget.dart';
import 'scene_snapshot.dart';
import 'liquid_refresh_budget.dart';
import 'liquid_capability_probe.dart';

/// A selector samples the composed glass underneath through a distinct input.
/// Its own shell keeps local refraction without a second blur or opaque fill.
enum LiquidMaterialRole { regular, selector }

@immutable
class LiquidSettings {
  const LiquidSettings({
    this.blurRadius = 8,
    this.saturation = 1.5,
    this.lensHeight = 24,
    this.lensAmount = 24,
    this.dispersion = false,
    this.dark = false,
    this.highlight = 0.5,
    this.highlightBlendMode = ui.BlendMode.plus,
    this.press = 0,
    this.pointer = Offset.zero,
    this.innerShadow = false,
    this.surfaceColor,
    this.surfaceOverlayColor,
    this.softHighlight = false,
  });

  final double blurRadius, saturation, lensHeight, lensAmount;
  final bool dispersion, dark;
  final double highlight, press;
  final ui.BlendMode highlightBlendMode;
  final Offset pointer;
  final bool innerShadow;
  final Color? surfaceColor, surfaceOverlayColor;
  final bool softHighlight;

  LiquidSettings withInteraction(double value, Offset location) =>
      LiquidSettings(
        blurRadius: blurRadius,
        saturation: saturation,
        lensHeight: lensHeight,
        lensAmount: lensAmount,
        dispersion: dispersion,
        dark: dark,
        highlight: highlight,
        highlightBlendMode: highlightBlendMode,
        press: value,
        pointer: location,
        innerShadow: innerShadow,
        surfaceColor: surfaceColor,
        surfaceOverlayColor: surfaceOverlayColor,
        softHighlight: softHighlight,
      );

  /// Regular, readable control material. This is our cross-platform tuning,
  /// not an Apple system material. It changes the optical shell only: the
  /// foreground remains independently painted after the live backdrop.
  LiquidSettings advancedRegular({
    bool highContrast = false,
    bool reduceTransparency = false,
    bool reduceMotion = false,
  }) {
    final opaque = highContrast || reduceTransparency;
    final foundation = dark ? const Color(0xff121212) : const Color(0xfffafafa);
    final tint = opaque
        ? Color.alphaBlend(
            (surfaceColor ?? foundation).withValues(alpha: .20),
            foundation,
          )
        : surfaceColor ?? foundation;
    final opacity = (surfaceColor?.a ?? .40).clamp(0.0, dark ? .48 : .40);
    return LiquidSettings(
      // Respect a clear/light caller: advanced interaction must not silently
      // turn every control, including zero-blur overlays, into a heavy panel.
      blurRadius: opaque ? 0 : blurRadius.clamp(0.0, 16.0),
      saturation: opaque ? 1 : saturation.clamp(1.0, 1.25),
      lensHeight: opaque ? 0 : lensHeight.clamp(0.0, 20.0),
      lensAmount: opaque ? 0 : lensAmount.clamp(0.0, 16.0),
      dispersion: false,
      dark: dark,
      highlight: opaque ? 0 : highlight.clamp(0.0, dark ? .16 : .18),
      highlightBlendMode: ui.BlendMode.srcOver,
      press: reduceMotion || opaque ? 0 : press.clamp(0.0, 1.0) * .30,
      pointer: pointer,
      innerShadow: false,
      surfaceColor: tint.withValues(alpha: opaque ? 1 : opacity),
      surfaceOverlayColor: opaque ? null : surfaceOverlayColor,
      softHighlight: true,
    );
  }

  /// A clear selection shell over an already sampled navigation material.
  /// Position and press feedback remain live; foreground glyphs are separate.
  LiquidSettings advancedSelector({
    bool highContrast = false,
    bool reduceTransparency = false,
    bool reduceMotion = false,
  }) {
    final opaque = highContrast || reduceTransparency;
    return LiquidSettings(
      blurRadius: 0,
      saturation: 1,
      lensHeight: opaque ? 0 : lensHeight.clamp(0.0, 16.0),
      lensAmount: opaque ? 0 : lensAmount.clamp(0.0, 24.0),
      dark: dark,
      highlight: opaque ? 0 : highlight.clamp(0.0, .12),
      highlightBlendMode: ui.BlendMode.srcOver,
      press: reduceMotion || opaque ? 0 : press.clamp(0.0, 1.0) * .65,
      pointer: pointer,
      surfaceColor: opaque
          ? (dark ? const Color(0xff353b44) : const Color(0xffdbe3ed))
          : surfaceColor,
      surfaceOverlayColor: opaque ? null : surfaceOverlayColor,
      softHighlight: true,
    );
  }

  @override
  bool operator ==(Object other) =>
      other is LiquidSettings &&
      blurRadius == other.blurRadius &&
      saturation == other.saturation &&
      lensHeight == other.lensHeight &&
      lensAmount == other.lensAmount &&
      dispersion == other.dispersion &&
      dark == other.dark &&
      highlight == other.highlight &&
      highlightBlendMode == other.highlightBlendMode &&
      press == other.press &&
      pointer == other.pointer &&
      innerShadow == other.innerShadow &&
      surfaceColor == other.surfaceColor &&
      surfaceOverlayColor == other.surfaceOverlayColor &&
      softHighlight == other.softHighlight;

  @override
  int get hashCode => Object.hash(
    blurRadius,
    saturation,
    lensHeight,
    lensAmount,
    dispersion,
    dark,
    highlight,
    highlightBlendMode,
    press,
    pointer,
    innerShadow,
    surfaceColor,
    surfaceOverlayColor,
    softHighlight,
  );
}

class LiquidProgram {
  static Future<ui.FragmentProgram>? _loading;
  static Future<ui.FragmentProgram>? _highlightLoading;
  static ui.FragmentProgram? readyProgram;
  static ui.FragmentProgram? readyHighlightProgram;
  static final _warming = RecoverableCapabilityWarmup(_warm);

  static Future<ui.FragmentProgram> load() {
    // 先确认引擎支持 shader image filter，再共享程序加载；失败清空 Future，允许后续重试。
    if (!ui.ImageFilter.isShaderFilterSupported) {
      return Future.error(
        UnsupportedError('液态玻璃需要支持 shader image filter 的 Impeller 客户端'),
      );
    }
    return _loading ??=
        ui.FragmentProgram.fromAsset(
          'packages/jimi_liquid_glass/shaders/liquid.frag',
        ).then(
          (program) => readyProgram = program,
          onError: (Object error, StackTrace stack) {
            _loading = null;
            Error.throwWithStackTrace(error, stack);
          },
        );
  }

  static Future<Map<String, dynamic>> capabilities() => _warming();

  static Future<ui.FragmentProgram> loadHighlight() => _highlightLoading ??=
      ui.FragmentProgram.fromAsset(
        'packages/jimi_liquid_glass/shaders/highlight.frag',
      ).then(
        (program) => readyHighlightProgram = program,
        onError: (Object error, StackTrace stack) {
          _highlightLoading = null;
          Error.throwWithStackTrace(error, stack);
        },
      );

  static Future<Map<String, dynamic>> _warm() async {
    // 探测必须真正绘制并回读一个像素，不能只凭 shader 文件成功打开就宣称 GPU 已就绪。
    if (!ui.ImageFilter.isShaderFilterSupported) {
      return {
        'available': false,
        'shader_ready': false,
        'retryable': false,
        'reason': '当前客户端没有启用 Impeller shader image filter',
      };
    }
    ui.FragmentShader? shader;
    ui.FragmentShader? highlightShader;
    ui.Picture? picture;
    ui.Image? image;
    try {
      shader = (await load()).fragmentShader();
      highlightShader = (await loadHighlight()).fragmentShader();
      final highlightUniforms = <double>[
        8,
        8,
        0,
        0,
        0,
        0,
        0.5,
        0.5,
        0.5,
        0.5,
        math.pi / 4,
        1,
        4,
        4,
        12,
        0,
        0,
      ];
      for (int i = 0; i < highlightUniforms.length; i++) {
        highlightShader.setFloat(i, highlightUniforms[i]);
      }
      setUniforms(
        shader,
        rect: const Rect.fromLTWH(0, 0, 8, 8),
        radii: BorderRadius.zero,
        pixelScale: 1,
        settings: const LiquidSettings(
          blurRadius: 0,
          saturation: 1,
          lensHeight: 0,
          lensAmount: 0,
          highlight: 0,
        ),
      );
      final recorder = ui.PictureRecorder();
      final canvas = Canvas(recorder);
      canvas.saveLayer(
        const Rect.fromLTWH(0, 0, 8, 8),
        Paint()..imageFilter = ui.ImageFilter.shader(shader),
      );
      canvas.drawRect(
        const Rect.fromLTWH(0, 0, 8, 8),
        Paint()..color = const Color(0xffed374b),
      );
      canvas.restore();
      canvas.drawRRect(
        RRect.fromRectAndRadius(const Rect.fromLTWH(0, 0, 8, 8), Radius.zero),
        Paint()
          ..shader = highlightShader
          ..style = PaintingStyle.stroke
          ..strokeWidth = 1,
      );
      picture = recorder.endRecording();
      image = await picture.toImage(8, 8);
      final bytes = await image.toByteData(format: ui.ImageByteFormat.rawRgba);
      final pixel = (4 * 8 + 4) * 4;
      if (bytes == null ||
          bytes.getUint8(pixel) < 200 ||
          bytes.getUint8(pixel + 3) != 255) {
        throw StateError(
          'GPU shader warm-up did not return the expected opaque backdrop sample',
        );
      }
      return {
        'available': true,
        'shader_ready': true,
        'retryable': false,
        'reason': '',
        'renderer': 'impeller-backdrop-shader',
        'extension_version': '0.1.0',
      };
    } catch (error) {
      return {
        'available': false,
        'shader_ready': false,
        'retryable': true,
        'reason': '原生玻璃着色器不可用：$error',
      };
    } finally {
      // 探测创建的是短命 GPU 资源；无论成功/失败均释放，常驻缓存仅保留可复用程序。
      image?.dispose();
      picture?.dispose();
      shader?.dispose();
      highlightShader?.dispose();
    }
  }

  static void setUniforms(
    ui.FragmentShader shader, {
    required Rect rect,
    required BorderRadius radii,
    required double pixelScale,
    required LiquidSettings settings,
    List<double> basis = const [1, 0, 0, 1],
  }) {
    final values = <double>[
      rect.left,
      rect.top,
      rect.width,
      rect.height,
      ...basis,
      radii.topLeft.x * pixelScale,
      radii.topRight.x * pixelScale,
      radii.bottomRight.x * pixelScale,
      radii.bottomLeft.x * pixelScale,
      math.max(settings.lensHeight, 0) * pixelScale,
      math.max(settings.lensAmount, 0) * pixelScale,
      0,
      settings.dispersion ? 1.0 : 0,
      1,
    ];
    // Float slots 0/1 and sampler slot 0 belong to the engine, not Dart.
    for (int i = 0; i < values.length; i++) {
      shader.setFloat(i + 2, values[i]);
    }
  }
}

/// Ancestor-driven motion (for example PageView) repaints optical geometry
/// directly without rebuilding Flet content or spawning idle frame clocks.
class LiquidMotionScope extends InheritedWidget {
  const LiquidMotionScope({
    super.key,
    required this.motion,
    required super.child,
  });
  final Listenable motion;
  static Listenable? maybeOf(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<LiquidMotionScope>()?.motion;
  @override
  bool updateShouldNotify(LiquidMotionScope oldWidget) =>
      oldWidget.motion != motion;
}

/// A viewport-wide stretch image filter isolates its descendants from the
/// wallpaper painted outside it. Backdrop lenses then sample an empty layer,
/// changing their material while dragging and reusing misaligned optics at the
/// scroll edge. Elastic scrolling moves the actual viewport offset instead:
/// the wallpaper remains fixed, while every glass surface observes the same
/// position updates during finger tracking and the spring back to the edge.
class LiquidScrollScope extends StatelessWidget {
  const LiquidScrollScope({
    super.key,
    required this.child,
    this.enabled = true,
  });
  final Widget child;
  final bool enabled;

  @override
  Widget build(BuildContext context) => ScrollConfiguration(
    behavior: enabled
        ? ScrollConfiguration.of(context).copyWith(
            overscroll: false,
            scrollbars: false,
            physics: LiquidVerticalScrollPhysics(
              parent: ScrollConfiguration.of(context).getScrollPhysics(context),
            ),
          )
        : ScrollConfiguration.of(context),
    child: child,
  );
}

/// Only vertical lists gain elastic offsets. PageView, horizontal tab swipes
/// and horizontal inputs keep the inherited platform physics unchanged.
class LiquidVerticalScrollPhysics extends ScrollPhysics {
  const LiquidVerticalScrollPhysics({super.parent});
  static const _elastic = BouncingScrollPhysics(
    parent: AlwaysScrollableScrollPhysics(),
  );

  @override
  LiquidVerticalScrollPhysics applyTo(ScrollPhysics? ancestor) =>
      LiquidVerticalScrollPhysics(parent: buildParent(ancestor));

  @override
  bool shouldAcceptUserOffset(ScrollMetrics position) =>
      position.axis == Axis.vertical
      ? _elastic.shouldAcceptUserOffset(position)
      : super.shouldAcceptUserOffset(position);

  @override
  double applyPhysicsToUserOffset(ScrollMetrics position, double offset) =>
      position.axis == Axis.vertical
      ? _elastic.applyPhysicsToUserOffset(position, offset)
      : super.applyPhysicsToUserOffset(position, offset);

  @override
  double applyBoundaryConditions(ScrollMetrics position, double value) =>
      position.axis == Axis.vertical
      ? _elastic.applyBoundaryConditions(position, value)
      : super.applyBoundaryConditions(position, value);

  @override
  Simulation? createBallisticSimulation(
    ScrollMetrics position,
    double velocity,
  ) => position.axis == Axis.vertical
      ? _elastic.createBallisticSimulation(position, velocity)
      : super.createBallisticSimulation(position, velocity);
}

/// One display-frame callback serves all mounted transform-tracking surfaces.
/// It stops as soon as the final tracked surface leaves the transition.
class LiquidTransformClock {
  // 所有跟踪外部变换的表面共享一个时钟；最后一个订阅取消后停止，不为空闲界面制造逐帧任务。
  static final _listeners = <VoidCallback, bool>{};
  static final _budget = LiquidMotionBudget();
  static final _ticker = Ticker((_) {
    _tickCount++;
    for (final listener in List<VoidCallback>.of(_listeners.keys)) {
      if (_listeners.containsKey(listener)) listener();
    }
  });
  static int _tickCount = 0;

  @visibleForTesting
  static int get debugListenerCount => _listeners.length;
  @visibleForTesting
  static int get debugTickCount => _tickCount;
  @visibleForTesting
  static bool get debugActive => _ticker.isActive;

  static void addListener(VoidCallback listener, {bool forceFrames = false}) {
    _listeners[listener] = forceFrames;
    _ticker.forceFrames = _listeners.values.any((force) => force);
    if (!_ticker.isActive) {
      _budget.setActive(true);
      _ticker.start();
    }
  }

  static void removeListener(VoidCallback listener) {
    _listeners.remove(listener);
    _ticker.forceFrames = _listeners.values.any((force) => force);
    if (_listeners.isEmpty && _ticker.isActive) {
      _ticker.stop();
      _budget.setActive(false);
    }
  }
}

class LiquidSurface extends StatefulWidget {
  const LiquidSurface({
    super.key,
    required this.child,
    this.settings = const LiquidSettings(),
    this.borderRadius = const BorderRadius.all(Radius.circular(28)),
    this.transitionCopy = false,
    this.trackTransform = false,
    this.backdropKey,
    this.backdropGrouped = false,
    this.paintSettings,
    this.advancedMaterial = false,
    this.materialRole = LiquidMaterialRole.regular,
    this.reduceTransparency = false,
  });

  final Widget child;
  final LiquidSettings settings;
  final BorderRadius borderRadius;
  final bool transitionCopy;
  final bool trackTransform;
  final BackdropKey? backdropKey;

  /// Opt in only for independent, non-overlapping siblings in a BackdropGroup.
  final bool backdropGrouped;

  /// Optional paint-time optics for a retained, ancestor-driven animation.
  /// Its ancestor must repaint when the values change.
  final ValueGetter<LiquidSettings>? paintSettings;
  final bool advancedMaterial;
  final LiquidMaterialRole materialRole;

  /// Explicit fallback for platforms exposing a reduced-transparency setting.
  /// Flutter currently supplies high contrast / reduce motion in MediaQuery;
  /// it does not supply a universal reduced-transparency OS flag.
  final bool reduceTransparency;

  @override
  State<LiquidSurface> createState() => _LiquidSurfaceState();
}

class _LiquidSurfaceState extends State<LiquidSurface> {
  final _paintKey = GlobalKey();
  ui.FragmentShader? _shader;
  ui.FragmentShader? _highlightShader;
  ui.FragmentShader? _interactiveShader;
  Object? _error;
  ScrollPosition? _scrollPosition;
  Listenable? _ancestorMotion;
  bool _trackingTransform = false;
  bool _trackingForceFrames = false;
  bool _paintEnabled = true;

  @override
  void initState() {
    super.initState();
    // 每个表面独占可变 uniform 的 shader 实例，共享的仅是 FragmentProgram，避免控件互相改参数。
    LiquidRefreshBudget.acquire();
    if (LiquidProgram.readyProgram != null &&
        LiquidProgram.readyHighlightProgram != null) {
      _shader = LiquidProgram.readyProgram!.fragmentShader();
      _highlightShader = LiquidProgram.readyHighlightProgram!.fragmentShader();
      _interactiveShader = LiquidProgram.readyHighlightProgram!
          .fragmentShader();
      return;
    }
    Future.wait([LiquidProgram.load(), LiquidProgram.loadHighlight()]).then(
      (programs) {
        if (!mounted) return;
        setState(() {
          _shader = programs[0].fragmentShader();
          _highlightShader = programs[1].fragmentShader();
          _interactiveShader = programs[1].fragmentShader();
        });
      },
      onError: (Object error) {
        if (mounted) setState(() => _error = error);
      },
    );
  }

  void _updateTransformTracking() {
    // 保留但不可见的页面服从 TickerMode；forceFrames 变化也需更新订阅，不能只比较启停状态。
    final values = TickerMode.valuesOf(context);
    final tracking = widget.trackTransform && values.enabled;
    if (tracking == _trackingTransform &&
        (!tracking || values.forceFrames == _trackingForceFrames))
      return;
    _trackingTransform = tracking;
    _trackingForceFrames = values.forceFrames;
    if (tracking) {
      LiquidTransformClock.addListener(
        _repaint,
        forceFrames: values.forceFrames,
      );
    } else {
      LiquidTransformClock.removeListener(_repaint);
    }
  }

  void _repaint() {
    if (!_paintEnabled) return;
    final render = _paintKey.currentContext?.findRenderObject();
    if (render is RenderLiquidSurface) render.markNeedsPaint();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    // 重新显示时立即失效绘制，并迁移滚动/祖先动画订阅；否则首帧可能沿用隐藏前的屏幕坐标。
    _paintEnabled = TickerMode.valuesOf(context).enabled;
    // A retained page can become visible at a different global transform.
    // Its ticker was muted, so waiting for the next motion event would reuse
    // the last page's shader rectangle for the first visible display frame.
    if (_paintEnabled) _repaint();
    _updateTransformTracking();
    final ancestor = TickerMode.valuesOf(context).enabled
        ? LiquidMotionScope.maybeOf(context)
        : null;
    if (ancestor != _ancestorMotion) {
      _ancestorMotion?.removeListener(_repaint);
      _ancestorMotion = ancestor;
      _ancestorMotion?.addListener(_repaint);
    }
    final position = Scrollable.maybeOf(context)?.position;
    if (position != _scrollPosition) {
      _scrollPosition?.removeListener(_repaint);
      _scrollPosition = position;
      _scrollPosition?.addListener(_repaint);
    }
  }

  @override
  void didUpdateWidget(LiquidSurface oldWidget) {
    super.didUpdateWidget(oldWidget);
    _updateTransformTracking();
  }

  @override
  void dispose() {
    // 先拆监听/共享预算，再释放本表面的三个 shader；RenderObject 只持有借用引用和图层句柄。
    _ancestorMotion?.removeListener(_repaint);
    LiquidRefreshBudget.release();
    if (_trackingTransform) LiquidTransformClock.removeListener(_repaint);
    _scrollPosition?.removeListener(_repaint);
    _shader?.dispose();
    _highlightShader?.dispose();
    _interactiveShader?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    // build 选择材质/无障碍回退，不驱动动画；不支持 Impeller 时高级材质保留可操作的实色内容。
    final media = MediaQuery.maybeOf(context);
    LiquidSettings resolve(LiquidSettings settings, {bool fallback = false}) {
      if (!widget.advancedMaterial) return settings;
      return widget.materialRole == LiquidMaterialRole.selector
          ? settings.advancedSelector(
              highContrast: media?.highContrast ?? false,
              reduceTransparency: fallback || widget.reduceTransparency,
              reduceMotion: media?.disableAnimations ?? false,
            )
          : settings.advancedRegular(
              highContrast: media?.highContrast ?? false,
              reduceTransparency: fallback || widget.reduceTransparency,
              reduceMotion: media?.disableAnimations ?? false,
            );
    }

    if (_error != null || !ui.ImageFilter.isShaderFilterSupported) {
      if (widget.advancedMaterial) {
        // Keep controls usable if a device cannot supply real optical glass.
        return ClipRRect(
          borderRadius: widget.borderRadius,
          child: ColoredBox(
            color: resolve(
              widget.paintSettings?.call() ?? widget.settings,
              fallback: true,
            ).surfaceColor!,
            child: widget.child,
          ),
        );
      }
      return ErrorWidget('真实液态玻璃不可用：${_error ?? 'Impeller 未启用'}');
    }
    if (_shader == null) {
      if (widget.advancedMaterial) {
        return ClipRRect(
          borderRadius: widget.borderRadius,
          child: ColoredBox(
            color: resolve(
              widget.paintSettings?.call() ?? widget.settings,
              fallback: true,
            ).surfaceColor!,
            child: widget.child,
          ),
        );
      }
      return Opacity(opacity: 0, child: widget.child);
    }
    return _LiquidRenderWidget(
      key: _paintKey,
      shader: _shader!,
      highlightShader: _highlightShader!,
      interactiveShader: _interactiveShader!,
      settings: resolve(widget.settings),
      borderRadius: widget.borderRadius,
      dpr: MediaQuery.maybeDevicePixelRatioOf(context) ?? 1,
      backdropKey:
          widget.backdropKey ??
          (widget.backdropGrouped
              ? BackdropGroup.of(context)?.backdropKey
              : null),
      paintSettings: widget.paintSettings == null
          ? null
          : () => resolve(widget.paintSettings!.call()),
      snapshotOrigin: SnapshotSpace.of(context),
      child: widget.child,
    );
  }
}

class _LiquidRenderWidget extends SingleChildRenderObjectWidget {
  const _LiquidRenderWidget({
    super.key,
    required this.shader,
    required this.highlightShader,
    required this.interactiveShader,
    required this.settings,
    required this.borderRadius,
    required this.dpr,
    required this.backdropKey,
    required this.paintSettings,
    required this.snapshotOrigin,
    required super.child,
  });
  final ui.FragmentShader shader;
  final ui.FragmentShader highlightShader;
  final ui.FragmentShader interactiveShader;
  final LiquidSettings settings;
  final BorderRadius borderRadius;
  final double dpr;
  final BackdropKey? backdropKey;
  final ValueGetter<LiquidSettings>? paintSettings;
  final GlobalKey? snapshotOrigin;

  @override
  RenderLiquidSurface createRenderObject(BuildContext context) =>
      RenderLiquidSurface(
        shader,
        highlightShader,
        interactiveShader,
        settings,
        borderRadius,
        dpr,
        backdropKey,
        paintSettings,
        snapshotOrigin,
      );

  @override
  void updateRenderObject(
    BuildContext context,
    RenderLiquidSurface renderObject,
  ) {
    renderObject.update(
      shader,
      highlightShader,
      interactiveShader,
      settings,
      borderRadius,
      dpr,
      backdropKey,
      paintSettings,
      snapshotOrigin,
    );
  }
}

class RenderLiquidSurface extends RenderProxyBox {
  RenderLiquidSurface(
    this._shader,
    this._highlightShader,
    this._interactiveShader,
    this._settings,
    this._radii,
    this._dpr,
    this._backdropKey, [
    this._paintSettings,
    this._snapshotOrigin,
  ]);
  ui.FragmentShader _shader;
  ui.FragmentShader _highlightShader;
  ui.FragmentShader _interactiveShader;
  LiquidSettings _settings;
  BorderRadius _radii;
  double _dpr;
  BackdropKey? _backdropKey;
  ValueGetter<LiquidSettings>? _paintSettings;
  GlobalKey? _snapshotOrigin;
  final _clipLayer = LayerHandle<ClipRRectLayer>();
  final _filterLayer = LayerHandle<BackdropFilterLayer>();
  // Cache filter objects, never the backdrop pixels. The engine still samples
  // the current scene every frame. Pointer lighting does not change the lens.
  ui.ImageFilter? _inputFilter;
  ui.ImageFilter? _lensFilter;
  bool _lensActive = false;
  double? _inputBlur, _inputSaturation, _inputDpr;
  Rect? _filterRect;
  BorderRadius? _filterRadii;
  List<double>? _filterBasis;
  double? _filterLensHeight, _filterLensAmount;
  bool? _filterDispersion;
  Path? _innerShadowPath;
  Size? _innerShadowSize;
  BorderRadius? _innerShadowRadii;
  double? _innerShadowPress;
  int _widgetUpdateCount = 0;
  int _layoutCount = 0;
  int _paintCount = 0;

  @visibleForTesting
  int get debugWidgetUpdateCount => _widgetUpdateCount;
  @visibleForTesting
  int get debugLayoutCount => _layoutCount;
  @visibleForTesting
  int get debugPaintCount => _paintCount;
  @visibleForTesting
  LiquidSettings get debugSettings => _settings;
  @visibleForTesting
  BackdropKey? get debugBackdropKey => _backdropKey;
  @visibleForTesting
  bool get debugLensShaderActive => _lensActive;
  @visibleForTesting
  bool get debugHasBackdropFilter => _filterLayer.layer != null;

  @override
  void performLayout() {
    _layoutCount++;
    super.performLayout();
  }

  @visibleForTesting
  ui.ImageFilter? get debugInputFilter => _inputFilter;
  @visibleForTesting
  ui.ImageFilter? get debugLensFilter => _lensFilter;
  @visibleForTesting
  Path? get debugInnerShadowPath => _innerShadowPath;

  @override
  bool get alwaysNeedsCompositing => true;

  void update(
    ui.FragmentShader shader,
    ui.FragmentShader highlightShader,
    ui.FragmentShader interactiveShader,
    LiquidSettings settings,
    BorderRadius radii,
    double dpr,
    BackdropKey? backdropKey, [
    ValueGetter<LiquidSettings>? paintSettings,
    GlobalKey? snapshotOrigin,
  ]) {
    _widgetUpdateCount++;
    if (identical(_shader, shader) &&
        identical(_highlightShader, highlightShader) &&
        identical(_interactiveShader, interactiveShader) &&
        _settings == settings &&
        _radii == radii &&
        _dpr == dpr &&
        identical(_backdropKey, backdropKey) &&
        identical(_paintSettings, paintSettings) &&
        identical(_snapshotOrigin, snapshotOrigin))
      return;
    if (!identical(_shader, shader)) _lensFilter = null;
    _shader = shader;
    _highlightShader = highlightShader;
    _interactiveShader = interactiveShader;
    _settings = settings;
    _radii = radii;
    _dpr = dpr;
    _backdropKey = backdropKey;
    _paintSettings = paintSettings;
    _snapshotOrigin = snapshotOrigin;
    markNeedsPaint();
  }

  @override
  void paint(PaintingContext context, Offset offset) {
    // 高频路径只更新光学几何与必要 filter；缓存的是滤镜对象，背景像素仍由引擎每帧实时采样。
    _paintCount++;
    if (child == null || size.isEmpty) return;
    _settings = _paintSettings?.call() ?? _settings;
    final inputChanged =
        _inputBlur != _settings.blurRadius ||
        _inputSaturation != _settings.saturation ||
        _inputDpr != _dpr;
    if (inputChanged) _cacheInputFilter();
    final hasLens = _settings.lensHeight > 0 && _settings.lensAmount > 0;
    if (!hasLens) {
      // The reference Lens effect is identity when either optical dimension
      // is zero. Keep live blur/vibrancy, skip its runtime-shader snapshot.
      _lensFilter = _inputFilter;
      _lensActive = false;
    } else {
      // Recomputed during paint, including native transforms and scroll offsets.
      final matrix = getTransformTo(
        // 冻结场景的纹理以局部原点采样，实时场景则以屏幕原点采样；不可混用两套坐标。
        _snapshotOrigin?.currentContext?.findRenderObject(),
      );
      final globalOrigin = MatrixUtils.transformPoint(matrix, Offset.zero);
      final rect = Rect.fromLTWH(
        globalOrigin.dx * _dpr,
        globalOrigin.dy * _dpr,
        size.width * _dpr,
        size.height * _dpr,
      );
      final basis = [
        matrix.entry(0, 0),
        matrix.entry(1, 0),
        matrix.entry(0, 1),
        matrix.entry(1, 1),
      ];
      if ((basis[0] * basis[3] - basis[1] * basis[2]).abs() < 0.00001) return;
      if (!_lensActive ||
          _lensFilter == null ||
          inputChanged ||
          _filterRect != rect ||
          _filterRadii != _radii ||
          !listEquals(_filterBasis, basis) ||
          _filterLensHeight != _settings.lensHeight ||
          _filterLensAmount != _settings.lensAmount ||
          _filterDispersion != _settings.dispersion) {
        LiquidProgram.setUniforms(
          _shader,
          rect: rect,
          radii: _radii,
          pixelScale: _dpr,
          settings: _settings,
          basis: basis,
        );
        ui.ImageFilter filter = ui.ImageFilter.shader(_shader);
        // Uniform snapshots are refreshed only when optical geometry changes.
        // The retained filter still reads the live GPU backdrop, not an image.
        if (_inputFilter != null) {
          filter = ui.ImageFilter.compose(outer: filter, inner: _inputFilter!);
        }
        _lensFilter = filter;
        _filterRect = rect;
        _filterRadii = _radii;
        _filterBasis = basis;
        _filterLensHeight = _settings.lensHeight;
        _filterLensAmount = _settings.lensAmount;
        _filterDispersion = _settings.dispersion;
      }
      _lensActive = true;
    }
    BackdropFilterLayer? filterLayer;
    if (_lensFilter == null) {
      _filterLayer.layer = null;
    } else {
      filterLayer = _filterLayer.layer ??= BackdropFilterLayer();
      filterLayer.filter = _lensFilter!;
      // A translated/rounded capture can contain uncovered input pixels at
      // the viewport edge. `src` replaces the already painted opaque scene
      // with those transparent samples (dark bands, even alpha holes on fades).
      // Match BackdropFilter's standard composition: opaque refracted samples
      // still replace their destination, partial coverage preserves the scene.
      filterLayer.blendMode = ui.BlendMode.srcOver;
      filterLayer.backdropKey = _backdropKey;
    }
    _clipLayer.layer = context.pushClipRRect(
      true,
      offset,
      Offset.zero & size,
      _radii.toRRect(Offset.zero & size),
      (context, offset) {
        void paintContent(PaintingContext context, Offset offset) {
          _paintSurfaceAndInteractive(context.canvas, offset);
          super.paint(context, offset);
        }

        if (filterLayer == null) {
          paintContent(context, offset);
        } else {
          context.pushLayer(filterLayer, paintContent, offset);
        }
        _paintHighlight(context.canvas, offset);
        _paintInnerShadow(context.canvas, offset);
      },
      oldLayer: _clipLayer.layer,
      clipBehavior: Clip.antiAlias,
    );
  }

  void _cacheInputFilter() {
    // 饱和度 -> 模糊 -> 折射顺序保持固定；仅 blur/saturation/DPR 变化才重建前两级滤镜。
    ui.ImageFilter? inputFilter;
    if (_settings.saturation != 1) {
      final s = math.max(_settings.saturation, 0);
      final inverse = 1 - s;
      final r = 0.213 * inverse;
      final g = 0.715 * inverse;
      final b = 0.072 * inverse;
      inputFilter = ui.ColorFilter.matrix([
        r + s,
        g,
        b,
        0,
        0,
        r,
        g + s,
        b,
        0,
        0,
        r,
        g,
        b + s,
        0,
        0,
        0,
        0,
        0,
        1,
        0,
      ]);
    }
    if (_settings.blurRadius > 0) {
      // Android BlurEffect radius -> equivalent Gaussian sigma, in logical units.
      final sigma = _settings.blurRadius * 0.57735 + 0.5 / _dpr;
      final blur = ui.ImageFilter.blur(
        sigmaX: sigma,
        sigmaY: sigma,
        tileMode: ui.TileMode.clamp,
      );
      inputFilter = inputFilter == null
          ? blur
          : ui.ImageFilter.compose(outer: blur, inner: inputFilter);
    }
    // Preserve vibrancy -> blur -> lens without reallocating invariant filters.
    _inputFilter = inputFilter;
    _inputBlur = _settings.blurRadius;
    _inputSaturation = _settings.saturation;
    _inputDpr = _dpr;
  }

  void _paintSurfaceAndInteractive(Canvas canvas, Offset offset) {
    final rect = offset & size;
    if (_settings.surfaceColor != null) {
      canvas.drawRect(rect, Paint()..color = _settings.surfaceColor!);
    }
    if (_settings.surfaceOverlayColor != null) {
      canvas.drawRect(rect, Paint()..color = _settings.surfaceOverlayColor!);
    }
    final progress = _settings.press.clamp(0.0, 1.0);
    if (progress <= 0) return;
    _configureHighlight(_interactiveShader, 0, interactive: true);
    canvas.save();
    canvas.translate(offset.dx, offset.dy);
    canvas.drawRect(Offset.zero & size, Paint()..shader = _interactiveShader);
    canvas.restore();
  }

  void _paintInnerShadow(Canvas canvas, Offset offset) {
    // 几何缓存只覆盖最近的尺寸/圆角/按压量，拖动平移由祖先承担，不重复执行路径布尔运算。
    if (!_settings.innerShadow || _settings.press <= 0) return;
    final progress = _settings.press.clamp(0.0, 1.0);
    final rect = Offset.zero & size;
    final rrect = _radii.toRRect(rect);
    // Drag translation and deformation live in ancestor transforms. The local
    // inner-shadow shape is unchanged while a press is held, so retain only
    // its latest geometry instead of doing path boolean work every frame.
    if (_innerShadowPath == null ||
        _innerShadowSize != size ||
        _innerShadowRadii != _radii ||
        _innerShadowPress != progress) {
      _innerShadowPath = Path.combine(
        PathOperation.difference,
        Path()..addRRect(rrect),
        Path()..addRRect(rrect.shift(Offset(0, 8 * progress))),
      );
      _innerShadowSize = size;
      _innerShadowRadii = _radii;
      _innerShadowPress = progress;
    }
    canvas.save();
    canvas.translate(offset.dx, offset.dy);
    canvas.clipRRect(rrect);
    canvas.drawPath(
      _innerShadowPath!,
      Paint()
        ..color = const Color(0xff000000).withValues(alpha: 0.15 * progress)
        ..maskFilter = ui.MaskFilter.blur(
          ui.BlurStyle.normal,
          8 * progress * 0.57735 + 0.5 / _dpr,
        ),
    );
    canvas.restore();
  }

  void _paintHighlight(Canvas canvas, Offset offset) {
    if (_settings.highlight <= 0) return;
    final alpha = _settings.highlight.clamp(0.0, 1.0);
    _configureHighlight(_highlightShader, alpha);
    canvas.save();
    canvas.translate(offset.dx, offset.dy);
    canvas.clipRRect(_radii.toRRect(Offset.zero & size));
    canvas.drawRRect(
      _radii.toRRect(Offset.zero & size),
      Paint()
        ..shader = _highlightShader
        ..style = PaintingStyle.stroke
        ..strokeWidth = _settings.softHighlight
            ? 2.25
            : 2 * (0.5 * _dpr).ceil() / _dpr
        ..maskFilter = ui.MaskFilter.blur(
          ui.BlurStyle.normal,
          (_settings.softHighlight ? 1.20 : 0.25) * 0.57735 + 0.5 / _dpr,
        )
        ..blendMode = _settings.highlightBlendMode,
    );
    canvas.restore();
  }

  void _configureHighlight(
    ui.FragmentShader shader,
    double alpha, {
    bool interactive = false,
  }) {
    final uniforms = <double>[
      size.width,
      size.height,
      _radii.topLeft.x,
      _radii.topRight.x,
      _radii.bottomRight.x,
      _radii.bottomLeft.x,
      alpha,
      alpha,
      alpha,
      alpha,
      math.pi / 4,
      1,
      _settings.pointer.dx,
      _settings.pointer.dy,
      math.min(size.width, size.height) * 1.5,
      _settings.press.clamp(0.0, 1.0),
      interactive ? 1 : 0,
    ];
    for (int i = 0; i < uniforms.length; i++) {
      shader.setFloat(i, uniforms[i]);
    }
  }

  @override
  void dispose() {
    _clipLayer.layer = null;
    _filterLayer.layer = null;
    super.dispose();
  }
}
