import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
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
