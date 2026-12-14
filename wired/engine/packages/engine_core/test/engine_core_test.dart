import 'dart:async';

import 'package:engine_core/engine_core.dart';
import 'package:test/test.dart';

class _Module extends EngineModule {
  _Module(
    this.id, {
    this.dependencies = const {},
    VersionConstraint? supportedCore,
    this.onStart,
    this.onStop,
  }) : supportedCore = supportedCore ?? VersionConstraint.any;

  @override
  final String id;
  @override
  final Map<String, VersionConstraint> dependencies;
  @override
  final VersionConstraint supportedCore;
  @override
  Version get version => Version(1, 2, 3);

  final FutureOr<void> Function(EngineContext)? onStart;
  final FutureOr<void> Function()? onStop;

  @override
  FutureOr<void> start(EngineContext context) => onStart?.call(context);
  @override
  FutureOr<void> stop() => onStop?.call();
}

abstract interface class _Counter {
  int get count;
}

class _FixedCounter implements _Counter {
  @override
  final int count;
  _FixedCounter(this.count);
}

Matcher engineError(String part) => throwsA(
      isA<EngineException>()
          .having((error) => error.message, 'message', contains(part)),
    );

void main() {
  final compatible = VersionConstraint.parse('^1.2.0');

  test('empty core starts, stops and restarts without any UI package',
      () async {
    final engine = EngineCore();
    await engine.start();
    await engine.start();
    expect(engine.state, EngineState.running);
    expect(() => engine.service<_Counter>(),
        engineError('No service registered for _Counter'));
    await engine.stop();
    await engine.stop();
    expect(engine.state, EngineState.idle);
    await engine.start();
    expect(engine.state, EngineState.running);
    await engine.stop();
  });

  test('dependencies start once before consumers, shutdown runs in reverse',
      () async {
    final calls = <String>[];
    final engine = EngineCore();
    final counter = _FixedCounter(42);
    engine
      ..register(_Module('page',
          dependencies: {'a': compatible, 'b': compatible},
          onStart: (_) => calls.add('+page'),
          onStop: () => calls.add('-page')))
      ..register(_Module('b',
          dependencies: {'store': compatible},
          onStart: (ctx) {
            expect(ctx.service<_Counter>(), same(counter));
            calls.add('+b');
          },
          onStop: () => calls.add('-b')))
      ..register(_Module('a',
          dependencies: {'store': compatible},
          onStart: (ctx) {
            expect(ctx.service<_Counter>().count, 42);
            calls.add('+a');
          },
          onStop: () => calls.add('-a')))
      ..register(_Module('store',
          onStart: (ctx) {
            ctx.provide<_Counter>(counter);
            calls.add('+store');
          },
          onStop: () => calls.add('-store')));
    await engine.start();
    expect(engine.service<_Counter>(), same(counter));
    await engine.stop();
    expect(
        calls, ['+store', '+a', '+b', '+page', '-page', '-b', '-a', '-store']);
    expect(() => engine.service<_Counter>(), engineError('idle'));
  });

  test('duplicate module IDs are reported at registration', () {
    final engine = EngineCore()..register(_Module('store'));
    expect(() => engine.register(_Module('store')),
        engineError('Duplicate module "store"'));
  });

  test(
      'missing dependency is reported before starting any hook and can be repaired',
      () async {
    var started = false;
    final engine = EngineCore()
      ..register(_Module('independent', onStart: (_) {
        started = true;
      }))
      ..register(_Module('page', dependencies: {'store': compatible}));
    await expectLater(
        engine.start(), engineError('"page" is missing dependency "store"'));
    expect(started, isFalse);
    expect(engine.state, EngineState.idle);
    engine.register(_Module('store'));
    await engine.start();
    expect(started, isTrue);
    await engine.stop();
  });

  test('cycle reports its closed path', () async {
    final engine = EngineCore()
      ..register(_Module('root', dependencies: {'a': compatible}))
      ..register(_Module('a', dependencies: {'b': compatible}))
      ..register(_Module('b', dependencies: {'a': compatible}));
    await expectLater(engine.start(), engineError('a -> b -> a'));
    expect(engine.state, EngineState.idle);
  });

  test('module and engine versions are checked before startup', () async {
    final engine = EngineCore()
      ..register(_Module('store'))
      ..register(_Module('page',
          dependencies: {'store': VersionConstraint.parse('^2.0.0')}));
    await expectLater(engine.start(), engineError('found 1.2.3'));
    final newer = EngineCore()
      ..register(
          _Module('plugin', supportedCore: VersionConstraint.parse('^2.0.0')));
    await expectLater(newer.start(), engineError('requires engine_core'));
  });

  test(
      'failed initialization unwinds partial module and restores a retryable engine',
      () async {
    final calls = <String>[];
    var failing = true;
    final engine = EngineCore()
      ..register(_Module('store',
          onStart: (ctx) {
            ctx.provide<_Counter>(_FixedCounter(1));
            calls.add('+store');
          },
          onStop: () => calls.add('-store')))
      ..register(_Module('page',
          dependencies: {'store': compatible},
          onStart: (ctx) async {
            ctx.provide<String>('page');
            calls.add('+page');
            if (failing) throw StateError('cannot attach');
          },
          onStop: () => calls.add('-page')))
      ..register(_Module('later', onStart: (_) => calls.add('+later')));
    await expectLater(engine.start(),
        engineError('"page" failed to start: Bad state: cannot attach'));
    expect(calls, ['+store', '+page', '-page', '-store']);
    expect(engine.state, EngineState.idle);
    failing = false;
    await engine.start();
    expect(engine.service<String>(), 'page');
    expect(calls.last, '+later');
    await engine.stop();
  });

  test('startup and rollback exceptions survive and cleanup continues',
      () async {
    var stopped = false;
    final engine = EngineCore()
      ..register(_Module('provider', onStop: () {
        stopped = true;
      }))
      ..register(_Module('broken',
          onStart: (_) => throw StateError('setup error'),
          onStop: () => throw StateError('cleanup error')));
    await expectLater(
        engine.start(),
        throwsA(isA<EngineException>().having(
            (error) => error.message,
            'message',
            allOf(contains('setup error'), contains('cleanup error')))));
    expect(stopped, isTrue);
    expect(engine.state, EngineState.idle);
  });

  test(
      'failed stop still runs remaining hooks and releases service registrations',
      () async {
    var stopped = false;
    final engine = EngineCore()
      ..register(_Module('provider',
          onStart: (ctx) => ctx.provide<String>('value'),
          onStop: () {
            stopped = true;
          }))
      ..register(_Module('consumer',
          onStop: () => throw StateError('shutdown error')));
    await engine.start();
    await expectLater(
        engine.stop(), engineError('"consumer": Bad state: shutdown error'));
    expect(stopped, isTrue);
    await engine.start();
    expect(engine.service<String>(), 'value');
    await expectLater(engine.stop(), engineError('shutdown error'));
  });

  test(
      'overlapping lifecycle calls see an explicit state and no partial services',
      () async {
    final startGate = Completer<void>();
    final stopGate = Completer<void>();
    final engine = EngineCore()
      ..register(_Module('provider',
          onStart: (ctx) async {
            ctx.provide<String>('ready');
            await startGate.future;
          },
          onStop: () => stopGate.future));
    final start = engine.start();
    expect(engine.state, EngineState.starting);
    expect(() => engine.register(_Module('late')), engineError('starting'));
    expect(() => engine.service<String>(), engineError('starting'));
    await expectLater(engine.stop(), engineError('starting'));
    await expectLater(engine.start(), engineError('starting'));
    startGate.complete();
    await start;
    expect(engine.service<String>(), 'ready');
    final stop = engine.stop();
    expect(engine.state, EngineState.stopping);
    await expectLater(engine.start(), engineError('stopping'));
    await expectLater(engine.stop(), engineError('stopping'));
    expect(() => engine.service<String>(), engineError('stopping'));
    stopGate.complete();
    await stop;
  });

  test('startup context expires and two engines have separate registries',
      () async {
    late EngineContext stale;
    final first = EngineCore()
      ..register(_Module('provider', onStart: (ctx) {
        stale = ctx;
        ctx.provide<String>('first');
      }));
    final second = EngineCore()
      ..register(
          _Module('provider', onStart: (ctx) => ctx.provide<String>('second')));
    await first.start();
    await second.start();
    expect(() => stale.provide<int>(1), engineError('expired'));
    expect(() => stale.service<String>(), engineError('expired'));
    await first.stop();
    expect(second.service<String>(), 'second');
    await second.stop();
  });

  test('collision and undeclared service dependencies name their owners',
      () async {
    final provider =
        _Module('provider', onStart: (ctx) => ctx.provide<String>('a'));
    final duplicate = EngineCore()
      ..register(provider)
      ..register(_Module('other', onStart: (ctx) => ctx.provide<String>('b')));
    await expectLater(
        duplicate.start(), engineError('already provided by "provider"'));
    final missingEdge = EngineCore()
      ..register(provider)
      ..register(_Module('consumer', onStart: (ctx) {
        ctx.service<String>();
      }));
    await expectLater(
        missingEdge.start(), engineError('must declare dependency "provider"'));
  });
  test('register after stop invalidates the plan without reusing services',
      () async {
    var started = 0;
    final engine = EngineCore()
      ..register(_Module('store', onStart: (ctx) {
        ctx.provide<_Counter>(_FixedCounter(++started));
      }));
    await engine.start();
    final previous = engine.service<_Counter>();
    await engine.stop();
    engine.register(_Module('view', dependencies: {'bridge': compatible}));
    await expectLater(
        engine.start(), engineError('missing dependency "bridge"'));
    expect(started, 1,
        reason: 'check the new plan before activating the store');
    engine.register(_Module('bridge',
        dependencies: {'store': compatible},
        onStart: (ctx) => ctx.provide<int>(ctx.service<_Counter>().count)));
    await engine.start();
    expect(engine.service<int>(), 2);
    expect(engine.service<_Counter>(), isNot(same(previous)));
    await engine.stop();
    await engine.start();
    expect(engine.service<int>(), 3);
    await engine.stop();
  });

  test(
      'synchronous hooks expire immediately and do not enqueue a task per module',
      () async {
    var tasks = 0;
    late EngineContext saved;
    final engine = EngineCore();
    for (var i = 0; i < 64; ++i) {
      engine.register(_Module('sync$i', onStart: (context) {
        saved = context;
      }));
    }
    await runZoned(() async {
      final start = engine.start();
      expect(() => saved.provide<int>(0), engineError('expired'));
      expect(engine.state, EngineState.starting);
      await start;
      final stop = engine.stop();
      expect(engine.state, EngineState.stopping);
      await stop;
    }, zoneSpecification: ZoneSpecification(
      scheduleMicrotask: (self, parent, zone, callback) {
        tasks++;
        parent.scheduleMicrotask(zone, callback);
      },
    ));
    expect(tasks, lessThan(10),
        reason: 'a fixed number, independent of 64 hooks');
  });

  test('deep dependency graphs do not consume the Dart call stack', () async {
    final engine = EngineCore();
    const count = 16000;
    int active = 0;
    for (var i = count - 1; i >= 0; --i) {
      engine.register(_Module('part$i',
          dependencies: i == 0 ? const {} : {'part${i - 1}': compatible},
          onStart: (_) {
        if (active++ != i) throw StateError('order $i');
      }, onStop: () {
        if (--active != i) throw StateError('unwind $i');
      }));
    }
    await engine.start();
    expect(active, count);
    await engine.stop();
    expect(active, 0);
  });

  test('async rollback of cached order skips unacquired later modules',
      () async {
    final calls = <String>[];
    var fail = false;
    final gate = Completer<void>();
    final engine = EngineCore()
      ..register(_Module('first', onStop: () => calls.add('first')))
      ..register(_Module('middle', onStart: (_) {
        if (fail) throw StateError('failed again');
      }, onStop: () async {
        calls.add('middle');
        if (fail) await gate.future;
      }))
      ..register(_Module('last', onStop: () => calls.add('last')));
    await engine.start();
    await engine.stop();
    calls.clear();
    fail = true;
    final checked = expectLater(engine.start(), engineError('failed again'));
    await Future<void>.delayed(Duration.zero);
    expect(calls, ['middle']);
    expect(engine.state, EngineState.stopping);
    gate.complete();
    await checked;
    expect(calls, ['middle', 'first']);
    expect(engine.state, EngineState.idle);
  });
}
