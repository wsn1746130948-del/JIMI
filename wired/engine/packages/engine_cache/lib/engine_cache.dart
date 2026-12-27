/// Caches for replaceable, non-secret byte resources. Never an account store.
library;

import 'dart:async';
import 'dart:collection';
import 'dart:convert';
import 'dart:io';
import 'dart:isolate';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:engine_core/engine_core.dart';

part 'src/file_tier.dart';

/// Register once per application. The optional directory must be private to
/// this host. No filesystem work is performed at registration or startup.
final class CacheModule extends EngineModule {
  CacheModule({
    this.memoryBytes = 8 << 20,
    this.diskBytes = 64 << 20,
    this.maxEntries = 512,
    this.defaultTtl = const Duration(hours: 1),
    this.directory,
    DateTime Function()? now,
  }) : _now = now ?? DateTime.now {
    RangeError.checkNotNegative(memoryBytes, 'memoryBytes');
    RangeError.checkNotNegative(diskBytes, 'diskBytes');
    if (maxEntries < 1) throw RangeError.value(maxEntries, 'maxEntries');
    if (defaultTtl.inMilliseconds < 1) {
      throw ArgumentError.value(defaultTtl, 'defaultTtl');
    }
  }

  final int memoryBytes, diskBytes, maxEntries;
  final Duration defaultTtl;
  final Directory? directory;
  final DateTime Function() _now;
  ResourceCache? _cache;

  @override
  String get id => 'engine_cache';
  @override
  Version get version => Version(0, 1, 0);
  @override
  VersionConstraint get supportedCore => VersionConstraint.parse('^0.1.0');

  @override
  void start(EngineContext context) {
    _cache = ResourceCache._(this);
    context.provide<ResourceCache>(_cache!);
  }

  @override
  Future<void> stop() async {
    final previous = _cache;
    _cache = null;
    await previous?._close();
  }
}

/// An obsolete account or resource request cannot publish its result.
final class CacheInvalidated implements Exception {
  const CacheInvalidated({this.abandoned = false});

  /// The shared loader gave up. A still-interested caller can retry. Scope
  /// removal and explicit invalidation never request such a retry.
  final bool abandoned;
  @override
  String toString() => 'CacheInvalidated';
}

/// Explicit invalidation may not silently report successful file removal.
final class CacheCleanupException implements Exception {
  const CacheCleanupException();
  @override
  String toString() => 'CacheCleanupException';
}

typedef CacheStats = ({
  int memoryBytes,
  int memoryEntries,
  int diskBytes,
  int diskEntries,
  int pendingLoads,
  int memoryHits,
  int diskHits,
  int misses,
  int diskErrors,
});

typedef _Key = ({String scope, String key});
typedef _Purge = ({String? scope, String? key});
typedef _Entry = ({int expires, Uint8List data});

String _hash(String value) {
  if (value.trim().isEmpty || value.length > 4096) {
    throw ArgumentError('A cache identifier needs 1 to 4096 characters.');
  }
  // Hash the original code units, including any unpaired surrogates.
  final units = ByteData(value.length * 2);
  for (var i = 0; i < value.length; i++) {
    units.setUint16(2 * i, value.codeUnitAt(i));
  }
  return sha256.convert(units.buffer.asUint8List()).toString();
}

Uint8List _copy(List<int> data) {
  if (data is! Uint8List && data.any((v) => v < 0 || v > 255)) {
    throw ArgumentError('Expected bytes in the range 0..255.');
  }
  return Uint8List.fromList(data);
}

final class _Ticket {
  int readers = 0;
  Future<Uint8List>? loading;
  Completer<Uint8List>? followers;
  bool abandoned = false;
}

/// Cache misses may invoke a host loader. A key has one shared loader until
/// success, failure, or explicit invalidation. The first caller supplies TTL.
final class ResourceCache {
  ResourceCache._(this._config)
      : _limit = _config.memoryBytes,
        _files = _config.directory == null || _config.diskBytes == 0
            ? null
            : _FileTier(_config);

