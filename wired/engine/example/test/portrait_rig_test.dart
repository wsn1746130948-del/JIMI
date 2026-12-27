import 'dart:typed_data';
import 'dart:ui' show Offset, Size;
import 'package:engine_3d/engine_3d.dart';
import 'package:engine_acceptance/robot.dart';
import 'package:engine_performance/engine_performance.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:vector_math/vector_math_64.dart' as vm;

void main() {
  final rig = buildRobotRig();
  Float32List posed(PoseFrame f) =>
      rig.deform(rig.matrices(robotPose(f)), f.smile, f.blink);
  final rest = posed(const PoseFrame());
  Vec3 point(Float32List p, int i) =>
      Vec3(p[3 * i], p[3 * i + 1], p[3 * i + 2]);

  test('every robot part is closed with a consistent winding', () {
    final edges = <(int, int)>{};
    for (final t in robotMesh.triangles) {
      for (final edge in [(t.a, t.b), (t.b, t.c), (t.c, t.a)]) {
        if (!edges.add(edge)) fail('duplicate directed edge $edge');
      }
    }
    for (final (a, b) in edges) {
      if (!edges.contains((b, a))) fail('open edge $a, $b');
    }
    expect(edges.length, robotMesh.triangles.length * 3);
  });

  test('both robot expressions have identical topology and rigid shells', () {
    final a = seriousRobotMesh;
    final b = robotMesh;
    expect(a.vertices.length, b.vertices.length);
    expect(a.triangles.length, b.triangles.length);
    for (final (i, t) in a.triangles.indexed) {
      final s = b.triangles[i];
      if (t.a != s.a || t.b != s.b || t.c != s.c || t.color != s.color) {
        fail('morph mismatch at triangle $i');
      }
    }
    expect(a.vertices, isNot(orderedEquals(b.vertices)));
    expect(rig.mesh, same(a));
    final half = posed(const PoseFrame(smile: .5));
    var moved = 0;
    var newUVs = 0;
    for (var i = 0; i < a.vertices.length; i++) {
      final p = a.vertices[i];
      final q = b.vertices[i];
      if ((point(half, i) - (p + q) * .5).length > 1e-5)
        fail('wrong smile at $i');
      final led = a.texCoords![i].x >= 0;
      if ((p - q).length > .0001) {
        expect(led, isTrue);
        expect(p.y, lessThan(5.25));
        expect(q.x, p.x);
        expect(q.z, p.z);
        expect(q.y, p.x.abs() > .19 ? greaterThan(p.y) : lessThan(p.y));
        moved++;
      }
      if (led) {
        expect(a.texCoords![i].x, .75);
        expect(rig.smileUV[i].x, .25);
        newUVs++;
      } else {
        expect(rig.smileUV[i].x, lessThan(0));
      }
    }
    // Nine mouth LEDs with three rings of eight points plus two poles each.
    expect(moved, 9 * (3 * 8 + 2));
    expect(newUVs, moved + 2 * (7 * 14 + 2));
    expect(rig.pack().indices.length, rig.mesh.triangles.length * 3);
  });

  test('only the two eye LEDs compress on blink, even during a smile', () {
    final open = posed(const PoseFrame(smile: .63));
    final shut = posed(const PoseFrame(smile: .63, blink: 1));
    int right = 0, left = 0;
    for (var i = 0; i < rig.skin.length; i++) {
      final shift = point(shut, i) - point(open, i);
      if (shift.length < .0001) continue;
      // Mouth, visor and casing stay fixed.
      expect(rig.mesh.texCoords![i].x, greaterThan(0));
      final p = rig.mesh.vertices[i];
      expect(p.z, greaterThan(.68));
      expect(p.y, inInclusiveRange(5.37, 5.63));
      expect(point(shut, i).y, closeTo(5.5 + (p.y - 5.5) * .12, 1e-5));
      if (p.x > 0) {
        right++;
      } else {
        left++;
      }
    }
    expect(right, greaterThan(12));
    expect(left, greaterThan(12));
  });

  test(
    'wave keeps boots rooted, exposes palm above shoulder, and stays pickable',
    () {
      final projection =
          vm.Matrix4.identity()
            ..scaleByDouble(.5, .25, -.2, 1)
            ..translateByDouble(0, -3.2, 0, 1);
      const size = Size(400, 800);
      final wrist = rig.joints.indexWhere((j) => j.name == 'wrist');
      final hand = [
        for (final (i, s) in rig.skin.indexed)
          if (s.a == wrist && s.wa > .98) i,
      ];
      final boots = [
        for (final (i, v) in rig.mesh.vertices.indexed)
          if (v.y < .40) i,
      ];
      expect(hand.length, greaterThan(250));
      expect(boots, isNotEmpty);
      Vec3 center(Float32List pos) =>
          hand.fold(const Vec3(0, 0, 0), (p, i) => p + point(pos, i)) *
          (1 / hand.length);
      expect(center(rest).y, lessThan(3.2));
      for (final w in [-1.0, 0.0, 1.0]) {
        final up = posed(
          PoseFrame(
            wave: 1,
            wrist: w,
            breath: .7,
            sway: .03,
            smile: .5,
            hair: .09,
          ),
        );
        final p = center(up);
        expect(p.y, greaterThan(5));
        expect(p.x, inInclusiveRange(.52, 1.44));
        expect(p.z, greaterThan(.1));
        for (final i in boots) {
          if ((point(up, i) - point(rest, i)).length > .00001)
            fail('floating foot');
        }
        expect(
          rig.pick(
            up,
            projection,
            size,
            Offset(200 + 100 * p.x, 720 - 100 * p.y),
          ),
          'wrist',
        );
      }
      expect(rig.pick(rest, projection, size, const Offset(200, 171)), 'head');
      expect(rig.pick(rest, projection, size, const Offset(200, 328)), 'spine');
    },
  );

  test('independent secondary joints leave the head and chest anchored', () {
    final moved = posed(const PoseFrame(hem: .06, hair: -.105));
    final joints = <String>{};
    for (var i = 0; i < rig.skin.length; i++) {
      if ((point(rest, i) - point(moved, i)).length > .0001) {
        joints.add(rig.joints[rig.skin[i].a].name);
      }
    }
    expect(joints, {'belt', 'antenna'});
  });
}
