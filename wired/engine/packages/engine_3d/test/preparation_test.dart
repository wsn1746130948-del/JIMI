import 'dart:async';

import 'package:engine_3d/engine_3d.dart';
import 'package:engine_core/engine_core.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

Mesh _mesh() => Mesh(
      vertices: const [Vec3(0, 1, 0), Vec3(-1, 0, 0), Vec3(1, 0, 0)],
      triangles: const [Triangle(0, 1, 2, Colors.white)],
    );

class _DelayedRenderer implements PreparedModelRenderer {
  final jobs = <Mesh, Completer<void>>{};
  final drawn = <Mesh>[];

  @override
  bool isPrepared(Mesh mesh) => jobs[mesh]?.isCompleted ?? false;

  @override
  Future<void> prepare(Mesh mesh) =>
      jobs.putIfAbsent(mesh, Completer<void>.new).future;

  @override
  void paint(Canvas canvas, Size size, Mesh mesh, ModelController camera,
      {required bool wireframe}) {
    drawn.add(mesh);
  }
}

void main() {
  test('stop discards queued and completed preparation', () async {
    final core = EngineCore()..register(ModelModule());
    await core.start();
    final renderer = core.service<ModelRenderer>() as PreparedModelRenderer;
    final first = _mesh(), second = _mesh();
    await renderer.prepare(first);
    expect(renderer.isPrepared(first), isTrue);
    final job = renderer.prepare(second);
    await core.stop();
    await job;
    expect(renderer.isPrepared(first), isFalse);
    expect(renderer.isPrepared(second), isFalse);
  });

  testWidgets('stale preparation cannot replace a new model or a disposed view',
      (t) async {
    final renderer = _DelayedRenderer();
    final a = _mesh(), b = _mesh(), c = _mesh();
    Widget host(Mesh mesh) => MaterialApp(
          home: ModelViewport(
            renderer: renderer,
            mesh: mesh,
            preparing: const Text('loading'),
          ),
        );
    await t.pumpWidget(host(a));
    await t.pumpWidget(host(b));
    renderer.jobs[a]!.complete();
    await t.pumpAndSettle();
    expect(find.text('loading'), findsOneWidget);
    expect(renderer.drawn, isEmpty);
    renderer.jobs[b]!.complete();
    await t.pumpAndSettle();
    expect(find.text('loading'), findsNothing);
    expect(renderer.drawn, [b]);
    await t.pumpWidget(host(c));
    await t.pumpWidget(const SizedBox.shrink());
    renderer.jobs[c]!.complete();
    await t.pumpAndSettle();
    expect(t.takeException(), isNull);
    expect(renderer.drawn, [b]);
  });
}
