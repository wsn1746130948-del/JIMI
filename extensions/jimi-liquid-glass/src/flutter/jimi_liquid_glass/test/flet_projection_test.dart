// 测试阅读说明：本文件覆盖“flet_projection_test”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:ui' as ui;

import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart'
    show RenderLiquidSurface, LiquidScrollScope;

class OfflineBackend extends FletBackend {
  OfflineBackend()
    : super(
        pageUri: Uri.parse('http://127.0.0.1/offline-test'),
        assetsDir: '',
        multiView: false,
        extensions: [Extension()],
      );
  final events = <String>[];
  final data = <dynamic>[];
  @override
  void triggerControlEvent(
    Control control,
    String eventName, [
    dynamic eventData,
  ]) {
    events.add('${control.id}:$eventName');
    data.add(eventData);
  }
}

void main() {
  testWidgets('modern dock stays seamless between idle tabs at both drag endpoints', (tester) async {
    final capture = GlobalKey();
    final backend = OfflineBackend();
    final dock = Control.fromMap({
      '_c': 'JimiMinimalTabs',
      '_i': 900, 'width': 320.0, 'height': 62.0, 'selected_index': 0,
      'bgcolor': '#00000000', 'thumb_color': '#FFBBBBBB', 'padding': 3,
      'controls': [
        for (var i = 0; i < 3; i++)
          {'_c': 'Container', '_i': 901 + i, 'height': 54.0},
      ],
      'on_change': true,
    }, backend);
    await tester.pumpWidget(ChangeNotifierProvider<FletBackend>.value(
      value: backend,
      child: MaterialApp(home: Center(child: RepaintBoundary(key: capture,
        child: ColoredBox(color: Colors.white,
          child: SizedBox(width: 320, height: 62, child: ControlWidget(control: dock)))))),
    ));
    final bounds = tester.getRect(find.byKey(capture));
    Offset slot(int index) => Offset(bounds.left + (index + .5) * bounds.width / 3, bounds.center.dy);
    Future<void> checkPixels(int selected) async {
      final render = capture.currentContext!.findRenderObject() as RenderRepaintBoundary;
      final failure = await tester.runAsync(() async {
        final image = await render.toImage(pixelRatio: 2);
        try {
          final rgba = (await image.toByteData(format: ui.ImageByteFormat.rawRgba))!;
          final row = image.width * (image.height ~/ 2);
          int pixel(int x) => rgba.getUint32((row + x) * 4);
          final idle = pixel(image.width ~/ 2);
          final active = pixel(((selected + .5) * image.width / 3).floor());
          if (active == idle) return 'The thumb is missing from tab $selected';
          final edge = (image.width * (selected == 0 ? 2 : 1) / 3).round();
          for (int x = edge - 12; x <= edge + 12; x++) {
            if (pixel(x) != idle) return 'Visible seam at x=$x with tab $selected selected';
          }
          return '';
        } finally {
          image.dispose();
        }
      });
      expect(failure, isEmpty);
    }
    await tester.pumpAndSettle();
    await checkPixels(0);
    Future<void> slide(int from, int to) async {
      final eventCount = backend.events.length;
      final gesture = await tester.startGesture(slot(from));
      await tester.pump(const Duration(milliseconds: 200));
      for (int i = 1; i <= 8; i++) {
        await gesture.moveTo(Offset.lerp(slot(from), slot(to), i / 8)!);
        await tester.pump(const Duration(milliseconds: 16));
      }
      expect(backend.events.length, eventCount);
      // The pressed scale is settled; only the thumb's horizontal spring
      // is still chasing the pointer. It should not repaint the static tabs.
      final labels = tester.renderObject(find.descendant(
        of: find.byKey(capture), matching: find.byType(Row),
      ).first);
      final thumb = find.descendant(of: find.byKey(capture), matching: find.byType(AnimatedScale));
      final startX = tester.getCenter(thumb).dx;
      final previous = debugOnProfilePaint;
      var labelPaints = 0;
      debugOnProfilePaint = (render) {
        previous?.call(render);
        if (identical(render, labels)) labelPaints++;
      };
      try {
        for (var i = 0; i < 12; i++) {
          await tester.pump(const Duration(microseconds: 8333));
        }
      } finally {
        debugOnProfilePaint = previous;
      }
      expect((tester.getCenter(thumb).dx - startX).abs(), greaterThan(1));
      expect(labelPaints, 0, reason: 'spring motion repainted the tab labels');
      await gesture.up();
      await tester.pumpAndSettle();
      await checkPixels(to);
    }
    await slide(0, 2);
    await slide(2, 0);
    await tester.tapAt(slot(1));
    await tester.pumpAndSettle();
    expect(backend.data, [2, 0, 1]);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    backend.dispose();
  });

  testWidgets(
    'floating chat keeps a full-height list with measured safe scroll padding',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(390, 844);
      addTearDown(tester.view.reset);
      final backend = OfflineBackend();
      final control = Control.fromMap({
        '_c': 'JimiFloatingChat',
        '_i': 1000,
        'horizontal_padding': 18.0,
        'content_top_padding': 6.0,
        'content_bottom_padding': 9.0,
        'header': {
          '_c': 'SafeArea',
          '_i': 1001,
          'avoid_intrusions_bottom': false,
          'content': {
            '_c': 'Container',
            '_i': 1002,
            'height': 56.0,
            '_internals': {
              'skip_properties': ['height'],
            },
          },
        },
        'composer': {
          '_c': 'SafeArea',
          '_i': 1003,
          'avoid_intrusions_top': false,
          'content': {
            '_c': 'Container',
            '_i': 1004,
            'height': 60.0,
            '_internals': {
              'skip_properties': ['height'],
            },
          },
        },
        'content': {
          '_c': 'ListView',
          '_i': 1005,
          'spacing': 0.0,
          'controls': List.generate(
            30,
            (index) => {
              '_c': 'Container',
              '_i': 1100 + index,
              'height': 40.0,
              '_internals': {
                'skip_properties': ['height'],
              },
            },
          ),
        },
      }, backend);
      await tester.pumpWidget(
        ChangeNotifierProvider<FletBackend>.value(
          value: backend,
          child: MaterialApp(
            home: MediaQuery(
              data: const MediaQueryData(
                size: Size(390, 844),
                padding: EdgeInsets.fromLTRB(4, 48, 6, 34),
              ),
              child: ControlWidget(control: control),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      final list = find.byType(ListView);
      final scrollable = find.descendant(
        of: list,
        matching: find.byType(Scrollable),
      );
      final position = tester.state<ScrollableState>(scrollable).position;
      Finder row(int id) => find.byWidgetPredicate(
        (widget) => widget is ControlWidget && widget.control.id == id,
      );
      expect(tester.getRect(list), const Rect.fromLTRB(22, 0, 366, 844));
      expect(position.viewportDimension, 844);
      expect(
        tester.getRect(row(1100)).top,
        48 + 56 + 6,
        reason: 'the header already includes the top safe area; count it once',
      );
      position.jumpTo(position.maxScrollExtent);
      await tester.pumpAndSettle();
      expect(
        tester.getRect(row(1129)).bottom,
        844 - 34 - 60 - 9,
        reason:
            'the final message can clear the floating composer and gesture area',
      );
      backend.controlsIndex
          .get(1004)!
          .updateProperties({'height': 100.0}, python: false, notify: true);
      await tester.pumpAndSettle();
      expect(
        tester.state<ScrollableState>(scrollable).position,
        same(position),
      );
      expect(position.viewportDimension, 844);
      position.jumpTo(position.maxScrollExtent);
      await tester.pumpAndSettle();
      expect(tester.getRect(row(1129)).bottom, 844 - 34 - 100 - 9);
      position.jumpTo(0);
      await tester.pumpAndSettle();
      expect(tester.getRect(row(1100)).top, 48 + 56 + 6);
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
      backend.dispose();
    },
  );
  for (final advanced in [false, true]) {
    testWidgets(
      'scrolling releases a glass card press before finger-up advanced=$advanced',
      (tester) async {
        final capability = await tester.runAsync(LiquidProgram.capabilities);
        expect(capability?['shader_ready'], isTrue, reason: '$capability');
        final backend = OfflineBackend();
        final button = Control(
          id: 900,
          type: 'JimiLiquidGlass',
          properties: {
            'height': 240.0,
            'interactive': true,
            'on_click': true,
            'advanced_material': advanced,
            'bgcolor': '#80FFFFFF',
          },
          backend: backend,
        );
        final scroll = ScrollController();
        await tester.pumpWidget(
          ChangeNotifierProvider<FletBackend>.value(
            value: backend,
            child: MaterialApp(
              home: LiquidScrollScope(
                child: ListView(
                  controller: scroll,
                  children: [
                    ControlWidget(control: button),
                    const SizedBox(height: 1400),
                  ],
                ),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
        final press = await tester.startGesture(const Offset(100, 160));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 100));
        final surface = tester.renderObject<RenderLiquidSurface>(
          find.byType(LiquidSurface),
        );
        expect(surface.debugSettings.press, greaterThan(0));
        await press.moveBy(const Offset(0, -80));
        await tester.pump(const Duration(milliseconds: 16));
        await press.moveBy(const Offset(0, -40));
        await tester.pumpAndSettle();
        expect(
          surface.debugSettings.press,
          0,
          reason:
              'a scrolling finger must not hold the card material in a pressed state',
        );
        expect(scroll.offset, greaterThan(0));
        expect(backend.events, isEmpty);
        final paints = surface.debugPaintCount;
        await tester.pump(const Duration(milliseconds: 200));
        expect(
          surface.debugPaintCount,
          paints,
          reason: 'no idle glass pointer-frame loop',
        );
        await press.up();
        await tester.pumpAndSettle();
        expect(backend.events, isEmpty);
        await tester.pumpWidget(const SizedBox.shrink());
        scroll.dispose();
        backend.dispose();
      },
    );
  }
  testWidgets('passive parent stays unpressed around an active glass button', (
    tester,
  ) async {
    final capability = await tester.runAsync(
      () => LiquidProgram.capabilities(),
    );
    expect(capability?['shader_ready'], isTrue);
    final backend = OfflineBackend();
    final parent = Control(
      id: 40,
      type: 'JimiLiquidGlass',
      properties: {
        'width': 260.0,
        'height': 140.0,
        'alignment': {'x': 0.0, 'y': 0.0},
        'bgcolor': '#40FFFFFF',
      },
      backend: backend,
    );
    final button = Control(
      id: 41,
      type: 'JimiLiquidGlass',
      properties: {
        'width': 120.0,
        'height': 64.0,
        'alignment': {'x': 0.0, 'y': 0.0},
        'interactive': true,
        'on_click': true,
        'bgcolor': '#40FFFFFF',
      },
      backend: backend,
      parent: parent,
    );
    final label = Control(
      id: 42,
      type: 'Text',
      properties: {'value': 'active button'},
      backend: backend,
      parent: button,
    );
    parent.properties['content'] = button;
    button.properties['content'] = label;
    await tester.pumpWidget(
      ChangeNotifierProvider<FletBackend>.value(
        value: backend,
        child: MaterialApp(
          home: Center(child: ControlWidget(control: parent)),
        ),
      ),
    );
    await tester.pump();
    final press = await tester.startGesture(
      tester.getCenter(find.text('active button')),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));
    final surfaces = tester
        .widgetList<LiquidSurface>(find.byType(LiquidSurface))
        .toList();
    expect(surfaces.length, 2);
    expect(surfaces.first.settings.press, 0);
    expect(surfaces.first.settings.pointer, Offset.zero);
    expect(surfaces.last.settings.press, greaterThan(.5));
    await press.up();
    await tester.pumpAndSettle();
    expect(backend.events, ['41:click']);
    expect(
      tester
          .widgetList<LiquidSurface>(find.byType(LiquidSurface))
          .map((s) => s.settings.press),
      everyElement(0),
    );
    // A passive parent still receives normal hit testing for its descendants,
    // but touching its otherwise empty area cannot animate the whole pane.
    final parentRect = tester.getRect(find.byType(LiquidSurface).first);
    final passivePress = await tester.startGesture(
      parentRect.topLeft + const Offset(12, 12),
    );
    await tester.pump(const Duration(milliseconds: 80));
    expect(
      tester
          .widget<LiquidSurface>(find.byType(LiquidSurface).first)
          .settings
          .press,
      0,
    );
    await passivePress.up();
    await tester.pumpAndSettle();
    expect(backend.events, ['41:click']);
    expect(tester.binding.transientCallbackCount, 0);
    expect(
      SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
      isNull,
    );
    final cancelled = await tester.startGesture(
      tester.getCenter(find.text('active button')),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 60));
    button.properties['transition_copy'] = true;
    await tester.pumpWidget(
      ChangeNotifierProvider<FletBackend>.value(
        value: backend,
        child: MaterialApp(
          home: Center(child: ControlWidget(control: parent)),
        ),
      ),
    );
    await tester.pump();
    await cancelled.up();
    await tester.pumpAndSettle();
    expect(backend.events, ['41:click']);
    expect(
      tester
          .widgetList<LiquidSurface>(find.byType(LiquidSurface))
          .map((s) => s.settings.press),
      everyElement(0),
    );
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
    expect(tester.takeException(), isNull);
    backend.dispose();
  });

  testWidgets('inert updates clear a held press and retained styles survive', (
    tester,
  ) async {
    final capability = await tester.runAsync(
      () => LiquidProgram.capabilities(),
    );
    expect(capability?['shader_ready'], isTrue);
    final backend = OfflineBackend();
    final label = Control(
      id: 52,
      type: 'Text',
      properties: {'value': 'explicit press'},
      backend: backend,
    );
    final control = Control(
      id: 51,
      type: 'JimiLiquidGlass',
      properties: {
        'width': 180.0,
        'height': 88.0,
        'interactive': true,
        'bgcolor': '#804466AA',
        'border_radius': 20.0,
        'content': label,
      },
      backend: backend,
    );
    Future<void> show() async {
      await tester.pumpWidget(
        ChangeNotifierProvider<FletBackend>.value(
          value: backend,
          child: MaterialApp(
            home: Center(child: ControlWidget(control: control)),
          ),
        ),
      );
      await tester.pump();
    }

    for (final property in [
      'disabled',
      'transition_copy',
      'glass_enabled',
      'interactive',
    ]) {
      control.properties
        ..['disabled'] = false
        ..['transition_copy'] = false
        ..['glass_enabled'] = true
        ..['interactive'] = true;
      await show();
      final press = await tester.startGesture(
        tester.getCenter(find.text('explicit press')),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 60));
      expect(
        tester.widget<LiquidSurface>(find.byType(LiquidSurface)).settings.press,
        greaterThan(.5),
      );
      control.properties[property] =
          property == 'disabled' || property == 'transition_copy';
      await show();
      if (property == 'glass_enabled') {
        expect(find.byType(LiquidSurface), findsNothing);
        expect(
          tester
              .widgetList<Container>(find.byType(Container))
              .any(
                (container) =>
                    container.decoration is BoxDecoration &&
                    (container.decoration as BoxDecoration).color ==
                        const Color(0x804466aa),
              ),
          isTrue,
          reason: 'Disabling glass retains the original Container paint',
        );
      } else {
        final settings = tester
            .widget<LiquidSurface>(find.byType(LiquidSurface))
            .settings;
        expect(settings.press, 0);
        expect(settings.pointer, Offset.zero);
      }
      expect(tester.binding.transientCallbackCount, 0);
      expect(
        SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
        isNull,
      );
      await press.up();
      control.properties
        ..['disabled'] = false
        ..['transition_copy'] = false
        ..['glass_enabled'] = true
        ..['interactive'] = true;
      await show();
      final restored = tester
          .widget<LiquidSurface>(find.byType(LiquidSurface))
          .settings;
      expect(restored.press, 0);
      expect(restored.pointer, Offset.zero);
      expect(backend.events, isEmpty);
    }
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
    expect(tester.takeException(), isNull);
    backend.dispose();
  });

  testWidgets(
    'direct long-press event enables glass feedback without duplicate callbacks',
    (tester) async {
      final capability = await tester.runAsync(
        () => LiquidProgram.capabilities(),
      );
      expect(capability?['shader_ready'], isTrue);
      final backend = OfflineBackend();
      final label = Control(
        id: 62,
        type: 'Text',
        properties: {'value': 'direct long press'},
        backend: backend,
      );
      final control = Control(
        id: 61,
        type: 'JimiLiquidGlass',
        properties: {
          'width': 180.0,
          'height': 88.0,
          'on_long_press': true,
          'content': label,
        },
        backend: backend,
      );
      await tester.pumpWidget(
        ChangeNotifierProvider<FletBackend>.value(
          value: backend,
          child: MaterialApp(
            home: Center(child: ControlWidget(control: control)),
          ),
        ),
      );
      await tester.pump();
      final press = await tester.startGesture(
        tester.getCenter(find.text('direct long press')),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 100));
      expect(
        tester.widget<LiquidSurface>(find.byType(LiquidSurface)).settings.press,
        greaterThan(.5),
      );
      await tester.pump(const Duration(milliseconds: 500));
      expect(backend.events, ['61:long_press']);
      await press.up();
      await tester.pumpAndSettle();
      expect(backend.events, ['61:long_press']);
      final rest = tester
          .widget<LiquidSurface>(find.byType(LiquidSurface))
          .settings;
      expect(rest.press, 0);
      expect(rest.pointer, Offset.zero);
      expect(
        SchedulerBinding.instance.debugGetRequestedPerformanceMode(),
        isNull,
      );
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump();
      expect(tester.takeException(), isNull);
      backend.dispose();
    },
  );

  testWidgets(
    'actual Flet container projection retains content, padding, size and final click',
    (tester) async {
      await tester.runAsync(() => LiquidProgram.capabilities());
      final backend = OfflineBackend();
      final label = Control(
        id: 11,
        type: 'Text',
        properties: {'value': '离线控件'},
        backend: backend,
      );
      final control = Control(
        id: 10,
        type: 'JimiLiquidGlass',
        properties: {
          'width': 180.0,
          'height': 88.0,
          'padding': 12.0,
          'margin': 8.0,
          'bgcolor': '#80FFFFFF',
          'border_radius': 20.0,
          'on_click': true,
          'content': label,
          '_internals': {
            'skip_properties': ['width', 'height', 'margin'],
          },
        },
        backend: backend,
      );
      Future<void> show() async {
        await tester.pumpWidget(
          ChangeNotifierProvider<FletBackend>.value(
            value: backend,
            child: MaterialApp(
              home: Center(child: ControlWidget(control: control)),
            ),
          ),
        );
        await tester.pump();
      }

      await show();
      expect(find.text('离线控件'), findsOneWidget);
      expect(find.byType(LiquidSurface), findsOneWidget);
      final content = find.text('离线控件');
      final contentRect = tester.getRect(content);
      final surfaceRect = tester.getRect(find.byType(LiquidSurface));
      expect(surfaceRect.width, 196);
      expect(surfaceRect.height, 104);
      expect(contentRect.left - surfaceRect.left, 20);
      await tester.tap(content);
      await tester.pumpAndSettle();
      expect(backend.events.where((event) => event.endsWith(':click')), [
        '10:click',
      ]);
      expect(tester.takeException(), isNull);
      final textWidget = tester.widget<Text>(content);
      final press = await tester.startGesture(tester.getCenter(content));
      for (int i = 0; i < 6; i++) {
        await press.moveBy(const Offset(1, 0));
        await tester.pump(const Duration(microseconds: 8333));
        expect(
          identical(tester.widget<Text>(content), textWidget),
          isTrue,
          reason:
              'Pointer lighting must not reconstruct the Flet content subtree',
        );
      }
      await press.up();
      await tester.pumpAndSettle();
      control.properties['glass_enabled'] = false;
      await show();
      expect(find.byType(LiquidSurface), findsNothing);
      expect(find.text('离线控件'), findsOneWidget);
      await tester.pumpWidget(const SizedBox.shrink());
      backend.dispose();
    },
  );

  testWidgets(
    'actual contact control delegates both Flet pages and native move_to',
    (tester) async {
      await tester.runAsync(() => LiquidProgram.capabilities());
      final backend = OfflineBackend();
      final friend = Control(
        id: 31,
        type: 'Text',
        properties: {'value': 'offline-friends'},
        backend: backend,
      );
      final group = Control(
        id: 32,
        type: 'Text',
        properties: {'value': 'offline-groups'},
        backend: backend,
      );
      final control = Control(
        id: 30,
        type: 'JimiLiquidContacts',
        properties: {
          'width': 390.0,
          'height': 500.0,
          'selected_index': 0,
          'friend_content': friend,
          'group_content': group,
          'on_change': true,
        },
        backend: backend,
      );
      for (final node in [control, friend, group]) {
        backend.controlsIndex.set(node.id, node);
      }
      await tester.pumpWidget(
        ChangeNotifierProvider<FletBackend>.value(
          value: backend,
          child: MaterialApp(
            home: Center(child: ControlWidget(control: control)),
          ),
        ),
      );
      await tester.pump();
      expect(find.text('offline-friends'), findsOneWidget);
      expect(find.byType(NativeLiquidContacts), findsOneWidget);
      expect(find.byType(LiquidSurface), findsNWidgets(2));
      final moved = control.invokeMethod('move_to', {
        'index': 1,
        'duration': 330,
        'curve': 'easeOutCubic',
      }, const Duration(seconds: 2));
      await tester.pumpAndSettle();
      await moved;
      expect(
        tester.widget<PageView>(find.byType(PageView)).controller!.page,
        1,
      );
      expect(find.text('offline-groups'), findsOneWidget);
      expect(backend.events, ['30:change']);
      expect(backend.data, [1]);
      expect(control.getInt('selected_index'), 1);
      await expectLater(
        control.invokeMethod('move_to', {
          'index': true,
        }, const Duration(seconds: 2)),
        throwsArgumentError,
      );
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump();
      expect(tester.takeException(), isNull);
      expect(tester.binding.transientCallbackCount, 0);
      backend.dispose();
    },
  );
}
