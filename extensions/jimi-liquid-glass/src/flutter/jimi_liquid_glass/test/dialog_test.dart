// 测试阅读说明：本文件覆盖“dialog_test”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:ui' as ui;

import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart';
import 'package:provider/provider.dart';

class DialogOfflineBackend extends FletBackend {
  DialogOfflineBackend()
    : super(
        pageUri: Uri.parse('http://127.0.0.1/offline-dialog-test'),
        assetsDir: '',
        multiView: false,
        extensions: [Extension()],
      );

  final events = <String>[];
  final eventData = <dynamic>[];

  @override
  void triggerControlEvent(Control control, String eventName, [dynamic data]) {
    events.add('${control.id}:$eventName');
    eventData.add(data);
  }

  Control dialog({
    bool modal = false,
    bool scrollable = false,
    bool backdrop = false,
    bool floating = false,
    bool glass = true,
  }) => Control.fromMap({
    '_c': 'JimiLiquidDialog',
    '_i': 100,
    'open': true,
    'modal': modal,
    'scrollable': scrollable,
    'floating_actions': floating,
    'glass_enabled': glass,
    'bgcolor': '#24FFFFFF',
    'barrier_color': '#66000000',
    'on_dismiss': true,
    if (backdrop)
      'backdrop': {
        '_c': 'Container',
        '_i': 106,
        'bgcolor': '#418FDA',
        'on_click': true,
      },
    'title': {'_c': 'Text', '_i': 101, 'value': '添加好友'},
    'content': {
      '_c': 'Column',
      '_i': 102,
      'tight': true,
      'controls': [
        {
          '_c': 'TextField',
          '_i': 103,
          'value': '',
          'label': '好友 ID',
          'on_change': true,
        },
        {'_c': 'Text', '_i': 104, 'value': '输入好友 ID'},
      ],
    },
    'actions': [
      {'_c': 'TextButton', '_i': 105, 'content': '搜索', 'on_click': true},
    ],
  }, this);
}

