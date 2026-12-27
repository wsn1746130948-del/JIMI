import 'package:flutter/widgets.dart';

/// A read-only snapshot of input already handled by a wired control.
/// [contact] and [strain] are normalized to -1..1 on each axis. [pressure]
/// follows the engine spring in 0..1. All motion is zeroed in reduced mode.
@immutable
class WiredControlState {
  const WiredControlState({
    required this.pressure,
    required this.strain,
    required this.contact,
    required this.enabled,
    required this.selected,
    required this.hovered,
    required this.focused,
    required this.reduceMotion,
    required this.radius,
    required this.foreground,
    required this.tint,
    required this.passThrough,
  });
  final double pressure;
  final Offset strain;
  final Offset contact;
  final bool enabled;
  final bool selected;
  final bool hovered;
  final bool focused;
  final bool reduceMotion;
  final double radius;
  final Color foreground;
  final Color tint;
  final bool passThrough;
}

/// Render either the padded content or the supplied built-in surface, which
/// already contains that content. Input and semantics stay outside this hook.
typedef WiredControlBuilder = Widget Function(
  BuildContext context,
  WiredControlState state,
  Widget child,
  Widget defaultSurface,
);

/// Replace a local effect or page transform with a pure progress projection.
/// Progress runs from 0 (inactive/offstage) to 1 (active/visible).
typedef WiredMotionBuilder = Widget Function(
    BuildContext context, double progress, Widget child);

/// Install under MaterialApp.builder, around a screen, or around a single
/// component. Each non-null field overrides its ancestor independently.
/// Set [inherit] to false to start from built-in behavior for a subtree.
/// This scope never replaces the host's route clock or gesture ownership.
class WiredStyle extends StatelessWidget {
  const WiredStyle({
    super.key,
    this.controlBuilder,
    this.motionBuilder,
    this.pageBuilder,
    this.duration,
    this.curve,
    this.inherit = true,
    required this.child,
  });
  final WiredControlBuilder? controlBuilder;
  final WiredMotionBuilder? motionBuilder;

  /// Presentation for MotionPageLayer. Its timing comes from MotionTransitions.
  final WiredMotionBuilder? pageBuilder;

  /// Timing for local WiredMotion effects.
  final Duration? duration;
  final Curve? curve;
  final bool inherit;
  final Widget child;

  static WiredStyleData of(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<_WiredScope>()?.data ??
      const WiredStyleData._();

  @override
  Widget build(BuildContext context) {
    final base = inherit ? of(context) : const WiredStyleData._();
    return _WiredScope(
      data: WiredStyleData._(
        controlBuilder: controlBuilder ?? base.controlBuilder,
        motionBuilder: motionBuilder ?? base.motionBuilder,
        pageBuilder: pageBuilder ?? base.pageBuilder,
        duration: duration ?? base.duration,
        curve: curve ?? base.curve,
      ),
      child: child,
    );
  }
}

/// Effective builders and timing resolved for this subtree.
@immutable
class WiredStyleData {
  const WiredStyleData._(
      {this.controlBuilder,
      this.motionBuilder,
      this.pageBuilder,
      this.duration,
      this.curve});
  final WiredControlBuilder? controlBuilder;
  final WiredMotionBuilder? motionBuilder;
  final WiredMotionBuilder? pageBuilder;
  final Duration? duration;
  final Curve? curve;
}

class _WiredScope extends InheritedWidget {
  const _WiredScope({required this.data, required super.child});
  final WiredStyleData data;
  @override
  bool updateShouldNotify(_WiredScope oldWidget) =>
      data.controlBuilder != oldWidget.data.controlBuilder ||
      data.motionBuilder != oldWidget.data.motionBuilder ||
      data.pageBuilder != oldWidget.data.pageBuilder ||
      data.duration != oldWidget.data.duration ||
      data.curve != oldWidget.data.curve;
}
