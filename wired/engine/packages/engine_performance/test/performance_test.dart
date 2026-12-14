import 'package:engine_core/engine_core.dart';
import 'package:engine_performance/engine_performance.dart';
import 'package:test/test.dart';

Duration ms(int value) => Duration(milliseconds: value);

List<double> values(PoseFrame p) => [
      p.yaw,
      p.pitch,
      p.roll,
      p.sway,
      p.breath,
      p.wave,
      p.wrist,
      p.smile,
      p.blink,
      p.hair,
      p.hem,
    ];

// An alternative that follows the target without inertia. No implementation
// imports or callbacks into the behavior package's internals.
class _DirectModule extends EngineModule implements SpringPhysics {
  int calls = 0;
  @override
  String get id => PhysicsModule.moduleId;
  @override
  Version get version => Version(0, 1, 2);
  @override
  void start(EngineContext ctx) => ctx.provide<SpringPhysics>(this);
  @override
  void stop() {}
  @override
  SpringChannel spring({required double frequency, required double damping}) {
    calls++;
    return _Direct();
  }
}

class _Direct implements SpringChannel {
  @override
  double position = 0;
  @override
  double get velocity => 0;
  @override
  void reset([double position = 0]) => this.position = position;
  @override
  double step(double seconds, double target) => position = target;
}

