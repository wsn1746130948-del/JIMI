import 'dart:async';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:engine_adaptive/engine_adaptive.dart';
import 'package:engine_cache/engine_cache.dart';
import 'package:engine_core/engine_core.dart';
import 'package:engine_network/engine_network.dart';
import 'package:engine_scheduler/engine_scheduler.dart';

/// Optional composition. The four providers still work on their own.
final class ResourceModule extends EngineModule {
  ResourceLoader? _loader;
  @override
  String get id => 'engine_resources';
  @override
  Version get version => Version(0, 1, 0);
  @override
  VersionConstraint get supportedCore => VersionConstraint.parse('^0.1.0');
  @override
  Map<String, VersionConstraint> get dependencies => {
    for (final id in const [
      'engine_scheduler',
      'engine_cache',
      'engine_network',
      'engine_adaptive',
    ])
      id: VersionConstraint.parse('^0.1.0'),
  };

  @override
  void start(EngineContext context) {
    final loader =
        _loader = ResourceLoader._(
          context.service<WorkScheduler>(),
          context.service<ResourceCache>(),
          context.service<NetworkClient>(),
          context.service<AdaptiveBudget>(),
        );
    context.provide<ResourceLoader>(loader);
    loader._start();
  }

  @override
  void stop() {
    final loader = _loader;
    _loader = null;
    loader?._close();
  }
}

/// A shared path for disposable assets. Never use this store for passwords,
/// tokens, private messages or authoritative user records.
final class ResourceLoader {
  ResourceLoader._(this._jobs, this._cache, this._network, this._budget)
    : _initialJobs = _jobs.concurrency,
      _initialPrefetch = _jobs.prefetchLimit,
      _initialBytes = _cache.memoryLimit;

  final WorkScheduler _jobs;
  final ResourceCache _cache;
  final NetworkClient _network;
  final AdaptiveBudget _budget;
  final int _initialJobs, _initialPrefetch, _initialBytes;
  bool? _lastForeground;
  final _scopes = <String, int>{};
  StreamSubscription<BudgetState>? _subscription;
  int _pressure = 0;
  bool _closed = false;

  void _start() {
    _subscription = _budget.changes.listen(_apply);
    _apply(_budget.state);
  }

  void _apply(BudgetState state) {
    if (_closed) return;
    final limits = state.level;
    final resume = state.foreground && _lastForeground == false;
    _lastForeground = state.foreground;
    if (!state.foreground) _jobs.setForeground(false);
    _jobs.setLimits(
      concurrency: math.min(_initialJobs, limits.concurrency),
      prefetch: math.min(_initialPrefetch, limits.prefetch),
    );
    if (state.pressureCount != _pressure) {
      _pressure = state.pressureCount;
      _cache.trimMemory();
    }
    final fraction = state.foreground ? limits.cacheFraction : .125;
    _cache.setMemoryLimit((_initialBytes * fraction).floor());
    // A memory or quality update must not resume a manually suspended host.
    if (resume) _jobs.setForeground(true);
  }

  String _namespace(String scope) {
    if (_closed) throw StateError('Resource loader stopped');
    if (scope.trim().isEmpty) throw ArgumentError('Missing resource scope');
    return 'engine_resources:$scope';
  }

  /// A stable application key such as an asset ID plus its revision.
  Future<Uint8List> load(
    String scope,
    String key,
    Future<List<int>> Function(WorkToken token) source, {
    Duration? ttl,
    Duration? timeout,
    WorkPriority priority = WorkPriority.normal,
  }) {
    if (key.isEmpty) throw ArgumentError('Missing resource key');
    return _read(scope, 'local:$key', source, ttl, priority, timeout);
  }

  /// Public resources only. Recheck the origin before a possible disk hit.
  /// This method has no credentials parameter and never persists headers.
  Future<Uint8List> download(
    String scope,
    Uri uri, {
    Duration? ttl,
    Duration? timeout,
    WorkPriority priority = WorkPriority.normal,
  }) async {
    if (!_network.permits(uri))
      throw const NetworkException(NetworkFailure.notAllowed);
    return _read(
      scope,
      'remote:$uri',
      (token) {
        final cancel = NetworkCancel();
        token.onCancel(cancel.cancel);
        return _network.getBytes(uri, cancel: cancel);
      },
      ttl,
      priority,
      timeout,
    );
  }

  Future<Uint8List> _read(
    String scope,
    String key,
    Future<List<int>> Function(WorkToken token) source,
    Duration? ttl,
    WorkPriority priority,
    Duration? timeout,
  ) async {
    final owner = _namespace(scope);
    _scopes[owner] = (_scopes[owner] ?? 0) + 1;
    try {
      return await _jobs.run<Uint8List>(
        owner,
        (token) async {
          Future<Uint8List> attempt() => _cache.getOrLoad(
            owner,
            key,
            () async {
              token.check();
              final bytes = await source(token);
              token.check();
              return bytes;
            },
            ttl: ttl,
            registerAbort: token.onCancel,
          );
          token.check();
          try {
            return await attempt();
          } on CacheInvalidated catch (error) {
            // A tap can share a slow speculative load. If only the prefetch
            // owner is cancelled, immediately retry under this live token.
            token.check();
            if (!error.abandoned) rethrow;
            return attempt();
          }
        },
        priority: priority,
        timeout: timeout,
      );
    } finally {
      final remaining = _scopes[owner]! - 1;
      if (remaining == 0) {
        _scopes.remove(owner);
      } else {
        _scopes[owner] = remaining;
      }
    }
  }

  /// Cancel work for a departing page. Keep reusable, completed cache entries.
  void cancel(String scope) => _jobs.cancelScope(_namespace(scope));

  /// Invalidate pending responses before clearing memory and disk copies.
  Future<void> clearScope(String scope) {
    final owner = _namespace(scope);
    _jobs.cancelScope(owner);
    return _cache.clearScope(owner);
  }

  void _close() {
    _closed = true;
    // This is an in-process broadcast, with no async source teardown.
    // Remove the listener and revoke work in the same shutdown turn.
    unawaited(_subscription?.cancel());
    _subscription = null;
    for (final owner in _scopes.keys.toList()) {
      _jobs.cancelScope(owner);
    }
    _cache.setMemoryLimit(_initialBytes);
    _jobs.setLimits(concurrency: _initialJobs, prefetch: _initialPrefetch);
    if (!_budget.state.foreground) _jobs.setForeground(false);
  }
}
