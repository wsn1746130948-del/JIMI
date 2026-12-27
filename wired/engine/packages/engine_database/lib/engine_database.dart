/// Host-scoped, versioned SQLite records for non-sensitive application data.
library;

import 'dart:async';
import 'dart:convert';

import 'package:engine_core/engine_core.dart';
import 'package:flutter/foundation.dart' show compute;
import 'package:flutter/services.dart';

/// Optional transport for another platform. The Android channel is the default.
typedef RecordTransport =
    Future<Object?> Function(String method, Map<String, Object?> arguments);

const _channel = MethodChannel('dev.wired.database/records');

Future<Object?> _android(String method, Map<String, Object?> arguments) =>
    _channel.invokeMethod<Object?>(method, arguments);

final class DatabaseModule extends EngineModule {
  DatabaseModule({this.transport});
  final RecordTransport? transport;
  RecordDatabase? _service;

  @override
  String get id => 'engine_database';
  @override
  Version get version => Version(0, 1, 0);
  @override
  VersionConstraint get supportedCore => VersionConstraint.parse('^0.1.0');

  @override
  void start(EngineContext context) {
    _service = RecordDatabase._(transport ?? _android);
    context.provide<RecordDatabase>(_service!);
  }

  @override
  Future<void> stop() async {
    final previous = _service;
    _service = null;
    await previous?._close();
  }
}

void _key(String value) {
  if (value.length > 256 ||
      value.trim().isEmpty ||
      value.contains('\u0000') ||
      value.runes.any((r) => r == 0xfffd || (r >= 0xd800 && r <= 0xdfff))) {
    throw ArgumentError('Expected a nonempty key of up to 256 UTF-16 units');
  }
}

/// Use an opaque ID and a stable order. Updates with lower revisions are
/// ignored. Supply a larger revision when changing an existing record.
final class StoredRecord {
  const StoredRecord({
    required this.id,
    required this.order,
    required this.data,
    this.revision = 0,
  });
  final String id;
  final int order;
  final int revision;
  final Map<String, Object?> data;

  static StoredRecord _decode(Object? value) {
    final row = value as Map;
    return StoredRecord(
      id: row['id'] as String,
      order: row['order'] as int,
      revision: row['revision'] as int,
      data: Map.unmodifiable(jsonDecode(row['data'] as String) as Map),
    );
  }
}

/// Opaque continuation for the same engine run, account and collection.
final class RecordCursor {
  RecordCursor._(this._scope, StoredRecord last)
    : _order = last.order,
      _id = last.id;
  final RecordScope _scope;
  final int _order;
  final String _id;
}

final class RecordPage {
  RecordPage._(this.records, this.next);
  final List<StoredRecord> records;
  final RecordCursor? next;
}

typedef _Reply = ({List<StoredRecord> records, bool more});

List<StoredRecord> _decodeRows(List rows) =>
    List<StoredRecord>.unmodifiable(rows.map(StoredRecord._decode));

// Keep simple lookups local. Large batches share a single background decode,
// inside the serial barrier, so heavy reads cannot start an isolate per row.
Future<_Reply> _decodeRead(String method, Object? result) async {
  final body = method == 'page' ? result as Map : null;
  final List rows =
      body == null ? [if (result != null) result] : body['records'] as List;
  var units = 0;
  for (final row in rows) {
    units += ((row as Map)['data'] as String).length;
    if (units >= 64 * 1024) break;
  }
  final records =
      units < 64 * 1024
          ? _decodeRows(rows)
          : await compute(
            _decodeRows,
            rows,
            debugLabel: 'wired.records.decode',
          );
  return (records: records, more: body?['more'] == true);
}

/// One instance per running engine. No file is opened until first use.
final class RecordDatabase {
  RecordDatabase._(this._transport);
  static int _last = 0;
  final int _session = ++_last;
  final RecordTransport _transport;
  final _accounts = <String, Object>{};
  // A new login can enqueue work before an earlier purge returns. Capture its
  // outcome at admission, even if a second purge is requested in the interim.
  final _purges = <String, Future<bool>>{};
  bool _closed = false, _started = false;
  int _pending = 0;
  Future<void> _barrier = Future.value();

  RecordScope scope(String account, String collection) {
    _checkOpen();
    _key(account);
    _key(collection);
    return RecordScope._(
      this,
      account,
      collection,
      _accounts.putIfAbsent(account, Object.new),
    );
  }

  void _checkOpen() {
    if (_closed) throw StateError('Record database stopped');
  }

  /// Revoke views and outstanding reads on logout without deleting history.
  /// Accepted writes still drain in order. New scopes require host consent.
  void releaseAccount(String account) {
    _checkOpen();
    _key(account);
    _accounts.remove(account);
  }

