import 'dart:io';
import 'dart:ui' as ui;
import 'package:flutter/rendering.dart';
import 'package:engine_acceptance/main.dart' as app;
import 'package:engine_interop/engine_interop.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

Finder key(String id) => find.byKey(ValueKey(id));
const radio = MethodChannel('dev.example.engine_acceptance/interop');
void main() {
  for (final size in [const Size(390, 760), const Size(320, 604)]) {
    testWidgets(
      'nearby is off by default, opt-in demo works across routes at $size',
      (t) async {
        t.view.devicePixelRatio = 1;
        t.view.physicalSize = size;
        addTearDown(t.view.reset);
        final transport = t.binding.defaultBinaryMessenger;
        final calls = <String>[];
        transport.setMockMethodCallHandler(radio, (message) async {
          calls.add(message.method);
          return message.method == 'start' ? 'denied' : null;
        });
        addTearDown(() => transport.setMockMethodCallHandler(radio, null));
        await app.main();
        await t.pumpAndSettle();
        await t.tap(key('open-nearby'));
        await t.pumpAndSettle();
        expect(find.text('默认关闭'), findsOneWidget);
        expect(calls, isEmpty);
        await t.tap(key('nearby-start'));
        await t.pumpAndSettle();
        expect(calls, ['start', 'stop']);
        expect(find.textContaining('未获附近设备权限'), findsOneWidget);
        await t.ensureVisible(key('nearby-demo'));
        await t.tap(key('nearby-demo'));
        await t.pumpAndSettle();
        expect(find.text('正在演练 · 模拟设备'), findsOneWidget);
        await t.tap(key('nearby-back'));
        await t.pumpAndSettle();
        expect(find.text('演练'), findsOneWidget);
        expect(find.text('可见'), findsNothing);
        expect(key('nearby-prompt'), findsNothing);
        for (var i = 0; i < 5; i++) {
          await t.pump(const Duration(seconds: 1));
        }
        await t.pumpAndSettle();
        expect(find.textContaining('模拟设备  ABC123'), findsOneWidget);
        expect(t.getSize(key('nearby-prompt')).height, lessThan(255));
        await t.tap(key('nearby-confirm'));
        await t.pumpAndSettle();
        expect(key('nearby-prompt'), findsNothing);
        await t.pump(const Duration(seconds: 2));
        await t.pumpAndSettle();
        expect(find.textContaining('已互相确认'), findsOneWidget);
        await t.tap(key('nearby-skip'));
        await t.pumpAndSettle();
        await t.tap(key('open-nearby'));
        await t.pumpAndSettle();
        expect(find.textContaining('已互相确认'), findsOneWidget);
        await t.tap(key('nearby-stop'));
        await t.pumpAndSettle();
        expect(find.textContaining('已停止'), findsOneWidget);
        expect(calls, ['start', 'stop']);
        await t.pumpWidget(const SizedBox.shrink());
      },
    );
  }
  testWidgets(
    'a foreground radio clears on background, resume never restarts',
    (t) async {
      final calls = <String>[];
      final transport = t.binding.defaultBinaryMessenger;
      transport.setMockMethodCallHandler(radio, (message) async {
        calls.add(message.method);
        return message.method == 'start' ? 'active' : null;
      });
      addTearDown(() => transport.setMockMethodCallHandler(radio, null));
      final core = await app.startAcceptanceEngine();
      final link = core.service<Interconnection>();
      await t.pumpWidget(app.AcceptanceHost(engine: core));
      await t.pumpAndSettle();
      await t.tap(key('open-nearby'));
      await t.pumpAndSettle();
      await t.tap(key('nearby-start'));
      await t.pumpAndSettle();
      expect(link.state.status, LinkStatus.active);
      t.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      await t.pump();
      expect(calls, ['start']);
      t.binding.handleAppLifecycleStateChanged(AppLifecycleState.hidden);
      await t.pump();
      t.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      t.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await t.pumpAndSettle();
      expect(calls, ['start', 'stop']);
      expect(link.state.session, isNull);
      expect(link.state.status, LinkStatus.stopped);
      await t.pumpWidget(const SizedBox.shrink());
    },
  );
  testWidgets(
    'foreground Android signals enter through real main, manual mutual consent only',
    (t) async {
      t.view.devicePixelRatio = 1;
      t.view.physicalSize = const Size(390, 820);
      t.view.viewPadding = const FakeViewPadding(top: 28, bottom: 20);
      t.view.padding = const FakeViewPadding(top: 28, bottom: 20);
      addTearDown(t.view.reset);
      final messenger = t.binding.defaultBinaryMessenger;
      const peer = '0000000000a11ce5';
      String? token;
      final sent = <int>[];
      messenger.setMockMethodCallHandler(radio, (call) async {
        final args = call.arguments as Map;
        if (call.method == 'start') {
          token = args['token'] as String;
          expect(args['capabilities'], 1);
          return 'active';
        }
        if (call.method == 'send') {
          expect(args['peer'], peer);
          expect(args['capability'], 1);
          sent.add(args['opcode'] as int);
          return true;
        }
        return null;
      });
      addTearDown(() => messenger.setMockMethodCallHandler(radio, null));
      Future<Object?> emit(String method, Map<String, dynamic> args) async {
        final answer = await messenger.handlePlatformMessage(
          radio.name,
          radio.codec.encodeMethodCall(
            MethodCall(method, {'token': token, 'peer': peer, ...args}),
          ),
          null,
        );
        return answer == null ? null : radio.codec.decodeEnvelope(answer);
      }

      final output = Platform.environment['INTEROP_CAPTURES'];
      if (output != null) {
        await t.runAsync(() async {
          await Directory(output).create(recursive: true);
          final text = FontLoader('Roboto')..addFont(
            File(
              Platform.environment['MOTION_CAPTURE_FONT']!,
            ).readAsBytes().then(ByteData.sublistView),
          );
          final icons = FontLoader('MaterialIcons')
            ..addFont(rootBundle.load('fonts/MaterialIcons-Regular.otf'));
          await Future.wait([text.load(), icons.load()]);
        });
      }
      Future<void> capture(String name) async {
        if (output == null) return;
        final layer = t.renderObject<RenderRepaintBoundary>(
          key('acceptance-frame'),
        );
        await t.runAsync(() async {
          final frame = await layer.toImage(pixelRatio: 2);
          final data =
              (await frame.toByteData(format: ui.ImageByteFormat.png))!;
          await File(
            '$output/$name.png',
          ).writeAsBytes(data.buffer.asUint8List());
          frame.dispose();
        });
      }

      await app.main();
      await t.pumpAndSettle();
      expect(find.text('wired'), findsOneWidget);
      await capture('home');
      await t.tap(key('open-nearby'));
      await t.pumpAndSettle();
      await capture('intro');
      await t.tap(key('nearby-start'));
      await t.pumpAndSettle();
      await emit('seen', {'capabilities': 1});
      expect(await emit('received', {'capability': 1, 'opcode': 1}), false);
      await t.pump(const Duration(milliseconds: 3100));
      await emit('seen', {'capabilities': 1});
      await t.pumpAndSettle();
      expect(find.text('发送申请'), findsOneWidget);
      await capture('offer');
      expect(await emit('received', {'capability': 1, 'opcode': 1}), true);
      await t.pumpAndSettle();
      expect(sent, isEmpty);
      expect(find.text('同意申请'), findsOneWidget);
      await capture('incoming');
      await t.tap(key('nearby-confirm'));
      await t.pumpAndSettle();
      expect(sent, [2]);
      expect(find.text('知道了'), findsOneWidget);
      await capture('accepted');
      await emit('ended', {'reason': 'bluetoothOff'});
      await t.pumpAndSettle();
      expect(key('nearby-prompt'), findsNothing);
      expect(find.textContaining('蓝牙已关闭'), findsOneWidget);
      await t.pumpWidget(const SizedBox.shrink());
    },
  );
}
