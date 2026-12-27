import 'dart:async';

import 'package:pub_semver/pub_semver.dart';

export 'package:pub_semver/pub_semver.dart' show Version, VersionConstraint;

part 'src/live_modules.dart';

final engineCoreVersion = Version(0, 1, 0);

enum EngineState { idle, starting, running, stopping }

final class EngineException implements Exception {
  final String message;
  const EngineException(this.message);

  @override
  String toString() => 'EngineException: $message';
}

/// Metadata is captured on registration. Hooks may run again after a stop.
abstract class EngineModule {
  String get id;
  Version get version;
  VersionConstraint get supportedCore => VersionConstraint.any;
  Map<String, VersionConstraint> get dependencies => const {};

  FutureOr<void> start(EngineContext context);

  /// Also called when start throws, so tolerate partially acquired resources.
  FutureOr<void> stop();
}

/// Valid for the duration of one start hook. Retain the resolved service if
/// needed later. Register the public capability type explicitly.
abstract interface class EngineContext {
  void provide<T extends Object>(T implementation);
  T service<T extends Object>();
}

class _Entry {
  // Hooks on stateful modules keep a service instance. Starting the very
  // same object in another host would replace the first host's shutdown
  // target. Ownership is by identity, never by module ID or equality.
  static final _running = Expando<bool>('wired.module.active');

  void acquire() {
    if (_running[module] == true) {
      throw EngineException(
          'Module "$id" is already active in another engine.');
    }
    _running[module] = true;
  }

  void release() => _running[module] = null;

  _Entry(EngineModule module)
      : module = module,
        id = module.id,
        version = module.version,
        supportedCore = module.supportedCore,
        dependencies = _snapshot(module.dependencies);

  static Map<String, VersionConstraint> _snapshot(
          Map<String, VersionConstraint> source) =>
      source.isEmpty ? const {} : Map.unmodifiable(source);

  final EngineModule module;
  final String id;
  final Version version;
  final VersionConstraint supportedCore;
  final Map<String, VersionConstraint> dependencies;
}

final class _Visit {
  _Visit(this.entry) : edges = entry.dependencies.entries.iterator;
  final _Entry entry;
  final Iterator<MapEntry<String, VersionConstraint>> edges;
}

class _Services implements EngineContext {
  _Services(this.entry, this.bindings);
  final _Entry entry;
  final Map<Type, ({String owner, Object value})> bindings;
  bool open = true;

  void _checkOpen() {
    if (!open) {
      throw EngineException('Startup context for "${entry.id}" has expired.');
    }
  }

  @override
  void provide<T extends Object>(T implementation) {
    _checkOpen();
    final previous = bindings[T];
    if (previous != null) {
      throw EngineException(
        'Service $T from "${entry.id}" is already provided by "${previous.owner}".',
      );
    }
    bindings[T] = (owner: entry.id, value: implementation);
  }

  @override
  T service<T extends Object>() {
    _checkOpen();
    final binding = bindings[T];
    if (binding == null) {
      throw EngineException('Service $T required by "${entry.id}" is missing.');
    }
    if (binding.owner != entry.id &&
        !entry.dependencies.containsKey(binding.owner)) {
      throw EngineException(
        'Module "${entry.id}" must declare dependency "${binding.owner}" to use $T.',
      );
    }
    return binding.value as T;
  }
}

final class EngineCore {
  final _entries = <String, _Entry>{};
  // Registration snapshots are immutable. Retain only their validated
  // dependency order across restarts, never contexts or service instances.
  List<_Entry>? _plan;
  int _acquired = 0;
  final _bindings = <Type, ({String owner, Object value})>{};
  EngineState _state = EngineState.idle;
  bool _editing = false;

  EngineState get state => _state;

  void register(EngineModule module) {
    _requireState('register', EngineState.idle);
    final entry = _newEntry(module);
    _entries[entry.id] = entry;
    _plan = null;
  }

  _Entry _newEntry(EngineModule module) {
    final entry = _Entry(module);
    if (entry.id.trim().isEmpty) {
      throw const EngineException('Module id must contain a name.');
    }
    if (_entries.containsKey(entry.id)) {
      throw EngineException('Duplicate module "${entry.id}".');
    }
    return entry;
  }

