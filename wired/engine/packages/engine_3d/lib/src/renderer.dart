part of '../engine_3d.dart';

// Bake a soft approximation of overhead occlusion using twelve projected
// vertex clouds. Dense areas like the head shade the neck. A wide depth
// bias rejects adjacent surface points. Costs O(vertices), once per mesh.
Float32List _skyCover(List<Vec3> vertices, List<Triangle> triangles) {
  const n = 96;
  const views = 12;
  final depths = Float32List(n * n);
  final cover = Float32List(vertices.length);
  // Ignore orphan vertices in imported meshes. They cast no shadow.
  final used = Uint8List(vertices.length);
  for (final f in triangles) {
    used[f.a] = used[f.b] = used[f.c] = 1;
  }
  final indices = [
    for (int i = 0; i < vertices.length; i++)
      if (used[i] != 0) i
  ];
  final center = indices.fold(const Vec3(0, 0, 0), (a, i) => a + vertices[i]) *
      (1 / indices.length);
  final points = [for (final i in indices) vertices[i] - center];
  final extent = points.map((v) => v.length).reduce(math.max);
  final scale = (n - 4) * .5 / extent;
  final u = Float32List(vertices.length),
      v = Float32List(vertices.length),
      d = Float32List(vertices.length);
  for (int j = 0; j < views; j++) {
    final s = math.sin(j * 2 * math.pi / views),
        c = math.cos(j * 2 * math.pi / views);
    final tilt = .27 + .24 * (j % 3);
    final up = math.sqrt(1 - tilt * tilt);
    depths.fillRange(0, depths.length, double.negativeInfinity);
    for (int i = 0; i < points.length; i++) {
      final p = points[i];
      final x = c * p.x + s * p.z;
      final y = -s * p.x + c * p.z;
      u[i] = scale * x + n * .5;
      v[i] = scale * (up * y - tilt * p.y) + n * .5;
      d[i] = scale * (up * p.y + tilt * y);
      final cell = u[i].round() + n * v[i].round();
      if (depths[cell] < d[i]) depths[cell] = d[i];
    }
    for (int i = 0; i < points.length; i++) {
      final x = u[i].floor(), y = v[i].floor();
      final a = u[i] - x, b = v[i] - y;
      final k = x + n * y;
      final h = d[i];
      double tap(int t) => ((depths[t] - h - 2.1) * .28).clamp(0.0, 1.0);
      cover[indices[i]] += (((1 - a) * tap(k) + a * tap(k + 1)) * (1 - b) +
              ((1 - a) * tap(k + n) + a * tap(k + n + 1)) * b) /
          views;
    }
  }
  return cover;
}

// A UV split may duplicate an otherwise smooth vertex. Only join normals
// with similar tangent planes. Preserve sharp boundaries on collars or rims.
void _smoothSeams(List<Vec3> vertices, List<Vec3> normals) {
  final heads = <(int, int, int), int>{};
  final canonical = Int32List(vertices.length);
  for (int i = 0; i < vertices.length; i++) {
    final v = vertices[i];
    final key = ((v.x * 1e8).round(), (v.y * 1e8).round(), (v.z * 1e8).round());
    final first = heads.putIfAbsent(key, () => i);
    canonical[i] = i;
    if (first == i) continue;
    final sum = normals[first], n = normals[i], dot = sum.dot(n);
    if (dot.abs() < .72 * sum.length * n.length) continue;
    normals[first] = dot < 0 ? sum - n : sum + n;
    canonical[i] = first;
  }
  for (int i = 0; i < vertices.length; i++) {
    normals[i] = normals[canonical[i]];
  }
}

// Send only mesh data across isolates. Image handles and the Flutter canvas
// stay on the UI isolate. No rasterization or texture decoding in the worker.
class _MeshData {
  _MeshData(Mesh mesh)
      : vertices = mesh.vertices,
        triangles = mesh.triangles,
        focus = mesh.focus,
        radius = mesh.radius,
        texCoords = mesh.texCoords,
        lighting = mesh.lighting,
        width = mesh.texture?.width ?? 0,
        height = mesh.texture?.height ?? 0;

