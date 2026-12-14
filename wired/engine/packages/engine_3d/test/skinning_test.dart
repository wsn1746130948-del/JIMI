import 'dart:math' as math;
import 'dart:typed_data';
import 'dart:ui';

import 'package:engine_3d/avatar.dart';
import 'package:engine_3d/engine_3d.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:vector_math/vector_math_64.dart' as vm;

const origin = Vec3(0, 0, 0);
const root = Joint('root', -1, origin);
const arm = Joint('arm', 0, Vec3(1, 0, 0));
const red = Color(0xffff0000);
const blue = Color(0xff0000ff);
const size = Size(200, 100);
const center = Offset(100, 50);

AvatarRig rig({
  List<Joint> joints = const [root, arm],
  List<Skin>? skin,
  List<Vec3> points = const [origin, Vec3(1, 0, 0), Vec3(0, 1, 0)],
  List<Triangle> faces = const [Triangle(0, 1, 2, red)],
  List<Vec2>? uv,
  List<Vec2>? otherUV,
  List<Vec3>? other,
  List<Vec3>? blink,
}) =>
    AvatarRig(
        mesh: Mesh(vertices: points, triangles: faces, texCoords: uv),
        joints: joints,
        skin: skin ?? List.filled(points.length, const Skin(0)),
        smilePositions: other ?? points,
        smileUV: otherUV ?? uv ?? List.filled(points.length, Vec2.untextured),
        blinkDeltas: blink ?? List.filled(points.length, origin));

