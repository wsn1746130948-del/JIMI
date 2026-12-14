part of '../engine_3d.dart';

/// Normalized UV coordinates, with the origin at the top-left of the image.
/// A negative [x] marks an untextured vertex in a mixed mesh.
@immutable
class Vec2 {
  const Vec2(this.x, this.y);
  final double x, y;
  bool get isFinite => x.isFinite && y.isFinite;
  static const untextured = Vec2(-1, 0);
}

/// Cartesian coordinates: +X right, +Y up, +Z toward the viewer at zero yaw.
@immutable
class Vec3 {
  const Vec3(this.x, this.y, this.z);
  final double x, y, z;
  bool get isFinite => x.isFinite && y.isFinite && z.isFinite;
  Vec3 operator +(Vec3 v) => Vec3(x + v.x, y + v.y, z + v.z);
  Vec3 operator -(Vec3 v) => Vec3(x - v.x, y - v.y, z - v.z);
  Vec3 operator *(double s) => Vec3(x * s, y * s, z * s);
  double dot(Vec3 v) => x * v.x + y * v.y + z * v.z;
  Vec3 cross(Vec3 v) =>
      Vec3(y * v.z - z * v.y, z * v.x - x * v.z, x * v.y - y * v.x);
  double get length => math.sqrt(dot(this));
}

/// Zero-based indices. Faces are opaque and double-sided. The face color
/// modulates the texture, so use white for untinted photographic surfaces.
@immutable
class Triangle {
  const Triangle(this.a, this.b, this.c, this.color);
  final int a, b, c;
  final Color color;
}

/// Optional lighting for textured surfaces. Solid faces keep their original light.
enum MeshLighting {
  /// Subtle neutral texture modulation, compatible with earlier meshes.
  standard,

  /// Warm directional key, sky fill and cool rim for photographic textures.
  portrait,
}

/// An immutable mesh. The first render prepares a static visibility tree.
/// By default the focus and framing radius fit the model's bounding sphere.
class Mesh {
  Mesh(
      {required Iterable<Vec3> vertices,
      required Iterable<Triangle> triangles,
      Iterable<Vec2>? texCoords,
      this.texture,
      this.lighting = MeshLighting.standard,
      Vec3? focus,
      double? radius,
      this.groundY})
      : texCoords = texCoords == null ? null : List.unmodifiable(texCoords),
        vertices = List.unmodifiable(vertices),
        triangles = List.unmodifiable(triangles) {
    if (this.vertices.isEmpty ||
        this.triangles.isEmpty ||
        this.vertices.any((v) => !v.isFinite) ||
        !(groundY?.isFinite ?? true)) {
      throw ArgumentError('Expected finite vertices and non-empty triangles.');
    }
    double mid(Iterable<double> values) =>
        (values.reduce(math.max) + values.reduce(math.min)) * .5;
    this.focus = focus ??
        Vec3(
            mid(this.vertices.map((v) => v.x)),
            mid(this.vertices.map((v) => v.y)),
            mid(this.vertices.map((v) => v.z)));
    final extent =
        this.vertices.map((v) => (v - this.focus).length).reduce(math.max);
    this.radius = radius ?? extent;
    if (!this.focus.isFinite ||
        !this.radius.isFinite ||
        !extent.isFinite ||
        this.radius <= 0 ||
        extent > this.radius * 3.0) {
      throw ArgumentError(
          'Use a finite positive framing radius covering at least one third of the extent.');
    }
    final n = this.vertices.length;
    final uv = this.texCoords;
    if (uv == null && texture != null) {
      throw ArgumentError('An image texture requires texCoords.');
    }
    if (uv != null &&
        (uv.length != n ||
            uv.any((v) =>
                !v.isFinite ||
                v.x > 1 ||
                (v.x >= 0 && (v.y < 0 || v.y > 1))))) {
      throw ArgumentError(
          'Expected one normalized UV or untextured marker per vertex.');
    }
    for (final f in this.triangles) {
      if (f.a < 0 || f.a >= n || f.b < 0 || f.b >= n || f.c < 0 || f.c >= n) {
        throw ArgumentError('Triangle index outside mesh of $n vertices.');
      }
      if (uv != null &&
          ((uv[f.a].x < 0) != (uv[f.b].x < 0) ||
              (uv[f.a].x < 0) != (uv[f.c].x < 0))) {
        throw ArgumentError(
            'A triangle cannot mix UVs and untextured markers. Duplicate seam vertices.');
      }
      final a = this.vertices[f.a],
          b = this.vertices[f.b],
          c = this.vertices[f.c];
      final area = ((b - a) * (1 / this.radius))
          .cross((c - a) * (1 / this.radius))
          .length;
      if (area < 1e-12 || !area.isFinite) {
        throw ArgumentError('Degenerate triangle ${f.a},${f.b},${f.c}.');
      }
    }
  }
  final List<Vec3> vertices;
  final List<Triangle> triangles;

  /// One entry per vertex. Duplicate vertices at UV and material seams.
  final List<Vec2>? texCoords;

  /// A borrowed image. The host owns the handle through the last render.
  /// Without an image, all faces use their original flat color.
  final ui.Image? texture;

  /// Select the lighting used while sampling the texture.
  final MeshLighting lighting;
  late final Vec3 focus;
  late final double radius;

  /// Optional model-space ground level for a soft contact shadow.
  final double? groundY;
}

