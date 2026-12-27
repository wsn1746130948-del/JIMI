// Hydrogen material and pressed glyph map adapted from JIMI liquid_tabs.dart.
// Copyright 2025 Kyant. Apache-2.0. See LICENSE and NOTICE.
import 'dart:async';
import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/physics.dart';
import 'package:flutter/services.dart';

import 'glass_renderer.dart';
import 'glass_scene.dart';

/// One independently focusable, tappable tab. Keep [label] short; the full
/// string is always available to assistive technology. [key] marks its hit box.
@immutable
class GlassTabItem {
  const GlassTabItem({
    required this.label,
    required this.icon,
    this.selectedIcon,
    this.key,
  });

  final String label;
  final IconData icon;
  final IconData? selectedIcon;
  final Key? key;
}

/// A controlled bottom bar for three to five destinations.
///
/// Mount inside [GlassScene.child], above the real Flutter [GlassScene.backdrop].
/// Give the bar a bounded width, 64 logical pixels of height, and room to paint
/// beyond its box when pressed. The host owns its safe area and current route.
/// Write [onSelected] back to [selectedIndex]. An unaccepted change springs
/// back to the declared destination. Drag cancellation never selects a tab.
///
/// The lens, panel and foreground use a common pose. Only the first two sample
/// the backdrop, so there are no per-frame captures of the icons or labels.
class GlassBottomTabs extends StatefulWidget {
  const GlassBottomTabs({
    super.key,
    required this.selectedIndex,
    required this.onSelected,
    required this.items,
    this.onPreview,
    this.onRefractionChanged,
  });

  final int selectedIndex;
  final ValueChanged<int> onSelected;
  final List<GlassTabItem> items;

  /// Continuous logical tab position, independent of LTR/RTL. This includes
  /// the trip back on cancellation. Do not use it for committing a route.
  final ValueChanged<double>? onPreview;

  /// True only when both panel and selected lens are sampling the backdrop.
  final ValueChanged<bool>? onRefractionChanged;

  static const panelKey = ValueKey('glass-bottom-tabs-panel');
  static const lensKey = ValueKey('glass-bottom-tabs-lens');

  @override
  State<GlassBottomTabs> createState() => _GlassBottomTabsState();
}

