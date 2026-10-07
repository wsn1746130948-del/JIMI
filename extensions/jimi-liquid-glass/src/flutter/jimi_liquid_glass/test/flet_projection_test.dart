import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';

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
