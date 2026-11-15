// 测试阅读说明：本文件覆盖“contact_backdrop_scope_test”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart'
    show RenderLiquidSurface;

void main() {
  testWidgets('only explicitly grouped leaf cards use a contact page input', (
    tester,
  ) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(390, 600);
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    await tester.runAsync(() => LiquidProgram.capabilities());
    Widget card(bool grouped) => Padding(
      padding: const EdgeInsets.only(bottom: 9),
      child: LiquidSurface(
        backdropGrouped: grouped,
        child: const SizedBox(width: 320, height: 78),
      ),
    );
    final friend = Column(children: [card(true), card(true), card(false)]);
    await tester.pumpWidget(
      MaterialApp(
        home: Stack(
          children: [
            const Positioned.fill(child: ColoredBox(color: Color(0xff60bbd3))),
            NativeLiquidContacts(
              friend: friend,
              group: const SizedBox.shrink(),
              onChange: (_) {},
            ),
          ],
        ),
      ),
    );
    await tester.pump();
    final scope = tester.widget<BackdropGroup>(
      find.ancestor(
        of: find.byWidget(friend),
        matching: find.byType(BackdropGroup),
      ),
    );
    final filters = tester.layers.whereType<BackdropFilterLayer>().toList();
    expect(
      filters.where((layer) => identical(layer.backdropKey, scope.backdropKey)),
      hasLength(2),
    );
    expect(filters.where((layer) => layer.backdropKey == null), hasLength(3));
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
    expect(tester.binding.transientCallbackCount, 0);
  });

  testWidgets(
    'contact pages retain separate scoped inputs and original lists',
    (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(390, 600);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      await tester.runAsync(() => LiquidProgram.capabilities());
      final friends = ScrollController(), groups = ScrollController();
      final actions = <String>[];
      final changes = <int>[];
      Widget list(String name, ScrollController controller) => ListView(
        key: PageStorageKey(name),
        controller: controller,
        itemExtent: 78,
        children: List.generate(
          30,
          (i) => LiquidSurface(
            key: ValueKey('glass-$name-$i'),
            backdropGrouped: true,
            child: TextButton(
              key: ValueKey('$name-$i'),
              onPressed: () => actions.add('$name-$i'),
              child: Row(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  Text('$name-$i'),
                  if (i == 0)
                    LiquidSurface(
                      key: ValueKey('nested-$name'),
                      child: const SizedBox(width: 20, height: 20),
                    ),
                ],
              ),
            ),
          ),
        ),
      );
      final friend = list('friend-list', friends);
      final group = list('group-list', groups);
      Future<void> render({bool dark = false, int selected = 0}) =>
          tester.pumpWidget(
            MaterialApp(
              home: NativeLiquidContacts(
                key: const ValueKey('contacts'),
                dark: dark,
                selectedIndex: selected,
                friend: friend,
                group: group,
                onChange: changes.add,
              ),
            ),
          );
      BackdropGroup scope(Widget child) => tester.widget<BackdropGroup>(
        find.ancestor(
          of: find.byWidget(child, skipOffstage: false),
          matching: find.byType(BackdropGroup, skipOffstage: false),
        ),
      );

      await render();
      await tester.pump();
      final friendKey = scope(friend).backdropKey;
      final friendCard = tester.renderObject<RenderLiquidSurface>(
        find.byKey(const ValueKey('glass-friend-list-0')),
      );
      expect(identical(friendCard.debugBackdropKey, friendKey), isTrue);
      expect(
        tester
            .renderObject<RenderLiquidSurface>(
              find.byKey(const ValueKey('nested-friend-list')),
            )
            .debugBackdropKey,
        isNull,
        reason:
            'Nested surfaces must keep sampling their preceding parent paint',
      );
      expect(
        find.ancestor(
          of: find.byType(NativeLiquidContactSegment),
          matching: find.byType(BackdropGroup),
        ),
        findsNothing,
        reason: 'The layered selector is not part of the card input group',
      );
      await tester.tap(find.byKey(const ValueKey('friend-list-0')));
      friends.jumpTo(156);
      await tester.pumpAndSettle();
      final pageController = tester
          .widget<PageView>(find.byType(PageView))
          .controller!;
      pageController.jumpToPage(1);
      await tester.pumpAndSettle();
      final groupKey = scope(group).backdropKey;
      expect(identical(friendKey, groupKey), isFalse);
      final groupCard = tester.renderObject<RenderLiquidSurface>(
        find.byKey(const ValueKey('glass-group-list-0')),
      );
      expect(identical(groupCard.debugBackdropKey, groupKey), isTrue);
      expect(
        identical(groupCard.debugBackdropKey, friendCard.debugBackdropKey),
        isFalse,
      );
      expect(
        tester
            .renderObject<RenderLiquidSurface>(
              find.byKey(const ValueKey('nested-group-list')),
            )
            .debugBackdropKey,
        isNull,
      );
      await tester.tap(find.byKey(const ValueKey('group-list-0')));
      groups.jumpTo(234);
      await tester.pumpAndSettle();

      await render(dark: true, selected: 1);
      await tester.pump();
      expect(identical(scope(group).backdropKey, groupKey), isTrue);
      pageController.jumpToPage(0);
      await tester.pumpAndSettle();
      expect(identical(scope(friend).backdropKey, friendKey), isTrue);
      expect(friends.offset, 156);
      expect(groups.offset, 234);
      expect(actions, ['friend-list-0', 'group-list-0']);
      expect(changes, [1, 0]);
      expect(tester.takeException(), isNull);

      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump();
      friends.dispose();
      groups.dispose();
      expect(tester.binding.transientCallbackCount, 0);
    },
  );
}