class _GlassBottomTabsState extends State<GlassBottomTabs>
    with TickerProviderStateMixin {
  static const _snap = SpringDescription(mass: 1, stiffness: 590, damping: 41);
  static const _lift = SpringDescription(mass: 1, stiffness: 320, damping: 24);
  static const _relax = SpringDescription(mass: 1, stiffness: 355, damping: 28);
  late final _position = AnimationController.unbounded(
    vsync: this,
    value: widget.selectedIndex.toDouble(),
  )..addListener(_preview);
  late final _press = AnimationController.unbounded(vsync: this);
  late final _panel = AnimationController.unbounded(vsync: this);
  late final _strain = AnimationController.unbounded(vsync: this);
  late final _motion = Listenable.merge([_position, _press, _panel, _strain]);
  late double _goal = widget.selectedIndex.toDouble();
  late double _lastPreview;
  int? _pointer;
  int? _focus;
  int _sequence = 0;
  bool _dragging = false, _still = false, _previewQueued = false;
  bool? _panelActive, _lensActive, _reported;
  double _direction = 1, _pitch = 1, _dragIndex = 0, _travel = 0;
  Offset _contact = Offset.zero;

  double get _last => widget.items.length - 1.0;
  double get _value => _position.value.clamp(0.0, _last);

  @override
  void initState() {
    super.initState();
    _lastPreview = widget.selectedIndex.toDouble();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final still = MediaQuery.disableAnimationsOf(context) ||
        MediaQuery.highContrastOf(context);
    final direction =
        Directionality.of(context) == TextDirection.ltr ? 1.0 : -1.0;
    if ((still && !_still) || direction != _direction) _reset();
    _still = still;
    _direction = direction;
  }

  @override
  void didUpdateWidget(GlassBottomTabs oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.items.length != oldWidget.items.length) {
      _focus = null;
      _reset();
    } else if (widget.selectedIndex != oldWidget.selectedIndex) {
      // External navigation can take over a held drag or an in-flight spring.
      _pointer = null;
      _dragging = false;
      ++_sequence;
      _settle(widget.selectedIndex);
    }
    if (widget.onRefractionChanged != null &&
        oldWidget.onRefractionChanged == null) {
      _reported = null;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _reportMode();
      });
    }
  }

  void _reset() {
    _pointer = null;
    _dragging = false;
    ++_sequence;
    _goal = widget.selectedIndex.toDouble();
    _position.value = _goal;
    _press.value = _panel.value = _strain.value = 0;
  }

  void _reportMode() {
    if (_panelActive == null || _lensActive == null) return;
    final active = _panelActive! && _lensActive!;
    if (active == _reported) return;
    _reported = active;
    widget.onRefractionChanged?.call(active);
  }

  void _preview() {
    if (_pointer == null &&
        (_press.value > 0 || _press.isAnimating) &&
        (_position.value - _goal).abs() < .08 &&
        !_releasing) {
      _lower();
    }
    if (_previewQueued || widget.onPreview == null) return;
    // Coalesce pointer updates and notify the host outside layout/build.
    _previewQueued = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _previewQueued = false;
      if (!mounted || _lastPreview == _value) return;
      _lastPreview = _value;
      widget.onPreview?.call(_value);
    });
  }

  void _spring(AnimationController c, double target, SpringDescription spring,
      [double? initialVelocity]) {
    final v = (initialVelocity ?? c.velocity).clamp(-16.0, 16.0);
    if (_still || ((c.value - target).abs() < .0001 && v.abs() < .01)) {
      c.value = target;
      return;
    }
    c.animateWith(
        SpringSimulation(spring, c.value, target, v, snapToEnd: true));
  }

  bool _releasing = false;
  void _raise() {
    if (_still) return;
    _releasing = false;
    _spring(_press, 1, _lift);
  }

  void _lower() {
    _releasing = true;
    _spring(_press, 0, _relax);
  }

  void _settle(int index) {
    _goal = index.toDouble();
    _spring(_panel, 0, _relax);
    _spring(_strain, 0, _relax);
    if (_still) {
      _position.value = _goal;
      return;
    }
    // Carry the raised lens along the route, then release its pressure as it
    // approaches the chosen slot. A new intent reuses the current pose.
    final delta = _goal - _position.value;
    if (delta.abs() > .08) {
      _raise();
    } else {
      _lower();
    }
    final v = _position.velocity;
    _spring(_position, _goal, _snap, v * delta < 0 ? 0 : v);
  }

  void _choose(int index) {
    final sequence = ++_sequence;
    _pointer = null;
    _dragging = false;
    _settle(index);
    if (index == widget.selectedIndex) return;
    widget.onSelected(index);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && sequence == _sequence && widget.selectedIndex != index) {
        _settle(widget.selectedIndex);
      }
    });
  }

  void _cancel() {
    if (_pointer == null) return;
    ++_sequence;
    _pointer = null;
    _dragging = false;
    _settle(widget.selectedIndex);
  }

  double _physical(double index) => _direction > 0 ? index : _last - index;
  double _center(double index) => 4 + (_physical(index) + .5) * _pitch;
  int _indexAt(double x) =>
      _physical(((x - 4) / _pitch).floorToDouble().clamp(0.0, _last)).round();

  void _down(PointerDownEvent event) {
    if (_pointer != null || event.buttons & kPrimaryButton == 0) return;
    ++_sequence;
    _pointer = event.pointer;
    _contact = event.localPosition;
    _travel = 0;
    _dragging = false;
    _dragIndex = _indexAt(_contact.dx).toDouble();
    _raise();
    // Grab a moving lens in place when the user catches it mid-transition.
    if ((_center(_value) - _contact.dx).abs() < _pitch * .5) {
      _dragIndex = _value;
      _position.stop();
    } else if (!_still) {
      _goal = _dragIndex;
      _spring(_position, _goal, _snap);
    }
  }

  void _drag(DragUpdateDetails details) {
    if (!_dragging || _pointer == null) return;
    final dx = details.primaryDelta ?? 0;
    _travel += dx;
    _contact = details.localPosition;
    // Integrate a clamped logical value so reversing after overscroll has
    // immediate effect even if the pointer is still physically out of bounds.
    _dragIndex = (_dragIndex + _direction * dx / _pitch).clamp(0.0, _last);
    if (_still) return;
    _position.value = _dragIndex;
    final fraction =
        (_travel / (_pitch * widget.items.length + 8)).clamp(-1.0, 1.0);
    _panel.value = 4 * fraction.sign * Curves.easeOut.transform(fraction.abs());
    _strain.value = (dx / (_pitch * .16)).clamp(-1.0, 1.0);
    _spring(_strain, 0, _relax, 0);
  }

  @override
  Widget build(BuildContext context) {
    if (widget.items.length < 3 || widget.items.length > 5) {
      throw ArgumentError.value(
          widget.items.length, 'items.length', 'Expected 3–5 tabs');
    }
    RangeError.checkValidIndex(
        widget.selectedIndex, widget.items, 'selectedIndex');
    final media = MediaQuery.of(context);
    return SizedBox(
      height: 64,
      child: LayoutBuilder(builder: (context, constraints) {
        final width = constraints.maxWidth;
        if (!width.isFinite) {
          throw FlutterError(
              'GlassBottomTabs requires a finite, positive width.');
        }
        // Android may attach the view before supplying its first metrics.
        // Neither a lens nor an input target can fit within the two gutters.
        if (width <= 8 || constraints.maxHeight <= 0) {
          return const SizedBox.shrink();
        }
        _pitch = (width - 8) / widget.items.length;
        return MediaQuery(
          data: media.copyWith(
              gestureSettings: DeviceGestureSettings(
            touchSlop:
                math.min(5, media.gestureSettings.touchSlop ?? kTouchSlop),
          )),
          child: Listener(
            onPointerDown: _down,
            onPointerCancel: (event) {
              if (event.pointer == _pointer) _cancel();
            },
            child: GestureDetector(
              behavior: HitTestBehavior.opaque,
              excludeFromSemantics: true,
              dragStartBehavior: DragStartBehavior.down,
              onTapUp: (_) {
                if (_pointer != null) _choose(_indexAt(_contact.dx));
              },
              onTapCancel: () {
                // Let the drag recognizer claim the tap in this arena first.
                final token = _sequence;
                scheduleMicrotask(() {
                  if (mounted && token == _sequence && !_dragging) _cancel();
                });
              },
              onHorizontalDragStart: (_) => _dragging = _pointer != null,
              onHorizontalDragUpdate: _drag,
              onHorizontalDragEnd: (_) {
                if (_dragging && _pointer != null) _choose(_dragIndex.round());
              },
              onHorizontalDragCancel: () {
                if (_dragging) _cancel();
              },
              child: AnimatedBuilder(
                animation: _motion,
                builder: (context, _) => _bar(context, width),
              ),
            ),
          ),
        );
      }),
    );
  }

  Widget _bar(BuildContext context, double width) {
    final dark = Theme.of(context).brightness == Brightness.dark;
    final contrast = MediaQuery.highContrastOf(context);
    final ink = dark ? const Color(0xffdddddd) : const Color(0xff333333);
    final blue = contrast
        ? (dark ? const Color(0xffa6dbff) : const Color(0xff00347c))
        : (dark ? const Color(0xff0091ff) : const Color(0xff0088ff));
    final tint = dark ? const Color(0x66121212) : const Color(0x66fafafa);
    final p = _press.value.clamp(0.0, 1.0);
    final velocity = (_direction * _position.velocity / 13).clamp(-1.0, 1.0);
    final stretch = math.max(_strain.value.abs(), velocity.abs());
    final shift = _panel.value;
    final cx = _center(_value) + shift;
    final scale = 1 + 16 * p / math.max(64.0, width);
    final panel = Rect.fromCenter(
      center: Offset(width / 2 + shift, 32),
      width: width + math.min(16 * p, 2 * (11 - shift.abs())),
      height: 64 * scale,
    );
    // Hydrogen lifts the 56 dp lens to 78 dp. Reserve the outer gutter
    // when stretching the first or last tab on a narrow five-item bar.
    final lift = 1 + 22 / 56 * p;
    final lens = Rect.fromCenter(
      center: Offset(cx, 32),
      width: math.min(2 * (math.min(cx, width - cx) + 11),
          _pitch * lift / (1 - .16 * stretch)),
      height: 56 * lift * (1 - .08 * stretch),
    );
    final radius = Radius.elliptical(
        math.min(28.0, _pitch / 2) * lens.width / _pitch,
        math.min(28.0, _pitch / 2) * lens.height / 56);
    Widget layer(Rect rect, bool isPanel) => Positioned.fromRect(
          rect: rect,
          child: HydrogenTabSurface(
            key: isPanel ? GlassBottomTabs.panelKey : GlassBottomTabs.lensKey,
            radius: isPanel ? 32 : 28,
            pressure: p,
            contact: isPanel
                ? Offset(2 * (cx - panel.center.dx) / panel.width, 0)
                : Offset.zero,
            strain: Offset(
              rect.width / (isPanel ? width : _pitch) - 1,
              rect.height / (isPanel ? 64 : 56) - 1,
            ),
            selected: !isPanel,
            tint: tint,
            foregroundColor: ink,
            onRefractionChanged: (active) {
              if (isPanel) {
                _panelActive = active;
              } else {
                _lensActive = active;
              }
              _reportMode();
            },
          ),
        );
    return Stack(
      clipBehavior: Clip.none,
      children: [
        layer(panel, true),
        for (int i = 0; i < widget.items.length; ++i) _tab(i, ink, p, shift),
        // Keep the moving map separate from the interactive row. The map
        // and lens share a source and origin, including during RTL drags.
        layer(lens, false),
        Positioned.fromRect(
          rect: lens,
          child: IgnorePointer(
            child: ExcludeSemantics(
              child: ClipRRect(
                borderRadius: BorderRadius.all(radius),
                child: Stack(clipBehavior: Clip.none, children: [
                  for (int i = 0; i < widget.items.length; ++i)
                    if ((_center(i.toDouble()) + shift - cx).abs() <
                        (lens.width + _pitch * (1 + .2 * p)) / 2 + 1)
                      Positioned(
                        left: _center(i.toDouble()) +
                            shift -
                            lens.left -
                            _pitch / 2,
                        top: lens.height / 2 - 32,
                        width: _pitch,
                        height: 64,
                        child: _glyph(i, blue, p, active: true),
                      ),
                ]),
              ),
            ),
          ),
        ),
        if (_focus case final index?)
          Positioned(
            left: _center(index.toDouble()) + shift - _pitch / 2,
            top: 0,
            width: _pitch,
            height: 64,
            child: IgnorePointer(
              child: DecoratedBox(
                decoration: BoxDecoration(
                  borderRadius: BorderRadius.circular(32),
                  border: Border.all(width: 2, color: blue),
                ),
              ),
            ),
          ),
      ],
    );
  }

  Widget _glyph(int index, Color color, double pressure,
      {required bool active}) {
    final item = widget.items[index];
    final style = TextStyle(
      inherit: false,
      fontFamily: Theme.of(context).textTheme.labelSmall?.fontFamily,
      fontSize: 12,
      height: 1.16,
      fontWeight: FontWeight.w600,
      color: color,
      decoration: TextDecoration.none,
    );
    return Center(
      child: Transform.scale(
        scale: 1 + .2 * pressure,
        transformHitTests: false,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 5),
          child: FittedBox(
            fit: BoxFit.scaleDown,
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(active ? item.selectedIcon ?? item.icon : item.icon,
                    color: color, size: 24),
                const SizedBox(height: 2),
                if (active)
                  RichText(
                    text: TextSpan(text: item.label, style: style),
                    textScaler: MediaQuery.textScalerOf(context),
                    maxLines: 1,
                    softWrap: false,
                  )
                else
                  Text(item.label, maxLines: 1, softWrap: false, style: style),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _tab(int index, Color ink, double pressure, double shift) {
    final item = widget.items[index];
    final selected = index == widget.selectedIndex;
    final weight = (1 - (index - _value).abs()).clamp(0.0, 1.0);
    return Positioned(
      key: item.key ?? ValueKey(index),
      left: _center(index.toDouble()) - _pitch / 2,
      top: 0,
      width: _pitch,
      height: 64,
      child: Semantics(
        container: true,
        role: ui.SemanticsRole.tab,
        label: item.label,
        selected: selected,
        onTap: () => _choose(index),
        excludeSemantics: true,
        child: FocusableActionDetector(
          mouseCursor: SystemMouseCursors.click,
          onShowFocusHighlight: (show) {
            if (mounted && (show || _focus == index)) {
              setState(() => _focus = show ? index : null);
            }
          },
          shortcuts: const {
            SingleActivator(LogicalKeyboardKey.enter): ActivateIntent(),
            SingleActivator(LogicalKeyboardKey.space): ActivateIntent(),
          },
          actions: {
            ActivateIntent: CallbackAction<ActivateIntent>(
              onInvoke: (_) {
                _choose(index);
                return null;
              },
            ),
          },
          child: Transform.translate(
            offset: Offset(shift, 0),
            transformHitTests: false,
            child: _glyph(index, ink, pressure * weight, active: false),
          ),
        ),
      ),
    );
  }

  @override
  void dispose() {
    _pointer = null;
    _position.dispose();
    _press.dispose();
    _panel.dispose();
    _strain.dispose();
    super.dispose();
  }
}
