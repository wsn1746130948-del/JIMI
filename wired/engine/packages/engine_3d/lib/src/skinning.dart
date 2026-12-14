part of '../avatar.dart';

/// Bind-space pivot. A root's parent is -1. Order parents before children.
@immutable
class Joint {
  const Joint(this.name, this.parent, this.pivot);
  final String name;
  final int parent;
  final Vec3 pivot;
}

/// Four index/weight pairs. Unused influences still need valid indices since
/// a vertex shader can fetch each matrix before applying zero weights.
@immutable
class Skin {
  const Skin(this.a,
      [this.wa = 1,
      this.b = 0,
      this.wb = 0,
      this.c = 0,
      this.wc = 0,
      this.d = 0,
      this.wd = 0]);
  final int a, b, c, d;
  final double wa, wb, wc, wd;
}

/// Intrinsic action in the parent's rest frame. Angles are radians. A point
/// rotates around the bind pivot in X, Y, Z order, translates by [shift],
/// then inherits the parent's entire transformation.
@immutable
class JointPose {
  const JointPose({
    this.x = 0,
    this.y = 0,
    this.z = 0,
    this.shift = const Vec3(0, 0, 0),
  });
  final double x, y, z;
  final Vec3 shift;
}

/// Indexed skeletal mesh with two expression targets. Each source vertex
/// corresponds to exactly one alternate point, UV, eyelid offset and skin.
/// Supply the base data and zero offsets for rigs without face animation.
class AvatarRig {
  AvatarRig({
    required this.mesh,
    required List<Joint> joints,
    required List<Skin> skin,
    required List<Vec3> smilePositions,
    required List<Vec2> smileUV,
    required List<Vec3> blinkDeltas,
  })  : joints = List.unmodifiable(joints),
        skin = List.unmodifiable(skin),
        smilePositions = List.unmodifiable(smilePositions),
        smileUV = List.unmodifiable(smileUV),
        blinkDeltas = List.unmodifiable(blinkDeltas) {
    final n = mesh.vertices.length;
    if (joints.isEmpty ||
        joints.length > 32 ||
        n > 262144 ||
        mesh.triangles.length > 500000 ||
        skin.length != n ||
        smilePositions.length != n ||
        smileUV.length != n ||
        blinkDeltas.length != n) {
      throw ArgumentError('Invalid rig size or mismatched vertex streams.');
    }
    final names = <String>{};
    for (var i = 0; i < joints.length; i++) {
      final j = joints[i];
      if (j.parent < -1 ||
          j.parent >= i ||
          !j.pivot.isFinite ||
          j.name.trim().isEmpty ||
          !names.add(j.name)) {
        throw ArgumentError('Invalid or duplicate joint at index $i.');
      }
    }
    bool influence(int index, double w) =>
        index >= 0 && index < joints.length && w >= 0 && w <= 1;
    for (var i = 0; i < n; i++) {
      final s = skin[i], uv = smileUV[i];
      if (!influence(s.a, s.wa) ||
          !influence(s.b, s.wb) ||
          !influence(s.c, s.wc) ||
          !influence(s.d, s.wd) ||
          (s.wa + s.wb + s.wc + s.wd - 1).abs() > 1e-6) {
        throw ArgumentError('Invalid skin at vertex $i.');
      }
      if (!smilePositions[i].isFinite ||
          !blinkDeltas[i].isFinite ||
          !uv.isFinite ||
          uv.x > 1 ||
          (uv.x >= 0 && (uv.y < 0 || uv.y > 1)) ||
          (uv.x < 0) != ((mesh.texCoords?[i].x ?? -1) < 0)) {
        throw ArgumentError('Invalid expression target at vertex $i.');
      }
    }
  }

  final Mesh mesh;
  final List<Joint> joints;
  final List<Skin> skin;
  final List<Vec3> smilePositions, blinkDeltas;
  final List<Vec2> smileUV;

