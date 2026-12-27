part of '../engine_cache.dart';

typedef _DiskEntry = ({File file, int size, int expires});

/// A small immutable file per resource, with a SHA-256 corruption check.
/// Bind the opaque filename to its contents so copying bytes across accounts
/// does not create a valid cache hit. This is not encryption or authentication.
Future<List<int>> _checkBytes(String name, Uint8List bytes) {
  List<int> digest() => sha256.convert([
        ...ascii.encode(name),
        ...sha256.convert(bytes).bytes,
      ]).bytes;
  if (bytes.length >= 64 * 1024) return Isolate.run(digest);
  return Future.value(digest());
}

final class _FileTier {
  _FileTier(this._config)
      : _root = Directory.fromUri(
            _config.directory!.absolute.uri.resolve('wired-cache-v1'));

  final CacheModule _config;
  final Directory _root;
  static final _managed =
      RegExp(r'^([a-f0-9]{64})_([a-f0-9]{64})_(-?[0-9]{1,18})\.(wc|part)$');
  static const _checkSize = 32;
  final _index = LinkedHashMap<_Key, _DiskEntry>();
  // A failed replacement must not expose the old file on I/O recovery.
  final _pending = <_Purge>{};
  bool _quarantined = false;
  static const _all = (scope: null, key: null);
  bool _loaded = false;
  int size = 0, errors = 0;
  int get length => _index.length;
  int get _now => _config._now().millisecondsSinceEpoch;

  void detach() {
    _index.clear();
    size = 0;
    _loaded = false;
  }

  void touch(_Key key) {
    final value = _index.remove(key);
    if (value != null) _index[key] = value;
  }

  Future<void> _ensureRoot() async {
    final type = await FileSystemEntity.type(_root.path, followLinks: false);
    if (type == FileSystemEntityType.notFound) {
      detach();
      await _root.create(recursive: true);
    } else if (type != FileSystemEntityType.directory) {
      throw const FileSystemException('Expected a private cache directory.');
    }
  }

  Future<void> _erase(File file) async {
    final type = await FileSystemEntity.type(file.path, followLinks: false);
    if (type == FileSystemEntityType.notFound) return;
    if (type != FileSystemEntityType.file) {
      throw const FileSystemException('Unexpected file type in cache.');
    }
    await file.delete();
  }

  Future<void> _drop(_Key key) async {
    final old = _index[key];
    if (old != null) {
      await _erase(old.file);
      _index.remove(key);
      size -= old.size;
    }
  }

  Future<void> _budget(int incoming, int count) async {
    while (_index.isNotEmpty &&
        (size + incoming > _config.diskBytes ||
            length + count > _config.maxEntries)) {
      await _drop(_index.keys.first);
    }
  }

  // Rebuild the LRU index on first file access, never in the engine startup
  // hook. The filename carries expiry so a restart need not read all payloads.
  Future<void> _open() async {
    await _ensureRoot();
    if (_quarantined) throw const FileSystemException('Cache awaiting reset.');
    if (_pending.isNotEmpty) await _reconcile();
    if (_loaded) return;
    detach();
    final listing = <({_Key key, _DiskEntry entry, int modified})>[];
    await for (final entity in _root.list(followLinks: false)) {
      if (entity is! File) continue;
      final match = _managed.firstMatch(entity.uri.pathSegments.last);
      if (match == null) continue;
      final expires = int.parse(match[3]!);
      final info = await entity.stat();
      if (match[4] == 'part' ||
          expires <= _now ||
          info.size < _checkSize ||
          info.size > _config.diskBytes) {
        await _erase(entity);
        continue;
      }
      listing.add((
        key: (scope: match[1]!, key: match[2]!),
        entry: (file: entity, size: info.size, expires: expires),
        modified: info.modified.microsecondsSinceEpoch,
      ));
    }
    listing.sort((a, b) => a.modified.compareTo(b.modified));
    for (final row in listing) {
      if (_index.containsKey(row.key)) await _drop(row.key);
      _index[row.key] = row.entry;
      size += row.entry.size;
    }
    await _budget(0, 0);
    _loaded = true;
  }

