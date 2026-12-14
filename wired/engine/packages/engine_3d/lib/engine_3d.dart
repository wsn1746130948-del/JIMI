/// A Flutter companion module for interactive, opaque triangle meshes.
library;

import 'dart:math' as math;
import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:engine_core/engine_core.dart';
import 'package:flutter/foundation.dart' show compute;
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter/scheduler.dart' show Ticker;

part 'src/geometry.dart';
part 'src/renderer.dart';
part 'src/viewport.dart';

/// Register once before EngineCore.start. No dependency on other optional modules.
class ModelModule extends EngineModule {
  @override
  String get id => 'engine_3d';
  @override
  Version get version => Version(0, 10, 0);
  @override
  VersionConstraint get supportedCore => VersionConstraint.parse('^0.1.0');
  _TriangleRenderer? _renderer;
  @override
  void start(EngineContext context) {
    final renderer = _renderer = _TriangleRenderer();
    context.provide<ModelRenderer>(renderer);
  }

  @override
  void stop() {
    _renderer?.close();
    _renderer = null;
  }
}

/// The public rendering contract. A different provider may be registered
/// at startup without changing a feature's ModelViewport.
abstract interface class ModelRenderer {
  void paint(Canvas canvas, Size size, Mesh mesh, ModelController camera,
      {required bool wireframe});
}

/// Optional capability for expensive meshes. Callers may use [prepare] to
/// finish the CPU-only visibility and lighting setup before the first paint.
/// The host retains ownership of the texture throughout.
abstract interface class PreparedModelRenderer implements ModelRenderer {
  bool isPrepared(Mesh mesh);
  Future<void> prepare(Mesh mesh);
}
