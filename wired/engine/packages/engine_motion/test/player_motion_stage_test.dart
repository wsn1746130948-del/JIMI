import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

const _coverIcon = ValueKey('cover art contents');
const _title = '半岛以南';
const _lyrics = ['灯从远处亮起', '一片银色的海', '风落在窗台', '我们随潮声醒来'];

Widget _host(
  PlayerMotionController controller, {
  bool reduced = false,
  bool contrast = false,
  EdgeInsets safe = EdgeInsets.zero,
  ValueChanged<PlayerLevel>? onSettled,
  Widget? background,
}) =>
    MaterialApp(
        home: Builder(
            builder: (context) => MediaQuery(
                  data: MediaQuery.of(context).copyWith(
                      disableAnimations: reduced,
                      highContrast: contrast,
                      padding: safe),
                  child: Material(
                      child: PlayerMotionStage(
                    controller: controller,
                    artwork: const ColoredBox(
                        color: Colors.pink,
                        child: Icon(Icons.waves, key: _coverIcon)),
                    title: _title,
                    artist: '试听样带',
                    lyrics: _lyrics,
                    trackDuration: const Duration(seconds: 20),
                    onSettled: onSettled,
                    background: background,
                  )),
                )));

Future<void> _size(WidgetTester tester,
    [Size size = const Size(360, 690)]) async {
  tester.view.reset();
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = size;
  addTearDown(tester.view.reset);
}

