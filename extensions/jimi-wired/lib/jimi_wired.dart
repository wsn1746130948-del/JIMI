import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/widgets.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart';
import 'package:jimi_liquid_glass/src/primary_motion_scope.dart';

/// Place around a JIMI page stack, below the app's existing theme and router.
/// The owner supplies the service from its single EngineCore and stops it
/// after unmounting. No page owns a second engine or sends frames to Python.
class JimiWiredHost<T extends Object> extends StatelessWidget {
  const JimiWiredHost({
    super.key,
    required this.transitions,
    required this.initial,
    required this.parentOf,
    required this.builder,
    this.onSettled,
  });

  final MotionTransitions transitions;
  final T initial;
  final T? Function(T destination) parentOf;
  final ValueChanged<T>? onSettled;

  /// Called on route and phase changes. Use MotionPageLayer or a binding
  /// inside this builder for transforms that depend on interpolated weights.
  final Widget Function(BuildContext context, MotionFlow<T> flow) builder;

  @override
  Widget build(BuildContext context) => MotionHost<T>(
    transitions: transitions,
    initial: initial,
    parentOf: parentOf,
    onSettled: onSettled,
    rebuildOnTick: false,
    builder: (context, flow) => LiquidMotionScope(
      motion: flow,
      child: NativePrimaryMotionScope(
        moving: flow.value.phase != MotionPhase.idle,
        child: Builder(builder: (context) => builder(context, flow)),
      ),
    ),
  );
}
