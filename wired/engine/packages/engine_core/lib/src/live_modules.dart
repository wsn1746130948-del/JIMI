part of '../engine_core.dart';

/// Optional runtime assembly of already compiled modules. Existing services
/// remain usable while an independent module prepares its private bindings.
extension LiveModules on EngineCore {
  List<String> get moduleIds => List.unmodifiable(_entries.keys);

  /// Same service lifetime as [EngineCore.service], without throwing when an
  /// optional provider was left out. Lifecycle misuse is still an error.
  T? optional<T extends Object>() {
    _requireState('look up optional service', EngineState.running);
    return _bindings[T]?.value as T?;
  }

  Future<void> attach(EngineModule module) async {
    _requireState('attach', EngineState.running);
    _checkEdit();
    _editing = true;
    try {
      final entry = _newEntry(module);
      if (!entry.supportedCore.allows(engineCoreVersion)) {
        throw EngineException('Incompatible core for "${entry.id}".');
      }
      // All earlier dependencies are active. None may depend on the new
      // module, so appending preserves the existing topological stop order.
      for (final dependency in entry.dependencies.entries) {
        final target = _entries[dependency.key];
        if (target == null || !dependency.value.allows(target.version)) {
          throw EngineException('Module "${entry.id}" requires '
              '"${dependency.key}" ${dependency.value}.');
        }
      }
      final staged = Map.of(_bindings);
      final context = _Services(entry, staged);
      entry.acquire();
      try {
        final work = module.start(context);
        if (work is Future) await work;
      } catch (error, trace) {
        context.open = false;
        staged.clear();
        try {
          await module.stop();
        } catch (cleanup) {
          throw EngineException('Attach "${entry.id}" failed: $error. '
              'Rollback failed: $cleanup');
        } finally {
          entry.release();
        }
        Error.throwWithStackTrace(
            EngineException('Attach "${entry.id}" failed: $error'), trace);
      } finally {
        context.open = false;
      }
      _entries[entry.id] = entry;
      _plan!.add(entry);
      _acquired++;
      _bindings.addAll(staged);
      staged.clear();
    } finally {
      _editing = false;
    }
  }

  /// Reject removal while a consumer still depends on this provider.
  /// Unpublish before cleanup. A failing stop cannot leave a partially
  /// disposed service addressable and cannot stop unrelated modules.
  Future<void> detach(String id) async {
    _requireState('detach', EngineState.running);
    _checkEdit();
    final entry = _entries[id];
    if (entry == null) throw EngineException('Unknown module "$id".');
    for (final consumer in _entries.values) {
      if (consumer.dependencies.containsKey(id)) {
        throw EngineException('"${consumer.id}" still requires "$id".');
      }
    }
    _editing = true;
    try {
      _bindings.removeWhere((_, binding) => binding.owner == id);
      _entries.remove(id);
      _plan!.remove(entry);
      _acquired--;
      await entry.module.stop();
    } catch (error) {
      throw EngineException('Detached "$id" but cleanup failed: $error');
    } finally {
      entry.release();
      _editing = false;
    }
  }
}
