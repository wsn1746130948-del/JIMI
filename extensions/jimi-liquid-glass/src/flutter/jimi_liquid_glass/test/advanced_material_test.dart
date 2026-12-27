// 测试阅读说明：本文件覆盖“高级玻璃材质与动画开关”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:ui' as ui;

import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart';
import 'package:provider/provider.dart';

import 'dialog_test.dart' show DialogOfflineBackend;
import 'flet_projection_test.dart' show OfflineBackend;

Future<List<int>> pixels(WidgetTester tester, GlobalKey key) async =>
    (await tester.runAsync(() async {
      final boundary =
          key.currentContext!.findRenderObject() as RenderRepaintBoundary;
      final image = await boundary.toImage(pixelRatio: 1);
      try {
        final bytes = await image.toByteData(
          format: ui.ImageByteFormat.rawRgba,
        );
        return bytes!.buffer.asUint8List();
      } finally {
        image.dispose();
      }
    }))!;

void main() {
  testWidgets(
    'advanced plain interactive cards retain feedback without optics',
    (tester) async {
      final backend = OfflineBackend();
      final control = Control.fromMap({
        '_c': 'JimiLiquidGlass',
        '_i': 830,
        'width': 180.0,
        'height': 80.0,
        'advanced_material': true,
        'glass_enabled': false,
        'on_click': true,
        'bgcolor': '#FFF6F8FB',
        'content': {'_c': 'Text', '_i': 831, 'value': '联系人卡片'},
      }, backend);
      await tester.pumpWidget(
        ChangeNotifierProvider<FletBackend>.value(
          value: backend,
          child: MaterialApp(
            home: Center(child: ControlWidget(control: control)),
          ),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.byType(LiquidSurface), findsNothing);
      final label = find.text('联系人卡片');
      final rest = tester.getRect(label);
      final gesture = await tester.startGesture(tester.getCenter(label));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      final held = tester.getRect(label);
      expect(held.width, lessThan(rest.width));
      expect(
        held.width / rest.width,
        closeTo(held.height / rest.height, .0001),
      );
      await gesture.up();
      await tester.pumpAndSettle();
      expect(tester.getRect(label), rest);
      expect(backend.events, ['830:click']);
      expect(tester.binding.transientCallbackCount, 0);
      expect(find.byType(LiquidSurface), findsNothing);
      await tester.pumpWidget(const SizedBox.shrink());
      backend.dispose();
    },
  );

  test('advanced regular is a readable optical policy, not a shader stack', () {
    for (final dark in [false, true]) {
      final original = LiquidSettings(
        dark: dark,
        blurRadius: 32,
        saturation: 2,
        lensAmount: 40,
        dispersion: true,
        press: 1,
        pointer: const Offset(20, 30),
      );
      final glass = original.advancedRegular();
      expect(glass.dispersion, false);
      expect(glass.softHighlight, true);
      expect(glass.highlight, lessThan(.3));
      expect(glass.blurRadius, 16);
      expect(glass.saturation, 1.25);
      expect(glass.lensAmount, 16);
      expect(glass.surfaceColor!.a, closeTo(.4, .001));
      expect(glass.pointer, original.pointer);
      expect(glass.press, .3);
      expect(
        original.dispersion,
        true,
        reason: 'Ordinary settings are untouched',
      );
      final solid = original.advancedRegular(highContrast: true);
      expect(solid.surfaceColor!.a, 1);
      expect(solid.blurRadius, 0);
      expect(solid.lensAmount, 0);
      expect(solid.saturation, 1);
      expect(solid.press, 0);
      expect(original.advancedRegular(reduceMotion: true).press, 0);
    }
  });

  test(
    'advanced materials preserve light callers and clear selector optics',
    () {
      const light = LiquidSettings(
        blurRadius: 2,
        surfaceColor: Color(0x20e8f3ff),
      );
      final regular = light.advancedRegular();
      expect(regular.blurRadius, 2);
      expect(regular.surfaceColor, light.surfaceColor);
      final clear = light.withInteraction(1, Offset.zero).advancedSelector();
      expect(clear.blurRadius, 0);
      expect(clear.saturation, 1);
      expect(clear.lensHeight, 16);
      expect(clear.lensAmount, 24);
      expect(clear.surfaceColor, light.surfaceColor);
      expect(clear.press, .65);
      expect(
        light.advancedSelector(reduceTransparency: true).surfaceColor!.a,
        1,
      );
      expect(light.advancedSelector(highContrast: true).surfaceColor!.a, 1);
      for (final dark in [false, true]) {
        final accessible = LiquidSettings(
          dark: dark,
          surfaceColor: dark
              ? const Color(0x00ffffff)
              : const Color(0x00000000),
        ).advancedRegular(highContrast: true).surfaceColor!;
        expect(accessible.a, 1);
        expect(
          accessible.computeLuminance(),
          dark ? lessThan(.1) : greaterThan(.5),
        );
      }
    },
  );

  testWidgets(
    'advanced shell keeps live backdrop and stable filter resources',
    (tester) async {
      await tester.runAsync(LiquidProgram.capabilities);
      final key = GlobalKey();
      final background = ValueNotifier<Color>(Colors.red);
      final press = ValueNotifier<double>(0);
      await tester.pumpWidget(
        MaterialApp(
          home: Center(
            child: RepaintBoundary(
              key: key,
              child: SizedBox(
                width: 160,
                height: 90,
                child: Stack(
                  fit: StackFit.expand,
                  children: [
                    ValueListenableBuilder<Color>(
                      valueListenable: background,
                      builder: (_, color, child) => ColoredBox(color: color),
                    ),
                    LiquidMotionScope(
                      motion: press,
                      child: LiquidSurface(
                        advancedMaterial: true,
                        paintSettings: () => LiquidSettings(press: press.value),
                        child: const SizedBox.expand(),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      final render = tester.renderObject<RenderLiquidSurface>(
        find.byType(LiquidSurface),
      );
      final first = await pixels(tester, key);
      final input = render.debugInputFilter;
      final lens = render.debugLensFilter;
      final updates = render.debugWidgetUpdateCount;
      final idleMaterial = render.debugSettings;
      final initialPaintCount = render.debugPaintCount;
      for (var i = 0; i < 24; i++) {
        render.markNeedsPaint();
        await tester.pump();
        expect(identical(render.debugSettings, idleMaterial), isTrue);
      }
      expect(render.debugPaintCount - initialPaintCount, 24);
      background.value = Colors.blue;
      await tester.pump();
      final second = await pixels(tester, key);
      expect(
        first,
        isNot(equals(second)),
        reason: 'Glass must not retain stale backdrop pixels',
      );
      press.value = .7;
      await tester.pump();
      expect(identical(render.debugSettings, idleMaterial), isFalse);
      expect(identical(input, render.debugInputFilter), true);
      expect(identical(lens, render.debugLensFilter), true);
      expect(render.debugWidgetUpdateCount, updates);
      expect(tester.binding.transientCallbackCount, 0);
      await tester.pumpWidget(const SizedBox.shrink());
      background.dispose();
      press.dispose();
    },
  );

  testWidgets(
    'advanced press compresses only lens and can retarget continuously',
    (tester) async {
      await tester.runAsync(LiquidProgram.capabilities);
      final backend = OfflineBackend();
      final control = Control.fromMap({
        '_c': 'JimiLiquidGlass',
        '_i': 810,
        'width': 180.0,
        'height': 80.0,
        'advanced_material': true,
        'on_click': true,
        'content': {'_c': 'Text', '_i': 811, 'value': '清晰的前景'},
      }, backend);
      await tester.pumpWidget(
        ChangeNotifierProvider<FletBackend>.value(
          value: backend,
          child: MaterialApp(
            home: Center(child: ControlWidget(control: control)),
          ),
        ),
      );
      await tester.pumpAndSettle();
      final label = find.text('清晰的前景');
      final rect = tester.getRect(label);
      final textWidget = tester.widget<Text>(label);
      final surface = find.byType(LiquidSurface);
      final rest = tester.getRect(surface);
      final gesture = await tester.startGesture(tester.getCenter(label));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      final pressed = tester.getRect(surface);
      expect(pressed.width, lessThan(rest.width));
      expect(pressed.width / rest.width, greaterThanOrEqualTo(.98));
      expect(tester.getRect(label), rect);
      expect(identical(textWidget, tester.widget<Text>(label)), true);
      final updates = tester
          .renderObject<RenderLiquidSurface>(surface)
          .debugWidgetUpdateCount;
      await gesture.moveBy(const Offset(4, 0));
      await tester.pump(const Duration(milliseconds: 12));
      expect(
        tester
            .renderObject<RenderLiquidSurface>(surface)
            .debugWidgetUpdateCount,
        updates,
      );
      await gesture.up();
      await tester.pump(const Duration(milliseconds: 20));
      final beforeRetarget = tester.getRect(surface);
      final second = await tester.startGesture(tester.getCenter(label));
      await tester.pump();
      final afterRetarget = tester.getRect(surface);
      expect(afterRetarget.width, closeTo(beforeRetarget.width, .001));
      await tester.pump(const Duration(milliseconds: 80));
      await second.cancel();
      await tester.pumpAndSettle();
      expect(tester.getRect(surface), rest);
      expect(tester.getRect(label), rect);
      expect(backend.events, ['810:click']);
      expect(tester.binding.transientCallbackCount, 0);
      await tester.pumpWidget(const SizedBox.shrink());
      backend.dispose();
    },
  );

  testWidgets('advanced high contrast removes optical filters and motion', (
    tester,
  ) async {
    await tester.runAsync(LiquidProgram.capabilities);
    final backend = OfflineBackend();
    final control = Control.fromMap({
      '_c': 'JimiLiquidGlass',
      '_i': 820,
      'width': 160.0,
      'height': 64.0,
      'advanced_material': true,
      'on_click': true,
      'content': {'_c': 'Text', '_i': 821, 'value': '可访问按钮'},
    }, backend);
    await tester.pumpWidget(
      ChangeNotifierProvider<FletBackend>.value(
        value: backend,
        child: MaterialApp(
          home: MediaQuery(
            data: const MediaQueryData(
              highContrast: true,
              disableAnimations: true,
            ),
            child: Center(child: ControlWidget(control: control)),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    final surface = find.byType(LiquidSurface);
    final render = tester.renderObject<RenderLiquidSurface>(surface);
    expect(render.debugHasBackdropFilter, false);
    expect(render.debugSettings.surfaceColor!.a, 1);
    final bounds = tester.getRect(surface);
    final press = await tester.startGesture(
      tester.getCenter(find.text('可访问按钮')),
    );
    await tester.pump(const Duration(milliseconds: 90));
    expect(tester.getRect(surface), bounds);
    expect(tester.binding.transientCallbackCount, 0);
    await press.up();
    await tester.pumpAndSettle();
    expect(backend.events, ['820:click']);
    await tester.pumpWidget(const SizedBox.shrink());
    backend.dispose();
  });

  testWidgets(
    'advanced dialog can dismiss during its spring without an orphan',
    (tester) async {
      await tester.runAsync(LiquidProgram.capabilities);
      final backend = DialogOfflineBackend();
      final control = backend.dialog()..properties['advanced_material'] = true;
      await tester.pumpWidget(
        ChangeNotifierProvider<FletBackend>.value(
          value: backend,
          child: MaterialApp(
            home: Scaffold(body: ControlWidget(control: control)),
          ),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 50));
      expect(find.byType(LiquidSurface), findsOneWidget);
      expect(
        tester
            .widget<LiquidSurface>(find.byType(LiquidSurface))
            .advancedMaterial,
        true,
      );
      control.updateProperties({'open': false}, python: false, notify: true);
      await tester.pump();
      await tester.pumpAndSettle();
      expect(find.byType(LiquidSurface), findsNothing);
      expect(backend.events.where((s) => s == '100:dismiss'), ['100:dismiss']);
      expect(tester.binding.transientCallbackCount, 0);
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
      backend.dispose();
    },
  );

  testWidgets('advanced dialog reopening takes over one live shell and form', (
    tester,
  ) async {
    await tester.runAsync(LiquidProgram.capabilities);
    final backend = DialogOfflineBackend();
    final control = backend.dialog()..properties['advanced_material'] = true;
    await tester.pumpWidget(
      ChangeNotifierProvider<FletBackend>.value(
        value: backend,
        child: MaterialApp(
          home: Scaffold(body: ControlWidget(control: control)),
        ),
      ),
    );
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), 'draft-stays');
    await tester.pump();
    final field = tester.state(find.byType(TextField));
    final lens = tester.renderObject<RenderLiquidSurface>(
      find.byType(LiquidSurface),
    );
    control.updateProperties({'open': false}, python: false, notify: true);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 60));
    final before = tester.getRect(find.byType(LiquidSurface));
    control.updateProperties({'open': true}, python: false, notify: true);
    await tester.pump();
    final after = tester.getRect(find.byType(LiquidSurface));
    expect(after.width, closeTo(before.width, .001));
    expect(find.byType(LiquidSurface), findsOneWidget);
    await tester.pumpAndSettle();
    expect(identical(field, tester.state(find.byType(TextField))), true);
    expect(
      identical(
        lens,
        tester.renderObject<RenderLiquidSurface>(find.byType(LiquidSurface)),
      ),
      true,
    );
    expect(find.text('draft-stays'), findsOneWidget);
    expect(control.getBool('open'), true);
    expect(backend.events.where((s) => s == '100:dismiss'), isEmpty);
    control.updateProperties({'open': false}, python: false, notify: true);
    await tester.pumpAndSettle();
    expect(find.byType(LiquidSurface), findsNothing);
    expect(backend.events.where((s) => s == '100:dismiss'), ['100:dismiss']);
    expect(tester.binding.transientCallbackCount, 0);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    backend.dispose();
  });
}
