import 'dart:async';
import 'dart:isolate';

import 'package:engine_core/engine_core.dart';

/// Smaller indices run first. Within a class the oldest pending work wins.
enum WorkPriority { interactive, normal, prefetch }

enum CancelReason {
  replaced,
  scope,
  background,
  pressure,
  overflow,
  timeout,
  shutdown
}

final class WorkCancelled implements Exception {
  const WorkCancelled(this.reason);
  final CancelReason reason;
  @override
  String toString() => 'WorkCancelled(${reason.name})';
}

/// A running operation can cancel a real request as well as the result.
/// Check this token again before side effects that cannot be reversed.
final class WorkToken {
  WorkToken._();
  CancelReason? _reason;
  final _listeners = <void Function()>{};
  bool _done = false;
  bool get cancelled => _reason != null;

  void check() {
    if (_reason != null) throw WorkCancelled(_reason!);
  }

  void onCancel(void Function() cancel) {
    if (cancelled) {
      cancel();
    } else if (!_done) {
      _listeners.add(cancel);
    }
  }

  void _cancel(CancelReason reason) {
    if (cancelled || _done) return;
    _reason = reason;
    for (final cancel in _listeners) {
      try {
        cancel();
      } catch (_) {
        // A broken adapter cannot prevent the other owners from releasing.
      }
    }
    _listeners.clear();
  }
}

final class SchedulerModule extends EngineModule {
  SchedulerModule({
    this.concurrency = 4,
    this.prefetch = 2,
    this.maxQueued = 48,
    this.stopTimeout = const Duration(seconds: 5),
  });
  final int concurrency, prefetch, maxQueued;
  final Duration stopTimeout;
  WorkScheduler? _service;

  @override
  String get id => 'engine_scheduler';
  @override
  Version get version => Version(0, 1, 0);
  @override
  VersionConstraint get supportedCore => VersionConstraint.parse('^0.1.0');
  @override
  void start(EngineContext context) {
    if (maxQueued < 1 || stopTimeout <= Duration.zero) {
      throw ArgumentError('Invalid queue capacity or stop timeout.');
    }
    final service = WorkScheduler._(maxQueued);
    service.setLimits(concurrency: concurrency, prefetch: prefetch);
    context.provide<WorkScheduler>(_service = service);
  }

  @override
  Future<void> stop() async {
    final service = _service;
    _service = null;
    await service?._stop(stopTimeout);
  }
}

abstract class _Job {
  _Job(this.scope, this.key, this.priority);
  final String scope;
  final String? key;
  final WorkPriority priority;
  final token = WorkToken._();
  Timer? deadline;
  void cancel(CancelReason reason);
  Future<void> execute();
}

final class _Work<T> extends _Job {
  _Work(super.scope, super.key, super.priority, this.action);
  final FutureOr<T> Function(WorkToken) action;
  final result = Completer<T>();

  @override
  void cancel(CancelReason reason) {
    if (result.isCompleted) return;
    deadline?.cancel();
    result.completeError(WorkCancelled(reason));
    token._cancel(reason);
  }

  @override
  Future<void> execute() async {
    try {
      token.check();
      final value = await action(token);
      if (!result.isCompleted) result.complete(value);
    } catch (error, trace) {
      if (!result.isCompleted) result.completeError(error, trace);
    } finally {
      deadline?.cancel();
      token._done = true;
      token._listeners.clear();
    }
  }
}

/// Bounded host work. The scheduler owns admission and cancellation only.
/// No background timer, isolate pool or platform resource is created on start.
final class WorkScheduler {
  WorkScheduler._(this.maxQueued);
  final int maxQueued;
  final _pending = <_Job>[];
  final _active = <_Job>{};
  int _concurrency = 1, _prefetch = 0;
  bool _closed = false, _foreground = true, _interacting = false;
  Completer<void>? _drain;

  int get running => _active.length;
  int get queued => _pending.length;
  int get concurrency => _concurrency;
  int get prefetchLimit => _prefetch;
  bool get foreground => _foreground;
  bool get interacting => _interacting;

