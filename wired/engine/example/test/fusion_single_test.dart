import 'package:engine_acceptance/lab_art.dart';
import 'package:engine_acceptance/optics_lab.dart';
import 'package:engine_motion/glass.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

Finder _key(String id) => find.byKey(ValueKey(id));

void main() {
  for (final contrast in [false, true]) {
    testWidgets('single compact action on narrow screens, '
        'reduced motion with high contrast = $contrast', (tester) async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(320, 680);
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        MaterialApp(
          home: MediaQuery(
            data: MediaQueryData(
              size: const Size(320, 680),
              disableAnimations: true,
              highContrast: contrast,
            ),
            child: OpticsLab(onBack: () {}, onWorkbench: () {}),
          ),
        ),
      );
      await tester.pumpAndSettle();

      final toggle = _key('fusion-toggle');
      final before = _key('fusion-previous');
      final after = _key('fusion-next');
      final button = tester.getRect(toggle);
      final panel = tester.getRect(_key('fusion-art'));
      final sensor = find.descendant(
        of: _key('optics-fusion'),
        matching: find.byType(GlassFusionSurface),
      );
      GlassFusionSurface frame() => tester.widget<GlassFusionSurface>(sensor);
      int artwork() =>
          tester.widget<TideRibbons>(find.byType(TideRibbons)).index;
      final first = artwork();
      FocusNode node(Finder target) => Focus.of(
        tester.element(
          find.descendant(
            of: target,
            matching: target == toggle ? find.byType(Text) : find.byType(Icon),
          ),
        ),
      );

      void compact() {
        expect(frame().progress, 0);
        expect(frame().pressure, 0);
        expect(tester.getRect(toggle), button);
        expect(button.height, greaterThanOrEqualTo(48));
        expect(button.width, greaterThan(button.height));
        expect(toggle.hitTestable(), findsOneWidget);
        expect(tester.getSemantics(toggle).rect.size, tester.getSize(toggle));
        expect(node(toggle).canRequestFocus, isTrue);
        for (final arrow in [before, after]) {
          expect(arrow.hitTestable(), findsNothing);
          expect(node(arrow).canRequestFocus, isFalse);
        }
        expect(find.semantics.byLabel('分开按钮'), findsOneWidget);
        expect(find.semantics.byLabel('上一个背景'), findsNothing);
        expect(find.semantics.byLabel('下一个背景'), findsNothing);
        expect(artwork(), first);
      }

      void expanded() {
        expect(frame().progress, 1);
        expect(frame().pressure, 0);
        for (final arrow in [before, after]) {
          expect(arrow.hitTestable(), findsOneWidget);
          expect(tester.getSemantics(arrow).rect.size, tester.getSize(arrow));
          expect(node(arrow).canRequestFocus, isTrue);
          final rect = tester.getRect(arrow);
          expect(panel.contains(rect.topLeft), isTrue);
          expect(panel.contains(rect.bottomRight), isTrue);
          expect(rect.overlaps(button), isFalse);
        }
        expect(find.semantics.byLabel('合并按钮'), findsOneWidget);
        expect(find.semantics.byLabel('上一个背景'), findsOneWidget);
        expect(find.semantics.byLabel('下一个背景'), findsOneWidget);
        expect(artwork(), first);
      }

      compact();
      node(toggle).requestFocus();
      await tester.pumpAndSettle();
      await tester.sendKeyEvent(LogicalKeyboardKey.enter);
      await tester.pumpAndSettle();
      expanded();
      await tester.sendKeyEvent(LogicalKeyboardKey.space);
      await tester.pumpAndSettle();
      compact();

      for (final direction in [-1.0, 1.0]) {
        final pull = Offset(direction * 97, 0);
        final drag = await tester.startGesture(button.center);
        await drag.moveBy(pull);
        await tester.pump();
        // Reduced motion waits for a commit. No half-hidden focus targets.
        compact();
        await drag.up();
        await tester.pumpAndSettle();
        expanded();
        await tester.drag(direction < 0 ? before : after, -pull);
        await tester.pumpAndSettle();
        compact();
      }
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
    });
  }
}
