// Copyright 2025 Kyant. Modified for JIMI's Flutter renderer in 2026.
// Port of LiquidBottomTabs and DampedDragAnimation, Apache-2.0.
import 'dart:math' as math;

import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:flutter/physics.dart';
import 'package:flutter/scheduler.dart';

import 'liquid_surface.dart';
import 'liquid_motion_budget.dart';

class LiquidTabsControl extends StatelessWidget {
  const LiquidTabsControl({super.key, required this.control});
  final Control control;

  @override
  Widget build(BuildContext context) => LayoutControl(
    control: control,
    child: IgnorePointer(
      ignoring: control.disabled,
      child: NativeLiquidTabs(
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
  });
  final int selectedIndex;
  final List<String> labels;
  final bool dark, transitionCopy, trackTransform;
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
  late final Listenable _motion;
  late int _selected;
  double _target = 0;
  double _valueSpringTarget = 0;
  double _tabWidth = 1;
  bool _dragging = false;
  bool _pendingRelease = false;
  int? _dragFrameCallback;
  double _pendingPanelDelta = 0;
  int _dragRetargetCount = 0;
  final _sourceBackdrop = BackdropKey();
  final _budget = LiquidMotionBudget();

  @visibleForTesting
  int get debugDragRetargetCount => _dragRetargetCount;

  @visibleForTesting
  bool get debugHasPendingDragFrame => _dragFrameCallback != null;

  @visibleForTesting
  double get debugPanelDisplacement => _panel.value;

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
      if (!mounted || !_dragging || widget.transitionCopy) return;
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

  void _endDrag() {
    _dragging = false;
    _cancelDragFrame(applyPanelDelta: true);
    // _target already includes every pointer sample, even the last samples
    // received before a display frame. Snap directly from the current spring
    // position/velocity instead of starting an intermediate simulation.
    _select(_target.round());
    _release();
  }

  List<AnimationController> get _controllers => [
    _value,
    _press,
    _scaleX,
    _scaleY,
    _velocity,
    _panel,
  ];

  void _syncBudget([AnimationStatus? _]) => _budget.setActive(
    !widget.transitionCopy &&
        _controllers.any((controller) => controller.isAnimating),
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
    _motion = Listenable.merge([
      _value,
      _press,
      _scaleX,
      _scaleY,
      _velocity,
      _panel,
    ]);
    _value.addListener(_trackVelocityAndRelease);
    for (final controller in _controllers) {
      controller.addStatusListener(_syncBudget);
    }
  }

  bool _spring(
    AnimationController controller,
    double target, {
    double stiffness = 1000,
    double dampingRatio = 1,
  }) {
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
    _pendingRelease = false;
    _spring(_press, 1);
    _spring(_scaleX, 78 / 56, stiffness: 250, dampingRatio: 0.6);
    _spring(_scaleY, 78 / 56, stiffness: 250, dampingRatio: 0.7);
  }

  void _release() {
    final threshold = math.max(widget.labels.length - 1, 1) * 0.025;
    if ((_value.value - _target).abs() >= threshold) {
      _pendingRelease = true;
      return;
    }
    _finishRelease();
  }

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
    _pendingRelease = false;
    _spring(_press, 0);
    _spring(_scaleX, 1, stiffness: 250, dampingRatio: 0.6);
    _spring(_scaleY, 1, stiffness: 250, dampingRatio: 0.7);
    _spring(_velocity, 0, stiffness: 300, dampingRatio: 0.5);
    _spring(_panel, 0, stiffness: 300);
  }

  void _select(int index) {
    final selected = index
        .clamp(0, math.max(widget.labels.length - 1, 0))
        .toInt();
    _target = selected.toDouble();
    _spring(_value, _target);
    if (selected != _selected) {
      setState(() => _selected = selected);
      widget.onChange(selected);
    }
  }

