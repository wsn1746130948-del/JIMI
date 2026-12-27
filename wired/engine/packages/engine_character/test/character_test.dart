import 'dart:async';
import 'dart:typed_data';

import 'package:engine_3d/avatar.dart';
import 'package:engine_3d/engine_3d.dart';
import 'package:engine_character/engine_character.dart';
import 'package:engine_core/engine_core.dart';
import 'package:engine_performance/engine_performance.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

// A controllable renderer lets tests hold a GPU call across manual frames.
class _Screen implements AvatarSurface {
  _Screen(this.textureId);

  @override
  final int textureId;
  int closes = 0;
  int inflight = 0;
  final packets = <Float32List>[];
  final sizes = <(int, int)>[];
  Completer<void>? presenting, resizing;

  @override
  Future<void> present(Float32List data) async {
    expectSync(closes, 0, reason: 'presented to a retired surface');
    expectSync(++inflight, 1, reason: 'overlapping GPU presents');
    packets.add(data);
    try {
      if (presenting != null) await presenting!.future;
    } finally {
      inflight--;
    }
  }

  @override
  Future<void> resize(int width, int height) async {
    sizes.add((width, height));
    if (resizing != null) await resizing!.future;
  }

  @override
  Future<void> dispose() async => closes++;
}

class _Gpu extends EngineModule implements AvatarRenderer {
  @override
  String get id => AvatarModule.moduleId;
  @override
  Version get version => Version(0, 1, 0);
  @override
  void start(EngineContext context) => context.provide<AvatarRenderer>(this);
  @override
  void stop() {}

  final screens = <_Screen>[];
  Completer<void>? opening;
  @override
  Future<AvatarSurface> open(
    AvatarRig rig,
    Uint8List atlas,
    int width,
    int height,
  ) async {
    final screen = _Screen(screens.length + 1);
    screens.add(screen);
    if (opening != null) await opening!.future;
    return screen;
  }
}

const _origin = Vec3(0, 0, 0);
const _frame = Framing(centerY: 0, height: 2);

CharacterController _controller(CharacterService service) {
  const points = [Vec3(-.3, -.3, 0), Vec3(.3, -.3, 0), Vec3(0, .3, 0)];
  return service.create(
    rig: AvatarRig(
      mesh: Mesh(
        vertices: points,
        triangles: const [Triangle(0, 1, 2, Color(0xffffffff))],
      ),
      joints: const [Joint('hand', -1, _origin)],
      skin: List.filled(3, const Skin(0)),
      smilePositions: points,
      smileUV: List.filled(3, Vec2.untextured),
      blinkDeltas: List.filled(3, _origin),
    ),
    bind: (p) => [JointPose(shift: Vec3(p.wave * .6, 0, 0))],
    atlas: Uint8List(0), // The fake renderer never decodes the image.
    framing: _frame,
  );
}

class _Host {
  final gpu = _Gpu();
  final engine = EngineCore();
  final backends = <StageBackend>[];
  final hits = <String>[];
  late CharacterController c;

  Future<void> start() async {
    engine
      ..register(CharacterModule())
      ..register(BehaviorModule())
      ..register(gpu)
      ..register(PhysicsModule());
    await engine.start();
    addTearDown(engine.stop);
    c = _controller(engine.service<CharacterService>());
  }

  Future<void> show(
    WidgetTester t, {
    bool enabled = true,
    bool reduced = false,
    bool interactive = true,
    double side = 200,
    int fps = 60,
  }) async {
    await t.pumpWidget(
      MediaQuery(
        data: MediaQueryData(disableAnimations: reduced),
        child: TickerMode(
          enabled: enabled,
          child: Center(
            child: SizedBox.square(
              dimension: side,
              child: CharacterStage(
                controller: c,
                onHit: hits.add,
                onBackend: backends.add,
                interactive: interactive,
                maxFps: fps,
              ),
            ),
          ),
        ),
      ),
    );
    await t.pump();
  }
}

