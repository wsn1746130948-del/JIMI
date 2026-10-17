// Copyright 2025 Kyant. Modified for JIMI's Flutter renderer in 2026.
// Port of LiquidBottomTabs and DampedDragAnimation, Apache-2.0.
import 'dart:async';
import 'dart:math' as math;

import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:flutter/physics.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/scheduler.dart';

import 'liquid_surface.dart';
import 'liquid_motion_budget.dart';
import 'advanced_motion.dart';

// Layered navigation rims need a gentler reflection than a single glass card:
// Alpha-composited highlights avoid an additive white band over bright photos.
const double _navigationEdgeHighlight = 0.12;
const _holdDelay = Duration(milliseconds: 280);
const double _tapScale = 1.07;
const double _tapOptics = 0.35;

/// A short force pulse through a critically damped spring. Both edges and its
/// entire return are sampled by the native frame clock, so down/up in one frame
/// cannot erase the feedback before it is painted. Retargets preserve velocity.
class _TapFeedbackSimulation extends Simulation {
  _TapFeedbackSimulation(this.initial, this.velocity);

  final double initial, velocity;
  static const double _omega = 40;
  static const double _width = 0.07;
  static final double _peakTime = _width / (1 - math.exp(-_omega * _width));
  static final double _peak = _step(_peakTime) - _step(_peakTime - _width);

  static double _step(double time) =>
      time <= 0 ? 0 : 1 - (1 + _omega * time) * math.exp(-_omega * time);
  static double _stepVelocity(double time) =>
      time <= 0 ? 0 : _omega * _omega * time * math.exp(-_omega * time);

  double get _amplitude => (1 - initial).clamp(0.0, 1.0);

  @override
  double x(double time) =>
      (initial * (1 + _omega * time) + velocity * time) *
          math.exp(-_omega * time) +
      _amplitude * (_step(time) - _step(time - _width)) / _peak;

  @override
  double dx(double time) =>
      (velocity - _omega * (initial * _omega + velocity) * time) *
          math.exp(-_omega * time) +
      _amplitude * (_stepVelocity(time) - _stepVelocity(time - _width)) / _peak;

  @override
  bool isDone(double time) =>
      time > _width && x(time).abs() < 0.001 && dx(time).abs() < 0.01;
}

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
        onChange: (index) {
          control.updateProperties({'selected_index': index}, python: false);
          control.triggerEvent('change', {'index': index});
        },
      ),
    ),
  );
}

class NativeLiquidTabs extends StatefulWidget {
  const NativeLiquidTabs({
    super.key,
    required this.onChange,
    this.selectedIndex = 0,
    this.labels = const ['聊天', '搜索', '我的'],
    this.dark = false,
    this.accent = const Color(0xff0088ff),
    this.transitionCopy = false,
    this.trackTransform = false,
    this.enabled = true,
    this.advancedMaterial = false,
  });
  final int selectedIndex;
  final List<String> labels;
  final bool dark, transitionCopy, trackTransform, enabled;
  final bool advancedMaterial;
  final Color accent;
  final ValueChanged<int> onChange;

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
  late final AnimationController _tap;
  late final AnimationController _tapOpticalTail;
  late final List<AnimationController> _controllers;
  late final Listenable _motion;
  late final Listenable _semanticsMotion;
  late int _selected;
  double _target = 0;
  double _valueSpringTarget = 0;
  double _pressSpringTarget = 0;
  double _tabWidth = 1;
  bool _dragging = false;
  bool _pendingRelease = false;
  bool _strongPress = false;
  bool _reduceMotion = false;
  double _directDragPosition = 0;
  Timer? _holdTimer;
  int? _dragFrameCallback;
  double _pendingPanelDelta = 0;
  int _dragRetargetCount = 0;
  int _motionBuildCount = 0;
  final _trackKey = GlobalKey();
  final _sourceBackdrop = BackdropKey();
  final _budget = LiquidMotionBudget();

  @visibleForTesting
  int get debugDragRetargetCount => _dragRetargetCount;

