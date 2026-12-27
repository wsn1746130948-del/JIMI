import 'dart:math' as math;

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/physics.dart';
import 'package:flutter/services.dart';

import 'glass_renderer.dart';
import 'glass_scene.dart';
import 'wired_style.dart';

const _target = BoxConstraints(
  minWidth: kMinInteractiveDimension,
  minHeight: kMinInteractiveDimension,
);

/// An optical surface with one set of touch, focus and activation semantics.
///
/// Use [passThrough] around a slider or an existing drag recognizer. In that
/// mode the surrounding gesture owner keeps taps, drags, focus and semantics.
/// This surface observes pointer events for its shape and lighting only.
///
/// [surfaceSize] can draw a small handle inside a larger input area. The
/// default paints the glass over the full bounds. The child stays sharp above
/// the sampled material and retains its own hit testing in pass-through mode.
class GlassControl extends StatefulWidget {
  const GlassControl({
    super.key,
    required this.child,
    this.onPressed,
    this.enabled = true,
    this.passThrough = false,
    this.semanticLabel,
    this.selected = false,
    this.toggled,
    this.expanded,
    this.radius = 20,
    this.tint,
    this.foregroundColor,
    this.padding = EdgeInsets.zero,
    this.constraints = _target,
    this.surfaceSize,
    this.surfaceAlignment = Alignment.center,
    this.focusNode,
    this.autofocus = false,
    this.controlBuilder,
    this.onRefractionChanged,
  })  : assert(radius >= 0),
        assert(!passThrough || onPressed == null);

  final Widget child;
  final VoidCallback? onPressed;
  final bool enabled;
  final bool passThrough;
  final String? semanticLabel;
  final bool selected;
  final bool? toggled;
  final bool? expanded;
  final double radius;
  final Color? tint;
  final Color? foregroundColor;
  final EdgeInsetsGeometry padding;
  final BoxConstraints constraints;
  final Size? surfaceSize;
  final AlignmentGeometry surfaceAlignment;
  final FocusNode? focusNode;
  final bool autofocus;

  /// Overrides [WiredStyle.controlBuilder] for this control only.
  final WiredControlBuilder? controlBuilder;
  final ValueChanged<bool>? onRefractionChanged;

  @override
  State<GlassControl> createState() => _GlassControlState();
}

