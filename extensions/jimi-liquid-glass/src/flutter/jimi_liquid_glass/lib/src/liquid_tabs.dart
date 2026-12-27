// 维护说明（职责与约束）
// 底部导航玻璃镜片的点击、长按拖动和形变实现，业务选页通过事件交给上层。
// 镜片动画在 Flutter 内完成；不要让 Python 网络延迟决定每一帧的滑块位置。

// Copyright 2025 Kyant. Modified for JIMI's Flutter renderer in 2026.
// Port of LiquidBottomTabs and DampedDragAnimation, Apache-2.0.
import 'dart:math' as math;

import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:flutter/physics.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/scheduler.dart';

import 'liquid_surface.dart';
import 'liquid_motion_budget.dart';
import 'primary_navigation_gate.dart';

// Layered navigation rims need a gentler reflection than a single glass card:
// Alpha-composited highlights avoid an additive white band over bright photos.
const double _navigationEdgeHighlight = 0.12;

class LiquidTabsControl extends StatelessWidget {
  const LiquidTabsControl({super.key, required this.control});
  final Control control;

  @override
  Widget build(BuildContext context) => LayoutControl(
    control: control,
    child: IgnorePointer(
      ignoring: control.disabled,
      child: NativeLiquidTabs(
        enabled: !control.disabled,
        selectedIndex: control.getInt('selected_index', 0)!,
        labels: (control.get('labels') as List? ?? ['聊天', '搜索', '我的'])
            .map((label) => label.toString())
            .toList(),
        dark: control.getBool('dark', false)!,
        accent:
            HexColor.fromString(null, control.getString('accent', '#0088FF')) ??
            const Color(0xff0088ff),
        transitionCopy: control.getBool('transition_copy', false)!,
        trackTransform: control.getBool('track_transform', false)!,
        advancedMaterial: control.getBool('advanced_material', false)!,
        onReselect: (index) {
          if (index == 1) control.triggerEvent('change', {'index': index});
        },
        onChange: (index) {
          PrimaryNavigationMotion(index, moving: true).dispatch(context);
          control.updateProperties({'selected_index': index}, python: false);
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (context.mounted && control.getInt('selected_index', 0) == index) {
              control.triggerEvent('change', {'index': index});
            }
          });
        },
      ),
    ),
  );
}

class NativeLiquidTabs extends StatefulWidget {
  const NativeLiquidTabs({
    super.key,
    required this.onChange,
    this.onReselect,
    this.selectedIndex = 0,
    this.labels = const ['聊天', '搜索', '我的'],
    this.icons,
    this.dark = false,
    this.accent = const Color(0xff0088ff),
    this.transitionCopy = false,
    this.trackTransform = false,
    this.enabled = true,
    this.advancedMaterial = false,
    this.height = 64,
    this.iconSize = 23,
    this.expansion,
  });
  final int selectedIndex;
  final List<String> labels;
  final List<IconData>? icons;
  final bool dark, transitionCopy, trackTransform, enabled;

  // Compatibility with the current Python control protocol. Bottom navigation
  // deliberately retains the 0.5.8 material and motion for either setting;
  // advanced materials on the other controls are independent of this widget.
  final bool advancedMaterial;
  final Color accent;
  final ValueChanged<int> onChange;
  final ValueChanged<int>? onReselect;
  // Oxygen uses its own shorter track. Lay glyphs out at their real size rather
  // than squeezing the 64 px Hydrogen track through an anisotropic FittedBox.
  final double height, iconSize;
  final Animation<double>? expansion;

  @override
  State<NativeLiquidTabs> createState() => _NativeLiquidTabsState();
}