  final List<Vec3> vertices;
  final List<Triangle> triangles;
  final Vec3 focus;
  final double radius;
  final List<Vec2>? texCoords;
  final MeshLighting lighting;
  final int width, height;
}

// Vertex indices are local to one batch. Recycle these staging buffers as
// soon as Vertices.raw has copied a batch, including on very large meshes.
const _batchCorners = 60000;

class _Prepared {
  _Prepared(_MeshData mesh) {
    vertices = [
      for (final v in mesh.vertices) (v - mesh.focus) * (1 / mesh.radius)
    ];
    final samples = mesh.width == 0 ? null : _prepareSamples(mesh);
    final polygons = <_Poly>[];
    for (final f in mesh.triangles) {
      final a = vertices[f.a], b = vertices[f.b], c = vertices[f.c];
      final n = (b - a).cross(c - a);
      final projected = samples == null || samples[f.a] == null
          ? null
          : [samples[f.a]!, samples[f.b]!, samples[f.c]!];
      // Orient the three smooth normals towards their own face before
      // clipping. Otherwise a reversed winding can zero an interpolant.
      if (projected != null && mesh.lighting == MeshLighting.portrait) {
        for (var i = 0; i < 3; i++) {
          final s = projected[i];
          if (s.normal.dot(n) < 0) {
            projected[i] = _Sample(s.u, s.v, s.normal * -1, s.cover);
          }
        }
      }
      polygons.add(_Poly([a, b, c], n * (1 / n.length), f.color, projected));
    }
    root = _Node(polygons, 0, _Budget());
    final count = math.min(root.count * 3, _batchCorners);
    positions = Float32List(count * 2);
    colors = Int32List(count);
    if (samples != null) {
      uv = Float32List(count * 2);
      indices = Uint16List(count);
    }
  }
  Float32List? uv;
  Uint16List? indices;
  int batch = 0;

  List<_Sample?> _prepareSamples(_MeshData mesh) {
    final uv = mesh.texCoords!;
    final cover = mesh.lighting == MeshLighting.portrait
        ? _skyCover(vertices, mesh.triangles)
        : null;
    final normals = List.filled(vertices.length, const Vec3(0, 0, 0));
    // Weight unit normals by triangle area. Consistently orient neighboring
    // normals even when two-sided imports contain a reversed triangle.
    void accumulate(int i, Vec3 n) {
      final sum = normals[i];
      normals[i] = sum.dot(n) < 0 ? sum - n : sum + n;
    }

    for (final f in mesh.triangles) {
      if (uv[f.a].x < 0) continue;
      final a = vertices[f.a];
      final n = (vertices[f.b] - a).cross(vertices[f.c] - a);
      accumulate(f.a, n);
      accumulate(f.b, n);
      accumulate(f.c, n);
    }
    if (cover != null) _smoothSeams(vertices, normals);
    return List<_Sample?>.generate(uv.length, (i) {
      if (uv[i].x < 0) return null;
      final n = normals[i], length = n.length;
      return _Sample(
          uv[i].x * mesh.width,
          uv[i].y * mesh.height,
          length > 1e-14 ? n * (1 / length) : const Vec3(0, 0, 1),
          cover?[i] ?? 0);
    }, growable: false);
  }

  late final List<Vec3> vertices;
  late final _Node root;
  late final Float32List positions;
  late final Int32List colors;
  Float32List? edges;
}

// Keep these tight-loop clamps specialized for normalized light and packed
// color. Clamp after rounding each color channel, including wide-gamut tints.
double _saturate(double value) => value <= 0 ? 0 : (value < 1 ? value : 1);

int _channel(double scaled) {
  final value = scaled.round();
  return value < 0 ? 0 : (value > 255 ? 255 : value);
}