  /// Skin matrices in joint order. Only these matrices and the expression
  /// coefficients change each frame. All rig vertices stay in bind space.
  Float32List matrices(List<JointPose> poses) {
    if (poses.length != joints.length) {
      throw ArgumentError('Supply one pose per joint.');
    }
    final world = <vm.Matrix4>[];
    final out = Float32List(16 * poses.length);
    for (var i = 0; i < poses.length; i++) {
      final j = joints[i], p = poses[i], c = j.pivot;
      if (!p.x.isFinite ||
          !p.y.isFinite ||
          !p.z.isFinite ||
          !p.shift.isFinite) {
        throw ArgumentError('Nonfinite pose at joint $i.');
      }
      final m = j.parent < 0
          ? vm.Matrix4.identity()
          : vm.Matrix4.copy(world[j.parent]);
      m
        ..translateByDouble(
            c.x + p.shift.x, c.y + p.shift.y, c.z + p.shift.z, 1)
        ..rotateZ(p.z)
        ..rotateY(p.y)
        ..rotateX(p.x)
        ..translateByDouble(-c.x, -c.y, -c.z, 1);
      world.add(m);
      out.setRange(16 * i, 16 * (i + 1), m.storage);
    }
    if (out.any((v) => !v.isFinite)) throw ArgumentError('Matrix overflow.');
    return out;
  }

  /// CPU counterpart of the vertex shader, for precision hit tests or
  /// software drawing. The result contains xyz triples in source mesh order.
  Float32List deform(Float32List matrices, double smile, double blink) {
    if (matrices.length != 16 * joints.length ||
        matrices.any((n) => !n.isFinite) ||
        !(smile >= 0 && smile <= 1 && blink >= 0 && blink <= 1)) {
      throw ArgumentError('Invalid skin matrices or expression weights.');
    }
    final out = Float32List(3 * skin.length);
    final m = matrices;
    for (var i = 0; i < skin.length; i++) {
      final rest = mesh.vertices[i],
          alt = smilePositions[i],
          eye = blinkDeltas[i];
      final x = rest.x + (alt.x - rest.x) * smile + blink * eye.x;
      final y = rest.y + (alt.y - rest.y) * smile + blink * eye.y;
      final z = rest.z + (alt.z - rest.z) * smile + blink * eye.z;
      final s = skin[i];
      var px = 0.0, py = 0.0, pz = 0.0;
      void add(int joint, double w) {
        if (w == 0) return;
        final j = 16 * joint;
        px += w * (x * m[j] + y * m[j + 4] + z * m[j + 8] + m[j + 12]);
        py += w * (x * m[j + 1] + y * m[j + 5] + z * m[j + 9] + m[j + 13]);
        pz += w * (x * m[j + 2] + y * m[j + 6] + z * m[j + 10] + m[j + 14]);
      }

      add(s.a, s.wa);
      add(s.b, s.wb);
      add(s.c, s.wc);
      add(s.d, s.wd);
      out[i * 3] = px;
      out[i * 3 + 1] = py;
      out[i * 3 + 2] = pz;
    }
    return out;
  }

