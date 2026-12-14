import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

enum _Page { home, detail, player, lyrics }

void main() {
  testWidgets('only the moving route updates on a shell-only transition',
      (t) async {
    t.view.physicalSize = const Size(390, 760);
    t.view.devicePixelRatio = 1;
    addTearDown(t.view.reset);
    late MotionFlow<_Page> flow;
    var builds = 0;
    var pageBuilds = 0;
    var playerSignals = 0;
    await t.pumpWidget(MaterialApp(
        home: Material(
            child: MotionHost<_Page>(
      transitions: const FlutterMotionTransitions(),
      initial: _Page.home,
      rebuildOnTick: false,
      parentOf: (p) => p == _Page.home ? null : _Page.home,
      builder: (_, router) {
        builds++;
        flow = router;
        return Stack(fit: StackFit.expand, children: [
          PlayerMotionStage(
            binding:
                router.bind(const [_Page.home, _Page.player, _Page.lyrics]),
            artwork: const ColoredBox(color: Colors.orange),
            title: 'Title',
            artist: 'Artist',
            lyrics: const ['Line 1', 'Line 2'],
          ),
          MotionPageLayer(
            flow: router,
            destination: _Page.detail,
            builder: (_) {
              pageBuilds++;
              return const ColoredBox(
                  key: ValueKey('detail'), color: Colors.green);
            },
          ),
        ]);
      },
    ))));
    await t.pumpAndSettle();
    final player = flow.bind(const [_Page.home, _Page.player, _Page.lyrics]);
    player.addListener(() => playerSignals++);
    final source =
        GlassScene.sourceOf(t.element(find.byKey(PlayerMotionStage.coverKey)))!;
    final initial = source.revision;
    expect(initial, greaterThan(0));
    builds = 0;
    Future<void> run(_Page to) async {
      flow.to(to);
      await t.pump();
      Widget? track, lines;
      for (int i = 0; i < 28; i++) {
        await t.pump(const Duration(milliseconds: 16));
        if (to == _Page.lyrics && (i == 5 || i == 18)) {
          // Children may relayout as the transformed rect rounds to different
          // dimensions. The controls LayoutBuilder itself stays the same.
          final panel = t.widget(find
              .ancestor(
                of: find.byKey(PlayerMotionStage.progressKey),
                matching: find.byType(LayoutBuilder),
              )
              .first);
          final list = t.widget(find.byType(ListView));
          track ??= panel;
          lines ??= list;
          expect(panel, same(track));
          expect(list, same(lines));
        }
        if (i == 12 && to == _Page.detail) {
          expect(t.getTopLeft(find.byKey(const ValueKey('detail'))).dx,
              inExclusiveRange(0, 390));
        }
      }
      await t.pumpAndSettle();
      expect(flow.value.settled, to);
    }

    await run(_Page.detail);
    await run(_Page.home);
    debugPrint(
        'detail round trip / shell=$builds page=$pageBuilds unrelatedPlayer=$playerSignals miniCaptures=${source.revision - initial}');
    expect(builds, 4); // start and settlement of each leg
    expect(pageBuilds, 3); // unmounted at the end of the return
    expect(playerSignals, 0);
    expect(source.revision, initial);
    await run(_Page.player);
    final expanded = source.revision;
    expect(expanded, greaterThan(initial));
    expect(source.logicalSize, const Size(390, 760));
    playerSignals = 0;
    final full = t.getRect(find.byKey(PlayerMotionStage.coverKey));
    await run(_Page.lyrics);
    expect(playerSignals, greaterThan(2));
    expect(t.getRect(find.byKey(PlayerMotionStage.coverKey)).width,
        lessThan(full.width));
    expect(find.text('Line 1'), findsOneWidget);
    await t.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('default host and page builders still see interpolated weights',
      (t) async {
    late MotionFlow<_Page> flow;
    double? host, page;
    await t.pumpWidget(Directionality(
      textDirection: TextDirection.ltr,
      child: MotionHost<_Page>(
        transitions: const FlutterMotionTransitions(),
        initial: _Page.home,
        parentOf: (_) => null,
        builder: (_, router) {
          flow = router;
          host = flow.value.weight(_Page.detail);
          return MotionPageLayer(
              flow: flow,
              destination: _Page.detail,
              builder: (_) {
                page = flow.value.weight(_Page.detail);
                return const SizedBox();
              });
        },
      ),
    ));
    flow.to(_Page.detail);
    await t.pump();
    await t.pump(const Duration(milliseconds: 130));
    expect(host, inExclusiveRange(0, 1));
    expect(page, host);
    await t.pumpAndSettle();
    expect(page, 1);
  });

  testWidgets(
      'a projected observer may revoke its own subscription and stop on drag',
      (t) async {
    final flow = const FlutterMotionTransitions(duration: Duration.zero)
        .createFlow(vsync: t, initial: _Page.home, parentOf: (_) => _Page.home);
    final binding = flow.bind(const [_Page.home, _Page.player]);
    var detached = 0;
    void once() => binding.removeListener(once);
    binding.addListener(once);
    await binding.select(1);
    binding.addListener(() {
      if (binding.detached) detached++;
      if (binding.dragging) flow.dispose();
    });
    binding.beginReturn();
    expect(detached, 1);
    expect(await binding.select(0), MotionOutcome.detached);
    expect(t.takeException(), isNull);
  });
}