  @visibleForTesting
  int get debugMotionBuildCount => _motionBuildCount;

  @visibleForTesting
  int get debugTrackLayoutCount =>
      (_trackKey.currentContext?.findRenderObject() as _RenderLiquidTabs?)
          ?.debugLayoutCount ??
      0;

  @visibleForTesting
  int get debugSemanticMotionCount =>
      (_trackKey.currentContext?.findRenderObject() as _RenderLiquidTabs?)
          ?.debugSemanticMotionCount ??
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
  bool get debugHasPendingHold => _holdTimer != null;

  @visibleForTesting
  bool get debugStrongPress => _strongPress;

  @visibleForTesting
  double get debugTapProgress => _tapProgress(_tap.value);

  @visibleForTesting
  double get debugPosition => _value.value;

  @visibleForTesting
  double get debugPositionVelocity => _value.velocity;

  @visibleForTesting
  int get debugSelectedIndex => _selected;

  @visibleForTesting
  bool get debugHasActiveMotion =>
      _controllers.any((value) => value.isAnimating);

  // Soft saturation has no hard stop/flat peak when rapid retaps carry enough
  // velocity to overshoot the raw pulse. A single tap reaches about 6.9% scale;
  // even repeated impulses remain smoothly below 7%.
  static double _tapProgress(double value) =>
      1 - math.exp(-4 * math.max(0, value));

  @visibleForTesting
  double get debugTapProgressVelocity =>
      _tap.value > 0 ? 4 * math.exp(-4 * _tap.value) * _tap.velocity : 0;

  @visibleForTesting
  double get debugOpticalProgress => math.max(
    _press.value.clamp(0.0, 1.0),
    _tapOptics *
        math.max(debugTapProgress, _tapProgress(_tapOpticalTail.value)),
  );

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

  void _endDrag({double velocity = 0, bool canceled = false}) {
    if (widget.advancedMaterial) {
      if (!_dragging) return;
      _dragging = false;
      final release = AdvancedMotion.boundedVelocity(velocity);
      final target = canceled
          ? _selected
          : AdvancedMotion.snap(_value.value, release, widget.labels.length);
      _select(target, initialVelocity: canceled ? 0 : release);
      _finishRelease();
      return;
    }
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
    _tap = AnimationController.unbounded(vsync: this);
    _tapOpticalTail = AnimationController.unbounded(vsync: this);
    _controllers = [
      _value,
      _press,
      _scaleX,
      _scaleY,
      _velocity,
      _panel,
      _tap,
      _tapOpticalTail,
    ];
    _motion = Listenable.merge(_controllers);
    // Only the neutral icon layer exposes semantics. Its bounds move on a
    // held press/panel drag, not when the excluded selection lens slides.
    _semanticsMotion = Listenable.merge([_press, _panel]);
    _value.addListener(_trackVelocityAndRelease);
    for (final feedback in [_tap, _tapOpticalTail]) {
      feedback.addStatusListener((status) {
        if (status == AnimationStatus.completed &&
            !feedback.isAnimating &&
            feedback.value != 0) {
          feedback.value = 0;
        }
      });
    }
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

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final reduce =
        widget.advancedMaterial &&
        (MediaQuery.maybeOf(context)?.disableAnimations ?? false);
    if (reduce && !_reduceMotion) {
      _cancelHold();
      _cancelDragFrame();
      for (final controller in _controllers) controller.stop();
      _value.value = _target;
      _press.value = _tap.value = _tapOpticalTail.value = _velocity.value =
          _panel.value = 0;
      _scaleX.value = _scaleY.value = 1;
      _budget.setActive(false);
    }
    _reduceMotion = reduce;
  }

