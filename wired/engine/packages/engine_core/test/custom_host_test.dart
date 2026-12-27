import 'package:engine_core/host.dart';
import 'package:test/test.dart';

class _Service extends EngineModule {
  int starts = 0, stops = 0;
  @override
  String get id => 'optional_data';
  @override
  Version get version => Version(1, 0, 0);
  @override
  void start(EngineContext context) {
    starts++;
    context.provide<_Service>(this);
  }

  @override
  void stop() {
    stops++;
  }
}

void main() {
  test('custom host returns the exact root with no implicit dependencies',
      () async {
    final root = Object();
    final session =
        await WiredHost<Object>.custom(build: (engine) => root).start();
    expect(session.root, same(root));
    expect(session.engine.state, EngineState.running);
    expect(() => session.engine.service<_Service>(),
        throwsA(isA<EngineException>()));
    await session.stop();
    expect(session.engine.state, EngineState.idle);
  });
  test('opted-in service retained, shutdown and rollback each run once',
      () async {
    final service = _Service();
    final modules = [service];
    final host = WiredHost<_Service>.custom(
        modules: modules, build: (e) => e.service<_Service>());
    modules.clear();
    final session = await host.start();
    expect(session.root, same(service));
    await Future.wait([session.stop(), session.stop()]);
    expect(service.stops, 1);
    await expectLater(
        WiredHost<Object>.custom(
            modules: [service],
            build: (_) => throw StateError('custom app')).start(),
        throwsStateError);
    expect(service.starts, 2);
    expect(service.stops, 2);
  });
}