class _GlassControlState extends State<GlassControl>
    with TickerProviderStateMixin {
  static const _shape = SpringDescription(mass: 1, stiffness: 440, damping: 30);
  static const _release = SpringDescription(
    mass: 1,
    stiffness: 380,
    damping: 25,
  );
  late final _pressure = AnimationController.unbounded(vsync: this);
  late final _strainX = AnimationController.unbounded(vsync: this);
  late final _strainY = AnimationController.unbounded(vsync: this);
  late final _motion = Listenable.merge([_pressure, _strainX, _strainY]);
  final _surface = GlobalKey();

  int? _pointer;
  int _pressGeneration = 0;
  Offset _origin = Offset.zero;
  Offset _contact = Offset.zero;
  bool _hovered = false;
  bool _focused = false;
  bool _still = false;

  bool get _enabled =>
      widget.enabled && (widget.passThrough || widget.onPressed != null);

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final still = MediaQuery.disableAnimationsOf(context) ||
        MediaQuery.highContrastOf(context);
    if (still && !_still) _resetMaterial();
    _still = still;
  }

  @override
  void didUpdateWidget(GlassControl oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!_enabled || oldWidget.passThrough != widget.passThrough) {
      _hovered = false;
      _focused = false;
      _resetMaterial();
    }
  }

  void _resetMaterial() {
    _pointer = null;
    _pressGeneration++;
    _contact = Offset.zero;
    for (final controller in [_pressure, _strainX, _strainY]) {
      if (controller.isAnimating || controller.value != 0) controller.value = 0;
    }
  }

  double _unit(double value) => value.clamp(-1.0, 1.0);

  RenderBox? get _box {
    final render = _surface.currentContext?.findRenderObject();
    return render is RenderBox && render.hasSize && !render.size.isEmpty
        ? render
        : null;
  }

  Offset _localContact(RenderBox box, Offset global) {
    final p = box.globalToLocal(global);
    return Offset(
      _unit(2 * p.dx / box.size.width - 1),
      _unit(2 * p.dy / box.size.height - 1),
    );
  }

  void _spring(
    AnimationController controller,
    double target,
    SpringDescription spring,
  ) {
    // Keeping the current velocity when retargeting avoids a kink when a
    // finger reverses or touches a control that is still rebounding.
    final speed = controller.velocity.clamp(-12.0, 12.0);
    if (!controller.isAnimating && (controller.value - target).abs() < .0001)
      return;
    controller.animateWith(
      SpringSimulation(
        spring,
        controller.value,
        target,
        speed,
        snapToEnd: true,
      ),
    );
  }

  void _down(PointerDownEvent event) {
    if (!_enabled ||
        _still ||
        _pointer != null ||
        event.buttons & kPrimaryButton == 0) return;
    final box = _box;
    if (box == null) return;
    _pressGeneration++;
    _pointer = event.pointer;
    _origin = event.position;
    setState(() => _contact = _localContact(box, event.position));
    _spring(_pressure, 1, _shape);
  }

  void _move(PointerMoveEvent event) {
    if (_pointer != event.pointer || !_enabled || _still) return;
    final box = _box;
    if (box == null) return;
    final contact = _localContact(box, event.position);
    if (_contact != contact) setState(() => _contact = contact);
    final pull = event.position - _origin;
    _spring(
      _strainX,
      _unit(pull.dx / (box.size.width * .52).clamp(24.0, 86.0)),
      _shape,
    );
    _spring(
      _strainY,
      _unit(pull.dy / (box.size.height * .52).clamp(24.0, 86.0)),
      _shape,
    );
  }

  void _releaseMaterial() {
    _pointer = null;
    if (_still) return;
    _spring(_pressure, 0, _release);
    _spring(_strainX, 0, _release);
    _spring(_strainY, 0, _release);
  }

  void _up(PointerEvent event) {
    if (event.pointer == _pointer) _releaseMaterial();
  }

  void _hover(PointerHoverEvent event) {
    if (_pointer != null || _still || !_enabled) return;
    final box = _box;
    if (box == null) return;
    final contact = _localContact(box, event.position);
    if (_contact != contact) setState(() => _contact = contact);
  }

  void _activate() {
    if (_enabled) widget.onPressed?.call();
  }

  void _nonPointerActivate() {
    if (!_enabled || widget.passThrough) return;
    if (!_still && _pointer == null) {
      final generation = ++_pressGeneration;
      setState(() => _contact = Offset.zero);
      _pressure
          .animateTo(
        .65,
        duration: const Duration(milliseconds: 75),
        curve: Curves.easeOut,
      )
          .whenCompleteOrCancel(() {
        if (mounted && generation == _pressGeneration && _pointer == null)
          _releaseMaterial();
      });
    }
    _activate();
  }

  void _setHover(bool hovered) {
    if (_hovered != hovered && _enabled) setState(() => _hovered = hovered);
  }

  void _setFocus(bool focus) {
    if (_focused != focus && mounted) setState(() => _focused = focus);
  }

  @override
  void dispose() {
    _pressGeneration++;
    _pressure.dispose();
    _strainX.dispose();
    _strainY.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final builder =
        widget.controlBuilder ?? WiredStyle.of(context).controlBuilder;
    final theme = GlassScene.themeOf(context);
    final baseColor = widget.foregroundColor ?? theme.foreground;
    final ink = _enabled
        ? baseColor
        : baseColor.withValues(alpha: math.min(baseColor.a, .52));
    // Move material and content as one visual unit. Keep the outer box
    // stationary for pointer coordinates, gesture ownership and layout.
    Widget surface = KeyedSubtree(
      key: _surface,
      child: AnimatedBuilder(
        animation: _motion,
        child: Padding(
          padding: widget.padding,
          child: DefaultTextStyle.merge(
            style: TextStyle(color: ink),
            child: IconTheme.merge(
              data: IconThemeData(color: ink),
              child: widget.child,
            ),
          ),
        ),
        builder: (context, child) {
          final p = _still ? 0.0 : _pressure.value.clamp(0.0, 1.0);
          final strain = _still
              ? Offset.zero
              : Offset(_unit(_strainX.value), _unit(_strainY.value));
          final contact = _still ? Offset.zero : _contact;
          final selected = widget.selected || widget.toggled == true;
          final builtIn = Transform(
            alignment: Alignment.center,
            transformHitTests: false,
            transform: Matrix4.identity()
              ..setEntry(0, 0, 1 - .028 * p + .018 * strain.dx.abs())
              ..setEntry(1, 1, 1 - .055 * p + .015 * strain.dy.abs())
              ..setEntry(0, 3, 2.3 * strain.dx)
              ..setEntry(1, 3, 2.5 * p + 2.3 * strain.dy),
            child: GlassControlSurface(
              tint: widget.tint,
              foregroundColor: baseColor,
              radius: widget.radius,
              pressure: p,
              strain: strain,
              contact: contact,
              hovered: _enabled && _hovered,
              focused: _enabled && _focused,
              enabled: _enabled,
              selected: selected,
              onRefractionChanged: widget.onRefractionChanged,
              child: child!,
            ),
          );
          if (builder == null) return builtIn;
          return builder(
            context,
            WiredControlState(
              pressure: p,
              strain: strain,
              contact: contact,
              enabled: _enabled,
              selected: selected,
              hovered: _enabled && _hovered,
              focused: _enabled && _focused,
              reduceMotion: _still,
              radius: widget.radius,
              foreground: ink,
              tint: widget.tint ?? theme.tint,
              passThrough: widget.passThrough,
            ),
            child,
            builtIn,
          );
        },
      ),
    );
    if (widget.surfaceSize case final size?) {
      surface = Align(
        alignment: widget.surfaceAlignment,
        child: SizedBox.fromSize(size: size, child: surface),
      );
    }
    Widget control = ConstrainedBox(
      constraints: widget.constraints,
      child: surface,
    );
    if (!widget.passThrough) {
      control = IgnorePointer(
        ignoring: !_enabled,
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          excludeFromSemantics: true,
          onTap: _enabled ? _activate : null,
          onTapCancel: () {
            if (_pointer != null) _releaseMaterial();
          },
          child: control,
        ),
      );
    }
    control = MouseRegion(
      opaque: false,
      hitTestBehavior: HitTestBehavior.translucent,
      cursor: widget.passThrough
          ? MouseCursor.defer
          : (_enabled ? SystemMouseCursors.click : SystemMouseCursors.basic),
      onEnter: (_) => _setHover(true),
      onExit: (_) => _setHover(false),
      onHover: _hover,
      child: Listener(
        behavior: HitTestBehavior.translucent,
        onPointerDown: _down,
        onPointerMove: _move,
        onPointerUp: _up,
        onPointerCancel: _up,
        child: control,
      ),
    );
    if (widget.passThrough) {
      // Listen for a focusable descendant without adding a stop to traversal
      // or attaching to a FocusNode already owned by the existing control.
      return Focus(
        canRequestFocus: false,
        skipTraversal: true,
        includeSemantics: false,
        onFocusChange: _setFocus,
        child: control,
      );
    }
    return Semantics(
      container: true,
      excludeSemantics: widget.semanticLabel != null,
      label: widget.semanticLabel,
      button: widget.toggled == null,
      toggled: widget.toggled,
      selected: widget.selected ? true : null,
      expanded: widget.expanded,
      enabled: _enabled,
      focusable: _enabled,
      focused: _enabled && _focused,
      onTap: _enabled ? _nonPointerActivate : null,
      child: FocusableActionDetector(
        enabled: _enabled,
        focusNode: widget.focusNode,
        autofocus: widget.autofocus,
        includeFocusSemantics: false,
        onFocusChange: _setFocus,
        shortcuts: const {
          SingleActivator(LogicalKeyboardKey.space, includeRepeats: false):
              ActivateIntent(),
          SingleActivator(LogicalKeyboardKey.enter, includeRepeats: false):
              ActivateIntent(),
          SingleActivator(
            LogicalKeyboardKey.numpadEnter,
            includeRepeats: false,
          ): ActivateIntent(),
        },
        actions: {
          ActivateIntent: CallbackAction<ActivateIntent>(
            onInvoke: (_) {
              _nonPointerActivate();
              return null;
            },
          ),
        },
        child: control,
      ),
    );
  }
}