  Future<_Entry?> get(_Key key) async {
    try {
      await _open();
      final hit = _index[key];
      if (hit == null) return null;
      if (hit.expires <= _now) {
        await _drop(key);
        return null;
      }
      final file = hit.file;
      if (await FileSystemEntity.type(file.path, followLinks: false) !=
          FileSystemEntityType.file) {
        await _drop(key);
        return null;
      }
      final handle = await file.open();
      final Uint8List contents;
      try {
        // Bound reads even if the file grew unexpectedly since indexing.
        contents = await handle.read(hit.size + 1);
      } finally {
        await handle.close();
      }
      if (contents.length != hit.size) {
        errors++;
        await _drop(key);
        return null;
      }
      final data = Uint8List.sublistView(contents, _checkSize);
      final expected = await _checkBytes(file.uri.pathSegments.last, data);
      for (var i = 0; i < _checkSize; i++) {
        if (expected[i] != contents[i]) {
          errors++;
          await _drop(key);
          return null;
        }
      }
      touch(key);
      await file.setLastModified(_config._now());
      return (data: data, expires: hit.expires);
    } on FileSystemException {
      errors++;
      return null;
    }
  }

  Future<void> put(_Key key, _Entry value) async {
    File? staging;
    try {
      await _open();
      await _drop(key);
      final required = value.data.length + _checkSize;
      if (required > _config.diskBytes || value.expires <= _now) return;
      for (final stale
          in _index.keys.where((k) => _index[k]!.expires <= _now).toList()) {
        await _drop(stale);
      }
      await _budget(required, 1);
      final base = '${key.scope}_${key.key}_${value.expires}';
      final name = '$base.wc';
      final target = File.fromUri(_root.uri.resolve(name));
      final part = File.fromUri(_root.uri.resolve('$base.part'));
      final digest = await _checkBytes(name, value.data);
      await part.create(exclusive: true);
      staging = part;
      final handle = await part.open(mode: FileMode.writeOnly);
      try {
        await handle.writeFrom(digest);
        await handle.writeFrom(value.data);
      } finally {
        await handle.close();
      }
      await part.rename(target.path);
      staging = null;
      _index[key] = (file: target, size: required, expires: value.expires);
      size += required;
    } on FileSystemException {
      errors++;
      _rememberPurge(key);
      if (staging != null) {
        try {
          await _erase(staging);
        } on FileSystemException {
          errors++;
        }
      }
    }
  }

  void _rememberPurge(_Purge filter) {
    if (_quarantined || _pending.contains(_all)) return;
    if (filter.scope == null) {
      _pending.clear();
    } else if (filter.key == null) {
      _pending.removeWhere((p) => p.scope == filter.scope);
    } else if (_pending.contains((scope: filter.scope, key: null))) {
      return;
    }
    _pending.add(filter);
    // A broken volume must not grow a second, unbounded memory index.
    if (_pending.length > _config.maxEntries) {
      _pending.clear();
      _quarantined = true;
    }
  }

  Future<void> _reconcile() async {
    bool matches(_Key id) =>
        _pending.contains(_all) ||
        _pending.contains((scope: id.scope, key: null)) ||
        _pending.contains(id);
    // Scan only owned files, never follow links or recurse.
    await for (final entity in _root.list(followLinks: false)) {
      if (entity is! File) continue;
      final hit = _managed.firstMatch(entity.uri.pathSegments.last);
      if (hit != null && matches((scope: hit[1]!, key: hit[2]!))) {
        await _erase(entity);
      }
    }
    for (final key in _index.keys.where(matches).toList()) {
      size -= _index.remove(key)!.size;
    }
    if (_pending.contains(_all)) _quarantined = false;
    _pending.clear();
  }

  Future<void> clearWhere(_Purge filter) async {
    _rememberPurge(filter);
    if (_quarantined) {
      _pending
        ..clear()
        ..add(filter);
    }
    try {
      await _ensureRoot();
      await _reconcile();
    } on FileSystemException {
      errors++;
      throw const CacheCleanupException();
    }
  }
}