  /// Single immutable upload per model. The 27-float GLES layout is position,
  /// normal, UV, alternate position and UV, blink delta, joints, weights,
  /// and tint. Adjacent faces of different tints need distinct GPU vertices.
  ({Float32List vertices, Int32List indices}) pack() {
    final points = mesh.vertices;
    final normal = List.filled(points.length, const Vec3(0, 0, 0));
    final indices = Int32List(mesh.triangles.length * 3);
    final slots = <(int, Color), int>{};
    var corner = 0;
    for (final f in mesh.triangles) {
      final a = points[f.a];
      final n = (points[f.b] - a).cross(points[f.c] - a);
      for (final i in [f.a, f.b, f.c]) {
        // Double-sided imports need consistent winding for smooth normals.
        final sum = normal[i];
        normal[i] = sum.dot(n) < 0 ? sum - n : sum + n;
        indices[corner++] = slots.putIfAbsent((i, f.color), () => slots.length);
      }
      if (slots.length > 262144) {
        throw ArgumentError('Too many GPU vertices after tint splitting.');
      }
    }
    // Join matching positions on UV seams without smoothing hard corners.
    final seams = <(double, double, double), List<int>>{};
    for (var i = 0; i < points.length; i++) {
      final v = points[i];
      (seams[(v.x, v.y, v.z)] ??= <int>[]).add(i);
    }
    for (final seam in seams.values) {
      if (seam.length <= 1) continue;
      final first = seam.first;
      var sum = normal[first];
      final smooth = <int>[first];
      for (var j = 1; j < seam.length; j++) {
        final i = seam[j], n = normal[i];
        final dot = n.dot(sum);
        if (dot.abs() > .72 * n.length * sum.length) {
          sum = dot < 0 ? sum - n : sum + n;
          smooth.add(i);
        }
      }
      for (final i in smooth) {
        normal[i] = sum;
      }
    }
    final vertices = Float32List(27 * slots.length);
    slots.forEach((key, slot) {
      final (i, tint) = key;
      final p = points[i], uv = mesh.texCoords?[i] ?? Vec2.untextured;
      final q = smilePositions[i], st = smileUV[i];
      final s = skin[i], delta = blinkDeltas[i];
      final length = normal[i].length;
      final n = length > 0 ? normal[i] * (1 / length) : const Vec3(0, 0, 1);
      vertices.setAll(slot * 27, [
        p.x,
        p.y,
        p.z,
        n.x,
        n.y,
        n.z,
        uv.x,
        uv.y,
        q.x,
        q.y,
        q.z,
        st.x,
        st.y,
        delta.x,
        delta.y,
        delta.z,
        s.a.toDouble(),
        s.b.toDouble(),
        s.c.toDouble(),
        s.d.toDouble(),
        s.wa,
        s.wb,
        s.wc,
        s.wd,
        tint.r,
        tint.g,
        tint.b
      ]);
    });
    if (vertices.any((v) => !v.isFinite)) {
      throw ArgumentError('Vertex attributes exceed GPU range.');
    }
    return (vertices: vertices, indices: indices);
  }

  /// Return the strongest bone at the closest visible point of the deformed
  /// mesh. Unproject the tap through the same GL near/far planes as the GPU,
  /// then use barycentric weights in object space for perspective correctness.
  String? pick(
      Float32List positions, vm.Matrix4 projection, Size size, Offset local) {
    if (positions.length != skin.length * 3) {
      throw ArgumentError('Expected deformed xyz triples in mesh order.');
    }
    if (!size.isFinite || size.isEmpty || !size.contains(local)) return null;
    final inverse = vm.Matrix4.tryInvert(projection);
    if (inverse == null) return null;
    final x = 2 * local.dx / size.width - 1;
    final y = 1 - 2 * local.dy / size.height;
    Vec3 unproject(double z) {
      final v = inverse.transform(vm.Vector4(x, y, z, 1));
      return Vec3(v.x / v.w, v.y / v.w, v.z / v.w);
    }

    final origin = unproject(-1), dir = unproject(1) - origin;
    if (!origin.isFinite || !dir.isFinite) return null;

    Vec3 point(int i) =>
        Vec3(positions[i * 3], positions[i * 3 + 1], positions[i * 3 + 2]);
    var nearest = double.infinity;
    Triangle? hit;
    var u = 0.0, v = 0.0;
    for (final t in mesh.triangles) {
      final a = point(t.a), left = point(t.b) - a, right = point(t.c) - a;
      final p = dir.cross(right);
      final det = left.dot(p);
      if (det == 0) continue;
      final diff = origin - a;
      final b = diff.dot(p) / det;
      if (b < 0 || b > 1) continue;
      final q = diff.cross(left);
      final c = dir.dot(q) / det;
      if (c < 0 || b + c > 1) continue;
      final depth = right.dot(q) / det;
      if (depth >= 0 && depth <= 1 && depth < nearest) {
        nearest = depth;
        hit = t;
        u = b;
        v = c;
      }
    }
    if (hit == null) return null;
    final weights = Float64List(joints.length);
    void add(int i, double w) {
      final s = skin[i];
      weights[s.a] += w * s.wa;
      weights[s.b] += w * s.wb;
      weights[s.c] += w * s.wc;
      weights[s.d] += w * s.wd;
    }

    add(hit.a, 1 - u - v);
    add(hit.b, u);
    add(hit.c, v);
    var best = 0;
    for (var i = 1; i < weights.length; i++) {
      if (weights[i] > weights[best]) best = i;
    }
    return joints[best].name;
  }
}
