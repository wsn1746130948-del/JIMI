import 'dart:math' as math;

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/physics.dart';
import 'package:flutter/services.dart';

import '../glass.dart';

bool _quiet(BuildContext context) =>
    MediaQuery.disableAnimationsOf(context) ||
    MediaQuery.highContrastOf(context);

void _spring(AnimationController controller, double target) {
  controller.animateWith(SpringSimulation(
    const SpringDescription(mass: 1, stiffness: 354, damping: 28),
    controller.value,
    target,
    controller.velocity.clamp(-5.0, 5.0),
    snapToEnd: true,
  ));
}

/// A cyclic deck. Build cards in the available rectangle. The front card
/// receives a tap callback, while up to two inert previews receive null.
/// A completed left or right throw reveals the next item. Only the final
/// resting index is reported. Vertical gestures remain with a parent list.
class FlingDeck extends StatefulWidget {
  const FlingDeck(
      {super.key,
      required this.itemCount,
      required this.itemBuilder,
      this.onChanged})
      : assert(itemCount >= 2);
  final int itemCount;
  final Widget Function(BuildContext context, int index, VoidCallback? advance)
      itemBuilder;
  final ValueChanged<int>? onChanged;
  @override
  State<FlingDeck> createState() => _FlingDeckState();
}

class _FlingDeckState extends State<FlingDeck>
    with SingleTickerProviderStateMixin {
  late final _x = AnimationController.unbounded(vsync: this);
  int _first = 0;
  bool _leaving = false;
  double? _drag;

  @override
  void didUpdateWidget(FlingDeck oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.itemCount != widget.itemCount) {
      _first %= widget.itemCount;
      _leaving = false;
      _drag = null;
      _x.value = 0;
    }
  }

  void _restore() {
    if (_drag == null) return;
    _drag = null;
    if (_quiet(context)) {
      _x.value = 0;
    } else {
      _spring(_x, 0);
    }
  }

  Future<void> _advance([double direction = -1]) async {
    if (_leaving) return;
    _drag = null;
    _leaving = true;
    if (!_quiet(context)) {
      try {
        await _x
            .animateTo(1.2 * direction,
                duration: const Duration(milliseconds: 245),
                curve: Curves.easeOutCubic)
            .orCancel;
      } on TickerCanceled {
        return;
      }
    }
    if (!mounted) return;
    setState(() {
      _leaving = false;
      _first = (_first + 1) % widget.itemCount;
      _x.value = 0;
    });
    widget.onChanged?.call(_first);
  }

  @override
  void dispose() {
    _x.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => LayoutBuilder(builder: (context, box) {
        final width = math.max(1.0, box.maxWidth);
        final quiet = _quiet(context);
        final cards = [
          for (var i = 0; i < math.min(widget.itemCount, 3); i++)
            widget.itemBuilder(context, (_first + i) % widget.itemCount,
                i == 0 ? _advance : null),
        ];
        return Listener(
          onPointerCancel: (_) => _restore(),
          child: GestureDetector(
            behavior: HitTestBehavior.opaque,
            dragStartBehavior: DragStartBehavior.down,
            onHorizontalDragStart: (_) {
              if (_leaving) return;
              _x.stop();
              _drag = _x.value;
            },
            onHorizontalDragUpdate: (e) {
              if (_drag == null) return;
              _drag = (_drag! + e.delta.dx / width).clamp(-.98, .98);
              if (!quiet) _x.value = _drag!;
            },
            onHorizontalDragCancel: _restore,
            onHorizontalDragEnd: (e) {
              if (_drag == null) return;
              final intent = _drag! +
                  ((e.primaryVelocity ?? 0) / width * .10).clamp(-.6, .6);
              if (intent.abs() > .26) {
                _advance(intent.sign);
              } else {
                _restore();
              }
            },
            child: AnimatedBuilder(
              animation: _x,
              builder: (context, _) {
                final x = quiet ? 0.0 : _x.value;
                final reveal = x.abs().clamp(0.0, 1.0);
                return Stack(clipBehavior: Clip.hardEdge, children: [
                  for (var i = cards.length - 1; i >= 0; i--)
                    Positioned.fill(
                      key: ValueKey((_first + i) % widget.itemCount),
                      top: 30,
                      left: 14,
                      right: 14,
                      bottom: 12,
                      child: Transform.translate(
                        offset: i == 0
                            ? Offset(width * x, -12 * x.abs())
                            : Offset(0, -14 * (i - reveal)),
                        child: Transform.rotate(
                          angle: i == 0 ? .22 * x : -.025 * (i - reveal),
                          child: Transform.scale(
                            scale: i == 0 ? 1 : 1 - .056 * (i - reveal),
                            child: ExcludeSemantics(
                                excluding: i != 0,
                                child: IgnorePointer(
                                    ignoring: i != 0, child: cards[i])),
                          ),
                        ),
                      ),
                    ),
                ]);
              },
            ),
          ),
        );
      });
}

