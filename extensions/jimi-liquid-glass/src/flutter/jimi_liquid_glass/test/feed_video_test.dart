import 'dart:convert';

import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/feed_video.dart';
import 'package:provider/provider.dart';

import 'flet_projection_test.dart' show OfflineBackend;

void main() {
  testWidgets('nearby video warmups can be cancelled for the same account', (
    tester,
  ) async {
    const channel = MethodChannel('jimi/feed_video');
    final messenger = tester.binding.defaultBinaryMessenger;
    final calls = <MethodCall>[];
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return true;
    });
    addTearDown(() => messenger.setMockMethodCallHandler(channel, null));

    final scope = 'a' * 64;
    final urls = ['https://example.invalid/api/oxygen/media/71?stream=1'];
    expect(await prefetchFeedVideos(scope, urls), isTrue);
    expect(await prefetchFeedVideos(scope, []), isTrue);
    expect(calls.map((call) => call.method), ['prefetch', 'prefetch']);
    expect(calls.first.arguments, {'cache_scope': scope, 'urls': urls});
    expect(calls.last.arguments, {'cache_scope': scope, 'urls': <String>[]});
  });

  testWidgets(
    'feed video preserves swipe, shows retry and releases the old decoder',
    (tester) async {
      const channel = MethodChannel('jimi/feed_video');
      final messenger = tester.binding.defaultBinaryMessenger;
      final calls = <MethodCall>[];
      messenger.setMockMethodCallHandler(channel, (call) async {
        calls.add(call);
        return call.method == 'open' ? 7 : null;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));

      final poster = (await tester.runAsync(() async {
        final directory = await Directory.systemTemp.createTemp('jimi-video-test-');
        return File('${directory.path}/poster.png').writeAsBytes(base64Decode(
          'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jGZsAAAAASUVORK5CYII=',
        ));
      }))!;
      addTearDown(() async {
        await poster.delete();
        await poster.parent.delete();
      });
      final scope = 'a' * 64;
      final backend = OfflineBackend();
      final control = Control.fromMap({
        '_c': 'JimiFeedVideo',
        '_i': 170,
        'url': 'https://example.invalid/api/oxygen/media/70',
        'poster_path': poster.path,
        'poster_url': 'https://example.invalid/api/oxygen/media/70?preview=1',
        'cache_scope': scope,
        'watch_enabled': true,
        'on_watch': true,
      }, backend);
      var page = 0;
      await tester.pumpWidget(
        ChangeNotifierProvider<FletBackend>.value(
          value: backend,
          child: MaterialApp(
            home: Scaffold(
              body: PageView(
                scrollDirection: Axis.vertical,
                onPageChanged: (value) => page = value,
                children: [
                  FeedVideoControl(control: control),
                  const Text('下一条'),
                ],
              ),
            ),
          ),
        ),
      );
      await tester.pump();
      expect(find.byType(CircularProgressIndicator), findsOneWidget);
      expect(calls.map((call) => call.method), ['open']);
      final old = (calls.single.arguments as Map)['id'];
      expect((calls.single.arguments as Map)['cache_scope'], scope);
      expect((calls.single.arguments as Map)['user_initiated'], isFalse);
      final posterProvider = tester.widget<Image>(find.byType(Image)).image;
      expect((posterProvider as ResizeImage).imageProvider, FileImage(poster));

      Future<void> state(Object id, String value, String message, {bool rendered = false}) async {
        await messenger.handlePlatformMessage(
          channel.name,
          channel.codec.encodeMethodCall(
            MethodCall('state', {
              'id': id,
              'state': value,
              'message': message,
              'width': 1080,
              'height': 1920,
              'quarterTurns': 1,
              'rendered': rendered,
            }),
          ),
          (_) {},
        );
        await tester.pump();
      }

      await state(old, 'ready', '', rendered: true);
      await state(old, 'watched', '');
      expect(backend.events, isEmpty);
      await state(old, 'error', '加载超时');
      expect(find.text('加载超时'), findsOneWidget);
      await tester.tap(find.text('重试'));
      await tester.pump();
      expect(calls.map((call) => call.method), ['open', 'release', 'open']);
      final current = (calls.last.arguments as Map)['id'];
      expect(current, isNot(old));
      expect((calls.last.arguments as Map)['user_initiated'], isTrue);
      await state(old, 'error', '旧错误');
      expect(find.text('旧错误'), findsNothing);
      await state(current, 'loading', '正在加载视频…');
      expect(find.byType(Texture), findsNothing);
      await state(current, 'ready', '', rendered: true);
      expect(find.byType(Texture), findsOneWidget);
      expect(tester.widget<RotatedBox>(find.byType(RotatedBox)).quarterTurns, 1);
      expect(find.byType(CircularProgressIndicator), findsNothing);
      await state(current, 'loading', '视频缓冲中…', rendered: true);
      expect(find.byType(Texture), findsOneWidget);
      expect(find.byType(CircularProgressIndicator), findsOneWidget);
      expect(find.text('视频缓冲中…'), findsOneWidget);
      await state(current, 'ready', '', rendered: true);
      expect(find.text('视频缓冲中…'), findsNothing);
      await state(old, 'watched', '');
      expect(backend.events, isEmpty);
      await state(current, 'watched', '');
      await state(current, 'watched', '');
      expect(backend.events, ['170:watch']);
      expect(find.byType(CircularProgressIndicator), findsNothing);
      await tester.drag(find.byType(FeedVideoControl), const Offset(0, -490));
      await tester.pumpAndSettle();
      expect(page, 1);
      expect(calls.last.method, 'release');
      expect((calls.last.arguments as Map)['id'], current);
      await state(current, 'watched', '');
      expect(backend.events, ['170:watch']);
    },
  );
}
