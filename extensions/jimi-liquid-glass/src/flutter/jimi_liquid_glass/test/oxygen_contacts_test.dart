import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/jimi_liquid_glass.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart'
    show LiquidMotionScope;

Future<void> mount(WidgetTester tester, {required bool oxygen}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(390, 640);
  await tester.runAsync(LiquidProgram.capabilities);
  await tester.pumpWidget(
    MaterialApp(
      home: NativeLiquidContacts(
        edgeToEdgePages: oxygen,
        header: const SizedBox(height: 64),
        friend: ListView(
          children: const [SizedBox(key: ValueKey('friend-card'), height: 72)],
        ),
        group: ListView(
          children: const [SizedBox(key: ValueKey('group-card'), height: 72)],
        ),
        onChange: (_) {},
      ),
    ),
  );
  await tester.pump();
}

void main() {
  testWidgets(
    'released contact press reaches the exact neutral optical endpoint',
    (tester) async {
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      await mount(tester, oxygen: true);
      final lens = find.byKey(const ValueKey('contacts-liquid-selector'));
      final gesture = await tester.startGesture(tester.getCenter(lens));
      await tester.pump(const Duration(milliseconds: 600));
      await tester.pump(const Duration(milliseconds: 300));
      final surface = tester.widget<LiquidSurface>(lens);
      expect(surface.paintSettings!().press, greaterThan(.9));
      await gesture.up();
      // No visible-stage cutoff: the returning spring keeps its refraction.
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 50));
      expect(surface.paintSettings!().lensAmount, greaterThan(0));
      await tester.pumpAndSettle();
      final resting = surface.paintSettings!();
      expect(resting.press, 0);
      expect(resting.lensHeight, 0);
      expect(resting.lensAmount, 0);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump();
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'Oxygen header selector retains optical widgets and schedules paint during drag',
    (tester) async {
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      await mount(tester, oxygen: true);
      final segment = find.byType(NativeLiquidContactSegment);
      final flow = find.descendant(of: segment, matching: find.byType(Flow));
      final render = tester.renderObject<RenderFlow>(flow);
      final flowWidget = tester.widget<Flow>(flow);
      final lens = find.byKey(const ValueKey('contacts-liquid-selector'));
      final base = find.byKey(const ValueKey('contacts-frosted-base'));
      final retainedLens = tester.widget<LiquidSurface>(lens);
      final retainedBase = tester.widget<LiquidSurface>(base);
      final originalRect = tester.getRect(lens);
      final slot = (tester.getSize(segment).width - 6) / 2;
      final gesture = await tester.startGesture(originalRect.center);
      await tester.pump(const Duration(milliseconds: 600));
      await tester.pump(const Duration(milliseconds: 300));
      for (var frame = 1; frame <= 24; frame++) {
        await gesture.moveTo(
          originalRect.center + Offset(slot * frame / 30, 0),
        );
        expect(render.debugNeedsLayout, isFalse);
        expect(render.debugNeedsPaint, isTrue);
        await tester.pump(const Duration(microseconds: 8333));
        expect(identical(tester.widget<Flow>(flow), flowWidget), isTrue);
        expect(
          identical(tester.widget<LiquidSurface>(lens), retainedLens),
          isTrue,
        );
        expect(
          identical(tester.widget<LiquidSurface>(base), retainedBase),
          isTrue,
        );
        final current = tester.getRect(lens);
        expect(current.height, closeTo(40, .01));
        expect(current.center.dy, closeTo(originalRect.center.dy, .01));
        expect(current.center.dx, greaterThan(originalRect.center.dx));
        expect(retainedLens.paintSettings!().lensAmount, greaterThan(5));
      }
      await gesture.up();
      await tester.pumpAndSettle();
      expect(
        tester.widget<PageView>(find.byType(PageView)).controller!.page,
        closeTo(1, .001),
      );
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump();
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'retained Oxygen selector also repaints for ancestor page translation',
    (tester) async {
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(390, 640);
      final motion = ValueNotifier<double>(0);
      await tester.pumpWidget(
        MaterialApp(
          home: LiquidMotionScope(
            motion: motion,
            child: AnimatedBuilder(
              animation: motion,
              builder: (context, child) => Transform.translate(
                offset: Offset(motion.value, 0),
                child: child,
              ),
              child: NativeLiquidContacts(
                edgeToEdgePages: true,
                header: const SizedBox(height: 64),
                friend: const SizedBox.expand(),
                group: const SizedBox.expand(),
                onChange: (_) {},
              ),
            ),
          ),
        ),
      );
      await tester.pump();
      final segment = find.byType(NativeLiquidContactSegment);
      final flow = find.descendant(of: segment, matching: find.byType(Flow));
      final render = tester.renderObject<RenderFlow>(flow);
      final lens = find.byKey(const ValueKey('contacts-liquid-selector'));
      final retained = tester.widget<LiquidSurface>(lens);
      final initial = tester.getRect(lens);
      motion.value = -60;
      expect(render.debugNeedsPaint, isTrue);
      expect(render.debugNeedsLayout, isFalse);
      await tester.pump();
      expect(tester.getRect(lens).left, closeTo(initial.left - 60, .01));
      expect(identical(tester.widget<LiquidSurface>(lens), retained), isTrue);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump();
      motion.dispose();
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('Oxygen moves card insets with the full-width contact pages', (
    tester,
  ) async {
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    await mount(tester, oxygen: true);
    final pager = find.byType(PageView);
    final pages = tester.widget<PageView>(pager).controller!;
    final restingCard = tester.getRect(
      find.byKey(const ValueKey('friend-card')),
    );
    expect(tester.getRect(pager), const Rect.fromLTWH(0, 0, 390, 640));
    expect(restingCard.left, 16);
    expect(restingCard.right, 374);
    pages.jumpTo(195);
    await tester.pump();
    final movingCard = tester.getRect(
      find.byKey(const ValueKey('friend-card')),
    );
    expect(restingCard.left - movingCard.left, 195);
    expect(tester.getRect(pager).left, 0);
    expect(tester.getRect(pager).right, 390);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
    expect(tester.takeException(), isNull);
  });

  testWidgets('Oxygen keeps the live lens with bounded highlight composition', (
    tester,
  ) async {
    addTearDown(tester.view.resetDevicePixelRatio);
    addTearDown(tester.view.resetPhysicalSize);
    await mount(tester, oxygen: true);
    final lens = find.byKey(const ValueKey('contacts-liquid-selector'));
    final base = find.byKey(const ValueKey('contacts-frosted-base'));
    expect(
      tester.widget<LiquidSurface>(base).settings.highlightBlendMode,
      BlendMode.srcOver,
    );
    final gesture = await tester.startGesture(tester.getCenter(lens));
    await tester.pump(const Duration(milliseconds: 600));
    await tester.pump(const Duration(milliseconds: 300));
    final surface = tester.widget<LiquidSurface>(lens);
    final settings = surface.paintSettings?.call() ?? surface.settings;
    expect(settings.highlightBlendMode, BlendMode.srcOver);
    expect(settings.lensHeight, closeTo(12, .05));
    expect(settings.lensAmount, closeTo(16, .05));
    await gesture.up();
    await tester.pumpAndSettle();
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'Hydrogen retains its original viewport and optical composition',
    (tester) async {
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetPhysicalSize);
      await mount(tester, oxygen: false);
      expect(tester.getRect(find.byType(PageView)).left, 16);
      expect(tester.getRect(find.byType(PageView)).right, 374);
      final base = tester.widget<LiquidSurface>(
        find.byKey(const ValueKey('contacts-frosted-base')),
      );
      expect(base.settings.highlightBlendMode, BlendMode.plus);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump();
      expect(tester.takeException(), isNull);
    },
  );
}
