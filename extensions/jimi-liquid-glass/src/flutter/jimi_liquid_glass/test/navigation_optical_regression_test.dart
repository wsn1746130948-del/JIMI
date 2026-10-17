import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart';

class _Grid extends CustomPainter {
  const _Grid();
  @override
  void paint(Canvas canvas, Size size) {
    canvas.drawRect(
      Offset.zero & size,
      Paint()..color = const Color(0xffeef3f7),
    );
    for (double x = -32; x < size.width; x += 32) {
      canvas.drawRect(
        Rect.fromLTWH(x, 0, 16, size.height),
        Paint()..color = const Color(0xff2074bd),
      );
    }
    for (double y = 6; y < size.height; y += 24) {
      canvas.drawRect(
        Rect.fromLTWH(0, y, size.width, 3),
        Paint()..color = const Color(0xffee723d),
      );
    }
  }

  @override
  bool shouldRepaint(_Grid oldDelegate) => false;
}

Future<List<int>> _capture(
  WidgetTester tester,
  GlobalKey key,
  String name,
) async => (await tester.runAsync(() async {
  final render =
      key.currentContext!.findRenderObject() as RenderRepaintBoundary;
  final image = await render.toImage(pixelRatio: 1);
  try {
    final data = await image.toByteData(format: ui.ImageByteFormat.rawRgba);
    final output = Platform.environment['JIMI_OPTICAL_ARTIFACTS'];
    if (output != null && output.startsWith('D:')) {
      await Directory(output).create(recursive: true);
      final png = await image.toByteData(format: ui.ImageByteFormat.png);
      await File('$output/$name.png').writeAsBytes(png!.buffer.asUint8List());
    }
    return data!.buffer.asUint8List().toList();
  } finally {
    image.dispose();
  }
}))!;

double _difference(List<int> a, List<int> b, Rect area, {int width = 360}) {
  var sum = 0.0, channels = 0;
  for (var y = area.top.ceil(); y < area.bottom.floor(); y++) {
    for (var x = area.left.ceil(); x < area.right.floor(); x++) {
      final offset = (y * width + x) * 4;
      for (var c = 0; c < 3; c++) {
        sum += (a[offset + c] - b[offset + c]).abs();
        channels++;
      }
    }
  }
  return sum / channels;
}

Future<void> _prepare(WidgetTester tester) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(360, 192);
  addTearDown(tester.view.resetDevicePixelRatio);
  addTearDown(tester.view.resetPhysicalSize);
  expect(
    (await tester.runAsync(LiquidProgram.capabilities))?['available'],
    isTrue,
  );
}

LiquidSettings _withoutLens(LiquidSettings settings) => LiquidSettings(
  blurRadius: settings.blurRadius,
  saturation: settings.saturation,
  lensHeight: 0,
  lensAmount: 0,
  dark: settings.dark,
  highlight: settings.highlight,
  highlightBlendMode: settings.highlightBlendMode,
  press: settings.press,
  pointer: settings.pointer,
  innerShadow: settings.innerShadow,
  surfaceColor: settings.surfaceColor,
  surfaceOverlayColor: settings.surfaceOverlayColor,
  softHighlight: settings.softHighlight,
);

