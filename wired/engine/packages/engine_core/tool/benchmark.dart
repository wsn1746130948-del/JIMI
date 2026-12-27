/// Compile this same file against each engine_core to compare AOT runs.
/// Each line is a batch time in integer microseconds, not Android frame time.
import 'dart:async';
import 'dart:convert';
import 'package:engine_core/engine_core.dart';

class _Provider {
  const _Provider(this.value);
  final int value;
}

final class _Node extends EngineModule {
  _Node(int index)
      : id = 'part$index',
        dependencies =
            index == 0 ? const {} : {'part${index - 1}': VersionConstraint.any};
  @override
  final String id;
  @override
  final Map<String, VersionConstraint> dependencies;
  static final _v = Version(1, 0, 0);
  @override
  Version get version => _v;

  @override
  void start(EngineContext context) {
    if (dependencies.isEmpty) {
      context.provide<_Provider>(const _Provider(3));
    }
  }

  @override
  void stop() {}
}

EngineCore _register(List<_Node> nodes) {
  final engine = EngineCore();
  for (final node in nodes) {
    engine.register(node);
  }
  return engine;
}

Future<void> main() async {
  final nodes = List.generate(64, (i) => _Node(63 - i));
  final engine = _register(nodes);
  // Count scheduling separately, outside the timed loop.
  var microtasks = 0;
  await runZoned(() async {
    await engine.start();
    await engine.stop();
  }, zoneSpecification:
      ZoneSpecification(scheduleMicrotask: (self, parent, zone, f) {
    microtasks++;
    parent.scheduleMicrotask(zone, f);
  }));
  for (var pass = -1; pass < 7; pass++) {
    final sw = Stopwatch()..start();
    for (var i = 0; i < 500; ++i) {
      final fresh = _register(nodes);
      await fresh.start();
      await fresh.stop();
    }
    final freshUs = sw.elapsedMicroseconds;
    sw.reset();
    for (var i = 0; i < 2000; ++i) {
      await engine.start();
      await engine.stop();
    }
    final restartUs = sw.elapsedMicroseconds;
    await engine.start();
    var checksum = 0;
    sw.reset();
    for (var i = 0; i < 500000; ++i) {
      checksum += engine.service<_Provider>().value;
    }
    final lookupUs = sw.elapsedMicroseconds;
    if (checksum != 1500000) throw StateError('wrong provider');
    await engine.stop();
    if (pass < 0) continue;
    print(jsonEncode({
      'pass': pass,
      'microtasks': microtasks,
      'fresh_500_us': freshUs,
      'restart_2000_us': restartUs,
      'lookup_500000_us': lookupUs,
    }));
  }
}
