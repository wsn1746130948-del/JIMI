part of '../avatar.dart';

/// Portable, opaque character fallback. [positions] is a snapshot from
/// [AvatarRig.deform], [projection] maps world coordinates to GL clip space.
/// Both must be supplied afresh when changed. The caller owns [atlas].
///
/// This trades per-fragment depth for centroid sorting, uses affine UVs and
/// skips triangles crossing the near plane. Frame the model in front of the
/// near plane. Interpenetrating meshes can have visible ordering differences.
class PortableAvatarPainter extends CustomPainter {
  PortableAvatarPainter({
    required this.rig,
    required this.atlas,
    required this.positions,
    required this.projection,
    required this.smile,
    required this.toon,
  }) {
    if (positions.length != 3 * rig.mesh.vertices.length ||
        !(smile >= 0 && smile <= 1)) {
      throw ArgumentError('Invalid skinned vertex count or expression weight.');
    }
  }

  final AvatarRig rig;
  final ui.Image atlas;
  final Float32List positions;
  final vm.Matrix4 projection;
  final double smile;
  final bool toon;

  // Scratch space contains no image handles. Vertices.raw copies before
  // returning, so another viewport using this rig can reuse it immediately.
  static final _buffers = Expando<_PortableBuffers>();
  static final _identity = vm.Matrix4.identity().storage;

  @override
  void paint(Canvas canvas, Size size) {
    if (size.isEmpty || !size.isFinite) return;
    final work = _buffers[rig] ??= _PortableBuffers(rig.mesh);
    final faces = rig.mesh.triangles;
    final count =
        work.project(positions, faces, projection.storage, size, toon);
    if (count == 0) return;

    // Outside the image, decal samples transparent black. With opaque
    // destination (vertex) colors, multiply passes these through unmodified.
    // Solid rims and textured skin can therefore share a depth-ordered batch.
    final shader = ui.ImageShader(
        atlas, TileMode.decal, TileMode.decal, _identity,
        filterQuality: FilterQuality.low);
    final paint = Paint()
      ..isAntiAlias = false
      ..shader = shader;
    final width = atlas.width, height = atlas.height;
    final maxU = width - .5, maxV = height - .5;
    final bounds = Offset.zero & size;
    void layer(List<Vec2>? uv) {
      var n = 0;
      void vertex(int index, int color) {
        final t = uv?[index];
        work.xy[2 * n] = work.screen[2 * index];
        work.xy[2 * n + 1] = work.screen[2 * index + 1];
        if (t == null || t.x < 0) {
          work.st[2 * n] = work.st[2 * n + 1] = -8;
        } else {
          work.st[2 * n] = (t.x * width).clamp(.5, maxU);
          work.st[2 * n + 1] = (t.y * height).clamp(.5, maxV);
        }
        work.colors[n++] = color;
      }

      for (var i = 0; i < count; i++) {
        final index = work.order[i];
        final f = faces[index];
        final color = work.light[index];
        vertex(f.a, color);
        vertex(f.b, color);
        vertex(f.c, color);
        if (n == work.colors.length || i == count - 1) {
          final batch = ui.Vertices.raw(ui.VertexMode.triangles,
              Float32List.sublistView(work.xy, 0, 2 * n),
              textureCoordinates: Float32List.sublistView(work.st, 0, 2 * n),
              colors: Int32List.sublistView(work.colors, 0, n));
          try {
            canvas.drawVertices(batch, BlendMode.multiply, paint);
          } finally {
            batch.dispose();
          }
          n = 0;
        }
      }
    }

    canvas.save();
    try {
      canvas.clipRect(bounds);
      if (smile == 0 || smile == 1) {
        layer(smile == 0 ? rig.mesh.texCoords : rig.smileUV);
      } else {
        // Blend completed opaque surfaces, never the coordinates of unrelated
        // atlas regions or the individual (possibly occluded) triangles.
        layer(rig.mesh.texCoords);
        canvas.saveLayer(
            bounds, Paint()..color = Colors.white.withValues(alpha: smile));
        try {
          layer(rig.smileUV);
        } finally {
          canvas.restore();
        }
      }
    } finally {
      canvas.restore();
      shader.dispose();
    }
  }

  @override
  bool shouldRepaint(PortableAvatarPainter oldDelegate) =>
      oldDelegate.rig != rig ||
      oldDelegate.atlas != atlas ||
      oldDelegate.positions != positions ||
      oldDelegate.projection != projection ||
      oldDelegate.smile != smile ||
      oldDelegate.toon != toon;
}