void main() {
  test(
    'missing companion is reported, restart invalidates previous actors',
    () async {
      final e =
          EngineCore()
            ..register(CharacterModule())
            ..register(AvatarModule(enableGpu: false))
            ..register(BehaviorModule());
      await expectLater(
        e.start(),
        throwsA(
          isA<EngineException>().having(
            (e) => e.message,
            'missing',
            contains(PhysicsModule.moduleId),
          ),
        ),
      );
      expect(e.state, EngineState.idle);
      e.register(PhysicsModule());
      await e.start();
      final original = e.service<CharacterService>();
      final a = _controller(original), b = _controller(original);
      a.dispose();
      expect(b.isClosed, isFalse);
      await e.stop();
      expect(b.isClosed, isTrue);
      await e.start();
      expect(() => _controller(original), throwsStateError);
      final c = _controller(e.service<CharacterService>());
      expect(c.isClosed, isFalse);
      await e.stop();
      expect(c.isClosed, isTrue);
    },
  );

  test(
    'camera limits, framing changes, independent reset and invalid projection',
    () async {
      final h = _Host();
      await h.start();
      final c = h.c;
      c.camera(zoom: 7, yaw: 1, pitch: 2);
      expect((c.zoom, c.yaw, c.pitch), (2.6, 1, .75));
      c.camera(zoom: double.nan, yaw: 0);
      expect((c.zoom, c.yaw, c.pitch), (2.6, 1, .75));
      c.frame(const Framing(centerY: 1, height: 4));
      expect(c.zoom, 1);
      expect(c.framing.centerY, 1);
      c
        ..setSmile(true)
        ..setToon(true)
        ..pause(true)
        ..reset();
      expect((c.zoom, c.yaw, c.pitch), (1, 0, 0));
      expect(c.framing, _frame);
      expect(c.toon || c.smiling || c.paused, isFalse);
      expect(
        () => c.framing.projection(Size.zero, 1, 0, 0),
        throwsArgumentError,
      );
    },
  );

  testWidgets('reduced motion draws on demand and coalesces pending work', (
    t,
  ) async {
    final h = _Host();
    await h.start();
    await h.show(t, reduced: true);
    final gpu = h.gpu.screens.single;
    expect(h.backends, [StageBackend.gpu]);
    final initial = gpu.packets.length;
    await t.pump(const Duration(seconds: 4));
    expect(gpu.packets, hasLength(initial));
    final gate = gpu.presenting = Completer<void>();
    h.c
      ..setToon(true)
      ..setSmile(true)
      ..act(Act.wave)
      ..setToon(false);
    await t.pump(const Duration(milliseconds: 100));
    expect(gpu.inflight, 1);
    expect(gpu.packets, hasLength(initial + 1));
    expect(gpu.packets.last.take(3), [0, 0, 1]);
    gate.complete();
    await t.pump();
    expect(gpu.inflight, 0);
    expect(gpu.packets, hasLength(initial + 2));
    final packet = gpu.packets.last;
    expect(packet, hasLength(19 + 16));
    expect(packet.take(3), [1, 0, 0]);
    expect(packet[19 + 12], closeTo(.6, 1e-6));
    expect(h.backends, [StageBackend.gpu]);
    h.c.act(Act.wave);
    await t.pump();
    expect(gpu.packets.last[19 + 12], 0);
    await t.pumpWidget(const SizedBox.shrink());
    expect(gpu.closes, 1);
  });

  testWidgets(
    'tap resolves the visible mesh until the replacement actually lands',
    (t) async {
      final h = _Host();
      await h.start();
      await h.show(t, reduced: true);
      final center = t.getCenter(find.byType(CharacterStage));
      final hand = center + const Offset(60, 0);
      final gate = h.gpu.screens.single.presenting = Completer<void>();
      h.c.act(Act.wave);
      await t.tapAt(hand);
      expect(h.hits, isEmpty);
      await t.tapAt(center);
      expect(h.hits, ['hand']);
      gate.complete();
      await t.pump();
      await t.tapAt(center);
      expect(h.hits, ['hand']);
      await t.tapAt(hand);
      expect(h.hits, ['hand', 'hand']);
      await h.show(t, reduced: true, interactive: false);
      await t.tapAt(hand);
      expect(h.hits, hasLength(2));
      await t.pumpWidget(const SizedBox.shrink());
    },
  );

  testWidgets(
    'ticker respects frame cap and pauses without replaying the entire gap',
    (t) async {
      final h = _Host();
      await h.start();
      await h.show(t, fps: 20);
      final gpu = h.gpu.screens.single;
      final count = gpu.packets.length;
      await t.pump(const Duration(milliseconds: 25));
      expect(gpu.packets, hasLength(count));
      await t.pump(const Duration(milliseconds: 25));
      expect(gpu.packets, hasLength(count + 1));
      expect(h.c.pose.breath, greaterThan(0));
      h.c.pause(true);
      await t.pump();
      final last = gpu.packets.length;
      final pose = h.c.pose;
      await t.pump(const Duration(seconds: 10));
      expect(h.c.pose, same(pose));
      expect(gpu.packets, hasLength(last));
      h.c.pause(false);
      await t.pump();
      await t.pump(const Duration(milliseconds: 50));
      expect(h.c.pose.breath, inExclusiveRange(pose.breath, .05));
      await t.pumpWidget(const SizedBox.shrink());
    },
  );

  testWidgets(
    'background retires the surface and stale present cannot replace its successor',
    (t) async {
      final h = _Host();
      await h.start();
      await h.show(t);
      final old = h.gpu.screens.single;
      final gate = old.presenting = Completer<void>();
      h.c.look(1, -1);
      t.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      await t.pump();
      expect(old.closes, 1);
      expect(find.byType(Texture), findsNothing);
      final pose = h.c.pose;
      await t.pump(const Duration(seconds: 3));
      expect(h.c.pose, same(pose));
      t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await t.pump();
      await t.pump();
      expect(h.gpu.screens.length, 2);
      gate.complete();
      await t.pump();
      expect(t.widget<Texture>(find.byType(Texture)).textureId, 2);
      expect(h.backends, [StageBackend.gpu, StageBackend.gpu]);
      await t.pumpWidget(const SizedBox.shrink());
      expect(h.gpu.screens.last.closes, 1);
    },
  );

  testWidgets('late open is disposed after a controller swap', (t) async {
    final h = _Host();
    await h.start();
    final gate = h.gpu.opening = Completer<void>();
    await h.show(t);
    final old = h.gpu.screens.single;
    expect(find.byType(Texture), findsNothing);
    h.gpu.opening = null;
    h.c = _controller(h.engine.service<CharacterService>());
    await h.show(t);
    expect(t.widget<Texture>(find.byType(Texture)).textureId, 2);
    gate.complete();
    await t.pump();
    expect(old.closes, 1);
    expect(old.packets, isEmpty);
    expect(h.backends, [StageBackend.gpu]);
    await t.pumpWidget(const SizedBox.shrink());
  });

  testWidgets(
    'switching off the tab during resize discards the pending frame',
    (t) async {
      final h = _Host();
      await h.start();
      await h.show(t, reduced: true);
      final old = h.gpu.screens.single;
      final gate = old.resizing = Completer<void>();
      final count = old.packets.length;
      await h.show(t, reduced: true, side: 160);
      expect(old.sizes, [(160, 160)]);
      await h.show(t, reduced: true, enabled: false, side: 160);
      gate.complete();
      await t.pump();
      expect(old.packets, hasLength(count));
      expect(old.closes, 1);
      await h.show(t, reduced: true);
      expect(h.gpu.screens, hasLength(2));
      await t.pumpWidget(const SizedBox.shrink());
    },
  );

  testWidgets(
    'drag directs gaze until release and remount honors current motion settings',
    (t) async {
      final h = _Host();
      await h.start();
      await h.show(t, reduced: true);
      final drag = await t.startGesture(
        t.getCenter(find.byType(CharacterStage)),
      );
      await drag.moveBy(const Offset(30, -30));
      await drag.moveBy(const Offset(15, -15));
      await t.pump();
      expect(h.c.pose.yaw, greaterThan(0));
      expect(h.c.pose.pitch, lessThan(0));
      await drag.up();
      await t.pump();
      expect(h.c.pose.yaw, 0);
      await t.pumpWidget(const SizedBox.shrink());
      await h.show(t);
      await t.pump(const Duration(milliseconds: 100));
      expect(h.c.pose.breath, greaterThan(0));
      await t.pumpWidget(const SizedBox.shrink());
    },
  );

  testWidgets('two-finger pinch and orbit drive the camera without a tap', (
    t,
  ) async {
    final h = _Host();
    await h.start();
    await h.show(t, reduced: true);
    final center = t.getCenter(find.byType(CharacterStage));
    final a = await t.startGesture(center - const Offset(30, 0), pointer: 1);
    final b = await t.startGesture(center + const Offset(30, 0), pointer: 2);
    await a.moveBy(const Offset(-20, -18));
    await b.moveBy(const Offset(20, -18));
    await t.pump();
    await a.moveBy(const Offset(-5, -12));
    await b.moveBy(const Offset(25, -12));
    await t.pump();
    expect(h.c.zoom, greaterThan(1));
    expect(h.c.yaw.abs(), greaterThan(.01));
    expect(h.c.pitch.abs(), greaterThan(.01));
    await a.up();
    await b.up();
    await t.pump();
    expect(h.c.pose.yaw, 0);
    expect(h.hits, isEmpty);
    await t.pumpWidget(const SizedBox.shrink());
  });

  testWidgets(
    'hidden view opens lazily and ignores old GPU errors after unmount',
    (t) async {
      final h = _Host();
      await h.start();
      await h.show(t, enabled: false);
      expect(h.gpu.screens, isEmpty);
      h.c.setSmile(true);
      await h.show(t, reduced: true);
      final gpu = h.gpu.screens.single;
      expect(gpu.packets.last.first, 1);
      final gate = gpu.presenting = Completer<void>();
      h.c.act(Act.wave);
      await t.pumpWidget(const SizedBox.shrink());
      gate.completeError(Exception('renderer gone'));
      await t.pump();
      expect(h.backends, [StageBackend.gpu]);
      expect(gpu.closes, 1);
      expect(t.takeException(), isNull);
    },
  );
}