  bool _spring(
    AnimationController controller,
    double target, {
    double stiffness = 1000,
    double dampingRatio = 1,
    double? initialVelocity,
  }) {
    if (widget.advancedMaterial) {
      if (identical(controller, _press)) _pressSpringTarget = target;
      if (identical(controller, _value)) {
        if (_valueSpringTarget == target &&
            controller.isAnimating &&
            initialVelocity == null)
          return false;
        _valueSpringTarget = target;
      }
      if (_reduceMotion) {
        controller.value = target;
        return false;
      }
      if (!controller.isAnimating &&
          (controller.value - target).abs() < .001 &&
          (initialVelocity ?? 0).abs() < .001)
        return false;
      controller.animateWith(
        SpringSimulation(
          identical(controller, _value)
              ? AdvancedMotion.standard
              : AdvancedMotion.restrained,
          controller.value,
          target,
          initialVelocity ?? controller.velocity,
          tolerance: const Tolerance(distance: .001, velocity: .001),
        ),
      );
      return true;
    }
    if (identical(controller, _press)) _pressSpringTarget = target;
    if (identical(controller, _value)) {
      if (_valueSpringTarget == target &&
          (controller.isAnimating ||
              (controller.value - target).abs() < 0.001)) {
        return false;
      }
      _valueSpringTarget = target;
    }
    // A short tap does not need idle press/velocity/panel tickers. In
    // particular, do not start a zero-to-zero spring on every pointer release.
    if (!controller.isAnimating &&
        (controller.value - target).abs() < 0.001 &&
        (initialVelocity ?? 0).abs() < 0.001) {
      if (controller.value != target) controller.value = target;
      return false;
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
        initialVelocity ?? controller.velocity,
        tolerance: const Tolerance(distance: 0.001, velocity: 0.001),
      ),
    );
    return true;
  }

  void _pressDown() {
    if (!_interactive) return;
    _cancelHold();
    _pendingRelease = false;
    _strongPress = false;
    if (widget.advancedMaterial) {
      if (!_reduceMotion) {
        _spring(_press, .45);
        _spring(_scaleX, AdvancedMotion.pressScale);
        _spring(_scaleY, AdvancedMotion.pressScale);
      }
      return;
    }
    // A confirmed tap gets a complete native pulse below. Do not start then
    // immediately reverse its spring when down/up arrive in the same frame.
    _spring(_press, 0);
    _spring(_scaleX, 1, stiffness: 900);
    _spring(_scaleY, 1, stiffness: 900);
    _holdTimer = Timer(_holdDelay, () {
      _holdTimer = null;
      if (mounted && _interactive) _holdDown();
    });
  }

  void _cancelHold() {
    _holdTimer?.cancel();
    _holdTimer = null;
  }

  void _holdDown() {
    if (!_interactive) return;
    _cancelHold();
    _pendingRelease = false;
    _strongPress = true;
    if (widget.advancedMaterial) {
      if (!_reduceMotion) {
        _spring(_press, 1);
        _spring(_scaleX, 1.02);
        _spring(_scaleY, .99);
      }
      return;
    }
    // Move an interrupted tap's visual scale into the held spring before
    // removing the pulse; promoting to a drag must not suddenly shrink it.
    final tapScale = 1 + (_tapScale - 1) * debugTapProgress;
    final tapScaleVelocity = (_tapScale - 1) * debugTapProgressVelocity;
    final scaleXVelocity =
        _scaleX.velocity * tapScale + _scaleX.value * tapScaleVelocity;
    final scaleYVelocity =
        _scaleY.velocity * tapScale + _scaleY.value * tapScaleVelocity;
    if (tapScale != 1) {
      _scaleX.value *= tapScale;
      _scaleY.value *= tapScale;
    }
    // Scaling now belongs to the held spring, but its refractive pulse must
    // keep fading until the stronger hold optics overtake it. Resetting both
    // together would flash the lens to plain glass at the drag threshold.
    if (_tap.value > _tapOpticalTail.value) {
      final velocity = _tap.velocity;
      _tapOpticalTail.value = _tap.value;
      _spring(_tapOpticalTail, 0, stiffness: 1600, initialVelocity: velocity);
    }
    _tap.stop();
    _tap.value = 0;
    // A deliberate hold/drag retains the existing full-size liquid response.
    _spring(_press, 1);
    _spring(
      _scaleX,
      78 / 56,
      stiffness: 250,
      dampingRatio: 0.6,
      initialVelocity: scaleXVelocity,
    );
    _spring(
      _scaleY,
      78 / 56,
      stiffness: 250,
      dampingRatio: 0.7,
      initialVelocity: scaleYVelocity,
    );
  }

  void _release() {
    _cancelHold();
    if (!_interactive) return;
    if (widget.advancedMaterial) {
      _finishRelease();
      return;
    }
    final threshold = math.max(widget.labels.length - 1, 1) * 0.025;
    if (_strongPress && (_value.value - _target).abs() >= threshold) {
      _pendingRelease = true;
      return;
    }
    _finishRelease();
  }

  void _trackVelocityAndRelease() {
    if (widget.advancedMaterial) return;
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
    _pendingRelease = false;
    final strong = _strongPress;
    _strongPress = false;
    _spring(_press, 0);
    _spring(
      _scaleX,
      1,
      stiffness: strong ? 250 : 900,
      dampingRatio: strong ? 0.6 : 1,
    );
    _spring(
      _scaleY,
      1,
      stiffness: strong ? 250 : 900,
      dampingRatio: strong ? 0.7 : 1,
    );
    _spring(_velocity, 0, stiffness: 300, dampingRatio: 0.5);
    _spring(_panel, 0, stiffness: 300);
  }

  void _select(int index, {double? initialVelocity}) {
    if (!_interactive) return;
    final selected = index
        .clamp(0, math.max(widget.labels.length - 1, 0))
        .toInt();
    _target = selected.toDouble();
    _spring(_value, _target, initialVelocity: initialVelocity);
    if (selected != _selected) {
      setState(() => _selected = selected);
      widget.onChange(selected);
    }
  }

  void _tapSelect(int index) {
    if (!_interactive) return;
    _select(index);
    if (!_strongPress && !_reduceMotion) {
      _tap.animateWith(_TapFeedbackSimulation(_tap.value, _tap.velocity));
    }
    _release();
  }

  @override
  void didUpdateWidget(NativeLiquidTabs oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.advancedMaterial != oldWidget.advancedMaterial) {
      _reduceMotion =
          widget.advancedMaterial &&
          (MediaQuery.maybeOf(context)?.disableAnimations ?? false);
      _dragging = false;
      _cancelHold();
      _cancelDragFrame();
      _tap.value = _tapOpticalTail.value = _press.value = _velocity.value =
          _panel.value = 0;
      _scaleX.value = _scaleY.value = 1;
      _value.value = _selected.toDouble();
      _target = _valueSpringTarget = _value.value;
    }
    final wasInteractive =
        oldWidget.enabled &&
        !oldWidget.transitionCopy &&
        oldWidget.labels.isNotEmpty;
    if (!_interactive) {
      _dragging = false;
      _cancelHold();
      _strongPress = false;
      _pendingRelease = false;
      _cancelDragFrame();
      for (final controller in [
        _value,
        _press,
        _scaleX,
        _scaleY,
        _velocity,
        _panel,
        _tap,
        _tapOpticalTail,
      ]) {
        controller.stop();
      }
      if (!widget.transitionCopy) {
        _press.value = _tap.value = _tapOpticalTail.value = _velocity.value =
            _panel.value = 0;
        _scaleX.value = _scaleY.value = 1;
      }
    }
    if (_interactive && !wasInteractive) {
      // A reused snapshot must not keep its frozen pulse or half-travelled
      // selection indefinitely after returning to the interactive tree.
      _finishRelease();
      _spring(_tap, 0, stiffness: 1600);
      _spring(_tapOpticalTail, 0, stiffness: 1600);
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
    _syncBudget();
  }

  @override
  void dispose() {
    _cancelHold();
    _cancelDragFrame();
    _budget.dispose();
    for (final controller in [
      _value,
      _press,
      _scaleX,
      _scaleY,
      _velocity,
      _panel,
      _tap,
      _tapOpticalTail,
    ]) {
      controller.dispose();
    }
    super.dispose();
  }

  List<Widget> _glyphs(Color color) => List.generate(widget.labels.length, (
    index,
  ) {
    final icon = index == 0
        ? Icons.chat_bubble_outline_rounded
        : index == 1
        ? Icons.search_rounded
        : Icons.person_outline_rounded;
    final label = Text(
      widget.labels[index],
      maxLines: 1,
      overflow: TextOverflow.ellipsis,
      style: TextStyle(color: color, fontSize: 10, fontWeight: FontWeight.w600),
    );
    // Only the glyph display lists are isolated, never the live glass backdrop.
    return RepaintBoundary(
      child: Column(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          Icon(icon, color: color, size: 23),
          const SizedBox(height: 2),
          widget.advancedMaterial
              ? Flexible(
                  child: FittedBox(fit: BoxFit.scaleDown, child: label),
                )
              : label,
        ],
      ),
    );
  });

  Widget _icons(
    List<Widget> glyphs,
    double progress, {
    bool interactive = true,
    ValueGetter<double>? paintScale,
  }) => Padding(
    padding: const EdgeInsets.symmetric(horizontal: 4),
    child: Row(
      children: List.generate(widget.labels.length, (index) {
        final visual = paintScale == null
            ? Transform.scale(scale: 1 + 0.2 * progress, child: glyphs[index])
            : _LiquidGlyphScale(scale: paintScale, child: glyphs[index]);
        return Expanded(
          child: !interactive
              ? visual
              : Semantics(
                  label: widget.labels[index],
                  selected: index == _selected,
                  button: true,
                  onTap: !_interactive ? null : () => _tapSelect(index),
                  excludeSemantics: true,
                  child: visual,
                ),
        );
      }),
    ),
  );

  _LiquidTabsGeometry _geometry(double width, bool ltr) {
    final progress = _press.value.clamp(0.0, 1.0);
    final tapProgress = debugTapProgress;
    final tapScale = widget.advancedMaterial
        ? 1 - (1 - AdvancedMotion.pressScale) * tapProgress
        : 1 + (_tapScale - 1) * tapProgress;
    final fraction = (_panel.value / width).clamp(-1.0, 1.0);
    final selectedValue = widget.advancedMaterial
        ? _value.value.clamp(0.0, (widget.labels.length - 1).toDouble())
        : _value.value;
    final sx =
        tapScale *
        _scaleX.value /
        (1 - (_velocity.value / 10 * .75).clamp(-.2, .2));
    final sy =
        tapScale *
        _scaleY.value *
        (1 - (_velocity.value / 10 * .25).clamp(-.2, .2));
    return _LiquidTabsGeometry(
      width: width,
      tabWidth: _tabWidth,
      press: debugOpticalProgress,
      basePress: widget.advancedMaterial ? 0 : progress,
      panelOffset: 4 * fraction.sign * Curves.easeOut.transform(fraction.abs()),
      selectedLeft: ltr
          ? selectedValue * _tabWidth + 4
          : width - (selectedValue + 1) * _tabWidth - 4,
      sx: widget.advancedMaterial ? sx.clamp(.97, 1.03) : sx,
      sy: widget.advancedMaterial ? sy.clamp(.97, 1.03) : sy,
    );
  }

  LiquidSettings _settings(int layer, double width, bool ltr) {
    final geometry = _geometry(width, ltr);
    final progress = geometry.press;
    if (layer == 2) {
      return LiquidSettings(
        blurRadius: 0,
        saturation: 1,
        lensHeight: 10 * progress,
        lensAmount: 14 * progress,
        dispersion: true,
        dark: widget.dark,
        highlight: _navigationEdgeHighlight * progress,
        highlightBlendMode: BlendMode.srcOver,
        press: progress,
        pointer: Offset(_tabWidth / 2, 28),
        innerShadow: true,
        surfaceColor:
            (widget.dark ? const Color(0xffffffff) : const Color(0xff000000))
                .withValues(alpha: 0.1 * (1 - progress)),
        surfaceOverlayColor: const Color(
          0xff000000,
        ).withValues(alpha: 0.03 * progress),
      );
    }
    return LiquidSettings(
      blurRadius: 8,
      saturation: 1.5,
      lensHeight: layer == 0 ? 24 : 24 * progress,
      lensAmount: layer == 0 ? 24 : 24 * progress,
      dark: widget.dark,
      highlight: layer == 0
          ? _navigationEdgeHighlight
          : _navigationEdgeHighlight * progress,
      highlightBlendMode: BlendMode.srcOver,
      press: progress,
      pointer: Offset(
        geometry.selectedLeft + _tabWidth / 2,
        layer == 0 ? 32 : 28,
      ),
      surfaceColor:
          (widget.dark ? const Color(0xff121212) : const Color(0xfffafafa))
              .withValues(alpha: 0.4),
    );
  }

  @override
  Widget build(BuildContext context) {
    if (widget.labels.isEmpty) return const SizedBox.shrink();
    return LayoutBuilder(
      builder: (context, constraints) {
        _motionBuildCount++;
        final ltr = Directionality.of(context) == TextDirection.ltr;
        final width = constraints.hasBoundedWidth
            ? constraints.maxWidth
            : 300.0;
        _tabWidth = (width - 8) / widget.labels.length;
        // These objects are created on configuration/selection changes only,
        // not by the native spring controllers on every display frame.
        final neutralIcons = _icons(
          _glyphs(
            widget.dark ? const Color(0xffdddddd) : const Color(0xff333333),
          ),
          0,
        );
        final activeGlyphs = _glyphs(widget.accent);
        return IgnorePointer(
          ignoring: !_interactive,
          child: Listener(
            onPointerCancel: (_) {
              if (widget.advancedMaterial) {
                if (_dragging) _endDrag(canceled: true);
                _finishRelease();
              }
            },
            child: GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTapDown: (_) => _pressDown(),
              onTapUp: (details) {
                final index = ((details.localPosition.dx - 4) / _tabWidth)
                    .floor();
                _tapSelect(
                  Directionality.of(context) == TextDirection.ltr
                      ? index
                      : widget.labels.length - 1 - index,
                );
              },
              onTapCancel: () {
                if (!_dragging) _release();
              },
              onHorizontalDragStart: (_) {
                if (!_interactive) return;
                _dragging = true;
                if (widget.advancedMaterial) {
                  _directDragPosition = _value.value;
                  _value.stop();
                }
                _holdDown();
              },
              onHorizontalDragUpdate: (details) {
                if (!_interactive || !_dragging) return;
                final sign = Directionality.of(context) == TextDirection.ltr
                    ? 1.0
                    : -1.0;
                if (widget.advancedMaterial) {
                  _directDragPosition += details.delta.dx / _tabWidth * sign;
                  _value.value = AdvancedMotion.rubberBand(
                    _directDragPosition,
                    0,
                    (widget.labels.length - 1).toDouble(),
                  );
                  return;
                }
                _target = (_target + details.delta.dx / _tabWidth * sign).clamp(
                  0.0,
                  (widget.labels.length - 1).toDouble(),
                );
                _pendingPanelDelta += details.delta.dx;
                _scheduleDragFrame();
              },
              onHorizontalDragEnd: (details) => _endDrag(
                velocity:
                    (details.primaryVelocity ?? 0) / _tabWidth * (ltr ? 1 : -1),
              ),
              onHorizontalDragCancel: () => _endDrag(canceled: true),
              child: _LiquidTabsRenderWidget(
                key: _trackKey,
                motion: _motion,
                semanticsMotion: _semanticsMotion,
                geometry: () => _geometry(width, ltr),
                width: width,
                count: widget.labels.length,
                children: [
                  // All three layers remain live GPU backdrop samples. Motion
                  // changes their render geometry and optical uniforms in paint.
                  LiquidSurface(
                    key: const ValueKey('liquid-tabs-base'),
                    backdropKey: _sourceBackdrop,
                    transitionCopy: widget.transitionCopy,
                    trackTransform: widget.trackTransform,
                    advancedMaterial: widget.advancedMaterial,
                    borderRadius: BorderRadius.circular(32),
                    paintSettings: () => _settings(0, width, ltr),
                    child: neutralIcons,
                  ),
                  ExcludeSemantics(
                    child: LiquidSurface(
                      key: const ValueKey('liquid-tabs-blue-map'),
                      backdropKey: _sourceBackdrop,
                      transitionCopy: widget.transitionCopy,
                      trackTransform: widget.trackTransform,
                      advancedMaterial: widget.advancedMaterial,
                      borderRadius: BorderRadius.circular(28),
                      paintSettings: () => _settings(1, width, ltr),
                      child: _icons(
                        activeGlyphs,
                        0,
                        interactive: false,
                        paintScale: () => widget.advancedMaterial
                            ? 1
                            : 1 + 0.2 * _geometry(width, ltr).press,
                      ),
                    ),
                  ),
                  LiquidSurface(
                    key: const ValueKey('liquid-tabs-lens'),
                    transitionCopy: widget.transitionCopy,
                    trackTransform: widget.trackTransform,
                    advancedMaterial: widget.advancedMaterial,
                    borderRadius: BorderRadius.circular(28),
                    paintSettings: () => _settings(2, width, ltr),
                    child: const SizedBox.expand(),
                  ),
                ],
              ),
            ),
          ),
        );
      },
    );
  }
}