// Screen-relative softbox, sky and a narrow cool kicker. Its vertex colour
// is the backdrop in BlendMode.overlay: 0.5 is neutral, below neutral scales
// reflectance, above it mixes only the texture's remaining highlight headroom.
int _portraitLight(double x, double y, double z, Color tint, double cover) {
  final ndl = -.56 * x + .58 * y + .59 * z;
  final wrap = _saturate((ndl + .34) / 1.34);
  final sky = _saturate(.5 + .5 * y);
  final right = _saturate(.82 * x + .42 * y - .21 * z);
  final edge = 1 - _saturate(z.abs());
  final rim = edge * edge * (.25 + .75 * right);
  final half = _saturate(-.313 * x + .326 * y + .892 * z);
  final h2 = half * half, h4 = h2 * h2, h8 = h4 * h4;
  final spec = h8 * h8 * h4;
  final r = .694 +
      .088 * sky +
      .414 * wrap +
      .057 * right +
      .299 * rim +
      .051 * spec -
      .157 * cover;
  final g = .681 +
      .11 * sky +
      .377 * wrap +
      .082 * right +
      .347 * rim +
      .048 * spec -
      .174 * cover;
  final b = .689 +
      .153 * sky +
      .312 * wrap +
      .112 * right +
      .411 * rim +
      .047 * spec -
      .171 * cover;
  return 0xff000000 |
      (_channel(r * tint.r * 127.5) << 16) |
      (_channel(g * tint.g * 127.5) << 8) |
      _channel(b * tint.b * 127.5);
}

class _TriangleRenderer implements PreparedModelRenderer {
  Expando<_Prepared>? _cache = Expando();
  static final _identity = Matrix4.identity().storage;
  final _pending = Expando<Future<void>>();
  Future<void> _queue = Future.value();

  @override
  bool isPrepared(Mesh mesh) => _cache?[mesh] != null;

  @override
  Future<void> prepare(Mesh mesh) {
    if (_cache == null || isPrepared(mesh)) return Future.value();
    final pending = _pending[mesh];
    if (pending != null) return pending;
    // Snapshot the dimensions while the handle is live. Serialize work so
    // rapid view changes cannot start several large workers concurrently.
    final data = _MeshData(mesh);
    final job = _queue.then((_) async {
      if (_cache == null || isPrepared(mesh)) return;
      final shape = await compute(_Prepared.new, data, debugLabel: 'mesh-prep');
      _cache?[mesh] ??= shape;
    }).whenComplete(() => _pending[mesh] = null);
    _pending[mesh] = job;
    _queue = job.catchError((Object _) {});
    return job;
  }

  void close() {
    _cache = null;
  }

