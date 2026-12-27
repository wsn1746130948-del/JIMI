import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/floating_ball.dart';

Widget _scene(
  List<String> actions, {
  double keyboard = 0,
  double bottomOffset = 72,
  bool reduceMotion = false,
  VoidCallback? onBackgroundTap,
}) => MaterialApp(
  home: MediaQuery(
    data: MediaQueryData(
      padding: const EdgeInsets.only(bottom: 20, right: 10),
      viewInsets: EdgeInsets.only(bottom: keyboard),
      disableAnimations: reduceMotion,
    ),
    child: Stack(
      fit: StackFit.expand,
      children: [
        GestureDetector(
          behavior: HitTestBehavior.opaque,
          onTap: onBackgroundTap,
          child: const SizedBox.expand(),
        ),
        FloatingBallPanel(
          targets: const [
            {'id': 'chat', 'label': '聊天', 'icon': 'chat'},
          ],
          dark: false,
          accent: Colors.blue,
          bottomOffset: bottomOffset,
          onAction: actions.add,
        ),
      ],
    ),
  ),
);

void main() {
  testWidgets('slides to a changed corner height and retargets in place', (
    tester,
  ) async {
    final actions = <String>[];
    await tester.pumpWidget(_scene(actions));
    final home = find.byIcon(Icons.home_outlined);
    final original = tester.getCenter(home);

    await tester.pumpWidget(_scene(actions, bottomOffset: 152));
    expect(tester.getCenter(home), original);
    await tester.pump(const Duration(milliseconds: 80));
    final halfway = tester.getCenter(home);
    expect(halfway.dx, original.dx);
    expect(halfway.dy, inExclusiveRange(original.dy - 80, original.dy));
    await tester.tap(home);
    expect(actions, ['return_home']);

    await tester.pumpWidget(_scene(actions));
    expect(tester.getCenter(home), halfway);
    await tester.pumpAndSettle();
    expect(tester.getCenter(home), original);

    await tester.pumpWidget(
      _scene(actions, bottomOffset: 152, reduceMotion: true),
    );
    expect(tester.getCenter(home), original.translate(0, -80));
  });

  testWidgets('tap returns home and only a held drag selects a shortcut', (
    tester,
  ) async {
    final actions = <String>[];
    await tester.pumpWidget(_scene(actions));
    final home = find.byIcon(Icons.home_outlined);
    final chat = find.byIcon(Icons.chat_bubble_outline_rounded);
    await tester.tap(home);
    await tester.pumpAndSettle();
    expect(actions, ['return_home']);
    expect(chat, findsNothing);

    final hold = await tester.startGesture(tester.getCenter(home));
    await tester.pump(const Duration(milliseconds: 249));
    expect(chat, findsNothing);
    await tester.pump(const Duration(milliseconds: 1));
    await tester.pumpAndSettle();
    final target = tester.getCenter(chat);
    expect(find.text('聊天'), findsNothing);

    // A second finger cannot independently choose one of the small balls.
    await tester.tapAt(target);
    expect(actions, ['return_home']);
    await hold.moveTo(target);
    await tester.pump();
    expect(find.text('聊天'), findsOneWidget);
    expect(actions, ['return_home']);
    await hold.up();
    await tester.pumpAndSettle();
    expect(actions, ['return_home', 'chat']);
    expect(chat, findsNothing);
    expect(find.text('聊天'), findsNothing);
  });

  testWidgets('idle ball fades, wakes on touch, and stays bright while held', (
    tester,
  ) async {
    final actions = <String>[];
    await tester.pumpWidget(_scene(actions));
    final home = find.byIcon(Icons.home_outlined);
    final opacity = find.byType(AnimatedOpacity);
    double targetOpacity() => tester.widget<AnimatedOpacity>(opacity).opacity;

    await tester.pump(const Duration(milliseconds: 3999));
    expect(targetOpacity(), 1);
    await tester.pump(const Duration(milliseconds: 1));
    await tester.pumpAndSettle();
    expect(targetOpacity(), .5);

    final hold = await tester.startGesture(tester.getCenter(home));
    await tester.pump();
    expect(targetOpacity(), 1);
    await tester.pump(const Duration(seconds: 5));
    await tester.pumpAndSettle();
    expect(targetOpacity(), 1);
    await hold.cancel();
    await tester.pumpAndSettle();
    expect(targetOpacity(), 1);
    await tester.pump(const Duration(seconds: 4));
    await tester.pumpAndSettle();
    expect(targetOpacity(), .5);
    expect(actions, isEmpty);
  });

  testWidgets('a premature drag, an empty release, and cancellation do nothing', (
    tester,
  ) async {
    final actions = <String>[];
    await tester.pumpWidget(_scene(actions));
    final home = find.byIcon(Icons.home_outlined);
    final chat = find.byIcon(Icons.chat_bubble_outline_rounded);
    final anchor = tester.getCenter(home);
    var hold = await tester.startGesture(anchor);
    await hold.moveBy(const Offset(-68, 0));
    await tester.pump(const Duration(milliseconds: 600));
    await hold.up();
    expect(chat, findsNothing);
    expect(actions, isEmpty);

    hold = await tester.startGesture(anchor);
    await tester.pump(const Duration(milliseconds: 600));
    await tester.pumpAndSettle();
    await hold.moveTo(tester.getCenter(chat));
    await hold.moveTo(anchor);
    await hold.up();
    await tester.pumpAndSettle();
    expect(chat, findsNothing);
    expect(actions, isEmpty);

    hold = await tester.startGesture(anchor);
    await tester.pump(const Duration(milliseconds: 600));
    await tester.pumpAndSettle();
    await hold.moveTo(tester.getCenter(chat));
    await hold.cancel();
    await tester.pumpAndSettle();
    expect(chat, findsNothing);
    expect(actions, isEmpty);
  });

  testWidgets('respects window insets, passes beside taps, and yields to IME', (
    tester,
  ) async {
    final actions = <String>[];
    var backgroundTaps = 0;
    void backgroundTap() => backgroundTaps++;
    await tester.pumpWidget(_scene(actions, onBackgroundTap: backgroundTap));
    final home = find.byIcon(Icons.home_outlined);
    expect(tester.getCenter(home), const Offset(760, 484));
    await tester.tapAt(const Offset(732, 484));
    expect(actions, isEmpty);
    expect(backgroundTaps, 1);

    final hold = await tester.startGesture(tester.getCenter(home));
    await tester.pump(const Duration(milliseconds: 600));
    await tester.pumpAndSettle();
    expect(find.byIcon(Icons.add_rounded), findsOneWidget);
    await tester.pumpWidget(
      _scene(actions, keyboard: 260, onBackgroundTap: backgroundTap),
    );
    expect(home, findsNothing);
    expect(find.byIcon(Icons.add_rounded), findsNothing);
    await hold.up();
    await tester.pumpWidget(_scene(actions, onBackgroundTap: backgroundTap));
    expect(home, findsOneWidget);
    expect(find.byIcon(Icons.add_rounded), findsNothing);
    expect(actions, isEmpty);
  });
}
