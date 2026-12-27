import 'dart:math' as math;
import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:engine_3d/engine_3d.dart';
import 'package:engine_core/engine_core.dart';
import 'package:flutter/foundation.dart' show listEquals;
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

const _corners = [
  Vec3(-1, 1, 0),
  Vec3(1, 1, 0),
  Vec3(1, -1, 0),
  Vec3(-1, -1, 0)
];
const _uv = [Vec2(0, 0), Vec2(1, 0), Vec2(1, 1), Vec2(0, 1)];
const _faces = [
  Triangle(0, 1, 2, Colors.white),
  Triangle(0, 2, 3, Colors.white)
];
const _red = Color(0xffac3321),
    _turquoise = Color(0xff218f97),
    _green = Color(0xff288836),
    _yellow = Color(0xffcdc560),
    _violet = Color(0xff925299);

Future<ui.Image> _markers(WidgetTester t) async {
  final recorder = ui.PictureRecorder();
  final canvas = Canvas(recorder);
  void block(double x, double y, double width, Color color) =>
      canvas.drawRect(Rect.fromLTWH(x, y, width, 32), Paint()..color = color);
  block(0, 0, 32, _red);
  block(32, 0, 16, _turquoise);
  block(48, 0, 16, _green);
  block(0, 32, 32, _yellow);
  block(32, 32, 32, _violet);
  final pic = recorder.endRecording();
  final source = (await t.runAsync(() => pic.toImage(64, 64)))!;
  pic.dispose();
  addTearDown(source.dispose);
  return source;
}

Future<ModelRenderer> _renderer() async {
  final core = EngineCore()..register(ModelModule());
  await core.start();
  addTearDown(core.stop);
  return core.service<ModelRenderer>();
}

Future<ByteData> _render(WidgetTester t, ModelRenderer renderer, Mesh mesh,
    {double yaw = 0, bool wireframe = false}) async {
  final recorder = ui.PictureRecorder();
  final camera = ModelController(yaw: yaw, pitch: 0);
  renderer.paint(Canvas(recorder), const Size.square(320), mesh, camera,
      wireframe: wireframe);
  camera.dispose();
  final pic = recorder.endRecording();
  try {
    return (await t.runAsync(() async {
      final bitmap = await pic.toImage(320, 320);
      try {
        return await bitmap.toByteData(format: ui.ImageByteFormat.rawRgba);
      } finally {
        bitmap.dispose();
      }
    }))!;
  } finally {
    pic.dispose();
  }
}

void _pixel(ByteData rgba, int x, int y, Color color, {int tolerance = 7}) {
  final i = 4 * (320 * y + x);
  final expected = color.toARGB32();
  for (int c = 0; c < 3; c++) {
    expect(rgba.getUint8(i + c),
        closeTo((expected >> ((2 - c) * 8)) & 255, tolerance),
        reason: 'point ($x,$y), channel $c');
  }
  expect(rgba.getUint8(i + 3), 255);
}