class _LiquidTabsGeometry {
  const _LiquidTabsGeometry({
    required this.width,
    required this.tabWidth,
    required this.press,
    required this.basePress,
    required this.panelOffset,
    required this.selectedLeft,
    required this.sx,
    required this.sy,
  });
  final double width,
      tabWidth,
      press,
      basePress,
      panelOffset,
      selectedLeft,
      sx,
      sy;

  RRect get blueClip {
    final rect = Rect.fromCenter(
      // The map's parent already translates it down by four pixels. Use the
      // same local center as the 56-high lens, not the 64-high outer base.
      center: Offset(selectedLeft + tabWidth / 2, 28),
      width: tabWidth * sx,
      height: 56 * sy,
    );
    // Preserve the lens's anisotropic corner deformation, not a second
    // circular capsule whose arc would separate from the lens while dragging.
    return RRect.fromRectAndRadius(rect, Radius.elliptical(28 * sx, 28 * sy));
  }

  Matrix4 transform(int index) {
    final matrix = Matrix4.translationValues(
      panelOffset,
      index == 0 ? 0 : 4,
      0,
    );
    if (index == 1) return matrix;
    final center = index == 0
        ? Offset(width / 2, 32)
        : Offset(tabWidth / 2, 28);
    if (index == 2) matrix.translateByDouble(selectedLeft, 0, 0, 1);
    matrix.translateByDouble(center.dx, center.dy, 0, 1);
    final baseScale = 1 + 16 / width * basePress;
    matrix.scaleByDouble(
      index == 0 ? baseScale : sx,
      index == 0 ? baseScale : sy,
      1,
      1,
    );
    matrix.translateByDouble(-center.dx, -center.dy, 0, 1);
    return matrix;
  }
}