/// A labeled action. A null callback disables activation and touch response.
class GlassButton extends StatelessWidget {
  const GlassButton({
    super.key,
    required this.label,
    required this.onPressed,
    this.icon,
    this.foregroundColor,
    this.tint,
    this.radius = 22,
    this.padding = const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
    this.focusNode,
    this.autofocus = false,
    this.controlBuilder,
  });

  final String label;
  final VoidCallback? onPressed;
  final IconData? icon;
  final Color? foregroundColor;
  final Color? tint;
  final double radius;
  final EdgeInsetsGeometry padding;
  final FocusNode? focusNode;
  final bool autofocus;

  /// Overrides [WiredStyle.controlBuilder] for this control only.
  final WiredControlBuilder? controlBuilder;

  @override
  Widget build(BuildContext context) => GlassControl(
        onPressed: onPressed,
        semanticLabel: label,
        tint: tint,
        foregroundColor: foregroundColor,
        padding: padding,
        radius: radius,
        focusNode: focusNode,
        autofocus: autofocus,
        controlBuilder: controlBuilder,
        child: Row(
          mainAxisSize: MainAxisSize.min,
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            if (icon != null) ...[
              Icon(icon, size: 20),
              const SizedBox(width: 8)
            ],
            Flexible(child: Text(label, textAlign: TextAlign.center)),
          ],
        ),
      );
}

