import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:engine_3d/avatar.dart';
import 'package:engine_3d/engine_3d.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:vector_math/vector_math_64.dart' as vm;

const _white = Color(0xffffffff);
const _green = Color(0xff00ff00);
const _base = Vec2(1 / 6, .5);
const _alt = Vec2(5 / 6, .5);

AvatarRig _sample() {
  const vertices = [
    Vec3(-.3, -.3, -.5),
    Vec3(.3, -.3, -.5),
    Vec3(0, .3, -.5),
    Vec3(-1, -1, .5),
    Vec3(1, -1, .5),
    Vec3(0, 1, .5)
  ];
  List<Vec2> uvs(Vec2 sample) =>
      [...List.filled(3, Vec2.untextured), ...List.filled(3, sample)];
  return AvatarRig(
    mesh: Mesh(
        vertices: vertices,
        triangles: const [
          // Near green piece first, translucent-free textured surface behind it.
          Triangle(0, 1, 2, _green), Triangle(3, 5, 4, _white)
        ],
        texCoords: uvs(_base)),
    joints: const [Joint('body', -1, Vec3(0, 0, 0))],
    skin: List.filled(6, const Skin(0)),
    smilePositions: vertices,
    smileUV: uvs(_alt),
    blinkDeltas: List.filled(6, const Vec3(0, 0, 0)),
  );
}

Future<ui.Image> _atlas(WidgetTester t) async {
  final recorder = ui.PictureRecorder();
  final canvas = Canvas(recorder);
  for (var i = 0; i < 3; i++) {
    canvas.drawRect(
        Rect.fromLTWH(i * 16.0, 0, 16, 16),
        Paint()
          ..color = const [Color(0xffff0000), _green, Color(0xff0000ff)][i]);
  }
  final picture = recorder.endRecording();
  final image = (await t.runAsync(() => picture.toImage(48, 16)))!;
  picture.dispose();
  addTearDown(image.dispose);
  return image;
}

Future<ByteData> _pixels(WidgetTester t, CustomPainter painter) async {
  final recorder = ui.PictureRecorder();
  painter.paint(Canvas(recorder), const Size.square(100));
  final picture = recorder.endRecording();
  try {
    return (await t.runAsync(() async {
      final image = await picture.toImage(100, 100);
      try {
        return await image.toByteData(format: ui.ImageByteFormat.rawRgba);
      } finally {
        image.dispose();
      }
    }))!;
  } finally {
    picture.dispose();
  }
}

int _pixel(ByteData bytes, int x, int y) => bytes.getUint32(4 * (y * 100 + x));

void main() {
  testWidgets(
      'portable depth, UV crossfade and solid tint share one ordered pass',
      (t) async {
    final rig = _sample();
    final atlas = await _atlas(t);
    final xyz = rig.deform(rig.matrices(const [JointPose()]), 0, 0);
    Future<ByteData> render(double smile) => _pixels(
        t,
        PortableAvatarPainter(
          rig: rig,
          atlas: atlas,
          positions: xyz,
          projection: vm.Matrix4.identity(),
          smile: smile,
          toon: false,
        ));
    for (final s in [0.0, .5, 1.0]) {
      final image = await render(s);
      expect(_pixel(image, 50, 50), 0x00ff00ff, reason: 'solid near face');
      expect(_pixel(image, 2, 2), 0, reason: 'background');
      final sample = _pixel(image, 50, 21);
      expect(sample >> 24, closeTo((1 - s) * 255, 3));
      expect((sample >> 16) & 255, 0, reason: 'unrelated green UV region');
      expect((sample >> 8) & 255, closeTo(s * 255, 3));
      expect(sample & 255, 255);
    }
    for (var i = 0; i < 3; i++) {
      xyz[i * 3 + 2] = .7;
    }
    final front = _pixel(await render(0), 50, 50);
    expect(front >> 24, closeTo(255, 3), reason: 'depth reversal');
    expect(front & 0xffffff, 0x0000ff);
  });

  testWidgets('portable clips before eye, divides by w and protects canvas',
      (t) async {
    final rig = _sample();
    final atlas = await _atlas(t);
    final xyz = rig.deform(rig.matrices(const [JointPose()]), 0, 0);
    Future<ByteData> render(double w) => _pixels(
        t,
        PortableAvatarPainter(
          rig: rig,
          atlas: atlas,
          positions: xyz,
          projection: vm.Matrix4.identity()..setEntry(3, 3, w),
          smile: 1,
          toon: true,
        ));
    expect(_pixel(await render(2), 50, 21), 0, reason: 'perspective division');
    expect(_pixel(await render(-1), 50, 50), 0, reason: 'behind camera');
    expect(_pixel(await render(0), 50, 50), 0, reason: 'eye plane');
    expect(
        () => PortableAvatarPainter(
              rig: rig,
              atlas: atlas,
              positions: Float32List(4),
              projection: vm.Matrix4.identity(),
              smile: 0,
              toon: false,
            ),
        throwsArgumentError);
  });
}
