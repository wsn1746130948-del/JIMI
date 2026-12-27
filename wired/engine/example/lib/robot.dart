/// A small articulated survey robot built entirely from geometric primitives.
/// The turntable and the interactive stage share the same immutable topology.
library;

import 'dart:convert';
import 'dart:math' as math;
import 'dart:ui' show Color;

import 'package:engine_3d/avatar.dart';
import 'package:engine_3d/engine_3d.dart';
import 'package:engine_performance/engine_performance.dart';

// 4 x 2 RGB PNG with two solid swatches: mint and amber. This exercises the
// real atlas decode and UV interpolation paths without any external artwork.
final robotAtlas = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAQAAAACCAIAAADwyuo0AAAAJUlEQVR4AQEa'
  'AOX/AFz06Fz06P+3Uf+3UQBc9Ohc9Oj/t1H/t1HfuhD9qAjjCgAAAABJRU5ErkJggg==',
);

const _joints = [
  Joint('root', -1, Vec3(0, 0, 0)),
  Joint('spine', 0, Vec3(0, 2.2, 0)),
  Joint('neck', 1, Vec3(0, 4.42, 0)),
  Joint('head', 2, Vec3(0, 4.8, 0)),
  Joint('shoulder', 1, Vec3(1.04, 4.06, .2)),
  Joint('elbow', 4, Vec3(1.04, 3.32, .2)),
  Joint('wrist', 5, Vec3(1.04, 2.60, .46)),
  Joint('antenna', 3, Vec3(0, 6.00, 0)),
  Joint('belt', 1, Vec3(0, 2.40, 0)),
];

/// Split head motion between the neck and visor; the loose spring channels
/// drive the antenna and belt. Neither the feet nor their root should sway.
List<JointPose> robotPose(PoseFrame p) => [
  const JointPose(),
  JointPose(z: p.sway, shift: Vec3(0, .05 * p.breath, 0)),
  JointPose(y: .25 * p.yaw),
  JointPose(x: p.pitch, y: .75 * p.yaw, z: p.roll),
  JointPose(z: 2.55 * p.wave),
  JointPose(z: (math.pi - 2.55) * p.wave),
  JointPose(z: .55 * p.wrist),
  JointPose(z: p.hair),
  JointPose(z: p.hem),
];

final _model = _Robot();
final seriousRobotMesh = _model.mesh(false);
final robotMesh = _model.mesh(true);

AvatarRig buildRobotRig() => AvatarRig(
  mesh: seriousRobotMesh,
  joints: _joints,
  skin: _model.skin,
  smilePositions: robotMesh.vertices,
  smileUV: robotMesh.texCoords!,
  blinkDeltas: _model.blink,
);

class _Robot {
  static const shell = Color(0xfffff4d9);
  static const slate = Color(0xff27445a);
  static const amber = Color(0xffffa849);
  static const glass = Color(0xff102b40);
  static const light = Color(0xffffffff);
  final rest = <Vec3>[], smile = <Vec3>[], blink = <Vec3>[];
  final skin = <Skin>[];
  final faces = <Triangle>[];
  final uv = <Vec2>[], smileUV = <Vec2>[];

