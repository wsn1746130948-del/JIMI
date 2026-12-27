import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart';

// Run the real edge shader even on Windows hosts without Impeller backdrop
// support. A filter-free input isolates the highlight from refraction.
class _EdgeProbe extends SingleChildRenderObjectWidget {
  const _EdgeProbe(this.shader, this.read, {super.key})
    : super(child: const SizedBox.expand());

  final ui.FragmentShader shader;
  final ValueGetter<LiquidSettings> read;

  @override
  RenderLiquidSurface createRenderObject(BuildContext context) =>
      RenderLiquidSurface(
        shader,
        shader,
        shader,
        read(),
        BorderRadius.circular(12),
        1,
        null,
        read,
      );
}

void main() {
  testWidgets('edge light animates without re-creating its stroke and mask', (
    tester,
  ) async {
    final shader = (await tester.runAsync(
      () => ui.FragmentProgram.fromAsset('shaders/highlight.frag'),
    ))!.fragmentShader();
    addTearDown(shader.dispose);
    final boundary = GlobalKey();
    final probe = GlobalKey();
    double alpha = .1;
    var soft = false;
    await tester.pumpWidget(
      Center(
        child: RepaintBoundary(
          key: boundary,
          child: SizedBox(
            width: 160,
            height: 64,
            child: _EdgeProbe(
              shader,
              () => LiquidSettings(
                lensHeight: 0,
                blurRadius: 0,
                saturation: 1,
                highlight: alpha,
                softHighlight: soft,
              ),
              key: probe,
            ),
          ),
        ),
      ),
    );
    final surface = tester.renderObject<RenderLiquidSurface>(find.byKey(probe));
    final layer = tester.renderObject<RenderRepaintBoundary>(
      find.byKey(boundary),
    );
    Future<int> edgeAlpha() async => (await tester.runAsync(() async {
      final image = await layer.toImage();
      try {
        final bytes = await image.toByteData(
          format: ui.ImageByteFormat.rawRgba,
        );
        return bytes!.getUint8(80 * 4 + 3);
      } finally {
        image.dispose();
      }
    }))!;
    final before = await edgeAlpha();
    final paints = Set<Paint>.identity()..add(surface.debugEdgePaint!);
    for (var i = 1; i <= 40; i++) {
      alpha = .1 + i * .02;
      surface.markNeedsPaint();
      await tester.pump(const Duration(microseconds: 8333));
      paints.add(surface.debugEdgePaint!);
    }
    final after = await edgeAlpha();
    debugPrint('EDGE_STROKES count=${paints.length} alpha=$before..$after');
    expect(after, greaterThan(before));
    expect(paints, hasLength(1));
    soft = true;
    surface.markNeedsPaint();
    await tester.pump();
    expect(surface.debugEdgePaint, isNot(same(paints.single)));
    await tester.pumpWidget(const SizedBox.shrink());
  });
}
