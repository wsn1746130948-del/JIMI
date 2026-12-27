import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_core/engine_core.dart';
import 'package:engine_media/engine_media.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

/// Route the real acceptance host and Android Dart adapter to an isolated
/// channel responder. This exercises the boundary, not the device decoder.
void main() {
  testWidgets(
    'local selection, timed lines, seek and mini bar share one session',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(360, 760);
      addTearDown(t.view.reset);
      const channel = MethodChannel('dev.wired.media/local');
      final messenger = t.binding.defaultBinaryMessenger;
      final commands = <MethodCall>[];
      int owner = -1, token = -1, files = 0;

      Future<void> event(String kind, int position) async {
        final ByteData data = channel.codec.encodeMethodCall(
          MethodCall('event', {
            'owner': owner,
            'token': token,
            'kind': kind,
            'duration': 120000,
            'position': position,
          }),
        );
        await messenger.handlePlatformMessage(channel.name, data, (_) {});
        await t.pumpAndSettle();
      }

      messenger.setMockMethodCallHandler(channel, (call) async {
        commands.add(call);
        switch (call.method) {
          case 'open':
            owner = call.arguments['owner'];
          case 'pickAudio':
            files++;
            return {
              'id': 'id$files',
              'title': '测试录音 $files',
              'uri': 'content://unit/$files',
            };
          case 'load':
            token = call.arguments['token'];
          case 'pickTimedText':
            return List.generate(
              25,
              (i) => '[00:${i.toString().padLeft(2, '0')}.50]片段 $i',
            ).join('\n');
        }
        return null;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));
      final engine = await app.startAcceptanceEngine();
      final playback = engine.service<MediaPlayback>();
      await t.pumpWidget(app.AcceptanceHost(engine: engine));
      await t.pumpAndSettle();
      expect(commands, isEmpty);

      Future<void> tap(Finder finder) async {
        await t.tap(finder);
        await t.pumpAndSettle();
      }

      await tap(find.byKey(PlayerMotionStage.miniKey));
      await tap(find.byKey(PlayerMotionStage.playKey));
      expect(files, 1);
      expect(playback.phase, PlaybackPhase.preparing);
      expect(find.text('测试录音 1'), findsOneWidget);
      await event('ready', 0);
      expect(commands.last.method, 'play');
      await event('playing', 0);
      await event('progress', 13000);
      expect(find.text('0:13'), findsOneWidget);
      await t.pump(const Duration(seconds: 4));
      expect(
        find.text('0:13'),
        findsOneWidget,
        reason: 'no fake progress timer',
      );
      await tap(find.byKey(PlayerMotionStage.lyricsKey));
      await tap(find.text('导入歌词或字幕'));
      expect(playback.text.cues.length, 25);
      expect(find.text('片段 12'), findsOneWidget);
      await tap(find.text('片段 12'));
      expect(commands.last.method, 'seek');
      expect(commands.last.arguments['position'], 12500);
      await event('progress', 22000);
      expect(find.text('片段 21'), findsOneWidget);
      await tap(find.byKey(PlayerMotionStage.backKey));
      await tap(find.byTooltip('添加音频'));
      expect(playback.queue.length, 2);
      expect(playback.text.cues, isEmpty);
      await event('ready', 0);
      await event('playing', 0);
      await tap(find.byTooltip('上一首'));
      expect(playback.text.cues.length, 25);
      await event('ready', 0);
      await event('playing', 0);
      await tap(find.byTooltip('添加音频'));
      await event('ready', 0);
      await event('playing', 0);
      await tap(find.byTooltip('上一首'));
      await event('ready', 0);
      await event('playing', 0);
      t.view.physicalSize = const Size(320, 540);
      await t.pumpAndSettle();
      expect(find.byTooltip('上一首'), findsOneWidget);
      expect(find.byTooltip('下一首'), findsOneWidget);
      final lyrics = t.getSize(find.byKey(PlayerMotionStage.lyricsKey));
      expect(lyrics.shortestSide, greaterThanOrEqualTo(44));
      final bar = t.getRect(find.byKey(PlayerMotionStage.progressKey));
      final drag = await t.startGesture(bar.centerLeft + const Offset(28, 0));
      final seeks = commands.where((call) => call.method == 'seek');
      final before = seeks.length;
      for (int i = 0; i < 5; i++) {
        await drag.moveBy(const Offset(24, 0));
        await t.pump();
      }
      expect(seeks.length, before);
      await drag.up();
      await t.pumpAndSettle();
      expect(seeks.length, before + 1);
      await tap(find.byKey(PlayerMotionStage.backKey));
      expect(commands.last.method, 'visible');
      expect(commands.last.arguments['visible'], false);
      expect(playback.playing, isTrue);
      t.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
      await t.pump();
      expect(commands.last.method, 'pause');
      await event('paused', 500);
      t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await t.pumpAndSettle();
      expect(playback.playing, isFalse);
      await t.pumpWidget(const SizedBox.shrink());
      await t.pumpAndSettle();
      for (int i = 0; engine.state == EngineState.stopping && i < 10; i++) {
        await t.runAsync(() => Future<void>.delayed(Duration.zero));
        await t.pump();
      }
      expect(
        engine.state,
        EngineState.idle,
        reason: commands.map((e) => e.method).join(', '),
      );
      expect(commands.last.method, 'close');
    },
  );
}
