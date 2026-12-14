import 'dart:typed_data';
import 'dart:ui' show Offset, Size;
import 'package:engine_3d/engine_3d.dart';
import 'package:engine_acceptance/portrait_body.dart';
import 'package:engine_acceptance/portrait_head.dart';
import 'package:engine_acceptance/portrait_rig.dart';
import 'package:engine_performance/engine_performance.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:vector_math/vector_math_64.dart' as vm;

void main() {
  final rig = buildPortraitRig();
  Float32List posed(PoseFrame f) =>
      rig.deform(rig.matrices(portraitPose(f)), f.smile, f.blink);
  final rest = posed(const PoseFrame());
  Vec3 point(Float32List p, int i) =>
      Vec3(p[3 * i], p[3 * i + 1], p[3 * i + 2]);

  test('two original expressions re-lofted on a common seam and topology', () {
    final a = buildRigHead(serious: true).mesh;
    final b = buildRigHead(serious: false).mesh;
    expect(a.vertices.length, b.vertices.length);
    expect(a.triangles.length, b.triangles.length);
    for (final (i, t) in a.triangles.indexed) {
      final s = b.triangles[i];
      if (t.a != s.a || t.b != s.b || t.c != s.c || t.color != s.color) {
        fail('morph mismatch at triangle $i');
      }
    }
    expect(
      buildPortraitHead().vertices.length,
      isNot(buildPortraitHead(serious: true).vertices.length),
    );
    final offset = buildRigBody().mesh.vertices.length;
    final half = posed(const PoseFrame(smile: .5));
    var moved = 0;
    var newUVs = 0;
    for (var j = 0; j < a.vertices.length; j++) {
      final i = offset + j;
      final p = a.vertices[j];
      final q = b.vertices[j];
      if ((point(half, i) - (p + q) * .5).length > 1e-5)
        fail('wrong smile at $i');
      if ((p - q).length > .025) moved++;
      if ((rig.mesh.texCoords![i].x - rig.smileUV[i].x).abs() > .15) newUVs++;
    }
    expect(moved, greaterThan(2000));
    expect(newUVs, greaterThan(1000));
    expect(rig.pack().indices.length, rig.mesh.triangles.length * 3);
  });

  test('only eyelids compress on blink, even during a smile', () {
    final open = posed(const PoseFrame(smile: .63));
    final shut = posed(const PoseFrame(smile: .63, blink: 1));
    int right = 0, left = 0;
    for (var i = 0; i < rig.skin.length; i++) {
      final shift = point(shut, i) - point(open, i);
      if (shift.length < .0001) continue;
      // No spectacle rims, hair, neck, or jacket vertices.
      expect(rig.mesh.texCoords![i].x, greaterThan(0));
      final p = rig.mesh.vertices[i];
      expect(p.z, greaterThan(.26));
      expect(p.y, inInclusiveRange(5.45, 5.55));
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
          if (s.b == wrist && s.wb > .98) i,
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
        joints.add(rig.joints[rig.skin[i].b].name);
      }
    }
    expect(joints, {'hem', 'hair'});
  });
}
