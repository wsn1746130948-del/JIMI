import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/physics.dart';

import 'glass_controls.dart';
import 'glass_renderer.dart';
import 'glass_scene.dart';

/// A reusable horizontal liquid docking control. The host owns [docked].
/// At rest the docked control is one round button. The anchor reappears as
/// the handle travels away. The handle owns focus and activation throughout.
class GlassDock extends StatefulWidget {
  const GlassDock({
    super.key,
    required this.docked,
    required this.onChanged,
    this.handleIcon = Icons.auto_awesome_rounded,
    this.anchorIcon = Icons.link_rounded,
    this.onRefractionChanged,
  });

  final bool docked;
  final ValueChanged<bool> onChanged;
  final IconData handleIcon, anchorIcon;
  final ValueChanged<bool>? onRefractionChanged;

  @override
  State<GlassDock> createState() => _GlassDockState();
}

class _GlassDockState extends State<GlassDock> with TickerProviderStateMixin {
  static const _spring = SpringDescription(
    mass: 1,
    stiffness: 390,
    damping: 28,
  );
  late final _position = AnimationController.unbounded(
    vsync: this,
    value: widget.docked ? 0 : 1,
  );
  late final _press = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 110),
    reverseDuration: const Duration(milliseconds: 160),
  );
  late final _motion = Listenable.merge([_position, _press]);
  bool _dragging = false;
  int? _pointer;
  bool _cancelled = false;
  bool _enteredPreview = false;
  double _dragStartValue = 0, _totalDrag = 0;
  bool _still = false;
  String get _label => widget.docked ? '分开玻璃' : '合并玻璃';

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final still = MediaQuery.disableAnimationsOf(context) ||
        MediaQuery.highContrastOf(context);
    if (still && !_still) {
      _position.value = widget.docked ? 0 : 1;
      _press.value = 0;
    }
    _still = still;
  }

  @override
  void didUpdateWidget(GlassDock oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.docked != oldWidget.docked && !_dragging) {
      _settle(widget.docked, _position.velocity);
    }
  }

  void _settle(bool docked, [double velocity = 0]) {
    final goal = docked ? 0.0 : 1.0;
    if (_still) {
      _position.value = goal;
    } else {
      _position.animateWith(
        SpringSimulation(
          _spring,
          _position.value,
          goal,
          velocity.clamp(-7.0, 7.0),
          snapToEnd: true,
        ),
      );
    }
  }

  void _start(DragStartDetails _) {
    _position.stop();
    _dragStartValue = _position.value.clamp(0.0, 1.0);
    _totalDrag = 0;
    setState(() {
      _dragging = true;
      _enteredPreview = _dragStartValue <= .32;
    });
  }

  void _update(DragUpdateDetails event, double span) {
    final shift = (event.primaryDelta ?? 0) / span;
    // Accumulate from the unclipped pointer delta so pulling past an end
    // doesn't create a dead zone when the finger reverses direction.
    _totalDrag = (_totalDrag + shift).clamp(
      -_dragStartValue,
      1 - _dragStartValue,
    );
    final position = (_dragStartValue + _totalDrag).clamp(0.0, 1.0);
    if (!_still) _position.value = position;
    _enteredPreview = _enteredPreview ? position < .43 : position <= .32;
  }

  void _abort() {
    if (!_dragging) return;
    setState(() => _dragging = false);
    _settle(widget.docked);
  }

  void _commit(bool docked, [double velocity = 0]) {
    setState(() => _dragging = false);
    _settle(docked, velocity);
    if (docked != widget.docked) widget.onChanged(docked);
    // If the host declined the update, return to the controlled value.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && !_dragging && widget.docked != docked) {
        _settle(widget.docked, _position.velocity);
      }
    });
  }

  @override
  void dispose() {
    _pointer = null;
    _dragging = false;
    _press.dispose();
    _position.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => SizedBox(
        height: 100,
        child: LayoutBuilder(
          builder: (context, limits) {
            final width = limits.maxWidth.isFinite ? limits.maxWidth : 300.0;
            if (width < 148) {
              return Align(
                child: GlassIconButton(
                  key: const ValueKey('glass-dock-handle'),
                  tooltip: _label,
                  icon: widget.docked ? widget.handleIcon : widget.anchorIcon,
                  onPressed: () => _commit(!widget.docked),
                ),
              );
            }
            final radius = ((width - 100) / 2).clamp(24.0, 30.0);
            final anchor = Offset(radius + 14, 50);
            final span = width - 2 * anchor.dx;
            final ink = GlassScene.themeOf(context).foreground;
            return SizedBox(
              width: width,
              child: AnimatedBuilder(
                animation: _motion,
                builder: (context, _) {
                  final distance =
                      (_position.value * span).clamp(0.0, span + 5);
                  final handle = anchor + Offset(distance, 0);
                  final press =
                      _still ? 0.0 : Curves.easeOut.transform(_press.value);
                  final moving = handle + Offset(0, 1.75 * press);
                  // Hide the decorative icon before the two glyphs touch.
                  // The docked lens follows a press as one, even at full load.
                  final reveal = Curves.easeInOut
                      .transform((distance / radius - 1).clamp(0.0, 1.0));
                  final fixed = anchor + (moving - handle) * (1 - reveal);
                  final blendScale =
                      (1 - (distance - radius * 1.2) / (radius * 1.95)).clamp(
                    0.0,
                    1.0,
                  );
                  final blend = radius * (.16 + 1.12 * blendScale);
                  final pulling = _dragging && !_still;
                  final handleSize = radius * 2;
                  return Stack(
                    fit: StackFit.expand,
                    children: [
                      Positioned.fill(
                        child: IgnorePointer(
                          child: GlassControlSurface(
                            fusion:
                                GlassFusionShape(fixed, moving, radius, blend),
                            strain:
                                pulling ? const Offset(.32, 0) : Offset.zero,
                            pressure: press * (pulling ? .56 : .8),
                            contact: Offset(
                                (moving.dx - anchor.dx) /
                                    ((moving.dx - anchor.dx).abs() +
                                        2 * radius),
                                0),
                            onRefractionChanged: widget.onRefractionChanged,
                            child: const SizedBox.expand(),
                          ),
                        ),
                      ),
                      Positioned(
                        left: fixed.dx - 19,
                        top: fixed.dy - 19,
                        child: IgnorePointer(
                          child: ExcludeSemantics(
                            child: SizedBox.square(
                              dimension: 38,
                              child: reveal == 0
                                  ? null
                                  : Opacity(
                                      opacity: reveal,
                                      child: Icon(widget.anchorIcon,
                                          color: ink, size: 20),
                                    ),
                            ),
                          ),
                        ),
                      ),
                      Positioned(
                        left: handle.dx - handleSize / 2,
                        top: 50 - handleSize / 2,
                        width: handleSize,
                        height: handleSize,
                        child: Listener(
                          key: const ValueKey('glass-dock-handle'),
                          onPointerDown: (event) {
                            if (!mounted || _pointer != null) return;
                            if (!_still) _press.forward();
                            _pointer = event.pointer;
                            _cancelled = false;
                          },
                          onPointerUp: (event) {
                            if (event.pointer != _pointer) return;
                            _pointer = null;
                            _press.reverse();
                          },
                          onPointerCancel: (event) {
                            if (event.pointer != _pointer) return;
                            _pointer = null;
                            _press.reverse();
                            _cancelled = true;
                            _abort();
                          },
                          child: GestureDetector(
                            behavior: HitTestBehavior.opaque,
                            excludeFromSemantics: true,
                            dragStartBehavior: DragStartBehavior.down,
                            onHorizontalDragStart: _start,
                            onHorizontalDragUpdate: (event) =>
                                _update(event, span),
                            onHorizontalDragEnd: (event) {
                              if (_cancelled) {
                                _abort();
                                return;
                              }
                              final v = (event.primaryVelocity ?? 0) / span;
                              final next =
                                  v.abs() > 2.8 ? v < 0 : _enteredPreview;
                              _commit(next, v);
                            },
                            onHorizontalDragCancel: _abort,
                            child: IconButton(
                              tooltip: _label,
                              color: ink,
                              splashColor: Colors.transparent,
                              highlightColor: Colors.transparent,
                              onPressed: () => _commit(!widget.docked),
                              icon: Transform.translate(
                                  offset: moving - handle,
                                  child: Icon(widget.handleIcon, size: 21)),
                            ),
                          ),
                        ),
                      ),
                    ],
                  );
                },
              ),
            );
          },
        ),
      );
}