/// Two-dimensional draggable optical lens. Place inside a bounded GlassScene
/// with the content to magnify as its backdrop. The scene theme controls
/// refraction. Tap to recenter. A drag beginning outside the disk passes to
/// scrollable ancestors. [onChanged] reports the normalized resting position.
class GlassLoupe extends StatefulWidget {
  const GlassLoupe(
      {super.key,
      this.diameter = 96,
      this.onChanged,
      this.onRefractionChanged,
      this.label = '放大镜，拖动查看，轻点回中'})
      : assert(diameter >= 48);
  static const lensKey = ValueKey('glass-loupe-lens');
  final double diameter;
  final String label;
  final ValueChanged<Offset>? onChanged;
  final ValueChanged<bool>? onRefractionChanged;
  @override
  State<GlassLoupe> createState() => _GlassLoupeState();
}

class _GlassLoupeState extends State<GlassLoupe> with TickerProviderStateMixin {
  static const _center = Offset(.5, .5);
  late final _press = AnimationController.unbounded(vsync: this);
  late final _settle = AnimationController.unbounded(vsync: this, value: 1);
  late final _motion = Listenable.merge([_settle, _press]);
  Offset _from = _center, _to = _center;
  Offset _pull = Offset.zero;
  Offset? _start;
  Offset? _origin;
  bool _focus = false;

  Offset get _at => Offset.lerp(_from, _to, _settle.value)!;
  Offset _bound(Offset p) => Offset(p.dx.clamp(0.0, 1.0), p.dy.clamp(0.0, 1.0));
  void _go(Offset point, {bool notify = true}) {
    _from = _bound(_at);
    _to = _bound(point);
    _settle.value = 0;
    if (_quiet(context)) {
      _settle.value = 1;
    } else {
      _spring(_settle, 1);
    }
    if (notify) widget.onChanged?.call(_to);
  }

  void _cancel() {
    final start = _start;
    _start = null;
    if (start != null) _go(start, notify: false);
  }

