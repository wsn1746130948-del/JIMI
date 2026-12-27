/// Frame-clock agnostic character performance and secondary dynamics.
library;

import 'dart:math' as math;
import 'package:engine_core/engine_core.dart';

part 'src/physics.dart';
part 'src/behavior.dart';

/// A self-contained damped oscillator service. No display clock or timers.
final class PhysicsModule extends EngineModule {
  static const moduleId = 'engine_physics';
  _SpringPhysics? _service;

  @override
  String get id => moduleId;
  @override
  Version get version => Version(0, 1, 0);
  @override
  VersionConstraint get supportedCore => VersionConstraint.parse('^0.1.0');

  @override
  void start(EngineContext context) {
    final service = _service = _SpringPhysics();
    context.provide<SpringPhysics>(service);
  }

  @override
  void stop() {
    _service?._closed = true;
    _service = null;
  }
}

/// Binds independent sessions to the registered [SpringPhysics] provider.
/// A different implementation can publish [BehaviorService] in its place.
final class BehaviorModule extends EngineModule {
  static const moduleId = 'engine_behavior';
  _Behavior? _service;

  @override
  String get id => moduleId;
  @override
  Version get version => Version(0, 1, 0);
  @override
  VersionConstraint get supportedCore => VersionConstraint.parse('^0.1.0');
  @override
  Map<String, VersionConstraint> get dependencies =>
      {PhysicsModule.moduleId: VersionConstraint.parse('^0.1.0')};

  @override
  void start(EngineContext context) {
    final service = _service = _Behavior(context.service<SpringPhysics>());
    context.provide<BehaviorService>(service);
  }

  @override
  void stop() {
    _service?._closed = true;
    _service = null;
  }
}

enum Act { nod, shake, tilt, wave, blink }

/// Model-independent absolute controls relative to the bind pose.
/// Use a right-handed coordinate system (X right, Y up, Z toward the viewer).
final class PoseFrame {
  const PoseFrame({
    this.yaw = 0,
    this.pitch = 0,
    this.roll = 0,
    this.sway = 0,
    this.breath = 0,
    this.wave = 0,
    this.wrist = 0,
    this.smile = 0,
    this.blink = 0,
    this.hair = 0,
    this.hem = 0,
  });

  /// Head angles in radians, positive right, down, and counterclockwise.
  final double yaw, pitch, roll;

  /// Torso roll around Z in radians. [breath] is inhalation, from zero to one.
  final double sway, breath;

  /// Normalized arm raise [0, 1] and alternating wrist motion [-1, 1].
  final double wave, wrist;

  /// Zero is serious with eyes open. One is smiling or fully closed eyes.
  final double smile, blink;

  /// Additional local rotation around Z, in radians, on top of the rig.
  final double hair, hem;
}

abstract interface class BehaviorService {
  PerformanceSession create();
}

/// One character. Pass the elapsed *interval* each frame. Stop calling
/// [advance] while hidden, then resume from a fresh frame timestamp.
abstract interface class PerformanceSession {
  PoseFrame get pose;
  void advance(Duration delta);

  /// The latest body gesture supersedes its predecessor. Blink is independent.
  void act(Act action);

  /// Hold a normalized target: x positive right, y positive down, [-1, 1].
  void look(double x, double y);
  void releaseLook();

  /// Persistent expression, independent of attention and transient actions.
  void setSmile(bool value);

  /// True stops autoplay. A gesture now selects a still pose; repeat to clear.
  void setReduced(bool value);

  /// Immediately discard the gesture, gaze, expression, and all momentum.
  /// The accessibility preference is preserved.
  void reset();

  /// Idempotent. A stopped engine also invalidates existing sessions.
  void dispose();
}