void main() {
  testWidgets(
      'mini / full / lyrics / full / mini keeps cover and title and retraces endpoints',
      (tester) async {
    await _size(tester);
    final intent = PlayerMotionController();
    final calls = <PlayerLevel>[];
    await tester.pumpWidget(_host(intent, onSettled: calls.add));
    final cover = find.byKey(PlayerMotionStage.coverKey);
    final coverElement = tester.element(find.byKey(_coverIcon));
    final titleElement = tester.element(find.text(_title));
    final mini = tester.getRect(cover);
    final miniTitle = tester.getRect(find.byKey(PlayerMotionStage.titleKey));

    await tester.tap(find.byKey(PlayerMotionStage.miniKey));
    await tester.pump();
    expect(tester.getRect(cover), mini);
    await tester.pump(const Duration(milliseconds: 180));
    final mid = tester.getRect(cover);
    expect(mid.width, greaterThan(mini.width));
    expect(mid.top, lessThan(mini.top));
    await tester.pumpAndSettle();
    final full = tester.getRect(cover);
    final fullTitle = tester.getRect(find.byKey(PlayerMotionStage.titleKey));
    expect(full.width, greaterThan(mid.width));
    expect(fullTitle.top, lessThan(miniTitle.top));

    await tester.tap(find.byKey(PlayerMotionStage.lyricsKey));
    await tester.pump();
    expect(tester.getRect(cover), full);
    await tester.pump(const Duration(milliseconds: 235));
    final lyricsMid = tester.getRect(cover);
    await tester.pumpAndSettle();
    final lyricCover = tester.getRect(cover);
    expect(lyricsMid.width, lessThan(full.width));
    expect(lyricCover.width, lessThan(lyricsMid.width));
    expect(find.text(_lyrics.first), findsOneWidget);
    expect(tester.element(find.byKey(_coverIcon)), same(coverElement));
    expect(tester.element(find.text(_title)), same(titleElement));
    await tester.binding.handlePopRoute();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 235));
    expect(tester.getRect(cover).width, closeTo(lyricsMid.width, .01));
    await tester.pumpAndSettle();
    expect(tester.getRect(cover), full);
    expect(tester.getRect(find.byKey(PlayerMotionStage.titleKey)), fullTitle);
    await tester.tap(find.byKey(PlayerMotionStage.backKey));
    await tester.pumpAndSettle();
    expect(tester.getRect(cover), mini);
    expect(tester.getRect(find.byKey(PlayerMotionStage.titleKey)), miniTitle);
    expect(tester.element(find.byKey(_coverIcon)), same(coverElement));
    expect(tester.element(find.text(_title)), same(titleElement));
    expect(calls, [
      PlayerLevel.player,
      PlayerLevel.lyrics,
      PlayerLevel.player,
      PlayerLevel.mini
    ]);
  });

  testWidgets(
      'rapid commands reverse at current geometry; background responds only in mini',
      (tester) async {
    await _size(tester);
    final intent = PlayerMotionController();
    var taps = 0;
    final background =
        GestureDetector(behavior: HitTestBehavior.opaque, onTap: () => taps++);
    await tester.pumpWidget(_host(intent, background: background));
    await tester.tapAt(const Offset(70, 104));
    expect(taps, 1);
    final cover = find.byKey(PlayerMotionStage.coverKey);
    final mini = tester.getRect(cover);
    intent.showPlayer();
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 190));
    final middle = tester.getRect(cover);
    intent.minimize();
    await tester.pump();
    expect(tester.getRect(cover), middle);
    await tester.pump(const Duration(milliseconds: 50));
    final back = tester.getRect(cover);
    expect(back.width, lessThan(middle.width));
    intent.showPlayer();
    intent.showPlayer();
    await tester.pump();
    expect(tester.getRect(cover), back);
    await tester.pumpAndSettle();
    await tester.tapAt(const Offset(70, 104));
    expect(taps, 1);
    intent.minimize();
    await tester.pumpAndSettle();
    expect(tester.getRect(cover), mini);
  });

  testWidgets(
      'downward drag can be cancelled, reversed or completed to the original source',
      (tester) async {
    await _size(tester);
    final intent = PlayerMotionController();
    await tester.pumpWidget(_host(intent));
    final cover = find.byKey(PlayerMotionStage.coverKey);
    final mini = tester.getRect(cover);
    intent.showPlayer();
    await tester.pumpAndSettle();
    final full = tester.getRect(cover);
    final handle = find.byKey(PlayerMotionStage.handleKey);
    Future<TestGesture> pull(double dy) async {
      final g = await tester.startGesture(tester.getCenter(handle));
      await g.moveBy(const Offset(0, 28));
      await tester.pump(const Duration(milliseconds: 70));
      await g.moveBy(Offset(0, dy));
      await tester.pump(const Duration(milliseconds: 120));
      return g;
    }

    final cancel = await pull(125);
    expect(tester.getRect(cover).width, lessThan(full.width));
    await cancel.cancel();
    await tester.pumpAndSettle();
    expect(tester.getRect(cover), full);
    final short = await pull(60);
    await short.up();
    await tester.pumpAndSettle();
    expect(intent.level, PlayerLevel.player);
    expect(tester.getRect(cover), full);
    final long = await pull(240);
    final moved = tester.getRect(cover);
    await long.moveBy(const Offset(0, -32));
    await tester.pump(const Duration(milliseconds: 120));
    expect(tester.getRect(cover).width, greaterThan(moved.width));
    await long.up();
    await tester.pumpAndSettle();
    expect(intent.level, PlayerLevel.mini);
    expect(tester.getRect(cover), mini);
  });

  testWidgets(
      'reduced motion moves immediately and a disposed session stops simulated playback',
      (tester) async {
    await _size(tester);
    final intent = PlayerMotionController();
    await tester.pumpWidget(_host(intent, reduced: true));
    final cover = find.byKey(PlayerMotionStage.coverKey);
    final mini = tester.getRect(cover);
    await tester.tap(find.byKey(PlayerMotionStage.miniKey));
    await tester.pump();
    expect(tester.getRect(cover).width, greaterThan(mini.width * 3));
    await tester.tap(find.byKey(PlayerMotionStage.playKey));
    await tester.pump(const Duration(seconds: 3));
    expect(find.text('0:03'), findsOneWidget);
    intent.showLyrics();
    await tester.pump();
    expect(find.text(_lyrics[2]), findsOneWidget);
    await tester.tap(find.text(_lyrics[2]));
    intent.showPlayer();
    await tester.pump();
    expect(find.text('0:10'), findsOneWidget);
    intent.dispose();
    intent.dispose();
    await tester.pump();
    expect(find.byKey(PlayerMotionStage.coverKey), findsNothing);
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 2));
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'player keeps media separate from optics and supports touch, focus and keyboard',
      (tester) async {
    await _size(tester);
    final intent = PlayerMotionController();
    await tester.pumpWidget(_host(intent));
    final scene = tester.widget<GlassScene>(find.byType(GlassScene));
    final art = find.byKey(_coverIcon);
    final track = find.byKey(PlayerMotionStage.titleKey);
    final backdrop = find.byWidget(scene.backdrop);
    for (final content in [art, track]) {
      expect(find.descendant(of: backdrop, matching: content), findsNothing);
      expect(find.descendant(of: find.byWidget(scene.child), matching: content),
          findsOneWidget);
    }
    expect(scene.theme!.refraction, .26);
    expect(scene.theme!.specularStrength, .22);
    final mini = find.byKey(PlayerMotionStage.miniKey);
    expect(tester.widget(mini), isA<GlassControl>());
    final semantics = tester.ensureSemantics();
    expect(tester.getSemantics(mini).label, '展开播放器');
    final press = await tester.startGesture(tester.getCenter(mini));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));
    final surface =
        find.descendant(of: mini, matching: find.byType(GlassControlSurface));
    expect(
        tester.widget<GlassControlSurface>(surface).pressure, greaterThan(.1));
    expect(tester.getSize(surface), const Size.square(32));
    final miniLens = tester.getRect(surface);
    expect(miniLens.overlaps(tester.getRect(track)), isFalse);
    expect(miniLens.overlaps(tester.getRect(art)), isFalse);
    await press.up();
    await tester.pumpAndSettle();
    for (final key in [
      PlayerMotionStage.playKey,
      PlayerMotionStage.backKey,
      PlayerMotionStage.lyricsKey,
      PlayerMotionStage.handleKey
    ]) {
      expect(
          find.descendant(
              of: find.byKey(key), matching: find.byType(GlassControlSurface)),
          findsOneWidget);
    }
    final seek = find.byKey(PlayerMotionStage.progressKey);
    final seekGlass =
        find.byKey(const ValueKey('engine_motion.player.seek_glass'));
    expect(tester.widget<GlassControl>(seekGlass).passThrough, isTrue);
    final drag = await tester.startGesture(tester.getCenter(seek));
    await drag.moveBy(const Offset(65, 0));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 140));
    expect(
        tester
            .widget<GlassControlSurface>(find.descendant(
                of: seekGlass, matching: find.byType(GlassControlSurface)))
            .strain
            .dx,
        greaterThan(.1));
    await drag.up();
    await tester.pumpAndSettle();
    expect(tester.widget<Slider>(seek).value, greaterThan(.6));
    await tester.tap(find.byKey(PlayerMotionStage.lyricsKey));
    await tester.pumpAndSettle();
    final targetLine =
        find.byKey(const ValueKey('engine_motion.player.lyric.1'));
    expect(tester.getSemantics(targetLine).label, _lyrics[1]);
    final rowLens = find.descendant(
        of: targetLine, matching: find.byType(GlassControlSurface));
    expect(tester.getSize(rowLens).height, greaterThanOrEqualTo(48));
    final lyricText = find.text(_lyrics[1]);
    final initialLine = tester.getRect(lyricText);
    expect(tester.getRect(rowLens).contains(initialLine.center), isTrue);
    final hold = await tester.startGesture(initialLine.center);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 130));
    expect(tester.getRect(lyricText).center.dy,
        greaterThan(initialLine.center.dy));
    expect(
        tester.widget<GlassControlSurface>(rowLens).pressure, greaterThan(.2));
    await hold.cancel();
    await tester.pumpAndSettle();
    expect(
        tester
            .getRect(targetLine)
            .contains(tester.getCenter(find.text(_lyrics[1]))),
        isTrue);
    final lineIcon =
        find.descendant(of: targetLine, matching: find.byType(Icon));
    Focus.of(tester.element(lineIcon)).requestFocus();
    await tester.pump();
    await tester.sendKeyEvent(LogicalKeyboardKey.enter);
    await tester.pumpAndSettle();
    expect(tester.widget<GlassControl>(targetLine).selected, isTrue);
    expect(
        tester
            .widget<GlassControlSurface>(find.descendant(
                of: targetLine, matching: find.byType(GlassControlSurface)))
            .focused,
        isTrue);
    await tester.tap(find.byKey(PlayerMotionStage.backKey));
    await tester.pumpAndSettle();
    expect(tester.widget<Slider>(seek).value, .25);
    intent.minimize();
    await tester.pumpAndSettle();
    await tester.pumpWidget(_host(intent, contrast: true));
    await tester.pumpAndSettle();
    final coverRect = tester.getRect(find.byKey(PlayerMotionStage.coverKey));
    final opaqueAffordance = tester.getRect(surface);
    expect(opaqueAffordance.size, const Size.square(32));
    expect(opaqueAffordance.overlaps(coverRect), isFalse);
    await tester.tapAt(coverRect.center);
    await tester.pumpAndSettle();
    expect(intent.level, PlayerLevel.player);
    semantics.dispose();
  });

  for (final size in [const Size(390, 820), const Size(320, 440)]) {
    testWidgets(
        'portrait ${size.width}x${size.height} anchors cover directly below safe back control',
        (tester) async {
      await _size(tester, size);
      const safe = EdgeInsets.fromLTRB(6, 28, 8, 22);
      final intent = PlayerMotionController(initialLevel: PlayerLevel.player);
      await tester.pumpWidget(_host(intent, safe: safe));
      final back = tester.getRect(find.byKey(PlayerMotionStage.backKey));
      final cover = tester.getRect(find.byKey(PlayerMotionStage.coverKey));
      final progress =
          tester.getRect(find.byKey(PlayerMotionStage.progressKey));
      final lyrics = tester.getRect(find.byKey(PlayerMotionStage.lyricsKey));
      expect(cover.top, closeTo(safe.top + 56, .01));
      expect(cover.top - back.bottom, inInclusiveRange(4.0, 8.0));
      expect(cover.width, greaterThan(80));
      expect(cover.left, greaterThanOrEqualTo(safe.left));
      expect(cover.right, lessThanOrEqualTo(size.width - safe.right));
      expect(progress.top, greaterThan(cover.bottom));
      expect(lyrics.bottom, lessThanOrEqualTo(size.height - safe.bottom));
      expect(lyrics.height, greaterThanOrEqualTo(44.0));
      await tester.tap(find.byKey(PlayerMotionStage.lyricsKey));
      await tester.pumpAndSettle();
      expect(find.text(_lyrics.first), findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets(
      'on wide windows controls stay inside safe insets and landscape lyrics scroll',
      (tester) async {
    await _size(tester, const Size(660, 310));
    final intent = PlayerMotionController(initialLevel: PlayerLevel.player);
    await tester.pumpWidget(
        _host(intent, safe: const EdgeInsets.fromLTRB(28, 12, 32, 18)));
    final cover = tester.getRect(find.byKey(PlayerMotionStage.coverKey));
    final button = tester.getRect(find.byKey(PlayerMotionStage.lyricsKey));
    expect(button.left, greaterThan(cover.right));
    expect(button.right, lessThanOrEqualTo(628));
    expect(button.bottom, lessThanOrEqualTo(292));
    await tester.tap(find.byKey(PlayerMotionStage.lyricsKey));
    await tester.pumpAndSettle();
    await tester.scrollUntilVisible(find.text(_lyrics.last), 60,
        scrollable: find.byType(Scrollable));
    expect(find.text(_lyrics.last), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
}