void main() {
  testWidgets(
    'live glass preserves opaque backdrop and matches Flutter composition during fades',
    (tester) async {
      await _prepare(tester);
      final capture = GlobalKey();
      final shader = LiquidProgram.readyProgram!.fragmentShader();
      LiquidProgram.setUniforms(
        shader,
        rect: const Rect.fromLTWH(20, 64, 300, 64),
        radii: BorderRadius.circular(24),
        pixelScale: 1,
        settings: const LiquidSettings(lensHeight: 18, lensAmount: 20),
      );
      final referenceFilter = ui.ImageFilter.compose(
        outer: ui.ImageFilter.shader(shader),
        inner: ui.ImageFilter.blur(
          sigmaX: 4.5 * .57735 + .5,
          sigmaY: 4.5 * .57735 + .5,
          tileMode: ui.TileMode.clamp,
        ),
      );
      Future<List<int>> sample(
        double opacity,
        bool nestedTint, {
        bool reference = false,
      }) async {
        await tester.pumpWidget(
          MaterialApp(
            home: RepaintBoundary(
              key: capture,
              child: Stack(
                children: [
                  const Positioned.fill(child: CustomPaint(painter: _Grid())),
                  Positioned(
                    left: 20,
                    top: 64,
                    width: 300,
                    height: 64,
                    child: Opacity(
                      opacity: opacity,
                      child: Stack(
                        fit: StackFit.expand,
                        children: [
                          if (nestedTint)
                            const ColoredBox(color: Color(0x669025b4)),
                          if (reference)
                            ClipRRect(
                              borderRadius: BorderRadius.circular(24),
                              child: BackdropFilter(
                                filter: referenceFilter,
                                child: const ColoredBox(
                                  color: Color(0x66ffffff),
                                ),
                              ),
                            )
                          else
                            LiquidSurface(
                              settings: const LiquidSettings(
                                blurRadius: 4.5,
                                saturation: 1,
                                lensHeight: 18,
                                lensAmount: 20,
                                highlight: 0,
                                surfaceColor: Color(0x66ffffff),
                              ),
                              borderRadius: BorderRadius.circular(24),
                              child: const SizedBox.expand(),
                            ),
                        ],
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
        return _capture(tester, capture, 'opacity-$nestedTint-$opacity');
      }

      for (final nestedTint in [false, true]) {
        final clear = await sample(0, nestedTint);
        final solid = await sample(1, nestedTint);
        for (final opacity in [.25, .5, .75]) {
          final pixels = await sample(opacity, nestedTint);
          final reference = await sample(opacity, nestedTint, reference: true);
          var maxDifference = 0.0, maxReferenceError = 0;
          for (var y = 70; y < 122; y++) {
            for (var x = 48; x < 292; x++) {
              final offset = (y * 360 + x) * 4;
              expect(pixels[offset + 3], 255);
              for (var c = 0; c < 3; c++) {
                final expected =
                    clear[offset + c] * (1 - opacity) +
                    solid[offset + c] * opacity;
                final error = (pixels[offset + c] - expected).abs();
                if (error > maxDifference) maxDifference = error;
                final referenceError =
                    (pixels[offset + c] - reference[offset + c]).abs();
                if (referenceError > maxReferenceError)
                  maxReferenceError = referenceError;
              }
            }
          }
          debugPrint(
            'Opacity composition nested=$nestedTint opacity=$opacity maxError=$maxDifference referenceError=$maxReferenceError',
          );
          if (!nestedTint) expect(maxDifference, lessThanOrEqualTo(2));
          // A translucent layer painted before the filter changes the sampled
          // backdrop, so that nested composition need not be a linear tint.
          // Compare the same optics to Flutter's standard BackdropFilter instead.
          expect(maxReferenceError, lessThanOrEqualTo(1));
        }
      }
      await tester.pumpWidget(const SizedBox.shrink());
      shader.dispose();
    },
  );

  testWidgets('overlapping shader shells require separate backdrop inputs', (
    tester,
  ) async {
    await _prepare(tester);
    final boundary = GlobalKey();
    final shared = BackdropKey(), independent = BackdropKey();
    Future<List<int>> sample(bool sameKey, double lens) async {
      await tester.pumpWidget(
        MaterialApp(
          home: RepaintBoundary(
            key: boundary,
            child: Stack(
              children: [
                const Positioned.fill(child: CustomPaint(painter: _Grid())),
                Positioned(
                  left: 0,
                  top: 64,
                  width: 360,
                  height: 64,
                  child: LiquidSurface(
                    backdropKey: shared,
                    advancedMaterial: true,
                    settings: const LiquidSettings(
                      blurRadius: 8,
                      surfaceColor: Color(0x66fafafa),
                    ),
                    borderRadius: BorderRadius.circular(32),
                    child: const SizedBox.expand(),
                  ),
                ),
                Positioned(
                  left: 4,
                  top: 68,
                  width: 117,
                  height: 56,
                  child: LiquidSurface(
                    backdropKey: sameKey ? shared : independent,
                    advancedMaterial: true,
                    materialRole: LiquidMaterialRole.selector,
                    settings: LiquidSettings(
                      blurRadius: 0,
                      saturation: 1,
                      lensHeight: lens,
                      lensAmount: lens * 1.4,
                      highlight: 0,
                      surfaceColor: const Color(0x00ffffff),
                    ),
                    borderRadius: BorderRadius.circular(28),
                    child: const SizedBox.expand(),
                  ),
                ),
              ],
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      return _capture(
        tester,
        boundary,
        '${sameKey ? 'shared' : 'independent'}-$lens',
      );
    }

    final plain = await sample(false, 0);
    final sharedPixels = await sample(true, 10);
    final separatePixels = await sample(false, 10);
    const edge = Rect.fromLTRB(8, 78, 116, 116);
    final sharedDiff = _difference(plain, sharedPixels, edge);
    final separateDiff = _difference(plain, separatePixels, edge);
    // The middle is more than a lens-height away from the boundary, therefore
    // a clear selector must preserve the existing frosted input there. A shared
    // key incorrectly restores the sharp, pre-base grid across its whole area.
    const middle = Rect.fromLTRB(35, 86, 90, 106);
    expect(_difference(plain, separatePixels, middle), lessThanOrEqualTo(1));
    expect(_difference(plain, sharedPixels, middle), greaterThan(20));
    expect(sharedDiff, greaterThan(separateDiff * 10));
    expect(separateDiff, greaterThan(.1));
    await tester.pumpWidget(const SizedBox.shrink());
  });

  for (final advanced in [false, true]) {
    testWidgets(
      '${advanced ? 'advanced' : 'normal'} selector optical capture',
      (tester) async {
        await _prepare(tester);
        final boundary = GlobalKey(), navigation = GlobalKey();
        await tester.pumpWidget(
          MaterialApp(
            home: RepaintBoundary(
              key: boundary,
              child: Stack(
                children: [
                  const Positioned.fill(child: CustomPaint(painter: _Grid())),
                  Positioned(
                    left: 0,
                    top: 64,
                    width: 360,
                    height: 64,
                    child: NativeLiquidTabs(
                      key: navigation,
                      advancedMaterial: advanced,
                      onChange: (_) {},
                    ),
                  ),
                ],
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
        final prefix = advanced ? 'advanced' : 'normal';
        final rest = await _capture(tester, boundary, '$prefix-rest');
        final selector = tester.renderObject<RenderLiquidSurface>(
          find.byKey(const ValueKey('liquid-tabs-lens')),
        );
        final baseSettings = tester
            .renderObject<RenderLiquidSurface>(
              find.byKey(const ValueKey('liquid-tabs-base')),
            )
            .debugSettings;
        final restSettings = selector.debugSettings;
        final dynamic state = navigation.currentState;
        final Rect restBounds = state.debugLensBounds;
        final restingHeight = selector.debugSettings.lensHeight;
        if (advanced) {
          expect(selector.debugLensShaderActive, isTrue);
          expect(restingHeight, 8);
          expect(selector.debugSettings.lensAmount, 12);
        }
        await tester.tapAt(const Offset(62, 96));
        await tester.pump();
        for (var i = 0; i < 8; i++) {
          await tester.pump(const Duration(microseconds: 8333));
        }
        final tapped = await _capture(tester, boundary, '$prefix-tap');
        final tapHeight = selector.debugSettings.lensHeight;
        expect(tapHeight, greaterThan(restingHeight));
        expect(
          _difference(rest, tapped, const Rect.fromLTRB(8, 78, 116, 116)),
          greaterThan(.25),
        );
        await tester.pumpAndSettle();
        final gesture = await tester.startGesture(const Offset(62, 96));
        await tester.pump(const Duration(milliseconds: 200));
        await gesture.moveBy(const Offset(40, 0));
        await gesture.moveBy(const Offset(60, 0));
        for (var i = 0; i < 20; i++) {
          await tester.pump(const Duration(microseconds: 8333));
        }
        final dragged = await _capture(tester, boundary, '$prefix-drag');
        expect(selector.debugSettings.lensHeight, greaterThan(tapHeight));
        final Rect dragBounds = state.debugLensBounds;
        expect(dragBounds.center.dx - restBounds.center.dx, greaterThan(35));
        expect(
          _difference(rest, dragged, const Rect.fromLTRB(8, 78, 180, 116)),
          greaterThan(1),
        );
        await gesture.up();
        await tester.pumpAndSettle();
        if (advanced) {
          // Hold all shading, tint and blur constant and remove only the local
          // lens from an otherwise identical optical stack. Compare at its rim,
          // away from foreground text: this proves actual distortion at rest,
          // rather than merely testing that a shader object exists.
          await tester.pumpWidget(
            MaterialApp(
              home: RepaintBoundary(
                key: boundary,
                child: Stack(
                  children: [
                    const Positioned.fill(child: CustomPaint(painter: _Grid())),
                    Positioned(
                      left: 0,
                      top: 64,
                      width: 360,
                      height: 64,
                      child: LiquidSurface(
                        settings: baseSettings,
                        borderRadius: BorderRadius.circular(32),
                        child: const SizedBox.expand(),
                      ),
                    ),
                    Positioned(
                      left: 4,
                      top: 68,
                      width: (360 - 8) / 3,
                      height: 56,
                      child: LiquidSurface(
                        settings: _withoutLens(restSettings),
                        borderRadius: BorderRadius.circular(28),
                        child: const SizedBox.expand(),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          );
          await tester.pumpAndSettle();
          final reference = await _capture(
            tester,
            boundary,
            '$prefix-rest-no-lens-reference',
          );
          final actualRefraction = _difference(
            rest,
            reference,
            const Rect.fromLTRB(6, 86, 22, 107),
          );
          expect(actualRefraction, greaterThan(1));
        }
        await tester.pumpWidget(const SizedBox.shrink());
      },
    );
  }
}
