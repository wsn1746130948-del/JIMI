import 'dart:async';
import 'dart:collection';
import 'dart:isolate';

import 'package:engine_core/engine_core.dart';
import 'package:engine_database/engine_database.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

const entry = StoredRecord(id: 'id', order: 5, data: {'count': 1});
const row = {'id': 'id', 'order': 5, 'revision': 2, 'data': '{"title":"预览"}'};

// Make the isolate that decodes the page observable without a wall-clock test.
class _ProbeRow extends MapBase<String, Object> {
  _ProbeRow(this.padding);
  final String padding;

  @override
  Object? operator [](Object? key) =>
      key == 'data'
          ? '{"decoder":${Isolate.current.hashCode},"padding":"$padding"}'
          : row[key];
  @override
  Iterable<String> get keys => row.keys;
  @override
  void operator []=(String key, Object value) => throw UnsupportedError('read');
  @override
  void clear() => throw UnsupportedError('read');
  @override
  Object? remove(Object? key) => throw UnsupportedError('read');
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('dev.wired.database/records');
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  late EngineCore engine;
  late RecordDatabase db;
  late RecordScope scope;
  late List<MethodCall> calls;
  late Future<Object?> Function(MethodCall) handle;
  setUp(() async {
    calls = [];
    handle =
        (call) async => switch (call.method) {
          'get' => row,
          'page' => {
            'records': [row],
            'more': call.arguments['after'] == null,
          },
          'close' => null,
          _ => 1,
        };
    messenger.setMockMethodCallHandler(channel, (call) {
      calls.add(call);
      return handle(call);
    });
    engine = EngineCore()..register(DatabaseModule());
    await engine.start();
    db = engine.service<RecordDatabase>();
    scope = db.scope('demo', 'preview');
  });
  tearDown(() async {
    await engine.stop();
    messenger.setMockMethodCallHandler(channel, null);
  });

  test(
    'register, scope and empty writes need no platform activation',
    () async {
      expect(await scope.upsert([]), 0);
      expect(db, same(engine.service<RecordDatabase>()));
      await engine.stop();
      expect(calls, isEmpty);
      expect(() => db.scope('other', 'preview'), throwsStateError);
    },
  );

  test(
    'large responses decode off the host isolate; small reads stay local',
    () async {
      final engine =
          EngineCore()..register(
            DatabaseModule(
              transport: (method, args) async {
                if (method == 'page') {
                  return {
                    'records': [_ProbeRow('a' * 40000), _ProbeRow('b' * 40000)],
                    'more': false,
                  };
                }
                if (method == 'get') {
                  return _ProbeRow(args['id'] == 'short' ? 'x' : 'y' * 80000);
                }
                return null;
              },
            ),
          );
      await engine.start();
      try {
        final records = engine.service<RecordDatabase>().scope('staff', 'lab');
        final here = Isolate.current.hashCode;
        expect((await records.get('short'))!.data['decoder'], here);
        expect((await records.get('long'))!.data['decoder'], isNot(here));
        final page = await records.page();
        expect(page.records.first.data['decoder'], isNot(here));
        expect(
          page.records.last.data['decoder'],
          page.records.first.data['decoder'],
        );
        expect(page.records.last.data['padding'], 'b' * 40000);
      } finally {
        await engine.stop();
      }
    },
  );

  test('absent native plugin fails on access but allows shutdown', () async {
    messenger.setMockMethodCallHandler(channel, null);
    await expectLater(
      scope.get('record'),
      throwsA(isA<MissingPluginException>()),
    );
    await engine.stop();
    expect(engine.state, EngineState.idle);
  });

  test(
    'channel payload and order cursor round trip, metadata stays separate',
    () async {
      final body = <String, Object?>{'count': 1};
      final write = scope.upsert([
        StoredRecord(id: 'id', order: 5, data: body, revision: 2),
      ]);
      body['count'] = 8;
      expect(await write, 1);
      final args = calls.single.arguments as Map;
      expect(args['account'], 'demo');
      expect(args['collection'], 'preview');
      expect(args['records'].single['data'], '{"count":1}');
      expect(args['records'].single['revision'], 2);
      expect((await scope.get('id'))!.data, {'title': '预览'});
      final first = await scope.page(limit: 1);
      expect(first.records.single.revision, 2);
      expect(first.next, isNotNull);
      final next = await db.scope('demo', 'preview').page(after: first.next);
      expect(next.next, isNull);
      expect(calls.last.arguments['after'], {'id': 'id', 'order': 5});
      expect(await scope.delete('id'), isTrue);
      expect(await scope.clear(), 1);
      expect(calls.map((c) => c.method), [
        'upsert',
        'get',
        'page',
        'page',
        'delete',
        'clear',
      ]);
    },
  );

  test(
    'invalid, oversized and non-JSON batches fail before dispatch',
    () async {
      expect(() => db.scope('', 'preview'), throwsArgumentError);
      expect(() => db.scope('demo', 'x\u0000y'), throwsArgumentError);
      await expectLater(scope.page(limit: 0), throwsRangeError);
      await expectLater(scope.page(limit: 101), throwsRangeError);
      await expectLater(
        scope.upsert([
          entry,
          const StoredRecord(id: 'x', order: 0, revision: -1, data: {}),
        ]),
        throwsArgumentError,
      );
      await expectLater(
        scope.upsert(List.filled(101, entry)),
        throwsArgumentError,
      );
      await expectLater(
        scope.upsert([
          StoredRecord(id: 'x', order: 0, data: {'v': '字' * 50000}),
        ]),
        throwsArgumentError,
      );
      await expectLater(
        scope.upsert(
          List.filled(
            6,
            StoredRecord(id: 'x', order: 0, data: {'v': 'x' * 100000}),
          ),
        ),
        throwsArgumentError,
      );
      await expectLater(
        scope.upsert([
          StoredRecord(id: 'x', order: 0, data: {'v': double.nan}),
        ]),
        throwsA(isA<Error>()),
      );
      expect(calls, isEmpty);
    },
  );

