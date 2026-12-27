import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:engine_3d/engine_3d.dart';
import 'package:engine_core/engine_core.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

const _frame = ValueKey('test-volume');
const _view = ValueKey('test-view');
final crossing = Mesh(
  vertices: const [
    Vec3(-1, -1, -.55),
    Vec3(1, -1, .55),
    Vec3(1, 1, .55),
    Vec3(-1, 1, -.55),
    Vec3(-1, -1, 0),
    Vec3(1, -1, 0),
    Vec3(1, 1, 0),
    Vec3(-1, 1, 0),
  ],
  triangles: const [
    Triangle(0, 1, 2, Colors.red), Triangle(0, 2, 3, Colors.red),
    // Reverse the winding. Each face is double-sided.
    Triangle(6, 5, 4, Colors.blue), Triangle(7, 6, 4, Colors.blue)
  ],
);

Future<EngineCore> _start() async {
  final core = EngineCore()..register(ModelModule());
  await core.start();
  return core;
}

Widget _host(ModelRenderer renderer, ModelController camera,
    {bool wire = false, bool reduced = false, Mesh? model}) {
  return MaterialApp(
      home: MediaQuery(
    data: MediaQueryData(disableAnimations: reduced),
    child: Center(
        child: RepaintBoundary(
      key: _frame,
      child: SizedBox.square(
          dimension: 320,
          child: ColoredBox(
              color: Colors.white,
              child: ModelViewport(
                  key: _view,
                  renderer: renderer,
                  mesh: model ?? crossing,
                  controller: camera,
                  wireframe: wire))),
    )),
  ));
}

Future<Uint8List> _read(WidgetTester t) async {
  final boundary = t.renderObject<RenderRepaintBoundary>(find.byKey(_frame));
  return (await t.runAsync(() async {
    final image = await boundary.toImage();
    try {
      return (await image.toByteData(format: ui.ImageByteFormat.rawRgba))!
          .buffer
          .asUint8List();
    } finally {
      image.dispose();
    }
  }))!;
}