  final CacheModule _config;
  final _FileTier? _files;
  final _memory = LinkedHashMap<_Key, _Entry>();
  final _tickets = <_Key, _Ticket>{};
  final _writes = <_Key, Object>{};
  Future<void> _tail = Future.value();
  bool _closed = false;
  int _bytes = 0, _pressure = 0;
  int _limit;
  int get memoryLimit => _limit;
  int get memoryCapacity => _config.memoryBytes;

  /// Reducing the limit takes effect immediately and also bounds future fills.
  /// Increasing it permits new fills without fetching evicted items.
  void setMemoryLimit(int bytes) {
    _ensureOpen();
    RangeError.checkValueInInterval(bytes, 0, memoryCapacity, 'bytes');
    if (bytes < _limit) trimMemory(targetBytes: bytes);
    _limit = bytes;
  }

  int _memoryHits = 0, _diskHits = 0, _misses = 0;

  int get _now => _config._now().millisecondsSinceEpoch;
  CacheStats get stats => (
        memoryBytes: _bytes,
        memoryEntries: _memory.length,
        diskBytes: _files?.size ?? 0,
        diskEntries: _files?.length ?? 0,
        pendingLoads: _tickets.values.where((t) => t.loading != null).length,
        memoryHits: _memoryHits,
        diskHits: _diskHits,
        misses: _misses,
        diskErrors: _files?.errors ?? 0,
      );

  void _ensureOpen() {
    if (_closed) throw StateError('Cache has stopped.');
  }

  _Key _key(String scope, String key) {
    _ensureOpen();
    return (scope: _hash(scope), key: _hash(key));
  }

  int _lifetime(Duration? value) {
    final ms = (value ?? _config.defaultTtl).inMilliseconds;
    if (ms < 1) throw ArgumentError.value(value, 'ttl');
    return ms;
  }

  // Order file operations and invalidations, never user-provided loaders.
  Future<T> _ordered<T>(Future<T> Function() work) {
    final result = _tail.then((_) => work());
    _tail = result.then<void>((_) {}, onError: (Object _) {});
    return result;
  }

  void _check(_Key key, _Ticket ticket) {
    if (!identical(_tickets[key], ticket)) {
      throw CacheInvalidated(abandoned: ticket.abandoned);
    }
  }

  Future<T> _readGuard<T>(_Key key, Future<T> Function(_Ticket) read) async {
    final ticket = _tickets.putIfAbsent(key, _Ticket.new);
    ticket.readers++;
    try {
      final result = await read(ticket);
      _check(key, ticket);
      return result;
    } catch (_) {
      _check(key, ticket);
      rethrow;
    } finally {
      if (--ticket.readers == 0 && identical(_tickets[key], ticket)) {
        _tickets.remove(key);
      }
    }
  }

  /// Returns an independent byte array or null. Does not invoke a loader.
  Future<Uint8List?> get(String scope, String key) {
    final id = _key(scope, key);
    return _readGuard(id, (ticket) async {
      final data = await _read(id, ticket, _pressure);
      return data == null ? null : Uint8List.fromList(data);
    });
  }

  Future<Uint8List> getOrLoad(
      String scope, String key, Future<List<int>> Function() load,
      {Duration? ttl, void Function(void Function() abandon)? registerAbort}) {
    final id = _key(scope, key);
    final ms = _lifetime(ttl);
    return _readGuard(id, (ticket) async {
      final shared = ticket.loading;
      if (shared != null) {
        final followers = ticket.followers ??= Completer<Uint8List>();
        return Uint8List.fromList(await Future.any([shared, followers.future]));
      }
      registerAbort?.call(() {
        if (!identical(_tickets[id], ticket)) return;
        _tickets.remove(id);
        ticket.abandoned = true;
        ticket.followers
            ?.completeError(const CacheInvalidated(abandoned: true));
      });
      _check(id, ticket);
      final result = ticket.loading = _load(id, ticket, load, ms, _pressure);
      return Uint8List.fromList(await result);
    });
  }

  Future<Uint8List> _load(_Key id, _Ticket ticket,
      Future<List<int>> Function() load, int ttl, int pressure) async {
    final cached = await _read(id, ticket, pressure);
    _check(id, ticket);
    if (cached != null) return cached;
    final incoming = await load();
    _check(id, ticket);
    final data = _copy(incoming);
    await _write(id, data, ttl, pressure);
    return data;
  }