class _NativeLiquidTabsState extends State<NativeLiquidTabs>
    with TickerProviderStateMixin {
  late final AnimationController _value;
  late final AnimationController _press;
  late final AnimationController _scaleX;
  late final AnimationController _scaleY;
  late final AnimationController _velocity;
  late final AnimationController _panel;
  late final List<AnimationController> _controllers;
  late Listenable _motion;
  late int _selected;
  double _target = 0;
  double _valueSpringTarget = 0;
  double _pressSpringTarget = 0;
  double _tabWidth = 1;
  bool _dragging = false;
  bool _pendingRelease = false;
  bool _tapPulse = false;
  int? _dragFrameCallback;
  double _pendingPanelDelta = 0;
  int _dragRetargetCount = 0;
  int _motionBuildCount = 0;
  final _trackKey = GlobalKey();
  final _sourceBackdrop = BackdropKey();
  final _budget = LiquidMotionBudget();
  // Only Oxygen has a lifting dock. Its host acknowledges a local selection
  // while the springs are running. Keep that echo off the glass widget tree.
  Widget? _dockTrack;
  ValueNotifier<int>? _dockSelection;

  @visibleForTesting
  int get debugDragRetargetCount => _dragRetargetCount;

  @visibleForTesting
  int get debugMotionBuildCount => _motionBuildCount;

  @visibleForTesting
  int debugGeometryBuildCount = 0;

  @visibleForTesting
  int get debugTrackLayoutCount =>
      (_trackKey.currentContext?.findRenderObject() as _RenderLiquidTabs?)
          ?.debugLayoutCount ??
      0;

  @visibleForTesting
  Rect? get debugBlueMapClipBounds =>
      (_trackKey.currentContext?.findRenderObject() as _RenderLiquidTabs?)
          ?.debugBlueMapClipBounds;

  @visibleForTesting
  Rect? get debugLensBounds =>
      (_trackKey.currentContext?.findRenderObject() as _RenderLiquidTabs?)
          ?.debugLensBounds;

  @visibleForTesting
  bool get debugHasPendingDragFrame => _dragFrameCallback != null;

  @visibleForTesting
  double get debugPanelDisplacement => _panel.value;

  @visibleForTesting
  double get debugPosition => _value.value;

  @visibleForTesting
  double get debugPositionVelocity => _value.velocity;

  @visibleForTesting
  int get debugSelectedIndex => _selected;

  @visibleForTesting
  bool get debugHasActiveMotion =>
      _controllers.any((controller) => controller.isAnimating);

  bool get _interactive =>
      widget.enabled && !widget.transitionCopy && widget.labels.isNotEmpty;

  void _applyPanelDelta() {
    if (_pendingPanelDelta == 0) return;
    final width = _tabWidth * widget.labels.length + 8;
    // The rendered panel offset saturates at one track width. Discard that
    // invisible overscroll at each display frame so reversal responds at once.
    _panel.value = (_panel.value + _pendingPanelDelta).clamp(-width, width);
    _pendingPanelDelta = 0;
  }

  // Android may deliver several pointer samples between display frames. Keep
  // their full displacement, but retarget the same analytic chase spring only
  // once per frame, after its previous simulation has advanced to that frame.
  // 高频指针事件合并到单个显示帧，累计面板位移，避免每个原始样本都重启 spring。
  void _scheduleDragFrame() {
    _dragFrameCallback ??= SchedulerBinding.instance.scheduleFrameCallback((_) {
      _dragFrameCallback = null;
      if (!mounted || !_dragging || !_interactive) return;
      _applyPanelDelta();
      if (_spring(_value, _target)) _dragRetargetCount++;
    });
  }

  void _cancelDragFrame({bool applyPanelDelta = false}) {
    final callback = _dragFrameCallback;
    if (callback != null) {
      SchedulerBinding.instance.cancelFrameCallbackWithId(callback);
      _dragFrameCallback = null;
    }
    if (applyPanelDelta && _pendingPanelDelta != 0) {
      _applyPanelDelta();
    }
    _pendingPanelDelta = 0;
  }

  // 先应用最后一个尚未绘制的手势样本再吸附，松手不能丢失当帧位移。
  void _endDrag() {
    if (!_interactive) return;
    _dragging = false;
    _cancelDragFrame(applyPanelDelta: true);
    // _target already includes every pointer sample, even the last samples
    // received before a display frame. Snap directly from the current spring
    // position/velocity instead of starting an intermediate simulation.
    _select(_target.round());
    _release();
  }

  void _syncBudget([AnimationStatus? _]) => _budget.setActive(
    _interactive && _controllers.any((controller) => controller.isAnimating),
  );

  @override
  void initState() {
    super.initState();
    _selected = widget.selectedIndex.clamp(
      0,
      math.max(widget.labels.length - 1, 0),
    );
    _target = _selected.toDouble();
    _valueSpringTarget = _target;
    _value = AnimationController.unbounded(vsync: this, value: _target);
    _press = AnimationController.unbounded(vsync: this);
    _scaleX = AnimationController.unbounded(vsync: this, value: 1);
    _scaleY = AnimationController.unbounded(vsync: this, value: 1);
    _velocity = AnimationController.unbounded(vsync: this);
    _panel = AnimationController.unbounded(vsync: this);
    _controllers = [_value, _press, _scaleX, _scaleY, _velocity, _panel];
    _motion = Listenable.merge([
      ..._controllers,
      if (widget.expansion != null) widget.expansion!,
    ]);
    _value.addListener(_trackVelocityAndRelease);
    _press.addListener(_trackTapRelease);
    _press.addStatusListener((status) {
      if (status == AnimationStatus.completed &&
          !_press.isAnimating &&
          _pressSpringTarget == 0 &&
          _press.value != 0) {
        // The tolerance stops a spring just short of its target. Finish its
        // neutral endpoint so the identity lens has no residual GPU work.
        _press.value = 0;
      }
    });
    for (final controller in _controllers) {
      controller.addStatusListener(_syncBudget);
    }
  }

  // 保留当前速度重新定向控制器；已到稳定目标则不申请无意义的新帧。
  bool _spring(
    AnimationController controller,
    double target, {
    double stiffness = 1000,
    double dampingRatio = 1,
  }) {
    if (identical(controller, _press)) _pressSpringTarget = target;
    // A normal tap has no drag velocity or panel displacement to release.
    // Do not register idle tickers for these already settled properties.
    if (!controller.isAnimating && controller.value == target) {
      if (identical(controller, _value)) _valueSpringTarget = target;
      return false;
    }
    if (identical(controller, _value)) {
      if (_valueSpringTarget == target &&
          (controller.isAnimating ||
              (controller.value - target).abs() < 0.001)) {
        return false;
      }
      _valueSpringTarget = target;
    }
    controller.animateWith(
      SpringSimulation(
        SpringDescription.withDampingRatio(
          mass: 1,
          stiffness: stiffness,
          ratio: dampingRatio,
        ),
        controller.value,
        target,
        controller.velocity,
        tolerance: const Tolerance(distance: 0.001, velocity: 0.001),
      ),
    );
    return true;
  }

  void _pressDown() {
    if (!_interactive) return;
    _tapPulse = false;
    _pendingRelease = false;
    _spring(_press, 1);
    _spring(_scaleX, 78 / 56, stiffness: 250, dampingRatio: 0.6);
    _spring(_scaleY, 78 / 56, stiffness: 250, dampingRatio: 0.7);
  }

  void _releaseTap() {
    if (!_interactive) return;
    _pendingRelease = false;
    if (_press.value >= 0.18) {
      _finishRelease();
      return;
    }
    // A quick tap can report down/up in the same display frame. Keep its small
    // pulse visible, but never turn a long selection journey into a held press.
    _tapPulse = true;
    _spring(_press, 0.22);
    _spring(_scaleX, 1.06, stiffness: 250, dampingRatio: 0.6);
    _spring(_scaleY, 1.04, stiffness: 250, dampingRatio: 0.7);
  }

  void _trackTapRelease() {
    if (_tapPulse && _press.value >= 0.18) _finishRelease();
  }

  void _release() {
    if (!_interactive) return;
    final threshold = math.max(widget.labels.length - 1, 1) * 0.025;
    if ((_value.value - _target).abs() >= threshold) {
      _pendingRelease = true;
      return;
    }
    _finishRelease();
  }

  // 镜片速度驱动形变；释放等待运动稳定后统一收回按压效果和刷新预算。
  void _trackVelocityAndRelease() {
    if (_dragging) {
      final trackedVelocity =
          _value.velocity / math.max(widget.labels.length - 1, 1);
      _spring(_velocity, trackedVelocity, stiffness: 300, dampingRatio: 0.5);
    }
    final threshold = math.max(widget.labels.length - 1, 1) * 0.025;
    if (_pendingRelease && (_value.value - _target).abs() < threshold)
      _finishRelease();
  }

  void _finishRelease() {
    _tapPulse = false;
    _pendingRelease = false;
    _spring(_press, 0);
    _spring(_scaleX, 1, stiffness: 250, dampingRatio: 0.6);
    _spring(_scaleY, 1, stiffness: 250, dampingRatio: 0.7);
    _spring(_velocity, 0, stiffness: 300, dampingRatio: 0.5);
    _spring(_panel, 0, stiffness: 300);
  }

  // 选中立即反馈到本地几何，业务回调只在有效索引变化时发送，避免逐帧跨 Python 边界。
  void _select(int index, {bool tapped = false}) {
    if (!_interactive) return;
    final selected = index
        .clamp(0, math.max(widget.labels.length - 1, 0))
        .toInt();
    _target = selected.toDouble();
    _spring(_value, _target);
    if (selected != _selected) {
      if (widget.expansion == null) {
        setState(() => _selected = selected);
      } else {
        _selected = selected;
        _dockSelection?.value = selected;
      }
      widget.onChange(selected);
    } else if (tapped) {
      widget.onReselect?.call(selected);
    }
  }

  @override
  // 外部选中、数量或禁用状态改变时协调活动手势；转场副本保持只读且不占交互预算。
  void didUpdateWidget(NativeLiquidTabs oldWidget) {
    super.didUpdateWidget(oldWidget);
    // The dock uses constant labels and icons. Callbacks always read the
    // current widget, and LayoutBuilder still responds to width and RTL.
    if (oldWidget.expansion != widget.expansion ||
        oldWidget.labels != widget.labels ||
        oldWidget.icons != widget.icons ||
        oldWidget.iconSize != widget.iconSize ||
        oldWidget.height != widget.height ||
        oldWidget.accent != widget.accent ||
        oldWidget.dark != widget.dark ||
        oldWidget.enabled != widget.enabled ||
        oldWidget.trackTransform != widget.trackTransform ||
        oldWidget.transitionCopy != widget.transitionCopy) {
      _dockTrack = null;
    }
    if (oldWidget.expansion != widget.expansion) {
      _motion = Listenable.merge([
        ..._controllers,
        if (widget.expansion != null) widget.expansion!,
      ]);
    }
    final wasInteractive =
        oldWidget.enabled &&
        !oldWidget.transitionCopy &&
        oldWidget.labels.isNotEmpty;
    if (!_interactive) {
      _dragging = false;
      _tapPulse = false;
      _pendingRelease = false;
      _cancelDragFrame();
      for (final controller in [
        _value,
        _press,
        _scaleX,
        _scaleY,
        _velocity,
        _panel,
      ]) {
        controller.stop();
      }
      if (!widget.transitionCopy) {
        _press.value = _velocity.value = _panel.value = 0;
        _scaleX.value = _scaleY.value = 1;
      }
    }
    if (_interactive && !wasInteractive) {
      _finishRelease();
      _spring(_value, _target);
    }
    if (widget.selectedIndex != _selected && !_dragging) {
      _selected = widget.selectedIndex.clamp(
        0,
        math.max(widget.labels.length - 1, 0),
      );
      _target = _selected.toDouble();
      if (!_interactive) {
        _value.value = _target;
      } else {
        _spring(_value, _target);
      }
    }
    _dockSelection?.value = _selected;
    _syncBudget();
  }

  @override
  void dispose() {
    _cancelDragFrame();
    _dockSelection?.dispose();
    _budget.dispose();
    for (final controller in [
      _value,
      _press,
      _scaleX,
      _scaleY,
      _velocity,
      _panel,
    ]) {
      controller.dispose();
    }
    super.dispose();
  }

  List<Widget> _glyphs(Color color) => List.generate(widget.labels.length, (
    index,
  ) {
    final icon =
        widget.icons?[index] ??
        (index == 0
            ? Icons.chat_bubble_outline_rounded
            : index == 1
            ? Icons.search_rounded
            : Icons.person_outline_rounded);
    return Column(
      mainAxisAlignment: MainAxisAlignment.center,
      children: [
        Icon(icon, color: color, size: widget.iconSize),
        const SizedBox(height: 2),
        Text(
          widget.labels[index],
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(
            color: color,
            fontSize: 10,
            fontWeight: FontWeight.w600,
          ),
        ),
      ],
    );
  });

  // Highlight glyphs move and scale independently as the lens crosses them;
  // the neutral track moves as a unit and needs just one retained display list.
  List<Widget> _activeGlyphs() => _glyphs(widget.accent)
      .map((glyph) => RepaintBoundary(child: glyph))
      .toList(growable: false);

  double get _lensScaleX =>
      _scaleX.value / (1 - (_velocity.value / 10 * 0.75).clamp(-0.2, 0.2));

  double get _glyphScale => 1 + 0.2 * _press.value.clamp(0.0, 1.0);

  bool _glyphTouchesLens(int index) {
    // The blue map is clipped to the moving lens. A scaled glyph can extend
    // past its tab, so compare both scaled half widths plus the AA fringe.
    final separation = (index - _value.value).abs() * _tabWidth;
    return separation <= (_lensScaleX + _glyphScale) * _tabWidth / 2 + 1;
  }

  Widget _icons(List<Widget> glyphs, {bool interactive = true}) => Padding(
    padding: const EdgeInsets.symmetric(horizontal: 4),
    child: Row(
      children: List.generate(widget.labels.length, (index) {
        final visual = interactive
            ? glyphs[index]
            : _LiquidGlyphScale(
                scale: () => _glyphScale,
                visible: () => _glyphTouchesLens(index),
                child: glyphs[index],
              );
        return Expanded(
          child: !interactive
              ? visual
              : Semantics(
                  label: widget.labels[index],
                  selected: index == _selected,
                  button: true,
                  onTap: _interactive ? () => _select(index, tapped: true) : null,
                  excludeSemantics: true,
                  child: visual,
                ),
        );
      }),
    ),
  );

  // 同一几何快照生成底轨、色图和镜片变换；RTL 仅改变物理位置，选中索引仍是逻辑顺序。
  double _selectedLeft(double width, bool ltr) => ltr
      ? _value.value * _tabWidth + 4
      : width - (_value.value + 1) * _tabWidth - 4;

  _LiquidTabsGeometry _geometry(double width, bool ltr) {
    assert(() {
      debugGeometryBuildCount++;
      return true;
    }());
    final progress = _press.value.clamp(0.0, 1.0);
    final fraction = (_panel.value / width).clamp(-1.0, 1.0);
    return _LiquidTabsGeometry(
      width: width,
      height: widget.height,
      tabWidth: _tabWidth,
      press: progress,
      panelOffset: 4 * fraction.sign * Curves.easeOut.transform(fraction.abs()),
      selectedLeft: _selectedLeft(width, ltr),
      sx: _lensScaleX,
      sy: _scaleY.value * (1 - (_velocity.value / 10 * 0.25).clamp(-0.2, 0.2)),
    );
  }

  // 底轨和选中色层各采样背景，镜片只负责折射；材质参数在 paint 读取当前运动状态。
  LiquidSettings _settings(int layer, double width, bool ltr) {
    final progress = _press.value.clamp(0.0, 1.0);
    final glass = widget.expansion?.value.clamp(0.0, 1.0) ?? 1.0;
    if (layer == 2) {
      return LiquidSettings(
        blurRadius: 0,
        saturation: 1,
        lensHeight: 10 * progress * glass,
        lensAmount: 14 * progress * glass,
        dispersion: true,
        dark: widget.dark,
        highlight: _navigationEdgeHighlight * progress * glass,
        highlightBlendMode: BlendMode.srcOver,
        press: progress,
        pointer: Offset(_tabWidth / 2, (widget.height - 8) / 2),
        innerShadow: true,
        surfaceColor:
            (widget.dark ? const Color(0xffffffff) : const Color(0xff000000))
                .withValues(alpha: 0.1 * (1 - progress)),
        surfaceOverlayColor: const Color(
          0xff000000,
        ).withValues(alpha: 0.03 * progress),
      );
    }
    // The opaque Home shell already masks the backdrop at rest. Once it
    // starts fading, reuse one blur kernel while tint and refraction animate.
    final samplesBackdrop = glass > 0;
    return LiquidSettings(
      blurRadius: samplesBackdrop ? 8 : 0,
      saturation: samplesBackdrop ? 1.5 : 1,
      lensHeight: (layer == 0 ? 24 : 24 * progress) * glass,
      lensAmount: (layer == 0 ? 24 : 24 * progress) * glass,
      dark: widget.dark,
      highlight: layer == 0
          ? _navigationEdgeHighlight * glass
          : _navigationEdgeHighlight * progress * glass,
      highlightBlendMode: BlendMode.srcOver,
      press: progress,
      pointer: Offset(
        _selectedLeft(width, ltr) + _tabWidth / 2,
        layer == 0 ? widget.height / 2 : (widget.height - 8) / 2,
      ),
      surfaceColor:
          (widget.dark ? const Color(0xff121212) : const Color(0xfffafafa))
              .withValues(alpha: 0.4 * glass),
    );
  }

  @override
  Widget build(BuildContext context) {
    if (widget.labels.isEmpty) return const SizedBox.shrink();
    if (widget.expansion == null) return _buildTrack();
    _dockSelection ??= ValueNotifier<int>(_selected);
    return _dockTrack ??= _buildTrack();
  }

  Widget _buildTrack() {
    return LayoutBuilder(
      builder: (context, constraints) {
        _motionBuildCount++;
        final ltr = Directionality.of(context) == TextDirection.ltr;
        final width = constraints.hasBoundedWidth
            ? constraints.maxWidth
            : 300.0;
        _tabWidth = (width - 8) / widget.labels.length;
        final neutralGlyphs = _glyphs(
          widget.dark ? const Color(0xffdddddd) : const Color(0xff333333),
        );
        final activeGlyphs = _activeGlyphs();
        final lift = widget.expansion;
        final base = LiquidSurface(
          key: const ValueKey('liquid-tabs-base'),
          backdropKey: _sourceBackdrop,
          transitionCopy: widget.transitionCopy,
          trackTransform: widget.trackTransform,
          borderRadius: BorderRadius.circular(widget.height / 2),
          paintSettings: () => _settings(0, width, ltr),
          child: RepaintBoundary(
            child: lift == null
                ? _icons(neutralGlyphs)
                : ValueListenableBuilder<int>(
                    valueListenable: _dockSelection!,
                    builder: (_, _, _) => _icons(neutralGlyphs),
                  ),
          ),
        );
        return IgnorePointer(
          ignoring: !_interactive,
          child: GestureDetector(
            behavior: HitTestBehavior.opaque,
            onTapDown: (_) => _pressDown(),
            onTapUp: (details) {
              if (!_interactive) return;
              final index = ((details.localPosition.dx - 4) / _tabWidth)
                  .floor();
              _select(
                Directionality.of(context) == TextDirection.ltr
                    ? index
                    : widget.labels.length - 1 - index,
                tapped: true,
              );
              _releaseTap();
            },
            onTapCancel: () {
              if (!_dragging) _release();
            },
            onHorizontalDragStart: (_) {
              if (!_interactive) return;
              _dragging = true;
              _pressDown();
            },
            onHorizontalDragUpdate: (details) {
              if (!_interactive || !_dragging) return;
              final sign = Directionality.of(context) == TextDirection.ltr
                  ? 1.0
                  : -1.0;
              _target = (_target + details.delta.dx / _tabWidth * sign).clamp(
                0.0,
                (widget.labels.length - 1).toDouble(),
              );
              _pendingPanelDelta += details.delta.dx;
              _scheduleDragFrame();
            },
            onHorizontalDragEnd: (_) => _endDrag(),
            onHorizontalDragCancel: _endDrag,
            child: _LiquidTabsRenderWidget(
              key: _trackKey,
              motion: _motion,
              geometry: () => _geometry(width, ltr),
              width: width,
              height: widget.height,
              count: widget.labels.length,
              children: [
                // All three layers remain live GPU backdrop samples. Motion
                // changes their render geometry and optical uniforms in paint.
                if (lift == null)
                  base
                else
                  // The full-width base has no dependency on lens stretch
                  // or velocity. Retain the live filter layer on those ticks,
                  // never its pixels. Lift and press still move its optics.
                  LiquidMotionScope(
                    motion: Listenable.merge([
                      LiquidMotionScope.maybeOf(context),
                      lift, _press, _panel, _value,
                    ]),
                    child: RepaintBoundary(child: base),
                  ),
                ExcludeSemantics(
                  child: LiquidSurface(
                    key: const ValueKey('liquid-tabs-blue-map'),
                    backdropKey: _sourceBackdrop,
                    transitionCopy: widget.transitionCopy,
                    trackTransform: widget.trackTransform,
                    borderRadius: BorderRadius.circular(
                      (widget.height - 8) / 2,
                    ),
                    paintSettings: () => _settings(1, width, ltr),
                    child: _icons(activeGlyphs, interactive: false),
                  ),
                ),
                LiquidSurface(
                  key: const ValueKey('liquid-tabs-lens'),
                  transitionCopy: widget.transitionCopy,
                  trackTransform: widget.trackTransform,
                  borderRadius: BorderRadius.circular((widget.height - 8) / 2),
                  paintSettings: () => _settings(2, width, ltr),
                  child: const SizedBox.expand(),
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}

class _LiquidTabsGeometry {
  _LiquidTabsGeometry({
    required this.width,
    required this.height,
    required this.tabWidth,
    required this.press,
    required this.panelOffset,
    required this.selectedLeft,
    required this.sx,
    required this.sy,
  });
  final double width,
      height,
      tabWidth,
      press,
      panelOffset,
      selectedLeft,
      sx,
      sy;

  RRect get blueClip {
    final rect = Rect.fromCenter(
      // The map's parent already translates it down by four pixels. Use the
      // same local center as the 56-high lens, not the 64-high outer base.
      center: Offset(selectedLeft + tabWidth / 2, (height - 8) / 2),
      width: tabWidth * sx,
      height: (height - 8) * sy,
    );
    // Preserve the lens's anisotropic corner deformation, not a second
    // circular capsule whose arc would separate from the lens while dragging.
    final radius = (height - 8) / 2;
    return RRect.fromRectAndRadius(
      rect,
      Radius.elliptical(radius * sx, radius * sy),
    );
  }

  // A layer's transform is requested for both composition and the descendant
  // lens's getTransformTo(). Both use this same immutable frame geometry.
  Matrix4? _baseMatrix, _mapMatrix, _lensMatrix;
  Matrix4 transform(int index) {
    final cached = switch (index) {
      0 => _baseMatrix,
      1 => _mapMatrix,
      _ => _lensMatrix,
    };
    if (cached != null) return cached;
    final matrix = Matrix4.translationValues(
      panelOffset,
      index == 0 ? 0 : 4,
      0,
    );
    if (index == 1) return _mapMatrix = matrix;
    final center = index == 0
        ? Offset(width / 2, height / 2)
        : Offset(tabWidth / 2, (height - 8) / 2);
    if (index == 2) matrix.translateByDouble(selectedLeft, 0, 0, 1);
    matrix.translateByDouble(center.dx, center.dy, 0, 1);
    final baseScale = 1 + 16 / width * press;
    matrix.scaleByDouble(
      index == 0 ? baseScale : sx,
      index == 0 ? baseScale : sy,
      1,
      1,
    );
    matrix.translateByDouble(-center.dx, -center.dy, 0, 1);
    if (index == 0) return _baseMatrix = matrix;
    return _lensMatrix = matrix;
  }
}

class _LiquidTabsRenderWidget extends MultiChildRenderObjectWidget {
  const _LiquidTabsRenderWidget({
    super.key,
    required this.motion,
    required this.geometry,
    required this.width,
    required this.height,
    required this.count,
    required super.children,
  });
  final Listenable motion;
  final ValueGetter<_LiquidTabsGeometry> geometry;
  final double width;
  final double height;
  final int count;

  @override
  _RenderLiquidTabs createRenderObject(BuildContext context) =>
      _RenderLiquidTabs(motion, geometry, width, height, count);

  @override
  void updateRenderObject(
    BuildContext context,
    _RenderLiquidTabs renderObject,
  ) => renderObject.update(motion, geometry, width, height, count);
}

class _LiquidTabsParentData extends ContainerBoxParentData<RenderBox> {
  int index = 0;
}

/// The springs repaint retained layers; tab placement never dirties layout.
// 运动仅标脏 paint 与语义，配置尺寸变化才重新 layout；图层句柄随 RenderObject 释放。
class _RenderLiquidTabs extends RenderBox
    with ContainerRenderObjectMixin<RenderBox, _LiquidTabsParentData> {
  _RenderLiquidTabs(
    this._motion,
    this._readGeometry,
    this._width,
    this._height,
    this._count,
  );
  Listenable _motion;
  ValueGetter<_LiquidTabsGeometry> _readGeometry;
  double _width;
  double _height;
  int _count;
  // 底轨可以在自己的 RepaintBoundary 内先于父层绘制。各层求屏幕坐标、
  // 命中测试和父层绘制共享同一份局部矩阵，任一弹簧或布局输入变化即失效。
  // 不缓存全局坐标，祖先滚动和导航栏抬升仍通过 getTransformTo 实时叠加。
  _LiquidTabsGeometry? _cachedGeometry;
  _LiquidTabsGeometry get _geometry => _cachedGeometry ??= _readGeometry();
  final _transforms = List.generate(3, (_) => LayerHandle<TransformLayer>());
  final _blueClip = LayerHandle<ClipRRectLayer>();
  int debugLayoutCount = 0;

  @visibleForTesting
  Rect get debugBlueMapClipBounds {
    final geometry = _geometry;
    return MatrixUtils.transformRect(
      geometry.transform(1),
      geometry.blueClip.outerRect,
    );
  }

  @visibleForTesting
  Rect get debugLensBounds => MatrixUtils.transformRect(
    _geometry.transform(2),
    Rect.fromLTWH(0, 0, (_width - 8) / _count, _height - 8),
  );

  @override
  bool get alwaysNeedsCompositing => true;

  // The local press/selection springs must not bubble a paint invalidation
  // through the whole Flet page. Retain this navigation display list separately;
  // its BackdropFilterLayers still sample live scene pixels during composition.
  // This is not a page screenshot and does not raster-cache the backdrop.
  @override
  bool get isRepaintBoundary => true;

  void _onMotion() {
    _cachedGeometry = null;
    markNeedsPaint();
    markNeedsSemanticsUpdate();
  }

  void update(
    Listenable motion,
    ValueGetter<_LiquidTabsGeometry> geometry,
    double width,
    double height,
    int count,
  ) {
    if (_motion != motion) {
      if (attached) _motion.removeListener(_onMotion);
      _motion = motion;
      if (attached) _motion.addListener(_onMotion);
    }
    _readGeometry = geometry;
    _cachedGeometry = null;
    if (_width != width || _height != height || _count != count) {
      _width = width;
      _height = height;
      _count = count;
      markNeedsLayout();
    }
    markNeedsPaint();
    markNeedsSemanticsUpdate();
  }

  @override
  void attach(PipelineOwner owner) {
    super.attach(owner);
    _cachedGeometry = null;
    _motion.addListener(_onMotion);
  }

  @override
  void detach() {
    _motion.removeListener(_onMotion);
    super.detach();
  }

  @override
  void setupParentData(RenderBox child) {
    if (child.parentData is! _LiquidTabsParentData) {
      child.parentData = _LiquidTabsParentData();
    }
  }

  @override
  Size computeDryLayout(BoxConstraints constraints) =>
      constraints.constrain(Size(_width, _height));

  @override
  void performLayout() {
    debugLayoutCount++;
    size = computeDryLayout(constraints);
    var child = firstChild;
    var index = 0;
    while (child != null) {
      final data = child.parentData! as _LiquidTabsParentData;
      data.index = index;
      child.layout(
        BoxConstraints.tight(
          Size(
            index == 2 ? (_width - 8) / _count : _width,
            index == 0 ? _height : _height - 8,
          ),
        ),
      );
      child = data.nextSibling;
      index++;
    }
  }

  @override
  void applyPaintTransform(RenderBox child, Matrix4 transform) {
    final index = (child.parentData! as _LiquidTabsParentData).index;
    transform.multiply(_geometry.transform(index));
  }

  @override
  // 命中使用与绘制一致的几何变换，避免镜片位移后视觉位置与点击区域错位。
  bool hitTestChildren(BoxHitTestResult result, {required Offset position}) {
    final geometry = _geometry;
    var child = lastChild;
    while (child != null) {
      final current = child;
      final data = child.parentData! as _LiquidTabsParentData;
      if (result.addWithPaintTransform(
        transform: geometry.transform(data.index),
        position: position,
        hitTest: (result, position) =>
            current.hitTest(result, position: position),
      ))
        return true;
      child = data.previousSibling;
    }
    return false;
  }

  @override
  void paint(PaintingContext context, Offset offset) {
    final geometry = _geometry;
    var child = firstChild;
    while (child != null) {
      final current = child;
      final data = child.parentData! as _LiquidTabsParentData;
      final index = data.index;
      _transforms[index].layer = context.pushTransform(
        true,
        offset,
        geometry.transform(index),
        (context, offset) {
          if (index == 1) {
            final clip = geometry.blueClip;
            _blueClip.layer = context.pushClipRRect(
              true,
              offset,
              clip.outerRect,
              clip,
              (context, offset) => context.paintChild(current, offset),
              oldLayer: _blueClip.layer,
            );
          } else {
            if (index == 2 && geometry.press > 0) {
              final shadow = BoxShadow(
                color: const Color(
                  0xff000000,
                ).withValues(alpha: 0.1 * geometry.press),
                blurRadius: 24,
                offset: const Offset(0, 4),
              );
              context.canvas.drawRRect(
                RRect.fromRectAndRadius(
                  (offset + shadow.offset) & current.size,
                  Radius.circular((_height - 8) / 2),
                ),
                shadow.toPaint(),
              );
            }
            context.paintChild(current, offset);
          }
        },
        oldLayer: _transforms[index].layer,
      );
      child = data.nextSibling;
    }
  }

  @override
  void dispose() {
    for (final transform in _transforms) {
      transform.layer = null;
    }
    _blueClip.layer = null;
    super.dispose();
  }
}

class _LiquidGlyphScale extends SingleChildRenderObjectWidget {
  const _LiquidGlyphScale({
    required this.scale,
    required this.visible,
    required super.child,
  });
  final ValueGetter<double> scale;
  final ValueGetter<bool> visible;

  @override
  _RenderLiquidGlyphScale createRenderObject(BuildContext context) =>
      _RenderLiquidGlyphScale(scale, visible);
  @override
  void updateRenderObject(
    BuildContext context,
    _RenderLiquidGlyphScale renderObject,
  ) {
    renderObject.scale = scale;
    renderObject.visible = visible;
    renderObject.markNeedsPaint();
  }
}

// 字形放大仅在绘制阶段实现并复用 TransformLayer，不把每帧动画传播成布局更新。
class _RenderLiquidGlyphScale extends RenderProxyBox {
  _RenderLiquidGlyphScale(this.scale, this.visible);
  ValueGetter<double> scale;
  ValueGetter<bool> visible;
  final _layer = LayerHandle<TransformLayer>();
  Matrix4 get _transform =>
      Matrix4.translationValues(size.width / 2, size.height / 2, 0)
        ..scaleByDouble(scale(), scale(), 1, 1)
        ..translateByDouble(-size.width / 2, -size.height / 2, 0, 1);

  @override
  bool get alwaysNeedsCompositing => true;
  @override
  void applyPaintTransform(RenderBox child, Matrix4 transform) =>
      transform.multiply(_transform);
  @override
  void paint(PaintingContext context, Offset offset) {
    if (!visible()) {
      _layer.layer = null;
      return;
    }
    _layer.layer = context.pushTransform(
      true,
      offset,
      _transform,
      (context, offset) => super.paint(context, offset),
      oldLayer: _layer.layer,
    );
  }

  @override
  void dispose() {
    _layer.layer = null;
    super.dispose();
  }
}
