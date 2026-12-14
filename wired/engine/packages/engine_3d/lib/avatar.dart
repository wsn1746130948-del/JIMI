/// Skinned character rendering and hit testing for wired.
library;

import 'dart:async';
import 'dart:math' as math;
import 'dart:typed_data';
import 'dart:ui' as ui;
import 'package:flutter/material.dart';
import 'package:flutter/foundation.dart' show defaultTargetPlatform;
import 'package:flutter/services.dart';
import 'package:engine_core/engine_core.dart';
import 'package:vector_math/vector_math_64.dart' as vm;
import 'engine_3d.dart';
part 'src/skinning.dart';
part 'src/portable.dart';

/// Optional GPU capability. A null surface requests the portable renderer.
abstract interface class AvatarRenderer {
  Future<AvatarSurface?> open(
      AvatarRig rig, Uint8List atlas, int width, int height);
}

abstract interface class AvatarSurface {
  int get textureId;
  Future<void> resize(int width, int height);
  Future<void> present(Float32List data);
  Future<void> dispose();
}

class AvatarModule extends EngineModule {
  AvatarModule({this.enableGpu = true});
  final bool enableGpu;
  _Renderer? _renderer;
  static const moduleId = 'engine_avatar';
  @override
  String get id => moduleId;
  @override
  Version get version => Version(0, 1, 0);
  @override
  VersionConstraint get supportedCore => VersionConstraint.parse('^0.1.0');
  @override
  void start(EngineContext context) {
    final r = _renderer = _Renderer(enableGpu);
    context.provide<AvatarRenderer>(r);
  }

  @override
  Future<void> stop() async {
    await _renderer?.stop();
    _renderer = null;
  }
}

const _channel = MethodChannel('wired/avatar_gpu');

class _Renderer implements AvatarRenderer {
  _Renderer(this.enableGpu);
  final bool enableGpu;
  final _surfaces = <_Surface>{};
  bool _closed = false;
  @override
  Future<AvatarSurface?> open(
      AvatarRig rig, Uint8List atlas, int width, int height) async {
    if (_closed) throw StateError('Avatar renderer closed');
    if (!enableGpu || defaultTargetPlatform != TargetPlatform.android)
      return null;
    final mesh = rig.pack();
    final id = await _channel.invokeMethod<int>('create', {
      'atlas': atlas,
      'width': width,
      'height': height,
      'vertices': mesh.vertices,
      'indices': mesh.indices,
      'bones': rig.joints.length,
    });
    if (id == null) return null;
    final surface = _Surface(this, id);
    if (_closed) {
      await surface.dispose();
      return null;
    }
    _surfaces.add(surface);
    return surface;
  }

  Future<void> stop() async {
    _closed = true;
    await Future.wait(_surfaces.toList().map((s) => s.dispose()));
  }
}

class _Surface implements AvatarSurface {
  _Surface(this._owner, this.textureId);
  final _Renderer _owner;
  @override
  final int textureId;
  bool _closed = false;
  Future<void> _call(String method, Map<String, Object> values) async {
    if (_closed) throw StateError('Surface closed');
    await _channel.invokeMethod<void>(method, {'id': textureId, ...values});
  }

  @override
  Future<void> resize(int width, int height) =>
      _call('resize', {'width': width, 'height': height});
  @override
  Future<void> present(Float32List data) => _call('frame', {'data': data});
  @override
  Future<void> dispose() async {
    if (_closed) return;
    _closed = true;
    _owner._surfaces.remove(this);
    try {
      await _channel.invokeMethod<void>('dispose', {'id': textureId});
    } on MissingPluginException {
      // Host already detached.
    } on PlatformException {
      // A failed native surface has already been retired.
    }
  }
}