  /// Running engines accept repeat start calls. Overlapping transitions fail
  /// explicitly so the caller can await its in-flight operation.
  Future<void> start() async {
    _checkEdit();
    if (_state == EngineState.running) return;
    _requireState('start', EngineState.idle);
    _state = EngineState.starting;
    try {
      final order = _plan ??= _startupOrder();
      // Keep the public transition asynchronous even for synchronous hooks.
      if (order.isNotEmpty) await _activate(order);
      _state = EngineState.running;
    } catch (error, trace) {
      _state = EngineState.stopping;
      final failures = await _unwind();
      _state = EngineState.idle;
      if (failures.isEmpty) rethrow;
      Error.throwWithStackTrace(
        EngineException('$error. Rollback failed: ${failures.join('; ')}'),
        trace,
      );
    }
  }

  Future<void> _activate(List<_Entry> order) async {
    for (final entry in order) {
      entry.acquire();
      _acquired++; // Roll back the partially started module on error.
      final context = _Services(entry, _bindings);
      try {
        final result = entry.module.start(context);
        if (result is Future) await result;
      } catch (error, trace) {
        Error.throwWithStackTrace(
          EngineException('Module "${entry.id}" failed to start: $error'),
          trace,
        );
      } finally {
        context.open = false;
      }
    }
  }

  T service<T extends Object>() {
    // Formatting a Type on every successful lookup dominates the map read.
    if (_state != EngineState.running) {
      _requireState('look up $T', EngineState.running);
    }
    final binding = _bindings[T];
    if (binding == null) throw EngineException('No service registered for $T.');
    return binding.value as T;
  }

  Future<void> stop() async {
    _checkEdit();
    if (_state == EngineState.idle) return;
    _requireState('stop', EngineState.running);
    _state = EngineState.stopping;
    final failures = await _unwind();
    _state = EngineState.idle;
    if (failures.isNotEmpty) {
      throw EngineException('Shutdown failed: ${failures.join('; ')}');
    }
  }

  Future<List<String>> _unwind() async {
    List<String>? failures;
    while (_acquired > 0) {
      final entry = _plan![--_acquired];
      try {
        final result = entry.module.stop();
        if (result is Future) await result;
      } catch (error) {
        (failures ??= []).add('"${entry.id}": $error');
      } finally {
        entry.release();
      }
    }
    _bindings.clear();
    return failures ?? const [];
  }

  // Iterative depth-first traversal in registration and dependency order.
  // Only nodes with children need a suspended iterator. The stack also gives
  // the exact cyclic suffix for diagnostics, even on a very deep graph.
  List<_Entry> _startupOrder() {
    final order = <_Entry>[];
    // Reuse the already-hashed registration names. Unseen IDs have no entry.
    final marks = <String, bool>{};
    final stack = <_Visit>[];

    void enter(_Entry entry) {
      final done = marks[entry.id];
      if (done == true) return;
      if (!entry.supportedCore.allows(engineCoreVersion)) {
        throw EngineException(
          'Module "${entry.id}" requires engine_core ${entry.supportedCore}, '
          'found $engineCoreVersion.',
        );
      }
      if (entry.dependencies.isEmpty) {
        marks[entry.id] = true;
        order.add(entry);
        return;
      }
      if (done == false) {
        final cycle = [
          ...stack
              .skipWhile((frame) => frame.entry != entry)
              .map((f) => f.entry.id),
          entry.id,
        ];
        throw EngineException('Dependency cycle: ${cycle.join(' -> ')}.');
      }
      marks[entry.id] = false;
      stack.add(_Visit(entry));
    }

    for (final root in _entries.values) {
      enter(root);
      while (stack.isNotEmpty) {
        final frame = stack.last;
        final entry = frame.entry;
        final edges = frame.edges;
        if (!edges.moveNext()) {
          stack.removeLast();
          marks[entry.id] = true;
          order.add(entry);
          continue;
        }
        final dependency = edges.current;
        final required = _entries[dependency.key];
        if (required == null) {
          throw EngineException(
            'Module "${entry.id}" is missing dependency "${dependency.key}" '
            '(${dependency.value}).',
          );
        }
        if (!dependency.value.allows(required.version)) {
          throw EngineException(
            'Module "${entry.id}" requires "${required.id}" ${dependency.value}, '
            'found ${required.version}.',
          );
        }
        enter(required);
      }
    }
    return order;
  }

  void _requireState(String action, EngineState expected) {
    if (_state != expected) {
      throw EngineException(
        'Cannot $action while engine is ${_state.name}. Expected ${expected.name}.',
      );
    }
  }

  void _checkEdit() {
    if (_editing) throw const EngineException('Module change in progress.');
  }
}