class _PortableBuffers {
  _PortableBuffers(Mesh mesh)
      : screen = Float32List(2 * mesh.vertices.length),
        depth = Float64List(mesh.vertices.length),
        outcode = Uint8List(mesh.vertices.length),
        light = Int32List(mesh.triangles.length),
        order = Uint32List(mesh.triangles.length),
        temp = Uint32List(mesh.triangles.length),
        keys = Uint16List(mesh.triangles.length),
        xy = Float32List(6 * math.min(20000, mesh.triangles.length)),
        st = Float32List(6 * math.min(20000, mesh.triangles.length)),
        colors = Int32List(3 * math.min(20000, mesh.triangles.length));
  final Float32List screen, xy, st;
  final Float64List depth;
  final Uint8List outcode;
  final Int32List light, colors;
  final Uint32List order, temp;
  final Uint16List keys;
  final bins = Uint32List(256);

  /// Two stable counting passes on 16 bits of adaptive depth. Cost is linear
  /// in the number of visible triangles even as the pose changes every frame.
  void _radix(int count, Uint32List from, Uint32List to, int shift) {
    bins.fillRange(0, bins.length, 0);
    for (var i = 0; i < count; i++) {
      bins[(keys[from[i]] >> shift) & 255]++;
    }
    var start = 0;
    for (var i = 0; i < bins.length; i++) {
      final n = bins[i];
      bins[i] = start;
      start += n;
    }
    for (var i = 0; i < count; i++) {
      final index = from[i];
      to[bins[(keys[index] >> shift) & 255]++] = index;
    }
  }

  int project(Float32List p, List<Triangle> faces, Float64List m, Size size,
      bool toon) {
    var near = 1.0, far = -1.0;
    for (var i = 0; i < depth.length; i++) {
      final x = p[3 * i], y = p[3 * i + 1], z = p[3 * i + 2];
      final w = m[3] * x + m[7] * y + m[11] * z + m[15];
      final d = (m[2] * x + m[6] * y + m[10] * z + m[14]) / w;
      if (!(w > 1e-7 && d >= -1 && d <= 1)) {
        depth[i] = double.nan;
        continue;
      }
      screen[2 * i] =
          (1 + (m[0] * x + m[4] * y + m[8] * z + m[12]) / w) * size.width * .5;
      screen[2 * i + 1] =
          (1 - (m[1] * x + m[5] * y + m[9] * z + m[13]) / w) * size.height * .5;
      if (!screen[2 * i].isFinite || !screen[2 * i + 1].isFinite) {
        depth[i] = double.nan;
        continue;
      }
      // Cull only triangles entirely outside a shared side of the viewport.
      outcode[i] = (screen[2 * i] < 0
              ? 1
              : screen[2 * i] > size.width
                  ? 2
                  : 0) |
          (screen[2 * i + 1] < 0
              ? 4
              : screen[2 * i + 1] > size.height
                  ? 8
                  : 0);
      depth[i] = d;
      near = math.min(near, d);
      far = math.max(far, d);
    }
    final scale = 65535 / math.max(1e-12, 3 * (far - near));
    var visible = 0;
    for (var i = 0; i < faces.length; i++) {
      final f = faces[i];
      final sum = depth[f.a] + depth[f.b] + depth[f.c];
      if (!sum.isFinite || (outcode[f.a] & outcode[f.b] & outcode[f.c]) != 0)
        continue;
      final a = 3 * f.a, b = 3 * f.b, c = 3 * f.c;
      final ux = p[b] - p[a],
          uy = p[b + 1] - p[a + 1],
          uz = p[b + 2] - p[a + 2];
      final vx = p[c] - p[a],
          vy = p[c + 1] - p[a + 1],
          vz = p[c + 2] - p[a + 2];
      final x = uy * vz - uz * vy, y = uz * vx - ux * vz, z = ux * vy - uy * vx;
      final length = math.sqrt(x * x + y * y + z * z);
      if (length == 0) continue;
      final key = (-.347 * x + .511 * y + .785 * z).abs() / length;
      final gain = toon
          ? (key < .30
              ? .70
              : key < .73
                  ? .90
                  : 1.0)
          : .867 + .163 * key;
      final tint = f.color;
      int channel(double component, double fill) =>
          (255 * component * (gain + fill)).round().clamp(0, 255);
      light[i] = 0xff000000 |
          (channel(tint.r, 0) << 16) |
          (channel(tint.g, .006) << 8) |
          channel(tint.b, (1 - gain) * .33);
      // In GL, +1 is the far end. Draw it first.
      keys[i] = ((3 * far - sum) * scale).round().clamp(0, 65535);
      order[visible++] = i;
    }
    if (visible > 1) {
      _radix(visible, order, temp, 0);
      _radix(visible, temp, order, 8);
    }
    return visible;
  }
}