void main() {
  testWidgets(
      'portrait key, sky rim and tonal range survive two-sided rotation',
      (t) async {
    final recorder = ui.PictureRecorder();
    final c = Canvas(recorder);
    final shades = [128, 235, 247, 24];
    for (int i = 0; i < shades.length; i++) {
      c.drawRect(Rect.fromLTWH(16.0 * i, 0, 16, 16),
          Paint()..color = Color(0xff000000 + 0x10101 * shades[i]));
    }
    final pic = recorder.endRecording();
    final image = (await t.runAsync(() => pic.toImage(64, 16)))!;
    pic.dispose();
    addTearDown(image.dispose);
    final renderer = await _renderer();
    Future<List<int>> sample(double yaw,
        {int patch = 0, bool reverse = false}) async {
      final mesh = Mesh(
        vertices: _corners,
        triangles: reverse
            ? [for (final f in _faces) Triangle(f.a, f.c, f.b, f.color)]
            : _faces,
        lighting: MeshLighting.portrait,
        texture: image,
        texCoords: List.filled(4, Vec2((patch + .5) / 4, .5)),
      );
      final frame = await _render(t, renderer, mesh, yaw: yaw);
      const k = (153 * 320 + 160) * 4;
      expect(frame.getUint8(k + 3), 255);
      return [for (int i = 0; i < 3; i++) frame.getUint8(k + i)];
    }

    final key = await sample(-.66),
        shade = await sample(.66),
        rim = await sample(1.43);
    expect(key[0] - key[2], greaterThan(4));
    expect(key[0] - shade[0], greaterThan(17));
    expect(rim[2] - rim[0], greaterThan(9));
    expect(await sample(-.66, reverse: true), key);
    final back = await sample(math.pi - .66);
    for (int i = 0; i < 3; i++) {
      expect(back[i], closeTo(key[i], 2));
    }
    final light = await sample(-.66, patch: 1),
        highlight = await sample(-.66, patch: 2);
    final dark = await sample(.66, patch: 3);
    for (int i = 0; i < 3; i++) {
      expect(dark[i], inInclusiveRange(16, 26));
      expect(light[i], greaterThanOrEqualTo(233));
      expect(highlight[i], greaterThan(light[i] + 6));
      expect(highlight[i], lessThan(253));
    }
  });
  testWidgets('an overhead surface reduces sky illumination on dense meshes',
      (t) async {
    final image = await _markers(t);
    final renderer = await _renderer();
    Future<int> sample({required bool roof}) async {
      final vertices = [..._corners, const Vec3(0, 0, 0)];
      final faces = [
        for (int i = 0; i < 4; i++) Triangle(i, (i + 1) % 4, 4, Colors.white)
      ];
      if (roof) {
        const cells = 36;
        for (int y = 0; y <= cells; y++) {
          for (int x = 0; x <= cells; x++) {
            final i = vertices.length;
            vertices.add(Vec3(x * .04 - .72, .50, y * .04 - .72));
            if (x == 0 || y == 0) continue;
            faces.add(Triangle(i, i - 1, i - cells - 1, Colors.white));
            faces.add(
                Triangle(i - 1, i - cells - 2, i - cells - 1, Colors.white));
          }
        }
      }
      final mesh = Mesh(
        vertices: vertices,
        triangles: faces,
        lighting: MeshLighting.portrait,
        texture: image,
        texCoords: List.filled(vertices.length, const Vec2(.25, .25)),
        focus: const Vec3(0, 0, 0),
        radius: 1.5,
      );
      final frame = await _render(t, renderer, mesh);
      return frame.getUint8((153 * 320 + 160) * 4);
    }

    final bright = await sample(roof: false), shaded = await sample(roof: true);
    expect(bright - shaded, greaterThan(9));
    expect(shaded, greaterThan(bright * .70));
  });

  test('UVs are immutable, finite and matched to the mesh and its seams', () {
    Mesh make(List<Vec2> uv) =>
        Mesh(vertices: _corners, triangles: _faces, texCoords: uv);
    final coords = _uv.toList();
    final mesh = make(coords);
    expect(mesh.lighting, MeshLighting.standard);
    coords.clear();
    expect(mesh.texCoords, hasLength(4));
    expect(() => mesh.texCoords!.clear(), throwsUnsupportedError);
    expect(make(List.filled(4, Vec2.untextured)).texture, isNull);
    expect(() => make([]), throwsArgumentError);
    for (final p in const [
      Vec2(1.002, 0),
      Vec2(0, -.5),
      Vec2(double.nan, 1),
      Vec2(1, double.infinity),
      Vec2.untextured
    ]) {
      expect(() => make([p, ..._uv.skip(1)]), throwsArgumentError);
    }
  });
  testWidgets(
      'image UV orientation, per-vertex photo light and two-sided turning',
      (t) async {
    final image = await _markers(t);
    final renderer = await _renderer();
    expect(() => Mesh(vertices: _corners, triangles: _faces, texture: image),
        throwsArgumentError);
    final mesh = Mesh(
        vertices: _corners,
        triangles: _faces,
        texture: image,
        texCoords: _uv,
        radius: 1.5);
    final front = await _render(t, renderer, mesh);
    _pixel(front, 102, 102, _red);
    _pixel(front, 183, 102, _turquoise);
    _pixel(front, 232, 102, _green);
    _pixel(front, 102, 210, _yellow);
    _pixel(front, 232, 210, _violet);
    final back = await _render(t, renderer, mesh, yaw: math.pi);
    _pixel(back, 102, 102, _green);
    _pixel(back, 232, 102, _red);
    _pixel(back, 102, 210, _violet);
    _pixel(back, 232, 210, _yellow);
    final fallback = await _render(t, renderer,
        Mesh(vertices: _corners, triangles: _faces, texCoords: _uv));
    _pixel(fallback, 102, 102, const Color(0xffe6e7eb));
  });
  testWidgets('indexed shared UVs preserve per-face tint after background prep',
      (t) async {
    final image = await _markers(t);
    final renderer = await _renderer() as PreparedModelRenderer;
    const red = Color(0xffff0000), blue = Color(0xff0000ff);
    final indexed = Mesh(
      vertices: _corners,
      triangles: const [Triangle(0, 1, 2, red), Triangle(0, 2, 3, blue)],
      texture: image,
      texCoords: _uv,
      radius: 1.5,
    );
    final split = Mesh(
      vertices: [
        for (final i in [0, 1, 2, 0, 2, 3]) _corners[i]
      ],
      triangles: const [Triangle(0, 1, 2, red), Triangle(3, 4, 5, blue)],
      texture: image,
      texCoords: [
        for (final i in [0, 1, 2, 0, 2, 3]) _uv[i]
      ],
      radius: 1.5,
    );
    expect(renderer.isPrepared(indexed), isFalse);
    await t.runAsync(() async {
      final first = renderer.prepare(indexed);
      expect(renderer.prepare(indexed), same(first));
      await first;
    });
    expect(renderer.isPrepared(indexed), isTrue);
    expect(renderer.isPrepared(split), isFalse);
    for (final yaw in [0.0, math.pi, .5]) {
      final shared = await _render(t, renderer, indexed, yaw: yaw);
      final isolated = await _render(t, renderer, split, yaw: yaw);
      expect(
          listEquals(
              shared.buffer.asUint8List(), isolated.buffer.asUint8List()),
          isTrue);
    }
  });
  testWidgets('BSP cuts carry UVs and preserve solid/texture occlusion order',
      (t) async {
    final image = await _markers(t);
    final renderer = await _renderer();
    final mesh = Mesh(vertices: [
      ..._corners,
      for (final p in _corners) Vec3(p.x, p.y, p.x * .5)
    ], triangles: const [
      Triangle(0, 1, 2, Color(0xff0000ff)),
      Triangle(0, 2, 3, Color(0xff0000ff)),
      Triangle(4, 5, 6, Colors.white),
      Triangle(4, 6, 7, Colors.white)
    ], texCoords: [
      ...List.filled(4, Vec2.untextured),
      ..._uv
    ], texture: image, radius: 1.5);
    final frame = await _render(t, renderer, mesh);
    _pixel(frame, 110, 125, const Color(0xff0000eb));
    _pixel(frame, 168, 117, _turquoise, tolerance: 14);
    _pixel(frame, 230, 117, _green, tolerance: 14);
    _pixel(frame, 222, 202, _violet, tolerance: 14);
    final back = await _render(t, renderer, mesh, yaw: math.pi);
    _pixel(back, 110, 125, const Color(0xff0000eb));
    _pixel(back, 198, 140, _red, tolerance: 21);
    _pixel(back, 198, 205, _yellow, tolerance: 21);
  });
  testWidgets('wire projection reuse matches direct edges after mixed BSP cuts',
      (t) async {
    final image = await _markers(t);
    final renderer = await _renderer();
    // Two intersecting patches. Orphan vertices force the reference down the
    // unbatched wire projection path without changing the visible geometry.
    Mesh patch({required bool sparse}) => Mesh(
          vertices: [
            ..._corners,
            for (final p in _corners) Vec3(p.x, p.y, p.x * .5),
            if (sparse) ...List.filled(32, const Vec3(0, 0, 0)),
          ],
          triangles: const [
            Triangle(0, 1, 2, _red),
            Triangle(0, 2, 3, _red),
            Triangle(4, 5, 6, Colors.white),
            Triangle(4, 6, 7, Colors.white),
          ],
          texCoords: [
            ...List.filled(4, Vec2.untextured),
            ..._uv,
            if (sparse) ...List.filled(32, Vec2.untextured),
          ],
          texture: image,
          lighting: MeshLighting.portrait,
          radius: 1.5,
        );
    final dense = patch(sparse: false);
    final sparse = patch(sparse: true);
    Future<Uint8List> pixels(Mesh m, double yaw, bool wireframe) async =>
        (await _render(t, renderer, m, yaw: yaw, wireframe: wireframe))
            .buffer
            .asUint8List();
    for (final yaw in [0.0, .55, math.pi, -.88]) {
      final plain = await pixels(dense, yaw, false);
      final wire = await pixels(dense, yaw, true);
      expect(listEquals(plain, wire), isFalse);
      expect(listEquals(wire, await pixels(sparse, yaw, true)), isTrue);
      // Reusing the position staging area must not leak into later fills.
      expect(listEquals(plain, await pixels(dense, yaw, false)), isTrue);
    }
  });

  testWidgets(
      'large single-material patch keeps UVs after a vertex batch boundary',
      (t) async {
    final image = await _markers(t);
    final renderer = await _renderer();
    const columns = 100;
    for (final rows in [90, 102]) {
      final uv = [
        for (int y = 0; y <= rows; y++)
          for (int x = 0; x <= columns; x++) Vec2(x / columns, y / rows)
      ];
      final faces = <Triangle>[];
      for (int y = 0; y < rows; y++) {
        for (int x = 0; x < columns; x++) {
          final a = y * (columns + 1) + x, b = a + columns + 1;
          faces.add(Triangle(a, a + 1, b, Colors.white));
          faces.add(Triangle(a + 1, b + 1, b, Colors.white));
        }
      }
      final mesh = Mesh(vertices: [
        for (final pos in uv) Vec3(pos.x * 2 - 1, 1 - pos.y * 2, 0)
      ], triangles: faces, texCoords: uv, texture: image, radius: 1.5);
      final frame = await _render(t, renderer, mesh);
      _pixel(frame, 236, 101, _green);
      _pixel(frame, 112, 210, _yellow);
      _pixel(frame, 221, 249, _violet);
      for (int i = 0; i < frame.lengthInBytes; i += 4) {
        final x = (i ~/ 4) % 320, y = i ~/ 1280;
        if (x >= 66 &&
            x < 254 &&
            y >= 59 &&
            y < 249 &&
            frame.getUint8(i + 3) != 255) {
          fail(
              'Batch dropped a pixel at ($x,$y) on the ${faces.length}-face mesh.');
        }
      }
    }
  });
}