/// An icon-only action with a spoken label, tooltip, and 48dp minimum target.
class GlassIconButton extends StatelessWidget {
  const GlassIconButton({
    super.key,
    required this.icon,
    required this.tooltip,
    required this.onPressed,
    this.iconSize = 22,
    this.foregroundColor,
    this.tint,
    this.radius = 24,
    this.focusNode,
    this.autofocus = false,
    this.controlBuilder,
  });

  final IconData icon;
  final String tooltip;
  final VoidCallback? onPressed;
  final double iconSize;
  final Color? foregroundColor;
  final Color? tint;
  final double radius;
  final FocusNode? focusNode;
  final bool autofocus;

  /// Overrides [WiredStyle.controlBuilder] for this control only.
  final WiredControlBuilder? controlBuilder;

  @override
  Widget build(BuildContext context) => Tooltip(
        message: tooltip,
        excludeFromSemantics: true,
        child: GlassControl(
          onPressed: onPressed,
          semanticLabel: tooltip,
          tint: tint,
          foregroundColor: foregroundColor,
          radius: radius,
          focusNode: focusNode,
          autofocus: autofocus,
          controlBuilder: controlBuilder,
          child: Center(
            widthFactor: 1,
            heightFactor: 1,
            child: Icon(icon, size: iconSize),
          ),
        ),
      );
}

/// A controlled on/off choice. Tapping, pressing Space, and assistive
/// activation all request the opposite value through [onChanged].
class GlassChoice extends StatelessWidget {
  const GlassChoice({
    super.key,
    required this.label,
    required this.value,
    required this.onChanged,
    this.icon,
    this.foregroundColor,
    this.tint,
    this.radius = 22,
    this.focusNode,
    this.autofocus = false,
    this.controlBuilder,
  });

  final String label;
  final bool value;
  final ValueChanged<bool>? onChanged;
  final IconData? icon;
  final Color? foregroundColor;
  final Color? tint;
  final double radius;
  final FocusNode? focusNode;
  final bool autofocus;

  /// Overrides [WiredStyle.controlBuilder] for this control only.
  final WiredControlBuilder? controlBuilder;

  @override
  Widget build(BuildContext context) => GlassControl(
        onPressed: onChanged == null ? null : () => onChanged!(!value),
        semanticLabel: label,
        toggled: value,
        tint: tint,
        radius: radius,
        foregroundColor: foregroundColor,
        focusNode: focusNode,
        autofocus: autofocus,
        controlBuilder: controlBuilder,
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            if (icon != null) ...[
              Icon(icon, size: 20),
              const SizedBox(width: 8)
            ],
            Flexible(child: Text(label)),
            const SizedBox(width: 10),
            Builder(
              builder: (context) {
                final ink = DefaultTextStyle.of(context).style.color!;
                return DecoratedBox(
                  decoration: BoxDecoration(
                    color: ink.withValues(alpha: value ? .23 : .09),
                    border: MediaQuery.highContrastOf(context)
                        ? Border.all(color: ink)
                        : null,
                    borderRadius: BorderRadius.circular(12),
                  ),
                  child: SizedBox(
                    width: 36,
                    height: 22,
                    child: Padding(
                      padding: const EdgeInsets.all(3),
                      child: AnimatedAlign(
                        duration: MediaQuery.disableAnimationsOf(context) ||
                                MediaQuery.highContrastOf(context)
                            ? Duration.zero
                            : const Duration(milliseconds: 150),
                        curve: Curves.easeOutCubic,
                        alignment: value
                            ? AlignmentDirectional.centerEnd
                            : AlignmentDirectional.centerStart,
                        child: DecoratedBox(
                          decoration: BoxDecoration(
                            color: ink,
                            shape: BoxShape.circle,
                          ),
                          child: const SizedBox.square(dimension: 16),
                        ),
                      ),
                    ),
                  ),
                );
              },
            ),
          ],
        ),
      );
}
