import 'dart:async';

import 'package:engine_core/engine_core.dart';
import 'package:test/test.dart';

class _Part extends EngineModule {
  _Part(this.id, this.run, {this.requires = const {}, this.close, this.core});

  @override
  final String id;
  final Map<String, VersionConstraint> requires;
  final FutureOr<void> Function(EngineContext) run;
  final FutureOr<void> Function()? close;
  final VersionConstraint? core;
  @override
  Version get version => Version(1, 0, 0);
  @override
  VersionConstraint get supportedCore => core ?? VersionConstraint.any;
  @override
  Map<String, VersionConstraint> get dependencies => requires;
  @override
  FutureOr<void> start(EngineContext context) => run(context);
  @override
  FutureOr<void> stop() => close?.call();
}

void main() {
  final rejected = throwsA(isA<EngineException>());
  late EngineCore engine;
  late List<String> closed;
  setUp(() async {
    closed = [];
    engine = EngineCore()
      ..register(_Part('base', (ctx) => ctx.provide<String>('base'),
          close: () => closed.add('base')));
    await engine.start();
  });
  tearDown(() => engine.stop());

  test('one module instance cannot overwrite the service of another engine',
      () async {
    int starts = 0, stops = 0;
    final shared =
        _Part('shared', (ctx) => ctx.provide<int>(++starts), close: () {
      stops++;
    });
    final other = EngineCore()..register(shared);
    await engine.attach(shared);
    try {
      await expectLater(other.start(), rejected);
      expect(starts, 1);
      expect(stops, 0);
      expect(engine.service<int>(), 1);
      await engine.detach('shared');
      await other.start();
      expect(other.service<int>(), 2);
      await expectLater(engine.attach(shared), rejected);
      expect(stops, 1);
    } finally {
      await other.stop();
    }
  });

  test('failed hot attachment releases ownership after rollback', () async {
    var failOnce = true;
    final shared = _Part('retry', (ctx) {
      if (failOnce) {
        failOnce = false;
        throw StateError('not ready');
      }
      ctx.provide<int>(5);
    });
    await expectLater(engine.attach(shared), rejected);
    await engine.attach(shared);
    expect(engine.service<int>(), 5);
  });

  test('attach is atomic and serializes lifecycle edits', () async {
    final ready = Completer<void>();
    late EngineContext saved;
    final pending = engine.attach(_Part('new', (ctx) {
      saved = ctx;
      ctx.provide<int>(4);
      return ready.future;
    }));
    expect(engine.optional<int>(), isNull);
    expect(engine.service<String>(), 'base');
    expect(engine.moduleIds, ['base']);
    await expectLater(engine.detach('base'), rejected);
    await expectLater(engine.start(), rejected);
    await expectLater(engine.stop(), rejected);
    await expectLater(engine.attach(_Part('other', (_) {})), rejected);
    ready.complete();
    await pending;
    expect(engine.optional<int>(), 4);
    expect(() => saved.service<int>(), rejected);
    expect(engine.moduleIds, ['base', 'new']);
  });

  test('unload only leaves, replace a provider, preserve restart order',
      () async {
    await engine.attach(_Part(
        'extra', (ctx) => ctx.provide<int>(ctx.service<String>().length),
        requires: {'base': VersionConstraint.any},
        close: () => closed.add('extra')));
    await expectLater(engine.detach('base'), rejected);
    await engine.detach('extra');
    expect(engine.optional<int>(), isNull);
    await engine.attach(_Part('extra', (ctx) => ctx.provide<int>(8),
        close: () => closed.add('new')));
    await engine.stop();
    expect(closed, ['extra', 'new', 'base']);
    await engine.start();
    expect(engine.service<int>(), 8);
    expect(engine.moduleIds.length, 2);
  });

  test('unknown dependencies, bad versions and duplicates never start',
      () async {
    var starts = 0;
    for (final part in [
      _Part('base', (_) => starts++),
      _Part('bad', (_) => starts++,
          requires: {'missing': VersionConstraint.any}),
      _Part('bad', (_) => starts++, requires: {'base': Version(2, 0, 0)}),
      _Part('bad', (_) => starts++, core: Version(9, 0, 0)),
      _Part('self', (_) => starts++, requires: {'self': VersionConstraint.any}),
    ]) {
      await expectLater(engine.attach(part), rejected);
    }
    expect(starts, 0);
    expect(engine.service<String>(), 'base');
  });

  test('failed starts roll back staged bindings only', () async {
    await expectLater(
        engine.attach(_Part('collision', (c) {
          c.provide<int>(1);
          c.provide<String>('other');
        }, close: () => closed.add('collision'))),
        rejected);
    await expectLater(
        engine.attach(_Part('undeclared', (c) async {
          c.service<String>();
        }, close: () => throw StateError('cleanup'))),
        rejected);
    expect(engine.moduleIds, ['base']);
    expect(engine.optional<int>(), isNull);
    expect(engine.service<String>(), 'base');
    expect(closed, ['collision']);
  });

  test('bad cleanup cannot expose a dead provider', () async {
    await engine.attach(_Part('bad', (c) => c.provide<int>(2),
        close: () => throw StateError('close')));
    await expectLater(engine.detach('bad'), rejected);
    expect(engine.optional<int>(), isNull);
    await engine.stop();
    expect(closed, ['base']);
    await engine.start();
    expect(engine.moduleIds, ['base']);
  });
}