  @override
  void paint(Canvas canvas, Size size, Mesh mesh, ModelController camera,
      {required bool wireframe}) {
    final cache = _cache;
    if (cache == null || size.isEmpty || !size.isFinite) return;
    final shape = cache[mesh] ??= _Prepared(_MeshData(mesh));
    final ca = math.cos(camera.yaw),
        sa = math.sin(camera.yaw),
        cb = math.cos(camera.pitch),
        sb = math.sin(camera.pitch);
    const distance = 5.6;
    final eye = Vec3(-distance * sa * cb, distance * sb, distance * ca * cb);
    final length = size.shortestSide * .455 * camera.zoom;
    final cx = size.width * .5, cy = size.height * .48;
    void project(Vec3 v, Float32List dest, int offset) {
      final z = ca * v.z - sa * v.x;
      final s = length * distance / (distance - (z * cb + v.y * sb));
      dest[offset] = cx + (v.x * ca + v.z * sa) * s;
      dest[offset + 1] = cy - (v.y * cb - z * sb) * s;
    }

    final ground = mesh.groundY;
    if (ground != null) {
      final y = (ground - mesh.focus.y) / mesh.radius;
      final sc = length * distance / (distance - y * sb);
      final center = Offset(cx, cy - sc * y * cb);
      final r = length * .8;
      if (r.isFinite && r > 0 && center.isFinite) {
        canvas.save();
        canvas.translate(center.dx, center.dy);
        canvas.scale(1, .10 + .27 * sb.abs());
        final bounds = Rect.fromCircle(center: Offset.zero, radius: r);
        canvas.drawOval(
            bounds,
            Paint()
              ..shader = ui.Gradient.radial(Offset.zero, r, const [
                Color(0x4D211439),
                Color(0x20231137),
                Color(0x00231137)
              ], const [
                0,
                .57,
                1
              ]));
        canvas.restore();
      }
    }
    var i = 0, corners = 0;
    final indices = shape.indices;
    var batchId = ++shape.batch;
    final coords = shape.positions, colors = shape.colors, uv = shape.uv;
    final solid = Paint()..isAntiAlias = false;
    final image = mesh.texture;
    final shader = image == null
        ? null
        : ui.ImageShader(image, TileMode.clamp, TileMode.clamp, _identity,
            filterQuality: FilterQuality.low);
    final textured = shader == null
        ? null
        : (Paint()
          ..isAntiAlias = false
          ..shader = shader);
    final portrait = mesh.lighting == MeshLighting.portrait;
    final blend = portrait ? BlendMode.overlay : BlendMode.modulate;
    var withTexture = false;
    // A textured and a solid surface can interleave after splitting. Flush
    // only on a material boundary or at the 16-bit backend limit, never sort
    // by material (which would break visibility).
    void flush() {
      if (i == 0) return;
      final batch = ui.Vertices.raw(
          ui.VertexMode.triangles, Float32List.sublistView(coords, 0, i * 2),
          colors: Int32List.sublistView(colors, 0, i),
          indices:
              withTexture ? Uint16List.sublistView(indices!, 0, corners) : null,
          textureCoordinates:
              withTexture ? Float32List.sublistView(uv!, 0, i * 2) : null);
      try {
        canvas.drawVertices(batch, withTexture ? blend : BlendMode.dst,
            withTexture ? textured! : solid);
      } finally {
        batch.dispose();
      }
      i = corners = 0;
      batchId = ++shape.batch;
    }

    int solidColor(_Poly p) {
      final n = p.side(eye) >= 0 ? p.normal : p.normal * (-1);
      final z = ca * n.z - sa * n.x;
      final nx = ca * n.x + sa * n.z,
          ny = cb * n.y - sb * z,
          nz = sb * n.y + cb * z;
      final key = math.max(0.0, -.48 * nx + .68 * ny + .55 * nz);
      final fill = math.max(0.0, .86 * nx + .42 * ny - .29 * nz);
      final rim = math.pow(1.0 - nz.clamp(0.0, 1.0), 3).toDouble() * fill;
      final lamp = .665 + .43 * key + .13 * fill + .067 * ny;
      final c = p.color;
      final r = _channel(c.r * 255 * lamp + rim * 40);
      final g = _channel(c.g * 255 * lamp + rim * 39 + key * 2);
      final b = _channel(c.b * 255 * lamp + rim * 58 + (1 - key) * 12);
      final argb = 0xFF000000 | (r << 16) | (g << 8) | b;

      return argb;
    }

    // Keep exposure in the vertex color. Some drawVertices backends skip
    // post-blend gain filters, making the same portrait appear too dark.
    int texturedColor(Vec3 n, Color tint, double cover, bool flip) {
      final z = ca * n.z - sa * n.x;
      final nz = sb * n.y + cb * z;
      final sign = nz < 0 ? -1.0 : 1.0;
      final nx = ca * n.x + sa * n.z, ny = cb * n.y - sb * z;
      if (portrait) {
        return flip
            ? _portraitLight(-nx, -ny, -nz, tint, cover)
            : _portraitLight(nx, ny, nz, tint, cover);
      }
      final key = math.max(0.0, (-.48 * nx + .68 * ny + .55 * nz) * sign);
      final fill = math.max(0.0, (.86 * nx + .42 * ny - .29 * nz) * sign);
      final light = (.884 + .182 * key + .038 * fill).clamp(.88, 1.0) * 255;
      return 0xff000000 |
          (_channel(tint.r * light) << 16) |
          (_channel(tint.g * light) << 8) |
          _channel(tint.b * light);
    }

    int vertex(Vec3 point, _Sample sample, Color tint, int tag) {
      if (sample.batch == tag &&
          (identical(sample.tint, tint) || sample.tint == tint)) {
        return sample.index;
      }
      sample.batch = tag;
      sample.tint = tint;
      sample.index = i;
      final pos = i * 2;
      uv![pos] = sample.u;
      uv[pos + 1] = sample.v;
      project(point, coords, pos);
      colors[i] = texturedColor(sample.normal, tint, sample.cover, tag < 0);
      return i++;
    }

    try {
      shape.root.visit(eye, (p) {
        final samples = p.samples;
        final points = p.points;
        final count = points.length;
        // A convex polygon gains at most one vertex per BSP split.
        // Keep its complete triangle fan in the same 16-bit batch.
        if (withTexture != (samples != null) ||
            corners + 3 * (count - 2) > _batchCorners) {
          flush();
          withTexture = samples != null;
        }
        if (samples != null) {
          final tag = portrait && p.side(eye) < 0 ? -batchId : batchId;
          final tint = p.color;
          final first = vertex(points[0], samples[0], tint, tag);
          var previous = vertex(points[1], samples[1], tint, tag);
          // Resolve each polygon vertex exactly once. Adjacent triangles
          // share the origin and the previous endpoint by construction.
          final elements = indices!;
          for (var j = 2; j < count; j++) {
            final next = vertex(points[j], samples[j], tint, tag);
            elements[corners++] = first;
            elements[corners++] = previous;
            elements[corners++] = next;
            previous = next;
          }
        } else {
          final color = solidColor(p);
          final start = 2 * i;
          project(points[0], coords, start);
          project(points[1], coords, start + 2);
          project(points[2], coords, start + 4);
          colors[i++] = color;
          colors[i++] = color;
          colors[i++] = color;
          for (var j = 3; j < count; j++) {
            final offset = 2 * i;
            coords[offset] = coords[start];
            coords[offset + 1] = coords[start + 1];
            coords[offset + 2] = coords[offset - 2];
            coords[offset + 3] = coords[offset - 1];
            project(points[j], coords, offset + 4);
            colors[i++] = color;
            colors[i++] = color;
            colors[i++] = color;
          }
          corners = i;
        }
      });
      flush();
    } finally {
      shader?.dispose();
    }
    if (wireframe) {
      // X-ray view draws only the original edge topology, no BSP cut lines.
      final edges = shape.edges ??= Float32List(mesh.triangles.length * 12);
      // Vertices.raw already copied the last batch. Reuse the same staging
      // storage for the original vertex projections without enlarging it.
      // Sparse or oversized meshes still take the direct path.
      final vertices = shape.vertices;
      final reuse = vertices.length * 2 <= coords.length &&
          vertices.length < mesh.triangles.length * 3;
      if (reuse) {
        for (var j = 0; j < vertices.length; j++) {
          project(vertices[j], coords, 2 * j);
        }
      }
      var index = 0;
      for (final triangle in mesh.triangles) {
        if (reuse) {
          final a = triangle.a * 2, b = triangle.b * 2, c = triangle.c * 2;
          edges[index] = coords[a];
          edges[index + 1] = coords[a + 1];
          edges[index + 2] = coords[b];
          edges[index + 3] = coords[b + 1];
          edges[index + 6] = coords[c];
          edges[index + 7] = coords[c + 1];
        } else {
          project(vertices[triangle.a], edges, index);
          project(vertices[triangle.b], edges, index + 2);
          project(vertices[triangle.c], edges, index + 6);
        }
        edges[index + 4] = edges[index + 2];
        edges[index + 5] = edges[index + 3];
        edges[index + 8] = edges[index + 6];
        edges[index + 9] = edges[index + 7];
        edges[index + 10] = edges[index];
        edges[index + 11] = edges[index + 1];
        index += 12;
      }
      canvas.drawRawPoints(
          ui.PointMode.lines,
          edges,
          Paint()
            ..strokeWidth = .7
            ..color = const Color(0x75F2F9FF));
    }
  }
}
