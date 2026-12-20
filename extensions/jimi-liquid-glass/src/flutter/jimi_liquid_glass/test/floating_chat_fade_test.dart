import 'dart:ui' as ui;

import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:provider/provider.dart';

class _OfflineBackend extends FletBackend {
  _OfflineBackend()
    : super(
        pageUri: Uri.parse('http://127.0.0.1/offline-test'),
        assetsDir: '',
        multiView: false,
        extensions: [Extension()],
      );
  final events = <String>[];
  @override
  void triggerControlEvent(Control control, String eventName, [dynamic data]) {
    events.add('${control.id}:$eventName');
  }
}

void main() {
  testWidgets('assistant ink fades below its title without fading controls', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(390, 500);
    addTearDown(tester.view.reset);
    final backend = _OfflineBackend();
    final capture = GlobalKey();
    final control = Control.fromMap({
      '_c': 'JimiFloatingChat',
      '_i': 100,
      'horizontal_padding': 0.0,
      'header_fade_extent': 28.0,
      'header_fade_inset': 16.0,
      'header': {
        '_c': 'SafeArea',
        '_i': 101,
        'avoid_intrusions_bottom': false,
        'content': {'_c': 'Container', '_i': 102, 'height': 0.0},
      },
      'composer': {
        '_c': 'Container',
        '_i': 103,
        'height': 60.0,
        'bgcolor': '#FF0000FF',
        'on_click': true,
      },
      'content': {
        '_c': 'ListView',
        '_i': 104,
        'spacing': 0.0,
        'controls': List.generate(
          30,
          (i) => {
            '_c': 'Container',
            '_i': 110 + i,
            'height': 40.0,
            'bgcolor': '#FFFF0000',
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
              size: Size(390, 500),
              padding: EdgeInsets.only(top: 100),
            ),
            child: RepaintBoundary(
              key: capture,
              child: ColoredBox(
                color: Colors.white,
                child: ControlWidget(control: control),
              ),
            ),
          ),
        ),
      ),
    );
    final firstRow = find.byWidgetPredicate(
      (w) => w is ControlWidget && w.control.id == 110,
    );
    expect(
      tester.getTopLeft(firstRow).dy,
      110,
      reason: 'the first frame must use the pager title inset, without +70',
    );
    await tester.pumpAndSettle();
    expect(tester.getTopLeft(firstRow).dy, 110);
    final list = find.byType(ListView);
    final element = tester.element(list);
    final scrollable = find.descendant(
      of: list,
      matching: find.byType(Scrollable),
    );
    final position = tester.state<ScrollableState>(scrollable).position;
    final composer = find.byWidgetPredicate(
      (w) => w is ControlWidget && w.control.id == 103,
    );
    final composerElement = tester.element(composer);
    expect(position.viewportDimension, 500);
    position.jumpTo(180);
    await tester.pumpAndSettle();

    final boundary =
        capture.currentContext!.findRenderObject() as RenderRepaintBoundary;
    final pixels = await tester.runAsync(() async {
      final image = await boundary.toImage();
      try {
        final bytes = (await image.toByteData(
          format: ui.ImageByteFormat.rawRgba,
        ))!;
        int pixel(int y) => bytes.getUint32((y * image.width + 195) * 4);
        return [
          for (final y in [32, 60, 70, 82, 100, 470]) pixel(y),
        ];
      } finally {
        image.dispose();
      }
    });
    expect(
      pixels![0],
      0xffffffff,
      reason: 'messages must not cover the title/status area',
    );
    int green(int pixel) => (pixel >> 16) & 0xff;
    expect(green(pixels[1]), greaterThan(green(pixels[2])));
    expect(green(pixels[2]), greaterThan(green(pixels[3])));
    expect(
      pixels[4],
      0xff0000ff,
      reason: 'messages below the fade remain opaque',
    );
    expect(
      pixels[5],
      0x0000ffff,
      reason: 'the composer is outside the message mask',
    );

    await tester.drag(list, const Offset(0, -90));
    await tester.pumpAndSettle();
    expect(position.pixels, greaterThan(180));
    expect(tester.element(list), same(element));
    expect(tester.state<ScrollableState>(scrollable).position, same(position));
    expect(tester.element(composer), same(composerElement));
    await tester.tap(composer);
    expect(backend.events, contains('103:click'));
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    backend.dispose();
  });

  testWidgets('ordinary floating chats do not acquire an assistant mask', (
    tester,
  ) async {
    final backend = _OfflineBackend();
    final control = Control.fromMap({
      '_c': 'JimiFloatingChat',
      '_i': 200,
      'header': {'_c': 'Container', '_i': 201, 'height': 40.0},
      'composer': {'_c': 'Container', '_i': 202, 'height': 50.0},
      'content': {'_c': 'ListView', '_i': 203, 'controls': <dynamic>[]},
    }, backend);
    await tester.pumpWidget(
      ChangeNotifierProvider<FletBackend>.value(
        value: backend,
        child: MaterialApp(home: ControlWidget(control: control)),
      ),
    );
    await tester.pumpAndSettle();
    expect(
      find.byKey(const ValueKey('floating-chat-header-fade')),
      findsNothing,
    );
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    backend.dispose();
  });
}