void main() {
  test('standalone startup and stopped renderer invalidation', () async {
    final engine = await _start();
    final first = engine.service<ModelRenderer>();
    await engine.stop();
    expect(
        () => engine.service<ModelRenderer>(), throwsA(isA<EngineException>()));
    await engine.start();
    expect(engine.service<ModelRenderer>(), isNot(same(first)));
    await engine.stop();
    final recorder = ui.PictureRecorder();
    final canvas = Canvas(recorder);
    final controller = ModelController();
    first.paint(canvas, const Size.square(120), crossing, controller,
        wireframe: false);
    recorder.endRecording().dispose();
    controller.dispose();
  });

  test('mesh snapshots input and rejects bad faces and nonfinite coordinates',
      () {
    final vertices = crossing.vertices.toList();
    final m = Mesh(vertices: vertices, triangles: crossing.triangles);
    vertices.clear();
    expect(m.vertices, hasLength(8));
    expect(() => m.vertices.clear(), throwsUnsupportedError);
    for (final i in [-1, 2, 8]) {
      expect(
          () => Mesh(
              vertices: m.vertices,
              triangles: [Triangle(0, i, 2, Colors.black)]),
          throwsArgumentError);
    }
    expect(
        () => Mesh(
            vertices: [...m.vertices, const Vec3(double.nan, 1, 1)],
            triangles: m.triangles),
        throwsArgumentError);
    expect(() => Mesh(vertices: m.vertices, triangles: m.triangles, radius: 0),
        throwsArgumentError);
  });

  testWidgets(
      'intersecting faces resolve per side and double-sided projection flips',
      (t) async {
    final core = await _start();
    addTearDown(core.stop);
    final camera = ModelController(yaw: 0, pitch: 0);
    addTearDown(camera.dispose);
    final renderer = core.service<ModelRenderer>();
    await t.pumpWidget(_host(renderer, camera));
    await t.pumpAndSettle();
    final pixels = await _read(t);
    int redMinusBlue(Uint8List bytes, int x, int y) {
      final i = (y * 320 + x) * 4;
      return bytes[i] - bytes[i + 2];
    }

    expect(redMinusBlue(pixels, 100, 138), lessThan(-80));
    expect(redMinusBlue(pixels, 216, 138), greaterThan(80));
    camera.rotateBy(math.pi / 3, 0);
    await t.pump();
    final rotated = await _read(t);
    expect(rotated, isNot(orderedEquals(pixels)));
    camera.reset();
    await t.pumpWidget(_host(renderer, camera, wire: true));
    await t.pumpAndSettle();
    final wire = await _read(t);
    expect(wire, isNot(orderedEquals(pixels)));
    await t.pumpWidget(_host(renderer, camera));
    camera.rotateBy(math.pi, 0);
    await t.pump();
    final back = await _read(t);
    expect(redMinusBlue(back, 100, 138), lessThan(-80));
    expect(redMinusBlue(back, 216, 138), greaterThan(80));
    await t.pumpWidget(const SizedBox.shrink());
  });

  testWidgets(
      'rotation, finite inertia, cancel, keyboard, reduced motion, reset and dispose',
      (t) async {
    final core = await _start();
    addTearDown(core.stop);
    final renderer = core.service<ModelRenderer>();
    final camera = ModelController();
    addTearDown(camera.dispose);
    await t.pumpWidget(_host(renderer, camera));
    final view = find.byKey(_view);
    await t.fling(view, const Offset(140, -15), 890);
    final atRelease = camera.yaw;
    expect(atRelease, greaterThan(.73));
    await t.pump();
    await t.pump(const Duration(milliseconds: 120));
    expect(camera.yaw, greaterThan(atRelease));
    await t.pumpAndSettle();
    expect(t.binding.transientCallbackCount, 0);
    await t.tap(view);
    await t.pump(const Duration(milliseconds: 70));
    await t.tap(view);
    await t.pumpAndSettle();
    expect(camera.yaw, .73);
    expect(camera.pitch, .16);
    final g = await t.startGesture(t.getCenter(view));
    await g.moveBy(const Offset(40, 0));
    await t.pump(const Duration(milliseconds: 16));
    await g.moveBy(const Offset(30, 0));
    await g.cancel();
    final frozen = camera.yaw;
    await t.pumpAndSettle();
    expect(camera.yaw, frozen);
    await t.sendKeyEvent(LogicalKeyboardKey.tab);
    await t.pump();
    await t.sendKeyEvent(LogicalKeyboardKey.arrowRight);
    await t.pump();
    expect(camera.yaw, greaterThan(frozen));
    await t.pumpWidget(_host(renderer, camera, reduced: true));
    await t.fling(view, const Offset(-130, 0), 710);
    final still = camera.yaw;
    await t.pumpAndSettle();
    expect(camera.yaw, still);
    await t.pumpWidget(_host(renderer, camera));
    await t.fling(view, const Offset(100, 0), 990);
    await t.pumpWidget(const SizedBox.shrink());
    await t.pumpAndSettle();
    expect(t.takeException(), isNull);
  });

  testWidgets('simultaneous fingers zoom without creating a spin', (t) async {
    final core = await _start();
    addTearDown(core.stop);
    final camera = ModelController();
    addTearDown(camera.dispose);
    await t.pumpWidget(_host(core.service<ModelRenderer>(), camera));
    final center = t.getCenter(find.byKey(_view));
    final a = await t.startGesture(center - const Offset(30, 0), pointer: 1);
    final b = await t.startGesture(center + const Offset(30, 0), pointer: 2);
    for (int i = 0; i < 6; i++) {
      await a.moveBy(const Offset(-11, 0));
      await b.moveBy(const Offset(11, 0));
      await t.pump(const Duration(milliseconds: 16));
    }
    await a.up();
    await b.up();
    await t.pumpAndSettle();
    expect(camera.zoom, greaterThan(1.5));
    camera.zoomBy(100);
    expect(camera.zoom, 2.8);
    camera.zoomBy(.01);
    expect(camera.zoom, .65);
    camera.reset();
    expect(camera.zoom, 1);
    await t.pumpWidget(const SizedBox.shrink());
  });
}