  @override
  void didUpdateWidget(NativeLiquidTabs oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.transitionCopy) {
      _dragging = false;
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
    }
    if (widget.selectedIndex != _selected && !_dragging) {
      _selected = widget.selectedIndex.clamp(
        0,
        math.max(widget.labels.length - 1, 0),
      );
      _target = _selected.toDouble();
      if (widget.transitionCopy) {
        _value.value = _target;
      } else {
        _spring(_value, _target);
      }
    }
    _syncBudget();
  }

  @override
  void dispose() {
    _cancelDragFrame();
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
    final icon = index == 0
        ? Icons.chat_bubble_outline_rounded
        : index == 1
        ? Icons.search_rounded
        : Icons.person_outline_rounded;
    // Only the glyph display lists are isolated, never the live glass backdrop.
    return RepaintBoundary(
      child: Column(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          Icon(icon, color: color, size: 23),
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
      ),
    );
  });

  Widget _icons(
    List<Widget> glyphs,
    double progress, {
    bool interactive = true,
  }) => Padding(
    padding: const EdgeInsets.symmetric(horizontal: 4),
    child: Row(
      children: List.generate(widget.labels.length, (index) {
        final visual = Transform.scale(
          scale: 1 + 0.2 * progress,
          child: glyphs[index],
        );
        return Expanded(
          child: !interactive
              ? visual
              : Semantics(
                  label: widget.labels[index],
                  selected: index == _selected,
                  button: true,
                  onTap: widget.transitionCopy ? null : () => _select(index),
                  excludeSemantics: true,
                  child: visual,
                ),
        );
      }),
    ),
  );

  @override
  Widget build(BuildContext context) {
    if (widget.labels.isEmpty) return const SizedBox.shrink();
    return LayoutBuilder(
      builder: (context, constraints) {
        final width = constraints.hasBoundedWidth
            ? constraints.maxWidth
            : 300.0;
        _tabWidth = (width - 8) / widget.labels.length;
        // These objects are created on configuration/selection changes only,
        // not by the six spring controllers on every display frame.
        final neutralIcons = _icons(
          _glyphs(
            widget.dark ? const Color(0xffdddddd) : const Color(0xff333333),
          ),
          0,
        );
        final activeGlyphs = _glyphs(widget.accent);
        return IgnorePointer(
          ignoring: widget.transitionCopy,
          child: GestureDetector(
            behavior: HitTestBehavior.opaque,
            onTapDown: (_) => _pressDown(),
            onTapUp: (details) {
              final index = ((details.localPosition.dx - 4) / _tabWidth)
                  .floor();
              _select(
                Directionality.of(context) == TextDirection.ltr
                    ? index
                    : widget.labels.length - 1 - index,
              );
              _release();
            },
            onTapCancel: () {
              if (!_dragging) _release();
            },
            onHorizontalDragStart: (_) {
              _dragging = true;
              _pressDown();
            },
            onHorizontalDragUpdate: (details) {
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
            child: AnimatedBuilder(
              animation: _motion,
              builder: (context, _) {
                final progress = _press.value.clamp(0.0, 1.0);
                final fraction = (_panel.value / width).clamp(-1.0, 1.0);
                final panelOffset =
                    4 *
                    fraction.sign *
                    Curves.easeOut.transform(fraction.abs());
                final ltr = Directionality.of(context) == TextDirection.ltr;
                final selectedLeft = ltr
                    ? _value.value * _tabWidth + 4
                    : width - (_value.value + 1) * _tabWidth - 4;
                final sx =
                    _scaleX.value /
                    (1 - (_velocity.value / 10 * 0.75).clamp(-0.2, 0.2));
                final sy =
                    _scaleY.value *
                    (1 - (_velocity.value / 10 * 0.25).clamp(-0.2, 0.2));
                final selectorRect = Rect.fromLTWH(
                  selectedLeft,
                  4,
                  _tabWidth,
                  56,
                );
                final mappedRect = Rect.fromCenter(
                  center: selectorRect.center,
                  width: _tabWidth * sx,
                  height: 56 * sy,
                );
                final tint =
                    (widget.dark
                            ? const Color(0xff121212)
                            : const Color(0xfffafafa))
                        .withValues(alpha: 0.4);
                return SizedBox(
                  width: width,
                  height: 64,
                  child: Transform.translate(
                    offset: Offset(panelOffset.toDouble(), 0),
                    child: Stack(
                      clipBehavior: Clip.none,
                      children: [
                        // Layer 1: live backdrop, vibrancy, blur, lens, neutral icons.
                        Positioned.fill(
                          child: Transform.scale(
                            scale: 1 + 16 / width * progress,
                            child: LiquidSurface(
                              key: const ValueKey('liquid-tabs-base'),
                              backdropKey: _sourceBackdrop,
                              transitionCopy: widget.transitionCopy,
                              trackTransform: widget.trackTransform,
                              borderRadius: BorderRadius.circular(32),
                              settings: LiquidSettings(
                                blurRadius: 8,
                                saturation: 1.5,
                                lensHeight: 24,
                                lensAmount: 24,
                                dark: widget.dark,
                                press: progress,
                                pointer: Offset(selectorRect.center.dx, 32),
                                surfaceColor: tint,
                              ),
                              child: neutralIcons,
                            ),
                          ),
                        ),
                        // Layer 2: matching blue icon/label map painted into the current
                        // GPU backdrop only inside the moving capsule. It is never a
                        // screenshot; the next layer samples this live combined result.
                        Positioned(
                          left: 0,
                          right: 0,
                          top: 4,
                          height: 56,
                          child: ExcludeSemantics(
                            child: ClipPath(
                              key: const ValueKey('liquid-tabs-blue-map'),
                              clipper: _CapsuleMapClipper(mappedRect),
                              child: LiquidSurface(
                                backdropKey: _sourceBackdrop,
                                transitionCopy: widget.transitionCopy,
                                trackTransform: widget.trackTransform,
                                borderRadius: BorderRadius.circular(28),
                                settings: LiquidSettings(
                                  blurRadius: 8,
                                  saturation: 1.5,
                                  lensHeight: 24 * progress,
                                  lensAmount: 24 * progress,
                                  dark: widget.dark,
                                  highlight: 0.5 * progress,
                                  press: progress,
                                  pointer: Offset(selectorRect.center.dx, 28),
                                  surfaceColor: tint,
                                ),
                                child: _icons(
                                  activeGlyphs,
                                  progress,
                                  interactive: false,
                                ),
                              ),
                            ),
                          ),
                        ),
                        // Layer 3: the selected capsule samples the combined live base
                        // and blue map, with seven-tap dispersion while pressed.
                        Positioned(
                          left: selectedLeft,
                          top: 4,
                          width: _tabWidth,
                          height: 56,
                          child: Transform(
                            transform: Matrix4.diagonal3Values(sx, sy, 1),
                            alignment: Alignment.center,
                            child: DecoratedBox(
                              decoration: BoxDecoration(
                                borderRadius: BorderRadius.circular(28),
                                boxShadow: [
                                  BoxShadow(
                                    color: const Color(
                                      0xff000000,
                                    ).withValues(alpha: 0.1 * progress),
                                    blurRadius: 24,
                                    offset: const Offset(0, 4),
                                  ),
                                ],
                              ),
                              child: LiquidSurface(
                                key: const ValueKey('liquid-tabs-lens'),
                                transitionCopy: widget.transitionCopy,
                                trackTransform: widget.trackTransform,
                                borderRadius: BorderRadius.circular(28),
                                settings: LiquidSettings(
                                  blurRadius: 0,
                                  saturation: 1,
                                  lensHeight: 10 * progress,
                                  lensAmount: 14 * progress,
                                  dispersion: true,
                                  dark: widget.dark,
                                  highlight: 0.5 * progress,
                                  press: progress,
                                  pointer: Offset(_tabWidth / 2, 28),
                                  innerShadow: true,
                                  surfaceColor:
                                      (widget.dark
                                              ? const Color(0xffffffff)
                                              : const Color(0xff000000))
                                          .withValues(
                                            alpha: 0.1 * (1 - progress),
                                          ),
                                  surfaceOverlayColor: const Color(
                                    0xff000000,
                                  ).withValues(alpha: 0.03 * progress),
                                ),
                                child: const SizedBox.expand(),
                              ),
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                );
              },
            ),
          ),
        );
      },
    );
  }
}

class _CapsuleMapClipper extends CustomClipper<Path> {
  const _CapsuleMapClipper(this.rect);
  final Rect rect;
  @override
  Path getClip(Size size) => Path()
    ..addRRect(RRect.fromRectAndRadius(rect, Radius.circular(rect.height / 2)));
  @override
  bool shouldReclip(_CapsuleMapClipper oldClipper) => oldClipper.rect != rect;
}
