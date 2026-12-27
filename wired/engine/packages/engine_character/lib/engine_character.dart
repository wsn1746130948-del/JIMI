/// wired's character stage. No platform calls, asset names or actor-specific
/// bones are required from the screen using the stage.
library;

import 'dart:async';
import 'dart:math' as math;
import 'dart:typed_data';
import 'dart:ui' as ui;
import 'package:engine_3d/avatar.dart';
import 'package:engine_core/engine_core.dart';
import 'package:engine_performance/engine_performance.dart';
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';
import 'package:vector_math/vector_math_64.dart' as vm;
export 'package:engine_performance/engine_performance.dart' show Act, PoseFrame;

part 'src/stage.dart';

/// Register after selecting providers. Missing capabilities are diagnosed
/// by EngineCore at startup, before a viewport is opened.
class CharacterModule extends EngineModule {
  static const moduleId = 'engine_character';
  @override
  String get id => moduleId;
  @override
  Version get version => Version(0, 1, 0);
  @override
  VersionConstraint get supportedCore => VersionConstraint.parse('^0.1.0');
  @override
  Map<String, VersionConstraint> get dependencies => {
    AvatarModule.moduleId: VersionConstraint.parse('^0.1.0'),
    BehaviorModule.moduleId: VersionConstraint.parse('^0.1.0'),
  };
  _Director? _d;
  @override
  void start(EngineContext context) {
    context.provide<CharacterService>(
      _d = _Director(
        context.service<BehaviorService>(),
        context.service<AvatarRenderer>(),
      ),
    );
  }

  @override
  void stop() {
    _d?.close();
    _d = null;
  }
}

/// Coordinates use world-space Y up, with the resting actor facing +Z.
/// [height] is the visible world height at [centerY] when the camera is level.
@immutable
class Framing {
  const Framing({
    required this.centerY,
    required this.height,
    this.minWidth = 0,
    this.distance = 10,
  });
  final double centerY, height, minWidth, distance;
  vm.Matrix4 projection(Size size, double zoom, double yaw, double pitch) {
    if (!size.isFinite ||
        size.isEmpty ||
        !(zoom > 0) ||
        !zoom.isFinite ||
        !height.isFinite ||
        height <= 0 ||
        !minWidth.isFinite ||
        minWidth < 0 ||
        !distance.isFinite ||
        distance <= .1 ||
        !centerY.isFinite ||
        !yaw.isFinite ||
        !pitch.isFinite)
      throw ArgumentError('Invalid character camera');
    final h = math.max(height, minWidth / size.aspectRatio) / zoom;
    return vm.makePerspectiveMatrix(
        2 * math.atan(.5 * h / distance),
        size.aspectRatio,
        .05,
        distance * 5,
      )
      ..translateByDouble(0, 0, -distance, 1)
      ..rotateX(pitch)
      ..rotateY(yaw)
      ..translateByDouble(0, -centerY, 0, 1);
  }
}

typedef PoseMap = List<JointPose> Function(PoseFrame frame);

abstract interface class CharacterService {
  CharacterController create({
    required AvatarRig rig,
    required PoseMap bind,
    required Uint8List atlas,
    required Framing framing,
  });
}

final class _Director implements CharacterService {
  _Director(this.behavior, this.renderer);
  final BehaviorService behavior;
  final AvatarRenderer renderer;
  final _sessions = <CharacterController>{};
  bool _closed = false;
  @override
  CharacterController create({
    required AvatarRig rig,
    required PoseMap bind,
    required Uint8List atlas,
    required Framing framing,
  }) {
    if (_closed) throw StateError('Character service has stopped.');
    final c = CharacterController._(
      this,
      behavior.create(),
      rig,
      bind,
      atlas,
      framing,
    );
    _sessions.add(c);
    return c;
  }

  void close() {
    _closed = true;
    for (final c in _sessions.toList()) {
      c.dispose();
    }
  }
}

enum StageBackend { loading, gpu, portable, unavailable }

/// Commands change the character, never the app's route. A stage owns the
/// clock. A host can issue commands directly or map joint hits to gestures.
class CharacterController extends ChangeNotifier {
  CharacterController._(
    this._director,
    this._session,
    this.rig,
    this.bind,
    this.atlas,
    this._initial,
  ) : _framing = _initial;
  final _Director _director;
  final PerformanceSession _session;
  final AvatarRig rig;
  final PoseMap bind;
  final Uint8List atlas;
  final Framing _initial;
  Framing _framing;
  Framing get framing => _framing;
  bool _disposed = false, _paused = false, _toon = false, _smiling = false;
  double _yaw = 0, _pitch = 0, _zoom = 1;
  double get zoom => _zoom;
  double get yaw => _yaw;
  double get pitch => _pitch;
  bool get paused => _paused;
  bool get toon => _toon;
  bool get smiling => _smiling;
  bool get isClosed => _disposed;
  PoseFrame get pose => _session.pose;
  void act(Act action) {
    _session.act(action);
    notifyListeners();
  }

  void look(double x, double y) {
    _session.look(x, y);
    notifyListeners();
  }

  void releaseLook() {
    _session.releaseLook();
    notifyListeners();
  }

  void setSmile(bool value) {
    _smiling = value;
    _session.setSmile(value);
    notifyListeners();
  }

  void setToon(bool value) {
    _toon = value;
    notifyListeners();
  }

  void pause(bool value) {
    _paused = value;
    notifyListeners();
  }

  void frame(Framing value) {
    _framing = value;
    _zoom = 1;
    notifyListeners();
  }

  void camera({double? zoom, double? yaw, double? pitch}) {
    if (!(zoom ?? 1).isFinite || !(yaw ?? 0).isFinite || !(pitch ?? 0).isFinite)
      return;
    _zoom = (zoom ?? _zoom).clamp(.65, 2.6);
    _pitch = (pitch ?? _pitch).clamp(-.75, .75);
    _yaw = yaw ?? _yaw;
    notifyListeners();
  }

  void reset() {
    _session.reset();
    _framing = _initial;
    _yaw = _pitch = 0;
    _zoom = 1;
    _smiling = _toon = _paused = false;
    notifyListeners();
  }

  @override
  void dispose() {
    if (_disposed) return;
    _disposed = true;
    _director._sessions.remove(this);
    _session.dispose();
    super.dispose();
  }
}