  /// Reject old account handles immediately. New calls are ordered after the
  /// delete. On failure the caller should retry before reusing this account.
  Future<int> clearAccount(String account) async {
    releaseAccount(account);
    final gate = Completer<bool>();
    _purges[account] = gate.future;
    try {
      final count = await _call('clearAccount', {'account': account}) as int;
      gate.complete(true);
      if (identical(_purges[account], gate.future)) _purges.remove(account);
      return count;
    } catch (_) {
      gate.complete(false);
      rethrow;
    }
  }

  Future<Object?> _call(
    String operation,
    Map<String, Object?> arguments, {
    void Function()? beforeRead,
  }) {
    _checkOpen();
    // Reserve one additional position for a purge after accepted writes.
    if (_pending >= (operation == 'clearAccount' ? 33 : 32)) {
      throw StateError('Record queue is full');
    }
    _started = true;
    _pending++;
    final gate =
        operation == 'clearAccount' ? null : _purges[arguments['account']];
    final result = _barrier.then((_) async {
      if (gate != null && !await gate) {
        throw StateError(
          'Account clear failed. Retry before accessing records.',
        );
      }
      beforeRead?.call();
      final response = await _transport(operation, {
        'session': _session,
        ...arguments,
      });
      if (beforeRead == null) return response;
      beforeRead();
      return _decodeRead(operation, response);
    });
    _barrier = result.then<void>((_) {}, onError: (Object _) {}).whenComplete(
      () {
        _pending--;
      },
    );
    return result;
  }

  Future<void> _close() async {
    _closed = true;
    _accounts.clear();
    _purges.clear();
    await _barrier;
    if (_started) {
      try {
        await _transport('close', {'session': _session});
      } on MissingPluginException {
        // A host without the native plugin already rejected the first call.
        // There is no platform session to close on this host.
      }
    }
  }
}

/// An immutable handle for one account and collection.
final class RecordScope {
  RecordScope._(this._db, this._account, this._collection, this._identity);
  final RecordDatabase _db;
  final String _account, _collection;
  final Object _identity;

  void _checkCurrent() {
    if (!identical(_db._accounts[_account], _identity)) {
      throw StateError('Record scope expired');
    }
  }

  Future<Object?> _call(
    String operation, [
    Map<String, Object?> params = const {},
  ]) async {
    _checkCurrent();
    final reading = operation == 'get' || operation == 'page';
    final value = await _db._call(operation, {
      'account': _account,
      'collection': _collection,
      ...params,
    }, beforeRead: reading ? _checkCurrent : null);
    if (reading) _checkCurrent();
    return value;
  }

  /// Returns the count of changed records. Equal revisions with different
  /// payloads use the last accepted write. The whole batch is atomic.
  Future<int> upsert(Iterable<StoredRecord> rows) async {
    _checkCurrent();
    final batch = <Map<String, Object?>>[];
    int bytes = 0;
    for (final row in rows) {
      if (batch.length >= 100 || row.revision < 0) {
        throw ArgumentError('At most 100 records with nonnegative revisions');
      }
      _key(row.id);
      final encoded = jsonEncode(row.data);
      final size = utf8.encode(encoded).length;
      bytes += size;
      if (size > 128 * 1024 || bytes > 512 * 1024) {
        throw ArgumentError('Record or batch too large');
      }
      batch.add({
        'id': row.id,
        'order': row.order,
        'revision': row.revision,
        'data': encoded,
      });
    }
    if (batch.isEmpty) return 0;
    return await _call('upsert', {'records': batch}) as int;
  }

  Future<StoredRecord?> get(String id) async {
    _key(id);
    final result = await _call('get', {'id': id}) as _Reply;
    return result.records.firstOrNull;
  }

  /// Reads order DESC, id DESC. Keep sort keys stable during pagination.
  /// The byte budget may shorten a page, so check [RecordPage.next].
  Future<RecordPage> page({int limit = 30, RecordCursor? after}) async {
    RangeError.checkValueInInterval(limit, 1, 100, 'limit');
    if (after != null &&
        (after._scope._identity != _identity ||
            after._scope._collection != _collection)) {
      throw ArgumentError('Cursor belongs to another scope');
    }
    final result =
        await _call('page', {
              'limit': limit,
              if (after != null)
                'after': {'order': after._order, 'id': after._id},
            })
            as _Reply;
    final items = result.records;
    return RecordPage._(
      items,
      result.more ? RecordCursor._(this, items.last) : null,
    );
  }

  Future<bool> delete(String id) async {
    _key(id);
    return await _call('delete', {'id': id}) == 1;
  }

  Future<int> clear() async => await _call('clear') as int;
}
