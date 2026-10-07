import 'package:flet/flet.dart';
// Delegating the pinned Flet Container renderer retains its complete styling,
// ink, padding, alignment, content and event behavior without changing Flet.
import 'package:flet/src/controls/container.dart' show ContainerControl;
import 'package:flutter/physics.dart';
import 'package:flutter/widgets.dart';

import 'liquid_surface.dart';
import 'liquid_motion_budget.dart';

class LiquidGlassControl extends StatefulWidget {
  const LiquidGlassControl({super.key, required this.control});
  final Control control;
  @override
  State<LiquidGlassControl> createState() => _LiquidGlassControlState();
}

class _LiquidGlassControlState extends State<LiquidGlassControl>
    with SingleTickerProviderStateMixin {
  late final AnimationController _press = AnimationController.unbounded(
    vsync: this,
  );
  final _pointer = ValueNotifier<Offset>(Offset.zero);
  final _budget = LiquidMotionBudget();
  late final Listenable _motion = Listenable.merge([_press, _pointer]);

  @override
  void initState() {
    super.initState();
    _press.addStatusListener((_) => _budget.setActive(_press.isAnimating));
  }

  void _spring(double target) {
    _press.animateWith(
      SpringSimulation(
        SpringDescription.withDampingRatio(mass: 1, stiffness: 1000, ratio: 1),
        _press.value,
        target,
        _press.velocity,
      ),
    );
  }

  @override
  void dispose() {
    _budget.dispose();
    _pointer.dispose();
    _press.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final control = widget.control;
    final copy = control.getBool('transition_copy', false)!;
    final enabled = control.getBool('glass_enabled', true)!;
    final projection = _containerProjection(control, nativeGlass: enabled);
    if (!enabled) {
      _press.stop();
      _budget.setActive(false);
      return LayoutControl(
        control: control,
        child: ContainerControl(control: projection),
      );
    }
    final radius =
        control.getBorderRadius('border_radius') ?? BorderRadius.circular(28);
    return LayoutControl(
      control: control,
      child: AnimatedBuilder(
        animation: _motion,
        child: RepaintBoundary(child: ContainerControl(control: projection)),
        builder: (context, child) {
          final progress = _press.value.clamp(0.0, 1.0);
          return Listener(
            behavior: HitTestBehavior.translucent,
            onPointerDown: copy || control.disabled
                ? null
                : (event) {
                    _pointer.value = event.localPosition;
                    _spring(1);
                  },
            onPointerMove: copy || control.disabled
                ? null
                : (event) {
                    _pointer.value = event.localPosition;
                  },
            onPointerUp: copy || control.disabled ? null : (_) => _spring(0),
            onPointerCancel: copy || control.disabled
                ? null
                : (_) => _spring(0),
            child: Transform.scale(
              scale: 1 + progress * 0.012,
              child: LiquidSurface(
                transitionCopy: copy,
                trackTransform: control.getBool('track_transform', false)!,
                borderRadius: radius,
                settings: LiquidSettings(
                  blurRadius: control.getDouble('blur_radius', 8)!,
                  saturation: control.getDouble('saturation', 1.5)!,
                  lensHeight: control.getDouble('lens_height', 24)!,
                  lensAmount: control.getDouble('lens_amount', 24)!,
                  dispersion: control.getBool('dispersion', false)!,
                  dark: control.getBool('dark', false)!,
                  press: progress,
                  pointer: _pointer.value,
                  surfaceColor: control.getColor('bgcolor', context),
                ),
                child: IgnorePointer(ignoring: copy, child: child!),
              ),
            ),
          );
        },
      ),
    );
  }
}

Control _containerProjection(Control original, {bool nativeGlass = true}) {
  final properties = Map<String, dynamic>.from(original.properties);
  // The original LayoutControl remains outermost. Keep width/height/margin
  // because Container.init's skip_properties gives their ownership to the
  // inner Container/AnimatedContainer, exactly as in the standard Flet control.
  for (final key in <String>[
    'opacity',
    'animate_opacity',
    'tooltip',
    'rtl',
    'rotate',
    'animate_rotation',
    'scale',
    'animate_scale',
    'offset',
    'animate_offset',
    'flip',
    'transform',
    'aspect_ratio',
    'align',
    'expand',
    'expand_loose',
    'left',
    'top',
    'right',
    'bottom',
    'badge',
    'on_size_change',
  ]) {
    properties.remove(key);
  }
  if (nativeGlass) {
    properties.remove('blur');
    // Tint belongs below the press light, not in front of it. Preserve all
    // original content/events/layout while moving only the plain surface paint.
    properties.remove('bgcolor');
  }
  return Control(
    id: original.id,
    type: 'Container',
    properties: properties,
    backend: original.backend,
    parent: original.parent,
  );
}
