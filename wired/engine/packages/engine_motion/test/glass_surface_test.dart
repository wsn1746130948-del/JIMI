import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:engine_core/engine_core.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';

const _sceneKey = ValueKey<String>('two-tone-probe');
const _contentKey = ValueKey<String>('glass-content');

Widget _scene({
  double sigma = 15,
  bool reduceMotion = false,
  bool highContrast = false,
  bool interactive = true,
  VoidCallback? onTap,
}) {
  return MaterialApp(
    home: MediaQuery(
      data: MediaQueryData(
        disableAnimations: reduceMotion,
        highContrast: highContrast,
      ),
      child: Material(
        child: Center(
          child: RepaintBoundary(
            key: _sceneKey,
            child: SizedBox(
              width: 320,
              height: 180,
              child: Stack(
                alignment: Alignment.center,
                children: [
                  const Positioned.fill(
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        Expanded(child: ColoredBox(color: Color(0xff07152a))),
                        Expanded(child: ColoredBox(color: Color(0xfff6fcff))),
                      ],
                    ),
                  ),
                  GlassSurface(
                    tint: const Color(0x2299ccee),
                    padding: EdgeInsets.zero,
                    radius: 24,
                    blurSigma: sigma,
                    interactive: interactive,
                    onTap: onTap,
                    child: const SizedBox(
                      key: _contentKey,
                      width: 210,
                      height: 110,
                      child: Center(child: Text('Glass control')),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    ),
  );
}

Future<Uint8List> _pixels(WidgetTester tester) async {
  final boundary =
      tester.renderObject<RenderRepaintBoundary>(find.byKey(_sceneKey));
  return (await tester.runAsync(() async {
    final image = await boundary.toImage(pixelRatio: 1);
    try {
      final data = await image.toByteData(format: ui.ImageByteFormat.rawRgba);
      expect(image.width, 320);
      expect(image.height, 180);
      return data!.buffer.asUint8List(data.offsetInBytes, data.lengthInBytes);
    } finally {
      image.dispose();
    }
  }))!;
}

int _rgbDistance(Uint8List a, Uint8List b, int x, int y) {
  final i = (y * 320 + x) * 4;
  return (a[i] - b[i]).abs() +
      (a[i + 1] - b[i + 1]).abs() +
      (a[i + 2] - b[i + 2]).abs();
}

void main() {
  testWidgets('glass samples the backdrop only inside its clipped surface',
      (tester) async {
    await tester.pumpWidget(_scene());
    await tester.pumpAndSettle();
    Type filterType = ui.ImageFilter.blur(sigmaX: 1, sigmaY: 1).runtimeType;
    if (ui.ImageFilter.isShaderFilterSupported) {
      final program = await tester.runAsync(() async {
        // This test can run from either the package or its consumer app.
        const asset = 'shaders/glass_lens.frag';
        try {
          return await ui.FragmentProgram.fromAsset(
              'packages/engine_motion/$asset');
        } on Exception {
          return await ui.FragmentProgram.fromAsset(asset);
        }
      });
      final probe = program!.fragmentShader();
      filterType = ui.ImageFilter.shader(probe).runtimeType;
      probe.dispose();
      await tester.pumpAndSettle();
    }
    final filters =
        tester.widgetList<BackdropFilter>(find.byType(BackdropFilter));
    expect(
        filters.any((filter) =>
            filter.enabled && filter.filter.runtimeType == filterType),
        isTrue);
    final withSampling = await _pixels(tester);
    await tester.pumpWidget(_scene(sigma: 0));
    await tester.pumpAndSettle();
    final withoutSampling = await _pixels(tester);

    // The background has a dark/light edge at x=160. Sample clean glass away
    // from its label and rim, then compare an unoccluded point outside it.
    expect(
        _rgbDistance(withSampling, withoutSampling, 154, 60), greaterThan(15));
    expect(_rgbDistance(withSampling, withoutSampling, 160, 12), 0);
  });

  testWidgets(
      'press deforms glass and release restores it with a single action',
      (tester) async {
    var taps = 0;
    await tester.pumpWidget(_scene(onTap: () => taps++));
    final content = find.byKey(_contentKey);
    final resting = tester.getRect(content);
    final drag = await tester.startGesture(resting.center);
    await tester.pump(const Duration(milliseconds: 120));
    await tester.pump(const Duration(milliseconds: 100));
    final pressed = tester.getRect(content);
    expect((pressed.width - resting.width).abs(), greaterThan(0.4));
    expect((pressed.height - resting.height).abs(), greaterThan(0.2));
    expect(taps, 0);
    await drag.up();
    await tester.pumpAndSettle();
    expect(tester.getRect(content), resting);
    expect(taps, 1);
    final cancelled = await tester.startGesture(resting.center);
    await tester.pump(const Duration(milliseconds: 100));
    await cancelled.cancel();
    await tester.pumpAndSettle();
    expect(tester.getRect(content), resting);
    expect(taps, 1);
  });

  for (final releaseFirst in [true, false]) {
    final phase = releaseFirst ? 'during release' : 'while held';
    testWidgets('disabling interaction $phase preserves the current press pose',
        (tester) async {
      await tester.pumpWidget(_scene());
      final content = find.byKey(_contentKey);
      final resting = tester.getRect(content);
      final press = await tester.startGesture(resting.center);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 120));
      if (releaseFirst) {
        await press.up();
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 16));
      }
      final beforeSwitch = tester.getRect(content);
      expect(beforeSwitch.width, lessThan(resting.width - 0.4));
      await tester.pumpWidget(_scene(interactive: false));
      final afterSwitch = tester.getRect(content);
      expect(afterSwitch.width, closeTo(beforeSwitch.width, 0.01));
      expect(afterSwitch.height, closeTo(beforeSwitch.height, 0.01));
      await tester.pumpAndSettle();
      expect(tester.getRect(content), resting);
      if (!releaseFirst) await press.up();
      expect(tester.takeException(), isNull);
    });
  }

  for (final highContrast in [false, true]) {
    final mode = highContrast ? 'high contrast' : 'reduced motion';
    testWidgets('$mode preserves geometry and the control remains operable',
        (tester) async {
      var taps = 0;
      await tester.pumpWidget(_scene(
          highContrast: highContrast,
          reduceMotion: !highContrast,
          onTap: () => taps++));
      await tester.pumpAndSettle();
      if (highContrast) {
        expect(
            tester
                .widgetList<BackdropFilter>(find.byType(BackdropFilter))
                .any((filter) => filter.enabled),
            isFalse);
        final bytes = await _pixels(tester);
        final foreground =
            DefaultTextStyle.of(tester.element(find.text('Glass control')))
                .style
                .color!;
        for (final x in [100, 220]) {
          final i = (60 * 320 + x) * 4;
          final background =
              Color.fromARGB(255, bytes[i], bytes[i + 1], bytes[i + 2]);
          final lightness = [
            foreground.computeLuminance(),
            background.computeLuminance()
          ]..sort();
          expect((lightness.last + .05) / (lightness.first + .05),
              greaterThanOrEqualTo(4.5));
        }
      }
      final content = find.byKey(_contentKey);
      final resting = tester.getRect(content);
      final press = await tester.startGesture(resting.center);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 140));
      expect(tester.getRect(content), resting);
      await press.up();
      await tester.pumpAndSettle();
      expect(taps, 1);
      expect(tester.getRect(content), resting);
    });
  }

  testWidgets(
      'a glass card without artwork shows live host pixels at every pose',
      (tester) async {
    final engine = EngineCore()..register(CardMotionModule());
    await engine.start();
    final session = engine.service<CardMotionService>().createSession();
    final color = ValueNotifier(const Color(0xff182fc7));
    await tester.pumpWidget(MaterialApp(
      home: Center(
        child: RepaintBoundary(
          key: _sceneKey,
          child: SizedBox(
            width: 320,
            height: 180,
            child: Stack(fit: StackFit.expand, children: [
              ValueListenableBuilder<Color>(
                valueListenable: color,
                builder: (_, value, child) => ColoredBox(color: value),
              ),
              SharedCardStage(
                glass: true,
                session: session,
                glassTint: const Color(0x2799ccee),
                collapsedRect: (_) => const Rect.fromLTWH(30, 40, 260, 120),
                title: const Text('Glass'),
              ),
            ]),
          ),
        ),
      ),
    ));

    Future<void> checkHostVisible() async {
      color.value = const Color(0xff182fc7);
      await tester.pump();
      final blue = await _pixels(tester);
      color.value = const Color(0xffc72f18);
      await tester.pump();
      final red = await _pixels(tester);
      // This position stays inside the actual moving panel, clear of its text.
      expect(_rgbDistance(blue, red, 110, 128), greaterThan(90));
    }

    await checkHostVisible();
    await tester.tapAt(tester.getCenter(find.byKey(SharedCardStage.openKey)));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 180));
    await checkHostVisible();
    await tester.pumpAndSettle();
    await checkHostVisible();
    final close = session.close();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 180));
    await checkHostVisible();
    await tester.pumpAndSettle();
    expect(await close, CardMotionResult.collapsed);
    await checkHostVisible();
    await tester.pumpWidget(const SizedBox.shrink());
    color.dispose();
    session.dispose();
    await engine.stop();
  });

  testWidgets(
      'enabling glass keeps one card and title through the full transition',
      (tester) async {
    final engine = EngineCore()..register(CardMotionModule());
    await engine.start();
    final session = engine.service<CardMotionService>().createSession();
    const titleKey = ValueKey<String>('original-glass-title');
    await tester.pumpWidget(MaterialApp(
        home: Material(
            child: SharedCardStage(
      glass: true,
      session: session,
      collapsedRect: (_) => const Rect.fromLTWH(30, 160, 300, 130),
      title: const Text('One title', key: titleKey),
    ))));
    final title = find.byKey(titleKey);
    final surface = find.byKey(SharedCardStage.surfaceKey);
    final originalTitle = tester.element(title);
    final originalSurface = tester.element(surface);
    final compact = tester.getRect(surface);
    final open = session.open();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(tester.getRect(surface).width, greaterThan(compact.width));
    expect(tester.element(title), same(originalTitle));
    expect(tester.element(surface), same(originalSurface));
    await tester.pumpAndSettle();
    expect(await open, CardMotionResult.expanded);
    expect(find.ancestor(of: title, matching: find.byType(GlassSurface)),
        findsWidgets);
    expect(tester.element(title), same(originalTitle));
    final close = session.close();
    await tester.pumpAndSettle();
    expect(await close, CardMotionResult.collapsed);
    expect(tester.getRect(surface), compact);
    expect(tester.element(title), same(originalTitle));
    expect(tester.element(surface), same(originalSurface));
    await tester.pumpWidget(const SizedBox.shrink());
    session.dispose();
    await engine.stop();
    await tester.pumpAndSettle();
  });
}