void main() {
  test('rejects unsafe shader indices, cycles, NaN and stream mismatches', () {
    expect(() => rig(joints: const [Joint('self', 0, origin)]),
        throwsArgumentError);
    expect(() => rig(joints: const [root, root]), throwsArgumentError);
    expect(() => rig(joints: const [root, Joint('leaf', 2, origin)]),
        throwsArgumentError);
    expect(
        () =>
            rig(joints: List.generate(33, (i) => Joint('bone$i', -1, origin))),
        throwsArgumentError);
    for (final invalid in const [
      Skin(2),
      Skin(0, 1, 2, 0),
      Skin(0, .9),
      Skin(0, double.nan),
      Skin(0, 1, 1, -.1)
    ]) {
      expect(() => rig(skin: [invalid, const Skin(0), const Skin(0)]),
          throwsArgumentError);
    }
    expect(() => rig(other: const []), throwsArgumentError);
    expect(
        () => rig(blink: const [origin, Vec3(0, 0, double.infinity), origin]),
        throwsArgumentError);
    expect(() => rig(otherUV: List.filled(3, const Vec2(.25, .33))),
        throwsArgumentError);
    final a = rig();
    expect(() => a.matrices(const [JointPose()]), throwsArgumentError);
    expect(() => a.matrices(const [JointPose(y: double.nan), JointPose()]),
        throwsArgumentError);
    expect(() => a.deform(Float32List(32), double.nan, 0), throwsArgumentError);
    expect(() => a.deform(Float32List(32), 0, 1.2), throwsArgumentError);
    expect(() => a.deform(Float32List(16), 0, 1), throwsArgumentError);
  });

  test('immutable streams and identity rest pose', () {
    final joints = [root, arm];
    final skin = [const Skin(0), const Skin(1), const Skin(0, .25, 1, .75)];
    final a = rig(joints: joints, skin: skin);
    skin.clear();
    joints.clear();
    expect(() => a.skin.clear(), throwsUnsupportedError);
    final matrices = a.matrices(const [JointPose(), JointPose()]);
    expect(matrices,
        [...vm.Matrix4.identity().storage, ...vm.Matrix4.identity().storage]);
    expect(a.deform(matrices, 0, 0), [0, 0, 0, 1, 0, 0, 0, 1, 0]);
  });

  test('bind pivots inherit parent rotation after child shift', () {
    final a = rig(
      points: const [origin, Vec3(1, 0, 0), Vec3(2, 1, 0)],
      skin: const [Skin(0), Skin(1), Skin(1)],
    );
    final m = a.matrices(const [
      JointPose(z: math.pi / 2, shift: Vec3(3, 4, 0)),
      JointPose(z: math.pi / 2, shift: Vec3(1, 0, 0)),
    ]);
    final points = a.deform(m, 0, 0);
    // End point: (2,1) -> (0,1) around pivot -> (1,1) -> (2,5).
    expect(points, [3, 4, 0, 3, 6, 0, 2, 5, 0]);
  });

  test('XYZ rotation follows expression targets; four bone influences blend',
      () {
    final a = rig(
      joints: const [
        root,
        Joint('a', -1, origin),
        Joint('b', -1, origin),
        Joint('c', -1, origin)
      ],
      skin: const [Skin(0), Skin(0, .25, 1, .25, 2, .25, 3, .25), Skin(1)],
      other: const [Vec3(2, 0, 0), Vec3(1, 0, 0), Vec3(0, 1, 0)],
      blink: const [Vec3(0, 4, 6), origin, origin],
    );
    final m = a.matrices(const [
      JointPose(x: math.pi / 2, y: math.pi / 2, z: math.pi / 2),
      JointPose(shift: Vec3(4, 0, 0)),
      JointPose(shift: Vec3(0, 4, 0)),
      JointPose(shift: Vec3(0, 0, 4)),
    ]);
    // First shape: (1,2,3) -> (1,-3,2) -> (2,-3,-1) -> (3,2,-1).
    expect(a.deform(m, .5, .5), [3, 2, -1, 1.75, 1, .75, 4, 1, 0]);
  });

  test('27-float packed vertex layout, seam tints and reversed faces', () {
    final a = rig(
      faces: const [
        Triangle(0, 1, 2, red),
        Triangle(0, 2, 1, blue),
        Triangle(1, 2, 0, blue)
      ],
      skin: const [Skin(1, .75, 0, .25), Skin(0), Skin(1)],
      other: const [Vec3(6, 7, 8), Vec3(1, 0, 0), Vec3(0, 1, 0)],
      uv: const [Vec2(.25, .5), Vec2(1, 0), Vec2(0, 1)],
      otherUV: const [Vec2(.75, 1), Vec2(1, 0), Vec2(0, 1)],
      blink: const [Vec3(-1, 2, -3), origin, origin],
    );
    final packed = a.pack();
    expect(packed.indices, [0, 1, 2, 3, 4, 5, 5, 4, 3]);
    expect(packed.vertices, hasLength(27 * 6));
    expect(packed.vertices.take(27), [
      0,
      0,
      0,
      0,
      0,
      1,
      .25,
      .5,
      6,
      7,
      8,
      .75,
      1,
      -1,
      2,
      -3,
      1,
      0,
      0,
      0,
      .75,
      .25,
      0,
      0,
      1,
      0,
      0,
    ]);
    expect(packed.vertices.skip(27 * 3).take(24), packed.vertices.take(24));
    expect(packed.vertices.skip(27 * 3 + 24).take(3), [0, 0, 1]);
    expect(rig().pack().vertices[6], -1);
  });

  test(
      'pick resolves deformed nearest surface, rejects background and clipping',
      () {
    final a = rig(
      points: [
        for (final z in const [-.5, .5]) ...[
          Vec3(-.4, -.4, z),
          Vec3(.4, -.4, z),
          Vec3(0, .4, z)
        ]
      ],
      faces: const [Triangle(0, 2, 1, red), Triangle(3, 4, 5, blue)],
      joints: const [root, Joint('near', -1, origin)],
      skin: const [Skin(1), Skin(1), Skin(1), Skin(0), Skin(0), Skin(0)],
    );
    Float32List at(Vec3 delta) => a.deform(
        a.matrices([const JointPose(), JointPose(shift: delta)]), 0, 0);
    String? pick(Vec3 delta, Offset p) =>
        a.pick(at(delta), vm.Matrix4.identity(), size, p);
    expect(pick(origin, center), 'near');
    expect(pick(const Vec3(0, 0, -1), center), 'root');
    expect(pick(const Vec3(0, 0, 2), center), 'root');
    expect(pick(const Vec3(.5, .5, 0), center), 'root');
    expect(pick(const Vec3(.5, .5, 0), const Offset(150, 25)), 'near');
    expect(pick(origin, const Offset(4, 10)), isNull);
    expect(pick(origin, const Offset(-1, 35)), isNull);
    expect(a.pick(at(origin), vm.Matrix4.zero(), size, center), isNull);
    expect(() => a.pick(Float32List(0), vm.Matrix4.identity(), size, center),
        throwsArgumentError);
  });

  test('perspective picking recovers object-space barycentric skin weights',
      () {
    // Projected triangle fills viewport. At screen centre, projected apex
    // weight is .5, but its object-space contribution is .8 (at depth 1).
    final a = rig(
      points: const [Vec3(-4, -4, -4), Vec3(4, -4, -4), Vec3(0, 1, -1)],
      skin: const [Skin(0), Skin(0), Skin(1, .8, 0, .2)],
    );
    final points = a.deform(a.matrices(const [JointPose(), JointPose()]), 0, 0);
    final camera = vm.makePerspectiveMatrix(math.pi / 2, 1, .1, 10);
    expect(a.pick(points, camera, size, center), 'arm');
    expect(a.pick(points, camera, size, const Offset(100, 90)), 'root');
  });
}
