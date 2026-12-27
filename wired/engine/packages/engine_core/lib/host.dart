/// Optional pure Dart bootstrap for application-owned presentation.
/// No Flutter, renderer, gesture, navigation or animation dependency.
library;

import 'engine_core.dart';
export 'engine_core.dart';

/// Starts only the explicitly supplied services. The caller owns its root and
/// chooses how, when and where to mount it. No wrapper is inserted around it.
final class WiredHost<T extends Object> {
  WiredHost.custom({
    Iterable<EngineModule> modules = const [],
    required this.build,
  }) : modules = List.unmodifiable(modules);

  final List<EngineModule> modules;
  final T Function(EngineCore engine) build;

  Future<WiredSession<T>> start() async {
    final engine = EngineCore();
    for (final module in modules) {
      engine.register(module);
    }
    await engine.start();
    try {
      return WiredSession._(engine, build(engine));
    } catch (error, trace) {
      try {
        await engine.stop();
      } catch (cleanup) {
        Error.throwWithStackTrace(
          EngineException(
              'Host build failed: $error. Rollback failed: $cleanup'),
          trace,
        );
      }
      rethrow;
    }
  }
}

/// Keep the session as long as the root uses its services. The application
/// unmounts its own root before stopping the selected service modules.
final class WiredSession<T extends Object> {
  WiredSession._(this.engine, this.root);
  final EngineCore engine;
  final T root;
  Future<void>? _stopping;
  Future<void> stop() => _stopping ??= engine.stop();
}