class _LiquidTabsRenderWidget extends MultiChildRenderObjectWidget {
  const _LiquidTabsRenderWidget({
    super.key,
    required this.motion,
    required this.semanticsMotion,
    required this.geometry,
    required this.width,
    required this.count,
    required super.children,
  });
  final Listenable motion;
  final Listenable semanticsMotion;
  final ValueGetter<_LiquidTabsGeometry> geometry;
  final double width;
  final int count;

  @override
  _RenderLiquidTabs createRenderObject(BuildContext context) =>
      _RenderLiquidTabs(motion, semanticsMotion, geometry, width, count);

  @override
  void updateRenderObject(
    BuildContext context,
    _RenderLiquidTabs renderObject,
  ) => renderObject.update(motion, semanticsMotion, geometry, width, count);
}

class _LiquidTabsParentData extends ContainerBoxParentData<RenderBox> {
  int index = 0;
}

/// The springs repaint retained layers; tab placement never dirties layout.
class _RenderLiquidTabs extends RenderBox
    with ContainerRenderObjectMixin<RenderBox, _LiquidTabsParentData> {
  _RenderLiquidTabs(
    this._motion,
    this._semanticsMotion,
    this._geometry,
    this._width,
    this._count,
  );
  Listenable _motion;
  Listenable _semanticsMotion;
  ValueGetter<_LiquidTabsGeometry> _geometry;
  double _width;
  int _count;
  _LiquidTabsGeometry? _paintingGeometry;
  final _transforms = List.generate(3, (_) => LayerHandle<TransformLayer>());
  final _blueClip = LayerHandle<ClipRRectLayer>();
  int debugLayoutCount = 0;
  int debugSemanticMotionCount = 0;

  @visibleForTesting
  Rect get debugBlueMapClipBounds {
    final geometry = _geometry();
    return MatrixUtils.transformRect(
      geometry.transform(1),
      geometry.blueClip.outerRect,
    );
  }

  @visibleForTesting
  Rect get debugLensBounds => MatrixUtils.transformRect(
    _geometry().transform(2),
    Rect.fromLTWH(0, 0, (_width - 8) / _count, 56),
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
    markNeedsPaint();
  }

  void _onSemanticMotion() {
    debugSemanticMotionCount++;
    markNeedsSemanticsUpdate();
  }

  void update(
    Listenable motion,
    Listenable semanticsMotion,
    ValueGetter<_LiquidTabsGeometry> geometry,
    double width,
    int count,
  ) {
    if (_motion != motion) {
      if (attached) _motion.removeListener(_onMotion);
      _motion = motion;
      if (attached) _motion.addListener(_onMotion);
    }
    if (_semanticsMotion != semanticsMotion) {
      if (attached) _semanticsMotion.removeListener(_onSemanticMotion);
      _semanticsMotion = semanticsMotion;
      if (attached) _semanticsMotion.addListener(_onSemanticMotion);
    }
    _geometry = geometry;
    if (_width != width || _count != count) {
      _width = width;
      _count = count;
      markNeedsLayout();
    }
    markNeedsPaint();
    markNeedsSemanticsUpdate();
  }

  @override
  void attach(PipelineOwner owner) {
    super.attach(owner);
    _motion.addListener(_onMotion);
    _semanticsMotion.addListener(_onSemanticMotion);
  }

  @override
  void detach() {
    _motion.removeListener(_onMotion);
    _semanticsMotion.removeListener(_onSemanticMotion);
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
      constraints.constrain(Size(_width, 64));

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
            index == 0 ? 64 : 56,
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
    transform.multiply((_paintingGeometry ?? _geometry()).transform(index));
  }

  @override
  bool hitTestChildren(BoxHitTestResult result, {required Offset position}) {
    final geometry = _geometry();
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
    final geometry = _paintingGeometry = _geometry();
    var child = firstChild;
    try {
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
                    const Radius.circular(28),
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
    } finally {
      _paintingGeometry = null;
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
  const _LiquidGlyphScale({required this.scale, required super.child});
  final ValueGetter<double> scale;

  @override
  _RenderLiquidGlyphScale createRenderObject(BuildContext context) =>
      _RenderLiquidGlyphScale(scale);
  @override
  void updateRenderObject(
    BuildContext context,
    _RenderLiquidGlyphScale renderObject,
  ) {
    renderObject.scale = scale;
    renderObject.markNeedsPaint();
  }
}

class _RenderLiquidGlyphScale extends RenderProxyBox {
  _RenderLiquidGlyphScale(this.scale);
  ValueGetter<double> scale;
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