/// Texture coordinates in image pixels and an object-space smooth normal.
/// All interpolation at a BSP cut uses the same fraction as its 3D position.
class _Sample {
  _Sample(this.u, this.v, this.normal, this.cover);
  // One sample always represents a single position: split vertices create
  // new samples and share them only along that exact cut. Index reuse is
  // limited to one material batch, one face tint and one normal direction.
  int batch = 0, index = 0;
  Color? tint;
  final double cover;
  final double u, v;
  final Vec3 normal;
  _Sample interpolate(_Sample other, double t) {
    final b = normal * (1 - t) + other.normal * t;
    final length = b.length;
    return _Sample(
        u + (other.u - u) * t,
        v + (other.v - v) * t,
        length > 1e-10 ? b * (1 / length) : normal,
        cover + (other.cover - cover) * t);
  }
}

/// Static BSP. Split crossing triangles once in object space, then visit the
/// half spaces in camera-dependent order. No per-frame bitmap or depth buffer.
class _Poly {
  _Poly(this.points, this.normal, this.color, this.samples)
      : d = normal.dot(points.first);
  final List<Vec3> points;
  final List<_Sample>? samples;
  final Vec3 normal;
  final Color color;
  final double d;
  static const eps = 1e-8;
  double depth = 0;
  double side(Vec3 v) => normal.dot(v) - d;
  int classify(_Poly p) {
    int flag = 0;
    final points = p.points;
    for (var i = 0; i < points.length; i++) {
      final s = side(points[i]);
      if (s > eps) {
        flag |= 1;
      } else if (s < -eps) {
        flag |= 2;
      }
      if (flag == 3) break;
    }
    return flag;
  }

  void split(_Poly p, List<_Poly> plus, List<_Poly> minus) {
    final a = <Vec3>[], b = <Vec3>[];
    final uv = p.samples;
    final aUV = uv == null ? null : <_Sample>[],
        bUV = uv == null ? null : <_Sample>[];
    var prev = p.points.last, pd = side(prev);
    var from = uv?.last;
    for (var i = 0; i < p.points.length; i++) {
      final v = p.points[i];
      final to = uv?[i];
      final vd = side(v);
      if ((vd > eps && pd < -eps) || (vd < -eps && pd > eps)) {
        final t = pd / (pd - vd);
        final x = prev + (v - prev) * t;
        if (to != null) {
          final cut = from!.interpolate(to, t);
          aUV!.add(cut);
          bUV!.add(cut);
        }
        a.add(x);
        b.add(x);
      }
      if (vd >= -eps) {
        a.add(v);
        aUV?.add(to!);
      }
      if (vd <= eps) {
        b.add(v);
        bUV?.add(to!);
      }
      from = to;
      prev = v;
      pd = vd;
    }
    if (a.length >= 3) plus.add(_Poly(a, p.normal, p.color, aUV));
    if (b.length >= 3) minus.add(_Poly(b, p.normal, p.color, bUV));
  }
}

class _Node {
  _Node(List<_Poly> faces, int depth, _Budget budget) {
    // Bound preprocessing for unusually dense or intersecting user meshes.
    // Deep leaves fall back to local painter sorting.
    if (depth >= 96 || budget.left <= 0 || faces.length > 18000) {
      local = faces;
      fallback = true;
      return;
    }
    var best = 1 << 30;
    final probes = math.min(9, faces.length);
    probe:
    for (var i = 0; i < probes; i++) {
      final test = faces[(i * faces.length) ~/ probes];
      int cut = 0, a = 0, b = 0;
      for (final f in faces) {
        switch (test.classify(f)) {
          case 1:
            a++;
          case 2:
            b++;
          case 3:
            cut++;
        }
        // Scores can only increase. An equal score keeps the earlier plane.
        if (cut * 5 + math.max<int>(a, b) >= best) continue probe;
      }
      final score = cut * 5 + math.max<int>(a, b);
      if (score < best) {
        plane = test;
        best = score;
      }
    }
    final a = <_Poly>[], b = <_Poly>[];
    local = [];
    for (final f in faces) {
      switch (plane.classify(f)) {
        case 0:
          local.add(f);
        case 1:
          a.add(f);
        case 2:
          b.add(f);
        case 3:
          plane.split(f, a, b);
          budget.left--;
      }
    }
    if (a.isNotEmpty) positive = _Node(a, depth + 1, budget);
    if (b.isNotEmpty) negative = _Node(b, depth + 1, budget);
  }
  late _Poly plane;
  late List<_Poly> local;
  _Node? positive, negative;
  bool fallback = false;
  int get count =>
      local.fold<int>(0, (v, p) => v + p.points.length - 2) +
      (positive?.count ?? 0) +
      (negative?.count ?? 0);
  void visit(Vec3 eye, void Function(_Poly) emit) {
    if (fallback) {
      // Project each centroid once instead of for every sort comparison.
      // Sum in polygon order to keep even depth ties unchanged.
      for (final p in local) {
        double sum = 0;
        for (final v in p.points) {
          sum += eye.dot(v);
        }
        p.depth = sum / p.points.length;
      }
      local.sort((a, b) => a.depth.compareTo(b.depth));
      for (final face in local) {
        emit(face);
      }
      return;
    }
    final above = plane.side(eye) >= 0;
    (above ? negative : positive)?.visit(eye, emit);
    for (final face in local) {
      emit(face);
    }
    (above ? positive : negative)?.visit(eye, emit);
  }
}

class _Budget {
  int left = 27000;
}