  _Robot() {
    for (final side in [-1.0, 1.0]) {
      final x = .44 * side;
      part(0, Vec3(x, .31, .12), const Vec3(.39, .31, .57), slate);
      part(0, Vec3(x, 1.37, 0), const Vec3(.28, .96, .31), shell);
      part(0, Vec3(x, 1.30, .22), const Vec3(.25, .23, .15), amber);
    }
    part(1, const Vec3(0, 3.36, 0), const Vec3(.85, 1.13, .53), shell);
    part(8, const Vec3(0, 2.44, 0), const Vec3(.82, .16, .54), slate);
    part(1, const Vec3(0, 3.79, .5), const Vec3(.49, .24, .06), slate);
    for (var i = -1; i <= 1; i++) {
      part(1, Vec3(.24 * i, 3.79, .56), const Vec3(.07, .10, .04), amber);
    }
    part(2, const Vec3(0, 4.59, 0), const Vec3(.34, .28, .33), slate);
    part(3, const Vec3(0, 5.38, 0), const Vec3(.97, .69, .63), shell);
    part(3, const Vec3(0, 5.38, .56), const Vec3(.84, .49, .16), glass);
    part(7, const Vec3(0, 6.13, 0), const Vec3(.04, .15, .04), slate);
    part(7, const Vec3(0, 6.28, 0), const Vec3(.10, .10, .10), amber);
    for (final side in [-1.0, 1.0]) {
      part(3, Vec3(side, 5.39, 0), const Vec3(.11, .27, .27), amber);
      part(
        3,
        Vec3(side * .32, 5.50, .72),
        const Vec3(.075, .13, .035),
        light,
        led: true,
        eye: true,
      );
      // The waving arm has independently movable sections. Its counterpart
      // stays fixed to the torso so both sides inherit the same breathing.
      final x = side * 1.04;
      part(1, Vec3(x, 4.06, .2), const Vec3(.25, .25, .25), amber);
      part(
        side > 0 ? 4 : 1,
        Vec3(x, 3.69, .2),
        const Vec3(.17, .37, .17),
        slate,
      );
      part(
        side > 0 ? 5 : 1,
        Vec3(x, 3.00, .29),
        const Vec3(.21, .42, .24),
        shell,
      );
      part(
        side > 0 ? 6 : 1,
        Vec3(x, 2.60, .46),
        const Vec3(.25, .27, .22),
        amber,
        sectors: 20,
        stacks: 14,
      );
    }
    for (var i = -4; i <= 4; i++) {
      part(
        3,
        Vec3(i * .075, 5.19, .72),
        const Vec3(.032, .032, .022),
        light,
        led: true,
        lift: .009 * i * i - .055,
        sectors: 8,
        stacks: 4,
      );
    }
  }

  Mesh mesh(bool smiling) => Mesh(
    vertices: smiling ? smile : rest,
    triangles: faces,
    texCoords: smiling ? smileUV : uv,
    focus: const Vec3(0, 3.16, 0),
    radius: 3.36,
    groundY: 0,
  );

  /// One superellipsoid per rigid part. Shared poles and a wrapped last
  /// sector keep each shell watertight with no zero-area cap triangles.
  void part(
    int bone,
    Vec3 center,
    Vec3 size,
    Color color, {
    bool led = false,
    bool eye = false,
    double lift = 0,
    int sectors = 14,
    int stacks = 8,
  }) {
    void vertex(double x, double y, double z) {
      final p = center + Vec3(size.x * x, size.y * y, size.z * z);
      rest.add(p);
      smile.add(p + Vec3(0, lift, 0));
      blink.add(Vec3(0, eye ? -.88 * size.y * y : 0, 0));
      skin.add(Skin(bone));
      uv.add(led ? const Vec2(.75, .25) : Vec2.untextured);
      smileUV.add(led ? const Vec2(.25, .25) : Vec2.untextured);
    }

    double round(double x) => x.sign * math.pow(x.abs(), .58).toDouble();
    final south = rest.length;
    vertex(0, -1, 0);
    for (var j = 1; j < stacks; j++) {
      final lat = math.pi * (j / stacks - .5);
      for (var i = 0; i < sectors; i++) {
        final angle = 2 * math.pi * i / sectors;
        vertex(
          round(math.cos(lat) * math.cos(angle)),
          round(math.sin(lat)),
          round(math.cos(lat) * math.sin(angle)),
        );
      }
    }
    final north = rest.length;
    vertex(0, 1, 0);
    for (var i = 0; i < sectors; i++) {
      var a = south + 1 + i, b = south + 1 + (i + 1) % sectors;
      faces.add(Triangle(south, a, b, color));
      for (var j = 1; j < stacks - 1; j++) {
        faces.add(Triangle(a, a + sectors, b, color));
        faces.add(Triangle(b, a + sectors, b + sectors, color));
        a += sectors;
        b += sectors;
      }
      faces.add(Triangle(a, north, b, color));
    }
  }
}