Future<void> mountDialog(
  WidgetTester tester,
  DialogOfflineBackend backend,
  Control control, {
  GlobalKey<NavigatorState>? navigatorKey,
  ValueNotifier<bool>? hostVisible,
  GlobalKey? captureKey,
}) async {
  await tester.pumpWidget(
    ChangeNotifierProvider<FletBackend>.value(
      value: backend,
      child: RepaintBoundary(
        key: captureKey,
        child: MaterialApp(
          navigatorKey: navigatorKey,
          home: Scaffold(
            backgroundColor: const Color(0xff418fda),
            body: hostVisible == null
                ? ControlWidget(control: control)
                : ValueListenableBuilder<bool>(
                    valueListenable: hostVisible,
                    builder: (context, visible, child) => visible
                        ? ControlWidget(control: control)
                        : const SizedBox.shrink(),
                  ),
          ),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

Future<void> savePreview(
  WidgetTester tester,
  GlobalKey key,
  String name,
) async {
  await tester.runAsync(() async {
    final image =
        await (key.currentContext!.findRenderObject()! as RenderRepaintBoundary)
            .toImage();
    final bytes = (await image.toByteData(format: ui.ImageByteFormat.png))!;
    final output = File('D:/ai code/build/$name');
    await output.parent.create(recursive: true);
    await output.writeAsBytes(bytes.buffer.asUint8List());
    image.dispose();
  });
}

void main() {
  testWidgets('compact plain forms keep their material and one small footer', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(390, 720);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    final backend = DialogOfflineBackend();
    final control = backend.dialog(floating: true, glass: false);
    control.properties['bgcolor'] = '#FFF8F9FB';
    control.properties['inset_padding'] = 18.0;
    final captureKey = GlobalKey();
    await mountDialog(tester, backend, control, captureKey: captureKey);
    expect(find.byType(LiquidSurface), findsNothing);
    final panel = find.byKey(const ValueKey('dialog-regular-shell'));
    expect(tester.widget<Material>(panel).color, const Color(0xfff8f9fb));
    expect(tester.getSize(panel).height, lessThan(310));
    expect(find.byType(SingleChildScrollView), findsOneWidget);
    expect(find.byType(AnimatedPadding), findsNothing);
    final footer = tester.getRect(
      find.byKey(const ValueKey('dialog-footer-blur')),
    );
    final button = tester.getRect(find.text('搜索'));
    expect(footer.top, lessThan(button.top));
    expect(footer.height, lessThan(100));
    expect(footer.bottom, closeTo(tester.getRect(panel).bottom, .01));
    await savePreview(tester, captureKey, 'dialog-compact-preview.png');
    await tester.pumpWidget(const SizedBox.shrink());
    backend.dispose();
  });

  testWidgets(
    'floating actions stay above every IME sample and preserve input subtree',
    (tester) async {
      await tester.runAsync(LiquidProgram.capabilities);
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(320, 640);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetViewInsets);
      final backend = DialogOfflineBackend();
      final control = backend.dialog(floating: true, backdrop: true);
      control.properties['inset_padding'] = 16.0;
      backend.controlsIndex.get(104)!.properties['value'] = List.generate(
        22,
        (i) => '成员 $i',
      ).join('\n');
      await mountDialog(tester, backend, control);
      final field = find.byType(TextField);
      await tester.tap(field);
      await tester.enterText(field, '保留群聊草稿');
      await tester.pump();
      final state = tester.state(field);
      final fieldWidget = tester.widget(field);
      final scroller = find.byKey(const ValueKey('dialog-form-scroll'));
      final scrollState = tester.state(
        find.descendant(of: scroller, matching: find.byType(Scrollable)).first,
      );
      for (final inset in [
        32.0,
        68.0,
        116.0,
        172.0,
        224.0,
        260.0,
        224.0,
        136.0,
        48.0,
        0.0,
      ]) {
        tester.view.viewInsets = FakeViewPadding(bottom: inset);
        await tester.pump(const Duration(milliseconds: 8));
        final rect = tester.getRect(
          find.byKey(const ValueKey('dialog-optical-shell')),
        );
        expect(rect.bottom, lessThanOrEqualTo(640 - inset - 16 + .01));
        expect(find.text('搜索').hitTestable(), findsOneWidget);
        expect(identical(tester.state(field), state), true);
        expect(
          identical(tester.widget(field), fieldWidget),
          true,
          reason: 'keyboard geometry must not rebuild the Flet form',
        );
        expect(
          identical(
            tester.state(
              find
                  .descendant(of: scroller, matching: find.byType(Scrollable))
                  .first,
            ),
            scrollState,
          ),
          true,
        );
        expect(tester.widget<TextField>(field).controller!.text, '保留群聊草稿');
        expect(tester.widget<TextField>(field).focusNode!.hasFocus, true);
        final source = find.byWidgetPredicate(
          (w) => w is ControlWidget && w.control.id == 106,
        );
        expect(tester.getRect(source), const Rect.fromLTWH(0, 0, 320, 640));
        // The placement is final in this sample: there is no extra 100ms tween.
        await tester.pump(const Duration(milliseconds: 40));
        expect(
          tester.getRect(find.byKey(const ValueKey('dialog-optical-shell'))),
          rect,
        );
        expect(tester.takeException(), isNull);
      }
      expect(find.byType(AnimatedPadding), findsNothing);
      await tester.pumpWidget(const SizedBox.shrink());
      backend.dispose();
    },
  );

  testWidgets(
    'last member clears progressive footer with one viewport and large text',
    (tester) async {
      await tester.runAsync(LiquidProgram.capabilities);
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(390, 720);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetViewInsets);
      final backend = DialogOfflineBackend();
      final control = backend.dialog(floating: true);
      control.properties['inset_padding'] = 18.0;
      backend.controlsIndex.get(101)!.properties['value'] = '创建群聊';
      backend.controlsIndex.get(105)!.properties['content'] = '创建';
      final content = backend.controlsIndex.get(102)!;
      content.properties['controls'] = [
        backend.controlsIndex.get(103),
        for (var i = 0; i < 24; i++)
          Control.fromMap({
            '_c': 'Container',
            '_i': 210 + i,
            'height': 48.0,
            '_internals': {
              'skip_properties': ['height'],
            },
            'on_click': true,
            'content': {'_c': 'Text', '_i': 310 + i, 'value': '好友 $i'},
          }, backend),
      ];
      final captureKey = GlobalKey();
      await mountDialog(tester, backend, control, captureKey: captureKey);
      tester.view.viewInsets = const FakeViewPadding(bottom: 280);
      await tester.pump();
      expect(find.byType(SingleChildScrollView), findsOneWidget);
      final scroll = tester.state<ScrollableState>(
        find
            .descendant(
              of: find.byKey(const ValueKey('dialog-form-scroll')),
              matching: find.byType(Scrollable),
            )
            .first,
      );
      expect(scroll.position.maxScrollExtent, greaterThan(0));
      scroll.position.jumpTo(scroll.position.maxScrollExtent);
      await tester.pump();
      final last = find.text('好友 23');
      expect(last.hitTestable(), findsOneWidget);
      final footer = tester.getRect(
        find.byKey(const ValueKey('dialog-footer-blur')),
      );
      expect(tester.getRect(last).bottom, lessThanOrEqualTo(footer.top));
      await tester.tap(last);
      await tester.pump();
      expect(backend.events, contains('233:click'));
      await tester.tap(find.text('创建'));
      await tester.pump();
      expect(backend.events.where((e) => e == '105:click').length, 1);
      await savePreview(
        tester,
        captureKey,
        'dialog-members-keyboard-preview.png',
      );
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
      backend.dispose();
    },
  );

  testWidgets(
    'hybrid primary dialog has a clipped live screen-aligned optical source',
    (tester) async {
      await tester.runAsync(LiquidProgram.capabilities);
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(390, 720);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      final backend = DialogOfflineBackend();
      final control = backend.dialog(modal: true, backdrop: true);
      await mountDialog(tester, backend, control);
      final source = find.byWidgetPredicate(
        (widget) => widget is ControlWidget && widget.control.id == 106,
      );
      final surface = find.byType(LiquidSurface);
      final flow = find.descendant(
        of: find.byType(Dialog),
        matching: find.byType(Flow),
      );
      expect(flow, findsOneWidget);
      expect(tester.getRect(source), const Rect.fromLTWH(0, 0, 390, 720));
      expect(tester.getRect(flow), tester.getRect(surface));
      final clip = find
          .ancestor(of: flow, matching: find.byType(ClipRRect))
          .first;
      expect(
        tester.widget<ClipRRect>(clip).borderRadius,
        tester.widget<LiquidSurface>(surface).borderRadius,
      );
      expect(
        tester.renderObject<RenderLiquidSurface>(surface).debugLensFilter,
        isNotNull,
      );
      await tester.enterText(find.byType(TextField), 'kept-draft');
      final fieldState = tester.state(find.byType(TextField));
      backend.controlsIndex
          .get(106)!
          .updateProperties(
            {'bgcolor': '#123456'},
            python: false,
            notify: true,
          );
      await tester.pump();
      expect(
        identical(tester.state(find.byType(TextField)), fieldState),
        isTrue,
      );
      await tester.tap(find.text('搜索'));
      await tester.pump();
      expect(backend.events, contains('105:click'));
      expect(backend.events, isNot(contains('106:click')));
      control.updateProperties({'open': false}, python: false, notify: true);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 90));
      // The panel scales during its route animation; the photograph must not
      // stretch with it or restart its gradient at the panel's top-left corner.
      final rect = tester.getRect(source);
      expect(rect.left, closeTo(0, .01));
      expect(rect.top, closeTo(0, .01));
      expect(rect.width, closeTo(390, .01));
      expect(rect.height, closeTo(720, .01));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
      backend.dispose();
    },
  );

  testWidgets(
    'live Flet form, results and actions share one refractive shell',
    (tester) async {
      final capabilities = await tester.runAsync(LiquidProgram.capabilities);
      expect(capabilities!['shader_ready'], true);
      final backend = DialogOfflineBackend();
      final control = backend.dialog();
      await mountDialog(tester, backend, control);

      final surface = find.byType(LiquidSurface);
      expect(surface, findsOneWidget);
      expect(find.byType(AlertDialog), findsNothing);
      expect(
        tester.widget<Dialog>(find.byType(Dialog)).backgroundColor,
        Colors.transparent,
      );
      expect(
        find.ancestor(of: surface, matching: find.byType(FadeTransition)),
        findsNothing,
      );
      final render = tester.renderObject<RenderLiquidSurface>(surface);
      expect(render.debugLensFilter, isNotNull);
      expect(tester.getSize(surface).width, lessThanOrEqualTo(560));

      await tester.enterText(find.byType(TextField), 'friend-42');
      await tester.pump();
      expect(backend.events, contains('103:change'));
      expect(backend.controlsIndex.get(103)!.getString('value'), 'friend-42');
      await tester.tap(find.text('搜索'));
      await tester.pump();
      expect(backend.events, contains('105:click'));

      final fieldState = tester.state(find.byType(TextField));
      backend.controlsIndex
          .get(101)!
          .updateProperties({'value': '搜索结果'}, python: false, notify: true);
      backend.controlsIndex
          .get(104)!
          .updateProperties({'value': '已找到好友'}, python: false, notify: true);
      backend.controlsIndex
          .get(105)!
          .updateProperties(
            {'content': '添加', 'disabled': true},
            python: false,
            notify: true,
          );
      control.updateProperties(
        {'dark': true, 'bgcolor': '#300B1630'},
        python: false,
        notify: true,
      );
      await tester.pump();
      expect(find.text('搜索结果'), findsOneWidget);
      expect(find.text('已找到好友'), findsOneWidget);
      expect(find.text('添加'), findsOneWidget);
      expect(
        tester.widget<TextButton>(find.byType(TextButton)).onPressed,
        isNull,
      );
      expect(identical(tester.state(find.byType(TextField)), fieldState), true);
      expect(tester.widget<LiquidSurface>(surface).settings.dark, true);
      expect(surface, findsOneWidget);

      control.updateProperties({'open': false}, python: false, notify: true);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 90));
      expect(surface, findsOneWidget);
      expect(backend.events.where((event) => event == '100:dismiss'), isEmpty);
      await tester.pumpAndSettle();
      expect(surface, findsNothing);
      expect(backend.events.where((event) => event == '100:dismiss'), [
        '100:dismiss',
      ]);
      expect(control.getBool('open'), false);
      expect(control.getBool('_open'), false);
      expect(tester.takeException(), isNull);
      expect(tester.binding.transientCallbackCount, 0);
      await tester.pumpWidget(const SizedBox.shrink());
      backend.dispose();
    },
  );

  testWidgets('closing own route preserves a newer sibling dialog', (
    tester,
  ) async {
    await tester.runAsync(LiquidProgram.capabilities);
    final backend = DialogOfflineBackend();
    final control = backend.dialog(modal: true);
    final navigatorKey = GlobalKey<NavigatorState>();
    await mountDialog(tester, backend, control, navigatorKey: navigatorKey);
    final sibling = DialogRoute<void>(
      context: navigatorKey.currentContext!,
      builder: (context) => const AlertDialog(title: Text('newer-dialog')),
    );
    navigatorKey.currentState!.push(sibling);
    await tester.pumpAndSettle();
    control.updateProperties({'open': false}, python: false, notify: true);
    await tester.pumpAndSettle();
    expect(find.text('newer-dialog'), findsOneWidget);
    expect(find.byType(LiquidSurface, skipOffstage: false), findsNothing);
    expect(sibling.isCurrent, true);
    expect(backend.events.where((event) => event == '100:dismiss'), [
      '100:dismiss',
    ]);
    navigatorKey.currentState!.pop();
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    expect(tester.binding.transientCallbackCount, 0);
    await tester.pumpWidget(const SizedBox.shrink());
    backend.dispose();
  });

  testWidgets('ordinary Android password dialog follows each IME frame', (
    tester,
  ) async {
    await tester.runAsync(LiquidProgram.capabilities);
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(390, 720);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetViewInsets);
    final backend = DialogOfflineBackend();
    final control = backend.dialog(modal: true);
    backend.controlsIndex.get(103)!.properties['password'] = true;
    await mountDialog(tester, backend, control);
    final field = find.byType(TextField);
    await tester.tap(field);
    await tester.enterText(field, 'fixture');
    await tester.pumpAndSettle();
    final originalField = tester.widget<TextField>(field);
    final shell = find.byType(LiquidSurface);
    final originalShell = tester.renderObject<RenderLiquidSurface>(shell);

    for (final inset in [40.0, 96.0, 168.0, 252.0, 180.0, 60.0, 0.0]) {
      tester.view.viewInsets = FakeViewPadding(bottom: inset);
      await tester.pump(const Duration(milliseconds: 8));
      final rect = tester.getRect(shell);
      expect(rect.center.dy, closeTo((720 - inset) / 2, .01));
      await tester.pump(const Duration(milliseconds: 32));
      expect(tester.getRect(shell), rect);
      expect(tester.widget<TextField>(field), same(originalField));
      expect(originalField.controller!.text, 'fixture');
      expect(originalField.focusNode!.hasFocus, isTrue);
      expect(
        tester.renderObject<RenderLiquidSurface>(shell),
        same(originalShell),
      );
      expect(originalShell.debugLensFilter, isNotNull);
    }
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    backend.dispose();
  });

  testWidgets('mobile keyboard bounds scrolling while actions remain visible', (
    tester,
  ) async {
    await tester.runAsync(LiquidProgram.capabilities);
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(390, 720);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetViewInsets);
    final backend = DialogOfflineBackend();
    final control = backend.dialog(scrollable: true);
    backend.controlsIndex.get(104)!.properties['value'] = List.generate(
      30,
      (index) => '结果 $index',
    ).join('\n');
    await mountDialog(tester, backend, control);
    tester.view.viewInsets = const FakeViewPadding(bottom: 280);
    await tester.pumpAndSettle();
    final rect = tester.getRect(find.byType(LiquidSurface));
    expect(rect.width, lessThanOrEqualTo(310));
    expect(rect.bottom, lessThanOrEqualTo(720 - 280 - 24));
    expect(tester.getRect(find.text('搜索')).bottom, lessThan(720 - 280));
    final scroller = find.descendant(
      of: find.byType(LiquidSurface),
      matching: find.byType(SingleChildScrollView),
    );
    expect(scroller, findsOneWidget);
    final scrollable = find.descendant(
      of: scroller,
      matching: find.byType(Scrollable),
    );
    final position = tester.state<ScrollableState>(scrollable.first).position;
    expect(position.maxScrollExtent, greaterThan(0));
    position.jumpTo(position.maxScrollExtent);
    await tester.pump();
    expect(position.pixels, position.maxScrollExtent);
    expect(find.text('搜索').hitTestable(), findsOneWidget);
    expect(tester.takeException(), isNull);
    control.updateProperties({'open': false}, python: false, notify: true);
    await tester.pumpAndSettle();
    expect(tester.binding.transientCallbackCount, 0);
    await tester.pumpWidget(const SizedBox.shrink());
    backend.dispose();
  });

  testWidgets(
    'barrier dismissal and host disposal release only their own route',
    (tester) async {
      await tester.runAsync(LiquidProgram.capabilities);
      final backend = DialogOfflineBackend();
      final control = backend.dialog();
      final visible = ValueNotifier(true);
      await mountDialog(tester, backend, control, hostVisible: visible);
      await tester.tapAt(const Offset(8, 8));
      await tester.pumpAndSettle();
      expect(find.byType(LiquidSurface), findsNothing);
      expect(backend.events.where((event) => event == '100:dismiss'), [
        '100:dismiss',
      ]);

      control.updateProperties({'open': true}, python: false, notify: true);
      await tester.pumpAndSettle();
      expect(find.byType(LiquidSurface), findsOneWidget);
      visible.value = false;
      await tester.pumpAndSettle();
      expect(find.byType(LiquidSurface), findsNothing);
      expect(backend.events.where((event) => event == '100:dismiss'), [
        '100:dismiss',
      ]);
      expect(tester.takeException(), isNull);
      expect(tester.binding.transientCallbackCount, 0);
      await tester.pumpWidget(const SizedBox.shrink());
      visible.dispose();
      backend.dispose();
    },
  );

  testWidgets(
    '320px create-group ListView has finite width with the keyboard',
    (tester) async {
      await tester.runAsync(LiquidProgram.capabilities);
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(320, 640);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetViewInsets);
      final backend = DialogOfflineBackend();
      final control = backend.dialog(scrollable: true);
      final chooser = Control.fromMap({
        '_c': 'Container',
        '_i': 200,
        'height': 300.0,
        '_internals': {
          'skip_properties': ['height'],
        },
        'content': {
          '_c': 'ListView',
          '_i': 201,
          'spacing': 4.0,
          'controls': List.generate(
            12,
            (index) => {
              '_c': 'Container',
              '_i': 210 + index,
              'height': 60.0,
              '_internals': {
                'skip_properties': ['height'],
              },
              'on_click': true,
              'content': {
                '_c': 'Text',
                '_i': 310 + index,
                'value': '好友 $index',
              },
            },
          ),
        },
      }, backend);
      backend.controlsIndex.get(102)!.properties['controls'] = [
        backend.controlsIndex.get(103),
        chooser,
        backend.controlsIndex.get(104),
      ];
      backend.controlsIndex.get(101)!.properties['value'] = '创建群聊';
      backend.controlsIndex.get(105)!.properties['content'] = '创建';
      control.properties['inset_padding'] = 16.0;
      await mountDialog(tester, backend, control);
      expect(find.byType(ListView), findsOneWidget);
      final listSize = tester.getSize(find.byType(ListView));
      expect(listSize.height, 300);
      expect(listSize.width.isFinite, true);
      expect(listSize.width, lessThan(320));
      await tester.tap(find.text('好友 0'));
      await tester.pump();
      expect(backend.events, contains('210:click'));
      backend.controlsIndex
          .get(310)!
          .updateProperties({'value': '已选择好友 0'}, python: false, notify: true);
      await tester.pump();
      expect(find.text('已选择好友 0'), findsOneWidget);
      tester.view.viewInsets = const FakeViewPadding(bottom: 260);
      await tester.pumpAndSettle();
      final surface = find.byType(LiquidSurface);
      expect(tester.getRect(surface).width, lessThanOrEqualTo(288));
      expect(tester.getRect(surface).bottom, lessThanOrEqualTo(364));
      expect(find.text('创建').hitTestable(), findsOneWidget);
      final bodyScroller = find.descendant(
        of: surface,
        matching: find.byType(SingleChildScrollView),
      );
      final bodyPosition = tester
          .state<ScrollableState>(
            find
                .descendant(of: bodyScroller, matching: find.byType(Scrollable))
                .first,
          )
          .position;
      expect(bodyPosition.maxScrollExtent, greaterThan(0));
      bodyPosition.jumpTo(bodyPosition.maxScrollExtent);
      await tester.pump();
      expect(find.text('创建').hitTestable(), findsOneWidget);
      expect(tester.takeException(), isNull);
      control.updateProperties({'open': false}, python: false, notify: true);
      await tester.pumpAndSettle();
      expect(tester.binding.transientCallbackCount, 0);
      await tester.pumpWidget(const SizedBox.shrink());
      backend.dispose();
    },
  );
}