void main() {
  late EngineCore core;
  late SpringPhysics physics;
  late BehaviorService behavior;
  late PerformanceSession actor;

  setUp(() async {
    core = EngineCore()
      ..register(BehaviorModule())
      ..register(PhysicsModule());
    await core.start();
    physics = core.service<SpringPhysics>();
    behavior = core.service<BehaviorService>();
    actor = behavior.create();
  });
  tearDown(() => core.stop());

  test('missing physics is reported by the core, bare core stays usable',
      () async {
    final broken = EngineCore()..register(BehaviorModule());
    await expectLater(
        broken.start(),
        throwsA(isA<EngineException>().having(
            (e) => e.message, 'dependency', contains('engine_physics'))));
    final bare = EngineCore();
    await bare.start();
    expect(bare.state, EngineState.running);
    await bare.stop();
  });

  test('only the registered provider changes, behavior service stays callable',
      () async {
    final direct = _DirectModule();
    final other = EngineCore()
      ..register(direct)
      ..register(BehaviorModule());
    await other.start();
    final subject = other.service<BehaviorService>().create();
    for (final s in [subject, actor]) {
      s.look(1, 0);
      s.advance(ms(20));
    }
    expect(direct.calls, greaterThan(1));
    expect(subject.pose.yaw, .46);
    expect(subject.pose.hair, 0);
    expect(actor.pose.yaw, inExclusiveRange(0, .46));
    expect(actor.pose.hair, greaterThan(0));
    await other.stop();
  });

  test('stop invalidates services and sessions even across a restart',
      () async {
    final spring = physics.spring(frequency: 3, damping: .5);
    await core.stop();
    await core.start();
    expect(() => spring.step(.1, 1), throwsStateError);
    expect(() => physics.spring(frequency: 3, damping: .5), throwsStateError);
    expect(behavior.create, throwsStateError);
    expect(() => actor.advance(ms(1)), throwsStateError);
    final next = core.service<BehaviorService>().create();
    next.advance(ms(500));
    expect(next.pose.breath, greaterThan(0));
    next.dispose();
    next.dispose();
    expect(next.reset, throwsStateError);
  });

  test('closed-form damped response is independent of the sampling rate', () {
    for (final z in [.35, 1.0]) {
      final a = physics.spring(frequency: 3, damping: z);
      final b = physics.spring(frequency: 3, damping: z);
      for (final to in [1.0, -.9, 0.0]) {
        a.step(.16, to);
        for (var i = 0; i < 16; i++) {
          b.step(.01, to);
        }
        expect(a.position, closeTo(b.position, 1e-12));
        expect(a.velocity, closeTo(b.velocity, 1e-12));
        if (to == 1) {
          expect(a.position, z == 1 ? lessThan(1) : greaterThan(1));
        }
      }
      expect(a.step(1e6, .7), .7);
      expect(a.velocity, 0);
    }
  });

  test('invalid controls and physics parameters cannot poison future frames',
      () {
    expect(() => actor.look(1, double.nan), throwsArgumentError);
    expect(() => actor.advance(ms(-1)), throwsArgumentError);
    expect(() => physics.spring(frequency: 0, damping: 1), throwsArgumentError);
    expect(() => physics.spring(frequency: 1, damping: 2), throwsArgumentError);
    final spring = physics.spring(frequency: 1, damping: .5);
    expect(() => spring.step(-1, 1), throwsArgumentError);
    expect(() => spring.step(.1, double.infinity), throwsArgumentError);
    expect(spring.position, 0);
    actor.look(9, -9);
    actor.advance(ms(500));
    expect(actor.pose.yaw, closeTo(.46, .001));
    expect(actor.pose.pitch, closeTo(-.25, .001));
  });

  test('idle respiration, balance, gaze, automatic blink and recovery', () {
    actor.advance(ms(1100));
    expect(actor.pose.sway, greaterThan(.01));
    actor.advance(ms(900));
    expect(actor.pose.breath, greaterThan(.95));
    expect(actor.pose.yaw, greaterThan(.08));
    actor.advance(ms(730));
    expect(actor.pose.blink, closeTo(1, .01));
    actor.advance(ms(200));
    expect(actor.pose.blink, 0);
  });

  test('independent smile and gaze, release and mid-expression reversal', () {
    final other = behavior.create();
    actor
      ..setSmile(true)
      ..look(1, 1)
      ..advance(ms(100));
    expect(actor.pose.smile, inExclusiveRange(.5, .9));
    expect(other.pose.smile, 0);
    final frame = actor.pose;
    actor
      ..setSmile(false)
      ..releaseLook()
      ..advance(Duration.zero);
    expect(actor.pose, same(frame));
    actor.advance(ms(400));
    expect(actor.pose.smile, lessThan(.005));
    expect(actor.pose.yaw, closeTo(0, .001));
    actor
      ..setSmile(true)
      ..look(-1, 1)
      ..advance(ms(300));
    expect(actor.pose.pitch, closeTo(.25, .002));
    expect(actor.pose.yaw, closeTo(-.46, .005));
    expect(actor.pose.smile, greaterThan(.98));
  });

  test('nod, shake and tilt are distinct, hair follows with damped lag', () {
    actor
      ..act(Act.nod)
      ..advance(ms(300));
    expect(actor.pose.pitch, greaterThan(.27));
    actor
      ..reset()
      ..act(Act.shake)
      ..advance(ms(230));
    expect(actor.pose.yaw, greaterThan(.30));
    expect(actor.pose.hair, greaterThan(.05));
    actor.advance(ms(310));
    expect(actor.pose.yaw, lessThan(-.30));
    expect(actor.pose.hair, lessThan(-.04));
    actor.advance(ms(900));
    expect(actor.pose.hair.abs(), lessThan(.01));
    actor
      ..reset()
      ..act(Act.tilt)
      ..advance(ms(500));
    expect(actor.pose.roll, lessThan(-.20));
  });

  test('wave raises, alternates, returns and permits independent blinking', () {
    actor
      ..act(Act.wave)
      ..advance(ms(300));
    expect(actor.pose.hem, lessThan(-.04));
    actor
      ..advance(ms(240))
      ..act(Act.blink)
      ..advance(ms(90));
    expect(actor.pose.blink, 1);
    expect(actor.pose.wave, greaterThan(.99));
    expect(actor.pose.wrist, greaterThan(.90));
    actor.advance(ms(250));
    expect(actor.pose.blink, 0);
    expect(actor.pose.wrist, lessThan(-.90));
    actor.advance(ms(1220));
    expect(actor.pose.wave, lessThan(.001));
    expect(actor.pose.wrist.abs(), lessThan(.001));
    expect(actor.pose.hem.abs(), lessThan(.01));
  });

  test('repeated wave avoids dipping, latest gesture blends in immediately',
      () {
    actor
      ..act(Act.wave)
      ..advance(ms(640))
      ..act(Act.wave)
      ..advance(ms(120));
    expect(actor.pose.wave, greaterThan(.99));
    final before = actor.pose;
    actor.act(Act.nod);
    expect(actor.pose, same(before));
    actor.advance(ms(40));
    expect(actor.pose.wave, greaterThan(.98));
    actor.advance(ms(220));
    expect(actor.pose.wave, inExclusiveRange(.05, .45));
    expect(actor.pose.pitch, greaterThan(.25));
    actor.advance(ms(550));
    expect(actor.pose.wave, lessThan(.001));
  });

  test('reduced motion yields static actions and no stale dynamics on resume',
      () {
    actor
      ..act(Act.wave)
      ..advance(ms(100))
      ..setReduced(true)
      ..look(.5, -.5)
      ..setSmile(true)
      ..act(Act.nod);
    expect(actor.pose.wave, 0);
    expect(actor.pose.smile, 1);
    expect(actor.pose.pitch, .28);
    expect(actor.pose.yaw, .23);
    final frame = actor.pose;
    actor.advance(ms(1000));
    expect(actor.pose, same(frame));
    actor.act(Act.nod);
    expect(actor.pose.pitch, -.125);
    actor
      ..setReduced(false)
      ..advance(ms(5));
    expect(actor.pose.wrist, 0);
    expect(actor.pose.hair, closeTo(0, .001));
    expect(actor.pose.hem, closeTo(0, .001));
    expect(actor.pose.smile, 1);
  });

  test('reset is immediate, reproducible and preserves reduced motion', () {
    actor
      ..setSmile(true)
      ..act(Act.nod)
      ..look(1, .4)
      ..advance(ms(480))
      ..reset();
    expect(values(actor.pose), everyElement(0));
    final fresh = behavior.create();
    actor.advance(ms(920));
    fresh.advance(ms(920));
    expect(values(actor.pose), values(fresh.pose));
    actor
      ..setReduced(true)
      ..reset()
      ..advance(ms(920));
    expect(values(actor.pose), everyElement(0));
  });

  test('stalls are bounded and 30 / 60 Hz sampling agrees', () {
    final other = behavior.create()..act(Act.wave);
    actor.act(Act.wave);
    for (var n = 0; n < 60; n++) {
      other.advance(const Duration(microseconds: 16667));
      actor.advance(const Duration(microseconds: 33334));
      other.advance(const Duration(microseconds: 16667));
      final a = values(actor.pose);
      final b = values(other.pose);
      for (var i = 0; i < a.length; i++) {
        expect(a[i], closeTo(b[i], .015));
      }
    }
    final fresh = behavior.create()..advance(ms(2000));
    actor
      ..reset()
      ..advance(const Duration(days: 7));
    expect(values(actor.pose), values(fresh.pose));
  });
}