  test(
    'a clear invalidates old handles and late reads, including a later login to the same account',
    () async {
      final oldCursor = (await scope.page()).next;
      await expectLater(
        db.scope('other', 'preview').page(after: oldCursor),
        throwsArgumentError,
      );
      await expectLater(
        db.scope('demo', 'another').page(after: oldCursor),
        throwsArgumentError,
      );
      final started = Completer<void>();
      final gate = Completer<void>();
      handle = (call) async {
        if (call.method == 'get') {
          started.complete();
          await gate.future;
          return row;
        }
        return 1;
      };
      final read = expectLater(scope.get('id'), throwsStateError);
      await started.future;
      final clear = db.clearAccount('demo');
      final again = db.scope('demo', 'preview');
      final fresh = again.upsert([entry]);
      gate.complete();
      await read;
      expect(await clear, 1);
      expect(await fresh, 1);
      await expectLater(scope.upsert([entry]), throwsStateError);
      await expectLater(again.page(after: oldCursor), throwsArgumentError);
      expect(calls.map((c) => c.method), [
        'page',
        'get',
        'clearAccount',
        'upsert',
      ]);
    },
  );

  test(
    'failed purge blocks queued and future access until successful retry',
    () async {
      final wait = Completer<void>();
      var failed = false;
      handle = (call) async {
        if (call.method == 'get') return row;
        if (call.method == 'clearAccount' && !failed) {
          await wait.future;
          failed = true;
          throw PlatformException(code: 'full');
        }
        return 1;
      };
      final purge = expectLater(
        db.clearAccount('demo'),
        throwsA(isA<PlatformException>()),
      );
      final same = db.scope('demo', 'preview');
      final denied = expectLater(same.get('id'), throwsStateError);
      final deniedWrite = expectLater(same.upsert([entry]), throwsStateError);
      wait.complete();
      await Future.wait([purge, denied, deniedWrite]);
      await expectLater(
        db.scope('demo', 'preview').get('id'),
        throwsStateError,
      );
      expect(calls.map((c) => c.method), ['clearAccount']);
      expect(await db.scope('other', 'preview').get('id'), isNotNull);
      await db.clearAccount('demo');
      expect(await db.scope('demo', 'preview').upsert([entry]), 1);
    },
  );

  test(
    'revoked queued reads skip dispatch but accepted writes drain',
    () async {
      final wait = Completer<void>();
      handle = (call) async {
        await wait.future;
        if (call.method == 'get') return row;
        return 1;
      };
      final accepted = scope.upsert([entry]);
      final read = expectLater(scope.get('id'), throwsStateError);
      db.releaseAccount('demo');
      wait.complete();
      expect(await accepted, 1);
      await read;
      expect(calls.map((c) => c.method), ['upsert']);
    },
  );

  test(
    'malformed UTF-16 identifiers cannot alias across the platform channel',
    () async {
      expect(() => db.scope('A\uD800', 'c'), throwsArgumentError);
      expect(() => db.scope('A', '\uDFFF'), throwsArgumentError);
      await expectLater(scope.get('id\uDBFF'), throwsArgumentError);
      expect(calls, isEmpty);
      expect(await db.scope('a🛰', 'items').get('ok'), isNotNull);
    },
  );

  test('release revokes one account without deleting its history', () async {
    final other = db.scope('other', 'preview');
    db.releaseAccount('demo');
    await expectLater(scope.get('id'), throwsStateError);
    expect(calls, isEmpty);
    expect((await other.get('id'))!.revision, 2);
    expect((await db.scope('demo', 'preview').get('id'))!.revision, 2);
    expect(calls.map((c) => c.method), ['get', 'get']);
  });

  test('clear has reserved capacity after a burst of writes', () async {
    final writes = List.generate(32, (_) => scope.upsert([entry]));
    final clear = db.clearAccount('demo');
    await expectLater(scope.get('id'), throwsStateError);
    await Future.wait(writes);
    expect(await clear, 1);
    expect(calls.last.method, 'clearAccount');
  });

  test(
    'platform exception reaches caller and later operations still run',
    () async {
      handle = (call) async {
        if (call.method == 'upsert') throw PlatformException(code: 'records');
        return null;
      };
      await expectLater(
        scope.upsert([entry]),
        throwsA(isA<PlatformException>()),
      );
      expect(await scope.get('unknown'), isNull);
    },
  );

  test(
    'queue backpressure preserves accepted operations and closes in order',
    () async {
      final writes = List.generate(32, (_) => scope.upsert([entry]));
      await expectLater(scope.upsert([entry]), throwsStateError);
      final stopped = engine.stop();
      expect(await Future.wait(writes), List.filled(32, 1));
      await stopped;
      expect(calls.where((c) => c.method == 'upsert'), hasLength(32));
      expect(calls.last.method, 'close');
      final previous = calls.last.arguments['session'];
      await engine.start();
      final current = engine.service<RecordDatabase>().scope('demo', 'preview');
      await expectLater(scope.get('id'), throwsStateError);
      await current.get('id');
      expect(calls.last.arguments['session'], isNot(previous));
    },
  );
}