  @override
  void dispose() {
    _press.dispose();
    _settle.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => LayoutBuilder(builder: (context, box) {
        final quiet = _quiet(context);
        final size = box.biggest;
        final d = math.min(size.shortestSide * .83, widget.diameter);
        final span = Offset(math.max(1.0, size.width - d - 12),
            math.max(1.0, size.height - d - 12));
        return AnimatedBuilder(
            animation: _motion,
            builder: (context, _) {
              final at = _bound(_at);
              final center = size.center(Offset.zero) +
                  Offset((at.dx - .5) * span.dx, (at.dy - .5) * span.dy);
              final pressure = quiet ? 0.0 : _press.value.clamp(0.0, 1.0);
              final pull = _pull * pressure;
              final stretch = .105 * (pull.dx.abs() - pull.dy.abs());
              final lens = Rect.fromCenter(
                  center: center,
                  width: d * (1 + stretch),
                  height: d * (1 - stretch));
              return Stack(children: [
                Positioned.fromRect(
                  rect: lens,
                  child: Semantics(
                    label: widget.label,
                    button: true,
                    onTap: () => _go(_center),
                    child: CallbackShortcuts(
                      bindings: {
                        const SingleActivator(LogicalKeyboardKey.enter): () =>
                            _go(_center),
                        const SingleActivator(LogicalKeyboardKey.space): () =>
                            _go(_center),
                        const SingleActivator(LogicalKeyboardKey.arrowLeft):
                            () => _go(at + const Offset(-.1, 0)),
                        const SingleActivator(LogicalKeyboardKey.arrowRight):
                            () => _go(at + const Offset(.1, 0)),
                        const SingleActivator(LogicalKeyboardKey.arrowUp): () =>
                            _go(at + const Offset(0, -.1)),
                        const SingleActivator(LogicalKeyboardKey.arrowDown):
                            () => _go(at + const Offset(0, .1)),
                      },
                      child: FocusableActionDetector(
                        onShowFocusHighlight: (show) {
                          if (mounted) setState(() => _focus = show);
                        },
                        child: Listener(
                          onPointerDown: (event) {
                            if (_origin != null) return;
                            _origin = event.position;
                            _pull = Offset.zero;
                            if (!quiet) _spring(_press, 1);
                          },
                          onPointerCancel: (_) {
                            _origin = null;
                            _cancel();
                            if (!quiet) _spring(_press, 0);
                          },
                          onPointerUp: (_) {
                            _origin = null;
                            if (!quiet) _spring(_press, 0);
                          },
                          child: MediaQuery(
                            data: MediaQuery.of(context).copyWith(
                                gestureSettings:
                                    const DeviceGestureSettings(touchSlop: 2)),
                            child: GestureDetector(
                              key: GlassLoupe.lensKey,
                              behavior: HitTestBehavior.opaque,
                              excludeFromSemantics: true,
                              onTap: () => _go(_center),
                              onPanStart: (_) {
                                _settle.stop();
                                _start = _bound(_at);
                              },
                              onPanUpdate: (e) {
                                if (_start == null || _origin == null) return;
                                final delta = e.globalPosition - _origin!;
                                setState(() {
                                  _pull = Offset(
                                      (delta.dx / 42).clamp(-1.0, 1.0),
                                      (delta.dy / 42).clamp(-1.0, 1.0));
                                  _from = _to = _bound(_start! +
                                      Offset(delta.dx / span.dx,
                                          delta.dy / span.dy));
                                });
                              },
                              onPanCancel: _cancel,
                              onPanEnd: (_) {
                                if (_start == null) return;
                                _start = null;
                                widget.onChanged?.call(_to);
                              },
                              child: GlassControlSurface(
                                radius: d,
                                focused: _focus,
                                pressure: pressure,
                                strain: pull,
                                contact: pull * .45,
                                onRefractionChanged: widget.onRefractionChanged,
                                child: const SizedBox.expand(),
                              ),
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              ]);
            });
      });
}

/// One accessible action in a [FanMenu].
@immutable
class FanAction {
  const FanAction(
      {required this.icon,
      required this.label,
      required this.onPressed,
      this.key});
  final Key? key;
  final IconData icon;
  final String label;
  final VoidCallback onPressed;
}

/// A compact fan of two to four actions. Provide a bounded area at least
/// 240 x 170 and a surrounding GlassScene. Selecting an action closes the fan.
class FanMenu extends StatefulWidget {
  const FanMenu(
      {super.key, required this.actions, this.icon = Icons.palette_outlined})
      : assert(actions.length >= 2 && actions.length <= 4);
  static const anchorKey = ValueKey('glass-fan-anchor');
  final List<FanAction> actions;
  final IconData icon;
  @override
  State<FanMenu> createState() => _FanMenuState();
}

class _FanMenuState extends State<FanMenu> with SingleTickerProviderStateMixin {
  late final _controller = AnimationController.unbounded(vsync: this);
  bool _open = false;

  void _toggle() {
    setState(() => _open = !_open);
    final goal = _open ? 1.0 : 0.0;
    if (_quiet(context)) {
      _controller.value = goal;
    } else {
      _spring(_controller, goal);
    }
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => LayoutBuilder(builder: (context, box) {
        final anchor = Offset(box.maxWidth / 2, box.maxHeight - 40);
        final reach = math.max(
            0.0,
            math.min(
                105.0, math.min(box.maxHeight - 73, box.maxWidth / 2 - 28)));
        return AnimatedBuilder(
            animation: _controller,
            builder: (context, _) {
              final t = _controller.value.clamp(0.0, 1.04);
              final active = _open && t > .84;
              final actions = widget.actions;
              return Stack(children: [
                if (t > .001)
                  for (var i = 0; i < actions.length; i++)
                    Positioned.fromRect(
                      rect: Rect.fromCenter(
                          center: anchor +
                              Offset.fromDirection(
                                -math.pi / 2 +
                                    (2 * i / (actions.length - 1) - 1) *
                                        1.1 *
                                        t,
                                reach * t,
                              ),
                          width: 52,
                          height: 52),
                      child: IgnorePointer(
                        ignoring: !active,
                        child: ExcludeFocus(
                          excluding: !active,
                          child: ExcludeSemantics(
                            excluding: !active,
                            child: Transform.scale(
                              scale: t,
                              child: GlassIconButton(
                                key: actions[i].key,
                                icon: actions[i].icon,
                                tooltip: actions[i].label,
                                radius: 26,
                                onPressed: () {
                                  if (!_open) return;
                                  _toggle();
                                  actions[i].onPressed();
                                },
                              ),
                            ),
                          ),
                        ),
                      ),
                    ),
                Positioned.fromRect(
                  rect: Rect.fromCenter(center: anchor, width: 62, height: 62),
                  child: GlassControl(
                      key: FanMenu.anchorKey,
                      radius: 31,
                      semanticLabel: _open ? '收起选项' : '展开选项',
                      expanded: _open,
                      onPressed: _toggle,
                      child: Transform.rotate(
                          angle: t * math.pi / 2,
                          child: Icon(_open ? Icons.close_rounded : widget.icon,
                              size: 28))),
                ),
              ]);
            });
      });
}