  /// Retained capacity counts even cancelled operations until they actually
  /// finish. A task ignoring its token cannot create unlimited parallel work.
  Future<T> run<T>(
    String scope,
    FutureOr<T> Function(WorkToken token) action, {
    String? key,
    WorkPriority priority = WorkPriority.normal,
    Duration? timeout,
  }) {
    _checkOpen();
    if (timeout != null && timeout <= Duration.zero) {
      throw ArgumentError.value(timeout, 'timeout');
    }
    if (scope.trim().isEmpty || (key != null && key.isEmpty)) {
      throw ArgumentError('Provide a scope and a non-empty key if specified.');
    }
    if (priority == WorkPriority.prefetch && (!_foreground || _prefetch == 0)) {
      return Future.error(WorkCancelled(
          _foreground ? CancelReason.pressure : CancelReason.background));
    }
    // Publish the replacement before invoking cancellation callbacks. A
    // callback can submit a still newer job synchronously.
    final replaced = <_Job>[];
    if (key != null) {
      bool matches(_Job job) => job.scope == scope && job.key == key;
      replaced.addAll(_pending.where(matches));
      replaced.addAll(_active.where(matches));
      _pending.removeWhere(matches);
    }
    _Job? evicted;
    if (queued >= maxQueued) {
      // The tail is the newest item of the lowest priority class.
      if (_pending.last.priority.index <= priority.index) {
        return Future.error(const WorkCancelled(CancelReason.overflow));
      }
      evicted = _pending.removeLast();
    }
    final job = _Work<T>(scope, key, priority, action);
    final at =
        _pending.indexWhere((item) => item.priority.index > priority.index);
    _pending.insert(at == -1 ? queued : at, job);
    if (timeout != null) {
      // Start at admission, not dispatch. Do not free an active slot until
      // the cancelled operation really has returned.
      job.deadline = Timer(timeout, () {
        _pending.remove(job);
        job.cancel(CancelReason.timeout);
        _pump();
      });
    }
    for (final previous in replaced) {
      previous.cancel(CancelReason.replaced);
    }
    evicted?.cancel(CancelReason.overflow);
    _pump();
    return job.result.future;
  }

  /// Pass an isolate-sendable computation, e.g. a top-level parser. Once
  /// started, cancelling drops its output but does not kill the worker.
  Future<T> compute<T>(String scope, FutureOr<T> Function() work,
          {String? key,
          WorkPriority priority = WorkPriority.normal,
          Duration? timeout}) =>
      run(scope, (_) => Isolate.run(work),
          key: key, priority: priority, timeout: timeout);

  void setLimits({required int concurrency, required int prefetch}) {
    _checkOpen();
    if (concurrency < 1 || prefetch < 0) throw ArgumentError('Invalid limits');
    _concurrency = concurrency;
    // Keep a foreground slot available on pools with more than one slot.
    _prefetch = prefetch.clamp(0, concurrency == 1 ? 1 : concurrency - 1);
    if (_prefetch == 0) {
      _cancelWhere((job) => job.priority == WorkPriority.prefetch,
          CancelReason.pressure);
    }
    _pump();
  }

  void setForeground(bool value) {
    _checkOpen();
    _foreground = value;
    if (!value) {
      _cancelWhere((job) => job.priority == WorkPriority.prefetch,
          CancelReason.background);
    }
    _pump();
  }

  void setInteracting(bool value) {
    _checkOpen();
    _interacting = value;
    _pump();
  }

  void cancelScope(String scope) {
    _checkOpen();
    _cancelWhere((job) => job.scope == scope, CancelReason.scope);
    _pump();
  }

  void _cancelWhere(bool Function(_Job) matches, CancelReason reason) {
    final targets = [..._pending.where(matches), ..._active.where(matches)];
    _pending.removeWhere(matches);
    for (final job in targets) {
      job.cancel(reason);
    }
  }

  void _pump() {
    if (_closed || !_foreground) return;
    while (_pending.isNotEmpty && running < _concurrency) {
      final next = _pending.first;
      if (next.priority == WorkPriority.prefetch &&
          (_interacting ||
              _active
                      .where((job) => job.priority == WorkPriority.prefetch)
                      .length >=
                  _prefetch)) {
        return;
      }
      _pending.removeAt(0);
      _active.add(next);
      scheduleMicrotask(() async {
        await next.execute();
        _active.remove(next);
        if (_closed && _active.isEmpty) _drain?.complete();
        _pump();
      });
    }
  }

  void _checkOpen() {
    if (_closed) throw StateError('Work scheduler stopped');
  }

  Future<void> _stop(Duration timeout) async {
    _closed = true;
    _cancelWhere((_) => true, CancelReason.shutdown);
    if (_active.isNotEmpty) {
      _drain = Completer<void>();
      await _drain!.future.timeout(timeout);
    }
  }
}
