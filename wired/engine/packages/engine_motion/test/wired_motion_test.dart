import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';

const _tile = SizedBox(key: ValueKey('content'), width: 48, height: 48);

Widget _surface(
  bool active, {
  WiredMotionBuilder? local,
  WiredMotionBuilder? inherited,
  Duration? localDuration,
  Curve? localCurve,
  Duration? duration,
  Curve? curve,
  bool reduce = false,
  VoidCallback? onEnd,
}) =>
    MediaQuery(
      data: MediaQueryData(disableAnimations: reduce),
      child: WiredStyle(
        duration: duration,
        curve: curve,
        motionBuilder: inherited,
        child: WiredMotion(
          active: active,
          builder: local,
          duration: localDuration,
          curve: localCurve,
          onEnd: onEnd,
          child: _tile,
        ),
      ),
    );

void main() {
  testWidgets(
      'default endpoints are visible and an idle effect schedules no frames',
      (tester) async {
    var completions = 0;
    Widget host(bool active) => _surface(active, onEnd: () => completions++);
    double scale() =>
        tester.widget<Transform>(find.byType(Transform)).transform.entry(0, 0);
    await tester.pumpWidget(host(true));
    expect(scale(), 1);
    expect(find.byKey(_tile.key!), findsOneWidget);
    expect(completions, 0);
    expect(tester.binding.hasScheduledFrame, isFalse);
    await tester.pumpWidget(host(false));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 140));
    expect(scale(), inExclusiveRange(.96, 1));
    await tester.pumpAndSettle();
    expect(scale(), .96);
    expect(completions, 1);
    expect(tester.binding.hasScheduledFrame, isFalse);
  });

  testWidgets(
      'a scope defines the effect, component options override all three settings',
      (tester) async {
    double sampled = -1;
    Widget host(bool active, {bool custom = false}) => _surface(
          active,
          duration: const Duration(milliseconds: 600),
          curve: Curves.linear,
          inherited: (context, progress, child) {
            sampled = progress;
            return Opacity(opacity: progress, child: child);
          },
          localDuration: custom ? const Duration(milliseconds: 200) : null,
          localCurve: custom ? Curves.easeIn : null,
          local: custom
              ? (context, progress, child) {
                  expect(identical(child, _tile), isTrue);
                  sampled = progress;
                  return Transform.rotate(angle: progress, child: child);
                }
              : null,
        );
    await tester.pumpWidget(host(false));
    expect(sampled, 0);
    expect(find.byType(Opacity), findsOneWidget);
    await tester.pumpWidget(host(true));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 300));
    expect(sampled, closeTo(.5, 1e-5));
    await tester.pumpAndSettle();
    expect(sampled, 1);
    await tester.pumpWidget(host(false, custom: true));
    expect(find.byType(Opacity), findsNothing);
    expect(find.byType(Transform), findsOneWidget);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    expect(sampled, closeTo(1 - Curves.easeIn.transform(.5), 1e-5));
    await tester.pumpAndSettle();
    expect(sampled, 0);
  });

  testWidgets(
      'rapid reversals preserve the current pose and cancel obsolete completions',
      (tester) async {
    double sampled = -1;
    final completed = <bool>[];
    Widget host(bool active) => _surface(
          active,
          duration: const Duration(seconds: 1),
          curve: Curves.linear,
          inherited: (_, progress, child) {
            sampled = progress;
            return child;
          },
          onEnd: () => completed.add(active),
        );
    await tester.pumpWidget(host(false));
    await tester.pumpWidget(host(true));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));
    expect(sampled, closeTo(.4, 1e-5));
    await tester.pumpWidget(host(false));
    expect(sampled, closeTo(.4, 1e-5));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 200));
    expect(sampled, closeTo(.2, 1e-5));
    await tester.pumpWidget(host(true));
    expect(sampled, closeTo(.2, 1e-5));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 801));
    expect(sampled, 1);
    expect(completed, [true]);
    await tester.pumpWidget(host(true));
    await tester.pumpAndSettle();
    expect(completed, [true]);
  });

  testWidgets(
      'reduced motion interrupts immediately and zero duration also settles once',
      (tester) async {
    double sampled = -1;
    final completed = <bool>[];
    Widget host(bool active, {bool reduce = false, Duration? duration}) =>
        _surface(
          active,
          duration: duration ?? const Duration(seconds: 1),
          curve: Curves.linear,
          reduce: reduce,
          inherited: (_, progress, child) {
            sampled = progress;
            return child;
          },
          onEnd: () => completed.add(active),
        );
    await tester.pumpWidget(host(false));
    await tester.pumpWidget(host(true));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 220));
    expect(sampled, inExclusiveRange(0, 1));
    await tester.pumpWidget(host(true, reduce: true));
    expect(sampled, 1);
    expect(completed, [true]);
    await tester.pumpWidget(host(false, reduce: true));
    expect(sampled, 0);
    await tester.pumpWidget(host(true, duration: Duration.zero));
    expect(sampled, 1);
    await tester.pumpAndSettle();
    expect(completed, [true, false, true]);
    expect(tester.binding.hasScheduledFrame, isFalse);
  });

  testWidgets('disposal cancels the clock without a late callback',
      (tester) async {
    var fired = false;
    await tester.pumpWidget(_surface(false));
    await tester.pumpWidget(_surface(true, onEnd: () => fired = true));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 50));
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pumpAndSettle();
    expect(fired, isFalse);
    expect(tester.takeException(), isNull);
    expect(tester.binding.hasScheduledFrame, isFalse);
  });
}
