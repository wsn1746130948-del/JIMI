import 'package:engine_adaptive/engine_adaptive.dart';
import 'package:engine_core/engine_core.dart';
import 'package:flutter/widgets.dart';

/// Only material consumers depend on this scope. No rebuild per frame sample.
class RuntimeScope extends InheritedWidget {
  const RuntimeScope({
    super.key,
    required this.engine,
    required this.state,
    required super.child,
  });
  final EngineCore engine;
  final BudgetState state;

  static RuntimeScope? maybeOf(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<RuntimeScope>();

  static double scaleOf(BuildContext context) =>
      maybeOf(context)?.state.level.sampleScale ?? 1;

  @override
  bool updateShouldNotify(RuntimeScope oldWidget) =>
      engine != oldWidget.engine || state != oldWidget.state;
}
