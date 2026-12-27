// 测试阅读说明：本文件覆盖“页面过渡截图释放”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flet/flet.dart';
import 'package:provider/provider.dart';
import 'package:jimi_liquid_glass/src/liquid_page_frame.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart';
import 'package:jimi_liquid_glass/src/scene_snapshot.dart';
import 'package:jimi_liquid_glass/src/scene_stack.dart';

import 'performance_test.dart' show pixels;
import 'flet_projection_test.dart' show OfflineBackend;

void main() {
  testWidgets('covered chat releases keyboard and cannot reclaim focus', (
    tester,
  ) async {
    final composer = FocusNode();
    final draft = TextEditingController(text: '未发送的草稿');
    addTearDown(composer.dispose);
    addTearDown(draft.dispose);
    Widget scene(bool details) => MaterialApp(
      home: NativeSceneStack(
        ids: [1, if (details) 2],
        children: [
          Material(
            child: TextField(
              key: const ValueKey('composer'),
              focusNode: composer,
              controller: draft,
            ),
          ),
          if (details)
            Material(
              child: ListView.builder(
                key: const ValueKey('details'),
                itemCount: 80,
                itemBuilder: (_, index) =>
                    SizedBox(height: 64, child: Text('群成员 $index')),
              ),
            ),
        ],
      ),
    );
    await tester.pumpWidget(scene(false));
    await tester.tap(find.byKey(const ValueKey('composer')));
    await tester.pump();
    expect(composer.hasFocus, true);
    expect(tester.testTextInput.isVisible, true);
    await tester.pumpWidget(scene(true));
    await tester.pump();
    expect(composer.hasFocus, false);
    expect(tester.testTextInput.isVisible, false);
    composer.requestFocus(); // A delayed mention/avatar callback from the chat.
    await tester.pump();
    await tester.drag(
      find.byKey(const ValueKey('details')),
      const Offset(0, -400),
    );
    await tester.pumpAndSettle();
    expect(composer.hasFocus, false);
    expect(tester.testTextInput.isVisible, false);
    await tester.pumpWidget(scene(false));
    await tester.pump();
    expect(composer.hasFocus, false);
    expect(tester.testTextInput.isVisible, false);
    expect(draft.text, '未发送的草稿');
    await tester.tap(find.byKey(const ValueKey('composer')));
    await tester.pump();
    expect(composer.hasFocus, true);
    expect(tester.takeException(), isNull);
  });

  testWidgets('new route autofocus is not dismissed by old route cleanup', (
    tester,
  ) async {
    final composer = FocusNode(), editor = FocusNode();
    addTearDown(composer.dispose);
    addTearDown(editor.dispose);
    Widget scene(bool details) => MaterialApp(
      home: NativeSceneStack(
        ids: [1, if (details) 2],
        children: [
          Material(child: TextField(focusNode: composer)),
          if (details)
            Material(child: TextField(focusNode: editor, autofocus: true)),
        ],
      ),
    );
    await tester.pumpWidget(scene(false));
    composer.requestFocus();
    await tester.pump();
    await tester.pumpWidget(scene(true));
    await tester.pump();
    expect(editor.hasFocus, true);
    expect(composer.hasFocus, false);
    expect(tester.testTextInput.isVisible, true);
    expect(tester.takeException(), isNull);
  });

  testWidgets('advanced routes freeze only the noninteractive return page', (
    tester,
  ) async {
    await tester.pumpWidget(
      MaterialApp(
        home: NativeSceneStack(
          advancedMaterial: true,
          ids: const [1, 2],
          children: [
            const ColoredBox(color: Colors.green),
            NativeLiquidPageFrame(
              advancedMaterial: true,
              color: Colors.white,
              source: const EdgeInsets.fromLTRB(.1, .2, .1, .7),
              onSettled: (_) {},
              child: const Text('live foreground'),
            ),
          ],
        ),
      ),
    );
    await tester.pump();
    final states = tester.stateList<SceneSnapshotState>(
      find.byType(SceneSnapshot),
    );
    expect(states.where((s) => s.debugFrozen), hasLength(1));
    expect(states.where((s) => !s.debugFrozen), hasLength(2));
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'Flet scene stack preserves positioned children and route identity',
    (tester) async {
      final backend = OfflineBackend();
      final host = Control(
        id: 810,
        type: 'JimiSceneStack',
        backend: backend,
        properties: {
          '_internals': {'host_positioned': true},
        },
      );
      final root = Control(
        id: 811,
        type: 'Container',
        backend: backend,
        parent: host,
        properties: {
          'left': 0,
          'top': 0,
          'right': 0,
          'bottom': 0,
          'bgcolor': '#FFFFFF',
        },
      );
      final label = Control(
        id: 812,
        type: 'Text',
        backend: backend,
        parent: root,
        properties: {'value': '列表仍然保留'},
      );
      root.properties['content'] = label;
      host.properties['controls'] = [root];
      final page = Control(
        id: 813,
        type: 'JimiLiquidPageFrame',
        backend: backend,
        parent: host,
        properties: {
          'left': 0,
          'top': 0,
          'right': 0,
          'bottom': 0,
          'source_top': .2,
          'source_bottom': .7,
          'on_settled': true,
        },
      );
      final pageText = Control(
        id: 814,
        type: 'Text',
        backend: backend,
        parent: page,
        properties: {'value': '账号设置'},
      );
      page.properties['content'] = pageText;
      for (final control in [host, root, label, page, pageText]) {
        backend.controlsIndex.set(control.id, control);
      }
      await tester.pumpWidget(
        ChangeNotifierProvider<FletBackend>.value(
          value: backend,
          child: MaterialApp(home: ControlWidget(control: host)),
        ),
      );
      final rootElement = tester.element(find.text('列表仍然保留'));
      host.updateProperties(
        {
          'controls': [root, page],
        },
        python: false,
        notify: true,
      );
      await tester.pumpAndSettle();
      expect(find.text('列表仍然保留'), findsNothing);
      page.updateProperties({'opened': false}, python: false, notify: true);
      await tester.pumpAndSettle();
      host.updateProperties(
        {
          'controls': [root],
        },
        python: false,
        notify: true,
      );
      await tester.pump();
      expect(tester.element(find.text('列表仍然保留')), same(rootElement));
      expect(backend.data, [
        {'opened': true, 'motion_epoch': 0},
        {'opened': false, 'motion_epoch': 0},
      ]);
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox());
      backend.dispose();
    },
  );

  Future<void> warm(WidgetTester tester) async {
    final capabilities = await tester.runAsync(LiquidProgram.capabilities);
    expect(capabilities?['available'], true, reason: '$capabilities');
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(390, 844);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
  }

  Widget contents({String text = '完整页面', Color color = Colors.blue}) => Stack(
    fit: StackFit.expand,
    children: [
      DecoratedBox(
        decoration: BoxDecoration(
          gradient: LinearGradient(colors: [color, Colors.pink, Colors.green]),
        ),
      ),
      Positioned(
        left: 24,
        top: 72,
        width: 270,
        height: 84,
        child: LiquidSurface(
          settings: const LiquidSettings(),
          borderRadius: BorderRadius.circular(24),
          child: Center(child: Text(text)),
        ),
      ),
    ],
  );

  testWidgets('separate wallpaper keeps glass identical when freezing a page', (
    tester,
  ) async {
    await warm(tester);
    final capture = GlobalKey();
    final page = GlobalKey<NativeLiquidPageFrameState>();
    Widget scene(bool opened) => MaterialApp(
      home: RepaintBoundary(
        key: capture,
        child: NativeLiquidPageFrame(
          key: page,
          opened: opened,
          animateEntry: false,
          source: const EdgeInsets.fromLTRB(.1, .3, .1, .6),
          color: Colors.white,
          onSettled: (_) {},
          background: const DecoratedBox(
            decoration: BoxDecoration(
              gradient: LinearGradient(
                colors: [Colors.blue, Colors.pink, Colors.green],
              ),
            ),
          ),
          child: Stack(
            fit: StackFit.expand,
            children: [
              Positioned(
                left: 20,
                top: 120,
                width: 330,
                height: 100,
                child: LiquidSurface(
                  settings: const LiquidSettings(),
                  borderRadius: BorderRadius.circular(24),
                  child: const Center(child: Text('外观')),
                ),
              ),
            ],
          ),
        ),
      ),
    );
    await tester.pumpWidget(scene(true));
    await tester.pumpAndSettle();
    final live = await pixels(tester, capture);
    await tester.pumpWidget(scene(false));
    expect(page.currentState!.debugProgress, 1);
    final frozen = await pixels(tester, capture);
    var difference = 0;
    for (var i = 0; i < live.length; i++) {
      difference += (live[i] - frozen[i]).abs();
    }
    expect(difference / live.length, lessThan(0.8));
    // Cancel the return before it moves: the snapshot-to-live handoff must
    // restore exactly the same wallpaper and glass, not a white first frame.
    await tester.pumpWidget(scene(true));
    await tester.pumpAndSettle();
    expect(await pixels(tester, capture), live);
    await tester.pumpWidget(scene(false));
    await tester.pump();
    final snapshots = tester.stateList<SceneSnapshotState>(
      find.byType(SceneSnapshot),
    );
    expect(snapshots, hasLength(2));
    expect(snapshots.every((state) => state.debugCaptures == 2), true);
    final glass = tester.allRenderObjects
        .whereType<RenderLiquidSurface>()
        .toSet()
        .single;
    final paints = glass.debugPaintCount;
    final layouts = glass.debugLayoutCount;
    for (var frame = 0; frame < 24; frame++) {
      await tester.pump(const Duration(microseconds: 8333));
      expect(glass.debugPaintCount, paints);
      expect(glass.debugLayoutCount, layouts);
      expect(snapshots.every((state) => state.debugCaptures == 2), true);
    }
    await tester.pumpAndSettle();
    // A later open must acquire a fresh texture, never reuse the disposed
    // background image from the previous transition.
    await tester.pumpWidget(scene(true));
    await tester.pumpAndSettle();
    expect(await pixels(tester, capture), live);
    await tester.pumpWidget(const SizedBox());
    expect(tester.takeException(), isNull);
  });

  testWidgets('wallpaper capture follows inset and resized page coordinates', (
    tester,
  ) async {
    await warm(tester);
    final capture = GlobalKey();
    final page = GlobalKey<NativeLiquidPageFrameState>();
    Widget scene(bool opened) => MaterialApp(
      home: RepaintBoundary(
        key: capture,
        child: ColoredBox(
          color: Colors.amber,
          child: NativeLiquidPageFrame(
            key: page,
            opened: opened,
            animateEntry: false,
            target: const EdgeInsets.fromLTRB(.08, .1, .06, .07),
            targetRadius: 28,
            source: const EdgeInsets.fromLTRB(.12, .38, .12, .5),
            color: Colors.white,
            onSettled: (_) {},
            background: const DecoratedBox(
              decoration: BoxDecoration(
                gradient: LinearGradient(
                  begin: Alignment.topLeft,
                  end: Alignment.bottomRight,
                  colors: [Colors.blue, Colors.pink, Colors.green],
                ),
              ),
            ),
            child: Stack(
              children: [
                Positioned(
                  left: 30,
                  top: 130,
                  width: 260,
                  height: 100,
                  child: LiquidSurface(
                    settings: const LiquidSettings(),
                    borderRadius: BorderRadius.circular(24),
                    child: const Center(child: Text('外观')),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
    for (final size in [const Size(390, 844), const Size(450, 800)]) {
      tester.view.physicalSize = size;
      await tester.pumpWidget(scene(true));
      await tester.pumpAndSettle();
      final live = await pixels(tester, capture);
      await tester.pumpWidget(scene(false));
      expect(page.currentState!.debugProgress, 1);
      final frozen = await pixels(tester, capture);
      var difference = 0;
      for (var i = 0; i < live.length; i++) {
        difference += (live[i] - frozen[i]).abs();
      }
      expect(difference / live.length, lessThan(0.8));
      await tester.pumpWidget(scene(true));
      await tester.pumpAndSettle();
      expect(await pixels(tester, capture), live);
    }
    await tester.pumpWidget(scene(false));
    await tester.pump(const Duration(milliseconds: 64));
    tester.view.physicalSize = const Size(500, 900);
    await tester.pump(); // Autoresize replaces both textures during motion.
    await tester.pumpAndSettle();
    await tester.pumpWidget(scene(true));
    await tester.pumpAndSettle();
    expect(page.currentState!.debugSnapshotting, false);
    await tester.pumpWidget(const SizedBox());
    expect(tester.takeException(), isNull);
  });

  testWidgets('120Hz route steps reuse one full-resolution glass capture', (
    tester,
  ) async {
    await warm(tester);
    final key = GlobalKey<NativeLiquidPageFrameState>();
    Widget scene(bool opened, {Color color = Colors.blue}) => MaterialApp(
      home: NativeLiquidPageFrame(
        key: key,
        opened: opened,
        source: const EdgeInsets.fromLTRB(.05, .2, .05, .72),
        color: Colors.white,
        onSettled: (_) {},
        child: contents(color: color),
      ),
    );
    await tester.pumpWidget(scene(true));
    await tester.pump();
    final snapshot = tester.state<SceneSnapshotState>(
      find.byType(SceneSnapshot),
    );
    final glass = tester.allRenderObjects
        .whereType<RenderLiquidSurface>()
        .toSet()
        .single;
    final paints = glass.debugPaintCount;
    final layouts = glass.debugLayoutCount;
    for (var i = 0; i < 32; i++) {
      await tester.pump(const Duration(microseconds: 8333));
      expect(
        glass.debugPaintCount,
        paints,
        reason: 'no live optical repaint in flight',
      );
      expect(glass.debugLayoutCount, layouts);
      expect(snapshot.debugCaptures, 1);
    }
    await tester.pumpAndSettle();
    expect(snapshot.debugFrozen, false);
    expect(key.currentState!.debugProgress, 1);
    // Return captures current content, not the old entry texture.
    await tester.pumpWidget(scene(true, color: Colors.orange));
    await tester.pumpWidget(scene(false, color: Colors.orange));
    await tester.pump();
    expect(snapshot.debugCaptures, 2);
    final closePaints = glass.debugPaintCount;
    for (var i = 0; i < 32; i++) {
      await tester.pump(const Duration(microseconds: 8333));
      expect(glass.debugPaintCount, closePaints);
      expect(snapshot.debugCaptures, 2);
    }
    await tester.pumpAndSettle();
    await tester.pumpWidget(const SizedBox());
    expect(LiquidTransformClock.debugListenerCount, 0);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'snapshot uses its own shader coordinates without a glass flash',
    (tester) async {
      await warm(tester);
      final capture = GlobalKey();
      final frozen = ValueNotifier(false);
      addTearDown(frozen.dispose);
      await tester.pumpWidget(
        MaterialApp(
          home: RepaintBoundary(
            key: capture,
            child: ColoredBox(
              color: Colors.yellow,
              child: Stack(
                children: [
                  Positioned(
                    left: 32,
                    top: 60,
                    width: 320,
                    height: 400,
                    child: ValueListenableBuilder<bool>(
                      valueListenable: frozen,
                      child: contents(),
                      builder: (_, value, child) =>
                          SceneSnapshot(frozen: value, child: child!),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      final live = await pixels(tester, capture);
      frozen.value = true;
      await tester.pump();
      final cached = await pixels(tester, capture);
      var totalDifference = 0;
      for (var i = 0; i < live.length; i++) {
        totalDifference += (live[i] - cached[i]).abs();
      }
      expect(totalDifference / live.length, lessThan(0.8));
      frozen.value = false;
      await tester.pump();
      expect(await pixels(tester, capture), live);
    },
  );

  testWidgets(
    'covered scenes stop painting and resume with scroll and draft intact',
    (tester) async {
      await warm(tester);
      final scroll = ScrollController();
      final draft = TextEditingController(text: '未发送内容');
      addTearDown(scroll.dispose);
      addTearDown(draft.dispose);
      final root = Material(
        child: Column(
          children: [
            TextField(controller: draft),
            Expanded(
              child: ListView.builder(
                controller: scroll,
                itemCount: 100,
                itemBuilder: (_, i) =>
                    SizedBox(height: 60, child: Text('消息 $i')),
              ),
            ),
          ],
        ),
      );
      final pageKey = GlobalKey<NativeLiquidPageFrameState>();
      Widget scene(int depth, {bool opened = true}) => MaterialApp(
        home: NativeSceneStack(
          ids: [1, if (depth > 0) 2],
          children: [
            root,
            if (depth > 0)
              NativeLiquidPageFrame(
                key: pageKey,
                opened: opened,
                source: const EdgeInsets.all(.1),
                color: Colors.white,
                onSettled: (_) {},
                child: contents(),
              ),
          ],
        ),
      );
      await tester.pumpWidget(scene(0));
      scroll.jumpTo(780);
      await tester.pump();
      final position = scroll.position;
      await tester.pumpWidget(scene(1));
      await tester.pumpAndSettle();
      expect(find.byWidget(root), findsNothing); // Offstage, not disposed.
      expect(scroll.position, same(position));
      expect(scroll.offset, 780);
      expect(draft.text, '未发送内容');
      await tester.pumpWidget(scene(1, opened: false));
      await tester.pump(const Duration(milliseconds: 16));
      expect(find.byWidget(root), findsOneWidget);
      await tester.pumpAndSettle();
      await tester.pumpWidget(scene(0));
      expect(scroll.position, same(position));
      expect(scroll.offset, 780);
      expect(draft.text, '未发送内容');
      final snapshot = tester.state<SceneSnapshotState>(
        find.byType(SceneSnapshot),
      );
      expect(snapshot.debugFrozen, false);
      expect(tester.takeException(), isNull);
    },
  );

  for (final advanced in [false, true]) {
    testWidgets(
      'parent refresh during return never replays the route (advanced=$advanced)',
      (tester) async {
        final page = GlobalKey<NativeLiquidPageFrameState>();
        final events = <bool>[];
        Widget scene(bool opened, int revision) => MaterialApp(
          home: NativeSceneStack(
            ids: const [1, 2],
            advancedMaterial: advanced,
            children: [
              ColoredBox(
                color: revision.isEven ? Colors.blue : Colors.green,
                child: Text('Account card $revision'),
              ),
              NativeLiquidPageFrame(
                key: page,
                advancedMaterial: advanced,
                opened: opened,
                source: const EdgeInsets.fromLTRB(.08, .25, .08, .6),
                color: Colors.white,
                onSettled: events.add,
                child: Text('Secondary result $revision'),
              ),
            ],
          ),
        );
        await tester.pumpWidget(scene(true, 0));
        await tester.pumpAndSettle();
        final state = page.currentState!;
        final render = tester.allRenderObjects
            .whereType<RenderLiquidPageFrame>()
            .toSet()
            .single;
        await tester.pumpWidget(scene(false, 1));
        await tester.pump(const Duration(milliseconds: 120));
        final layouts = render.debugLayoutCount;
        var previous = state.debugProgress;
        expect(previous, inExclusiveRange(0.0, 1.0));
        for (var revision = 2; revision < 62; revision++) {
          // Background account/list results may rebuild both retained scenes
          // throughout the return and while Python is still removing it.
          await tester.pumpWidget(scene(false, revision));
          expect(page.currentState, same(state));
          expect(state.debugProgress, closeTo(previous, 1e-8));
          await tester.pump(const Duration(microseconds: 8333));
          expect(state.debugProgress, lessThanOrEqualTo(previous + 1e-8));
          expect(render.debugLayoutCount, layouts);
          previous = state.debugProgress;
        }
        await tester.pumpAndSettle();
        expect(events, [true, false]);
        expect(render.retired, true);
        await tester.pumpWidget(scene(false, 99));
        await tester.pump(const Duration(seconds: 1));
        expect(events, [true, false]);
        expect(render.retired, true);
        expect(tester.takeException(), isNull);
      },
    );
  }
}
