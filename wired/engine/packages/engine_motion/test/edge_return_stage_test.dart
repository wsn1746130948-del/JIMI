import 'package:engine_core/engine_core.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

const viewport = Size(390, 740);
const photoKey = ValueKey('original-photo');
const titleKey = ValueKey('original-title');
const controlKey = ValueKey('detail-control');
const collapsed = Rect.fromLTWH(62, 282, 236, 155);

Rect startRect(Size _) => collapsed;

Widget stage(
  CardMotionSession session, {
  bool reducedMotion = false,
  TextDirection direction = TextDirection.ltr,
  VoidCallback? onOutsideTap,
}) {
  return MaterialApp(
    home: MediaQuery(
      data: MediaQueryData(
        size: viewport,
        padding: const EdgeInsets.only(top: 28, bottom: 20),
        systemGestureInsets: const EdgeInsets.symmetric(horizontal: 18),
        disableAnimations: reducedMotion,
      ),
      child: Directionality(
        textDirection: direction,
        child: Material(
          child: Stack(
            fit: StackFit.expand,
            children: [
              GestureDetector(
                behavior: HitTestBehavior.opaque,
                onTap: onOutsideTap,
              ),
              EdgeReturnStage(
                session: session,
                collapsedRect: startRect,
                collapsedTitlePadding: const EdgeInsets.only(left: 12, top: 13),
                expandedTitlePadding: const EdgeInsets.only(left: 24, top: 49),
                media:
                    const ColoredBox(key: photoKey, color: Color(0xff142742)),
                title: const Text('Earthrise', key: titleKey),
                detailContent: Align(
                  alignment: AlignmentDirectional.centerStart,
                  child: IconButton(
                    key: controlKey,
                    icon: const Icon(Icons.close),
                    onPressed: session.close,
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    ),
  );
}

void main() {
  late EngineCore engine;
  late CardMotionSession session;
  final photo = find.byKey(photoKey);
  final title = find.byKey(titleKey);
  final edge = find.byKey(EdgeReturnStage.edgeKey);

  setUp(() async {
    engine = EngineCore()..register(CardMotionModule());
    await engine.start();
    session = engine.service<CardMotionService>().createSession();
  });

  tearDown(() async {
    session.dispose();
    await engine.stop();
  });

  Future<void> mount(
    WidgetTester tester, {
    bool reduced = false,
    TextDirection direction = TextDirection.ltr,
    VoidCallback? onOutsideTap,
  }) async {
    tester.view.physicalSize = viewport;
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(stage(
      session,
      reducedMotion: reduced,
      direction: direction,
      onOutsideTap: onOutsideTap,
    ));
  }

  testWidgets(
      'same thumbnail and title fill the real viewport and remain '
      'on their shared path throughout return and cancellation',
      (tester) async {
    var outsideTaps = 0;
    await mount(tester, onOutsideTap: () => outsideTaps++);
    final mountedPhoto = tester.element(photo);
    final mountedTitle = tester.element(title);
    final originalTitle = tester.getTopLeft(title);
    expect(tester.getRect(photo), collapsed);
    await tester.tapAt(const Offset(8, 100));
    expect(outsideTaps, 1);
    await tester.tapAt(tester.getCenter(photo));
    await tester.pumpAndSettle();
    expect(tester.getRect(photo), Offset.zero & viewport);
    final fullTitle = tester.getTopLeft(title);
    expect(tester.getTopLeft(find.byKey(SharedCardStage.handleKey)).dy, 28);
    expect(tester.getSize(edge).width, 70); // 52 inside the 18px system band.

    final finger = await tester.startGesture(const Offset(43, 510));
    await finger.moveBy(const Offset(25, 0));
    await tester.pump(const Duration(milliseconds: 100));
    await finger.moveBy(const Offset(90, 0));
    await tester.pump(const Duration(milliseconds: 120));
    final moving = tester.getRect(photo);
    final progress =
        (moving.width - collapsed.width) / (viewport.width - collapsed.width);
    expect(progress, inExclusiveRange(0, 1));
    final expectedRect =
        Rect.lerp(collapsed, Offset.zero & viewport, progress)!;
    expect((moving.topLeft - expectedRect.topLeft).distance, lessThan(0.01));
    expect((moving.bottomRight - expectedRect.bottomRight).distance,
        lessThan(0.01));
    // The existing title moves by the interpolated rectangle and its insets.
    expect(
        (tester.getTopLeft(title) -
                Offset.lerp(originalTitle, fullTitle, progress)!)
            .distance,
        lessThan(0.01));
    expect(tester.element(photo), same(mountedPhoto));
    expect(tester.element(title), same(mountedTitle));
    await finger.up();
    await tester.pumpAndSettle();
    expect(tester.getRect(photo), Offset.zero & viewport);

    final returning = await tester.startGesture(const Offset(43, 510));
    await returning.moveBy(const Offset(28, 0));
    await tester.pump(const Duration(milliseconds: 100));
    await returning.moveBy(const Offset(210, 0));
    await tester.pump(const Duration(milliseconds: 120));
    await returning.up();
    await tester.pumpAndSettle();
    expect(tester.getRect(photo), collapsed);
    expect(tester.getTopLeft(title), originalTitle);
    expect(tester.element(photo), same(mountedPhoto));
    expect(tester.element(title), same(mountedTitle));
    expect(session.active.value, isFalse);
  });

  testWidgets(
      'thumbnail and edge handle draw from the actual persistent photo, with a transparent gesture strip',
      (tester) async {
    await mount(tester);
    final scene = tester.widget<GlassScene>(find.byType(GlassScene));
    expect(scene.theme!.refraction, .24);
    expect(scene.theme!.specularStrength, .22);
    expect(find.descendant(of: find.byWidget(scene.backdrop), matching: photo),
        findsOneWidget);
    final source = find.byKey(SharedCardStage.openKey);
    expect(
        tester.widget<GlassControl>(source).surfaceSize, const Size.square(34));
    expect(tester.getSize(source), collapsed.size);
    expect(tester.widget<GlassControl>(source).foregroundColor, Colors.white);
    await tester.tapAt(tester.getCenter(photo));
    await tester.pumpAndSettle();
    final handles =
        find.descendant(of: edge, matching: find.byType(GlassControl));
    final handle = tester.widget<GlassControl>(handles);
    expect(handle.passThrough, isTrue);
    expect(handle.surfaceSize, const Size(7, 52));
    expect(tester.getSize(find.byKey(SharedCardStage.handleKey)),
        const Size(72, 44));
    final touch = await tester.startGesture(const Offset(38, 496));
    await touch.moveBy(const Offset(50, 0));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 120));
    expect(
        tester
            .widget<GlassControlSurface>(find.descendant(
                of: handles, matching: find.byType(GlassControlSurface)))
            .pressure,
        greaterThan(.1));
    await touch.cancel();
    await tester.pumpAndSettle();
    expect(tester.getRect(photo), Offset.zero & viewport);
  });

  testWidgets(
      'pointer cancellation restores detail beyond the threshold '
      'and the leading strip allows taps on detail controls', (tester) async {
    await mount(tester);
    await tester.tapAt(tester.getCenter(photo));
    await tester.pumpAndSettle();
    final gesture = await tester.startGesture(const Offset(42, 455));
    await gesture.moveBy(const Offset(26, 0));
    await tester.pump();
    await gesture.moveBy(const Offset(250, 0));
    await tester.pump();
    expect(tester.getRect(photo).width, lessThan(viewport.width));
    await gesture.cancel();
    await tester.pumpAndSettle();
    expect(tester.getRect(photo), Offset.zero & viewport);
    await tester.tap(find.byKey(controlKey));
    await tester.pumpAndSettle();
    expect(tester.getRect(photo), collapsed);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'return can be grabbed during opening and a quick re-open '
      'reverses at exactly the displayed rectangle', (tester) async {
    await mount(tester);
    final opening = session.open();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 110));
    final inFlight = tester.getRect(photo);
    expect(inFlight.width, inExclusiveRange(collapsed.width, viewport.width));
    final finger = await tester.startGesture(const Offset(30, 520));
    await tester.pump();
    expect(tester.getRect(photo), inFlight);
    await finger.moveBy(const Offset(26, 0));
    await tester.pump();
    expect(await opening, CardMotionResult.interrupted);
    final grabbed = tester.getRect(photo);
    final maxWidthDelta =
        (viewport.width - collapsed.width) * 26 / viewport.width;
    expect(inFlight.width - grabbed.width,
        inInclusiveRange(0, maxWidthDelta + 0.01));
    await finger.moveBy(const Offset(85, 0));
    await tester.pump();
    final scrubbed = tester.getRect(photo);
    expect(scrubbed.width, lessThan(inFlight.width));
    final reopen = session.open();
    await tester.pump();
    expect(tester.getRect(photo), scrubbed);
    await finger.up();
    await tester.pump(const Duration(milliseconds: 45));
    expect(tester.getRect(photo).width, greaterThan(scrubbed.width));
    final back = session.close();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 35));
    final returning = tester.getRect(photo);
    await tester.tapAt(returning.center);
    await tester.pump();
    expect(tester.getRect(photo), returning);
    await tester.pumpAndSettle();
    expect(await reopen, CardMotionResult.interrupted);
    expect(await back, CardMotionResult.interrupted);
    expect(tester.getRect(photo), Offset.zero & viewport);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'reaching the exact source while held restores the tap target '
      'on release', (tester) async {
    await mount(tester);
    await tester.tapAt(tester.getCenter(photo));
    await tester.pumpAndSettle();
    final finger = await tester.startGesture(const Offset(33, 440));
    await finger.moveBy(const Offset(30, 0));
    await tester.pump(const Duration(milliseconds: 100));
    await finger.moveBy(const Offset(415, 0));
    await tester.pump(const Duration(milliseconds: 100));
    expect(tester.getRect(photo), collapsed);
    await finger.up();
    await tester.pump();
    expect(edge, findsNothing);
    await tester.tapAt(tester.getCenter(photo));
    await tester.pumpAndSettle();
    expect(tester.getRect(photo), Offset.zero & viewport);
  });

  testWidgets(
      'RTL and reduced motion use the correct edge and avoid moving '
      'until commit', (tester) async {
    await mount(tester, reduced: true, direction: TextDirection.rtl);
    await tester.tapAt(tester.getCenter(photo));
    await tester.pump();
    expect(tester.getRect(photo), Offset.zero & viewport);
    expect(tester.getRect(edge).right, viewport.width);
    final gesture = await tester.startGesture(const Offset(349, 440));
    await gesture.moveBy(const Offset(-26, 0));
    await tester.pump();
    await gesture.moveBy(const Offset(-230, 0));
    await tester.pump();
    expect(tester.getRect(photo), Offset.zero & viewport);
    await gesture.up();
    await tester.pump();
    expect(tester.getRect(photo), collapsed);
    expect(session.active.value, isFalse);
  });
}