  Uint8List? _hit(_Key id) {
    final entry = _forget(id);
    if (entry == null || entry.expires <= _now) return null;
    _remember(id, entry);
    _files?.touch(id);
    _memoryHits++;
    return entry.data;
  }

  Future<Uint8List?> _read(_Key id, _Ticket ticket, int pressure) {
    // A hot avatar should not wait for an unrelated disk prefetch.
    final hot = _hit(id);
    if (hot != null) return Future.value(hot);
    return _ordered(() async {
      _check(id, ticket);
      final previousWrite = _hit(id);
      if (previousWrite != null) return previousWrite;
      final hit = await _files?.get(id);
      _check(id, ticket);
      if (hit == null || hit.expires <= _now) {
        _misses++;
        return null;
      }
      if (_pressure == pressure) _remember(id, hit);
      _diskHits++;
      return hit.data;
    });
  }

  Future<void> put(String scope, String key, List<int> data, {Duration? ttl}) {
    final id = _key(scope, key);
    final ms = _lifetime(ttl);
    final bytes = _copy(data);
    _tickets.remove(id);
    _forget(id);
    return _write(id, bytes, ms, _pressure);
  }

  Future<void> _write(_Key id, Uint8List bytes, int ttl, int pressure) {
    final stamp = _writes[id] = Object();
    return _ordered(() async {
      if (!identical(stamp, _writes[id])) return;
      try {
        final entry = (data: bytes, expires: _now + ttl);
        await _files?.put(id, entry);
        if (!_closed &&
            identical(stamp, _writes[id]) &&
            _pressure == pressure &&
            entry.expires > _now) {
          _remember(id, entry);
        }
      } finally {
        if (identical(stamp, _writes[id])) _writes.remove(id);
      }
    });
  }

  _Entry? _forget(_Key id) {
    final old = _memory.remove(id);
    if (old != null) _bytes -= old.data.length;
    return old;
  }

  void _remember(_Key id, _Entry entry) {
    _forget(id);
    if (_limit == 0 || entry.data.length > _limit) return;
    _memory[id] = entry;
    _bytes += entry.data.length;
    if (_bytes > _limit || _memory.length > _config.maxEntries) {
      final now = _now;
      for (final key
          in _memory.keys.where((k) => _memory[k]!.expires <= now).toList()) {
        _forget(key);
      }
    }
    while (_bytes > _limit || _memory.length > _config.maxEntries) {
      _forget(_memory.keys.first);
    }
  }

  /// Immediate pressure relief. Loads already in flight do not repopulate
  /// memory. The disk tier is independent and remains readable.
  void trimMemory({int targetBytes = 0}) {
    _ensureOpen();
    RangeError.checkNotNegative(targetBytes, 'targetBytes');
    _pressure++;
    while (_memory.isNotEmpty && (_bytes > targetBytes || targetBytes == 0)) {
      _forget(_memory.keys.first);
    }
  }

  Future<void> remove(String scope, String key) {
    final id = _key(scope, key);
    return _clearWhere(id);
  }

  Future<void> clearScope(String scope) {
    _ensureOpen();
    return _clearWhere((scope: _hash(scope), key: null));
  }

  Future<void> clear() {
    _ensureOpen();
    return _clearWhere((scope: null, key: null));
  }

  Future<void> _clearWhere(_Purge filter) {
    bool matches(_Key id) =>
        (filter.scope == null || filter.scope == id.scope) &&
        (filter.key == null || filter.key == id.key);
    _tickets.removeWhere((id, _) => matches(id));
    _writes.removeWhere((id, _) => matches(id));
    for (final id in _memory.keys.where(matches).toList()) {
      _forget(id);
    }
    return _ordered(() async {
      await _files?.clearWhere(filter);
    });
  }

  Future<void> _close() async {
    _closed = true;
    _tickets.clear();
    _memory.clear();
    _bytes = 0;
    await _tail;
    _files?.detach();
  }
}
