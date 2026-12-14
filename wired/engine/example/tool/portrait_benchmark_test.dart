// Run manually inside example/ with flutter test --no-pub -r expanded
// tool/portrait_benchmark_test.dart. This measures CPU draw recording only.
// Set PORTRAIT_RGBA to save lossless pixel buffers for A/B comparisons.
import 'dart:io';
import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:engine_3d/engine_3d.dart';
import 'package:engine_acceptance/portrait_mesh.dart';
import 'package:engine_core/engine_core.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

void main() {
  test('record a rotation of both portrait meshes', () async {
    final core = EngineCore()..register(ModelModule());
    await core.start();
    addTearDown(core.stop);
    final renderer = core.service<ModelRenderer>();
    final codec = await ui.instantiateImageCodec(
      await File('assets/model/portrait.jpg').readAsBytes(),
    );
    final image = (await codec.getNextFrame()).image;
    codec.dispose();
    addTearDown(image.dispose);
    const size = Size(520, 890);
    final output = Platform.environment['PORTRAIT_RGBA'];
    for (final (name, source) in [
      ('smile', portraitMesh),
      ('serious', seriousPortraitMesh),
    ]) {
      final mesh = Mesh(
        vertices: source.vertices,
        triangles: source.triangles,
        texCoords: source.texCoords,
        texture: image,
        lighting: MeshLighting.portrait,
        focus: const Vec3(0, 5.50, .12),
        radius: 1.92,
        groundY: source.groundY,
      );
      if (Platform.environment['PORTRAIT_PREPARE'] == '1') {
        final timer = Stopwatch()..start();
        final preparer = renderer as PreparedModelRenderer;
        await preparer.prepare(mesh);
        timer.stop();
        expect(preparer.isPrepared(mesh), isTrue);
        debugPrint('$name isolate prepare ${timer.elapsedMicroseconds} us');
      }
      const frames = 72;
      final times = <int>[];
      for (var i = -24; i < frames; i++) {
        final camera = ModelController(
          yaw: 2 * math.pi * i / frames,
          pitch: .27 * math.sin(4 * math.pi * i / frames),
          zoom: 2.22,
        );
        final recorder = ui.PictureRecorder();
        final canvas = Canvas(recorder);
        final timer = Stopwatch()..start();
        renderer.paint(canvas, size, mesh, camera, wireframe: false);
        final picture = recorder.endRecording();
        timer.stop();
        if (i == -24) {
          debugPrint(
            '$name ${mesh.triangles.length} faces, first paint ${timer.elapsedMicroseconds} us',
          );
        }
        if (i >= 0) times.add(timer.elapsedMicroseconds);
        if (output != null && i >= 0 && i % 12 == 0) {
          final bitmap = await picture.toImage(
            size.width.toInt(),
            size.height.toInt(),
          );
          final pixels = await bitmap.toByteData(
            format: ui.ImageByteFormat.rawRgba,
          );
          await File(
            '$output/$name-$i.rgba',
          ).writeAsBytes(pixels!.buffer.asUint8List());
          bitmap.dispose();
        }
        picture.dispose();
        camera.dispose();
      }
      times.sort();
      int percentile(int p) => times[(times.length * p / 100).ceil() - 1];
      debugPrint(
        '$name $frames frames: p50 ${percentile(50)} us, p95 ${percentile(95)} us',
      );
      expect(times.length, frames);
    }
  });
}
