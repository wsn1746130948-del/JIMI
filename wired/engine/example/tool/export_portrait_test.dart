/// Export both robot expressions with --dart-define=PORTRAIT_JSON=<path>
/// using the same geometry as the interactive viewport.
import 'dart:convert';
import 'dart:io';

import 'package:engine_3d/engine_3d.dart';
import 'package:engine_acceptance/robot.dart';
import 'package:flutter_test/flutter_test.dart';

Map<String, Object?> _encodeMesh(Mesh mesh) {
  expect(mesh.vertices, isNotEmpty);
  expect(mesh.triangles, isNotEmpty);
  return {
    'palette': base64Encode(robotAtlas),
    'vertices': [
      for (final v in mesh.vertices) [v.x, v.y, v.z],
    ],
    'faces': [
      for (final t in mesh.triangles)
        [t.a, t.b, t.c, t.color.toARGB32() & 0xffffff],
    ],
    if (mesh.texCoords != null)
      'uv': [
        for (final p in mesh.texCoords!) [p.x, p.y],
      ],
    'focus': [mesh.focus.x, mesh.focus.y, mesh.focus.z],
    'radius': mesh.radius,
    'ground': mesh.groundY,
  };
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  test('read the two application portrait meshes for offline export', () {
    const destination = String.fromEnvironment('PORTRAIT_JSON');
    final data = {
      'smile': _encodeMesh(robotMesh),
      'serious': _encodeMesh(seriousRobotMesh),
    };
    if (destination.isNotEmpty) {
      File(destination).writeAsStringSync(jsonEncode(data));
    }
  });
}
