// 测试阅读说明：本文件覆盖“输入栏附件菜单、点按转文字与长按录音”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:async';
import 'dart:io';
import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flet/flet.dart';
import 'package:flet/src/controls/textfield.dart';
import 'package:provider/provider.dart';
import 'package:jimi_update_native/src/chat_composer.dart';
import 'package:jimi_update_native/src/oxygen_search.dart';
import 'package:jimi_update_native/src/voice_engine.dart';

class FakeVoiceEngine implements VoiceEngine {
  final controller = StreamController<VoiceEvent>.broadcast(sync: true);
  bool ready = true;
  bool denyPermission = false;
  int starts = 0, stops = 0, cancels = 0, downloads = 0, disposals = 0;
  int readyChecks = 0, preparations = 0;
  bool? dictation;
  Completer<void>? pendingStart;
  Completer<void>? pendingPreparation;
  Completer<VoiceResult>? pendingStop;
  VoiceResult result = const VoiceResult(
    text: '你好世界',
    path: '',
    duration: Duration(seconds: 2),
  );
  @override
  Stream<VoiceEvent> get events => controller.stream;
  @override
  Future<bool> isModelReady() async {
    readyChecks++;
    return ready;
  }

  @override
  Future<void> prepare({bool allowDownload = false}) async {
    preparations++;
    if (allowDownload) {
      downloads++;
      ready = true;
    }
    await pendingPreparation?.future;
  }

  @override
  Future<void> start({required bool dictation}) async {
    if (denyPermission) throw const VoiceException('permission', '请允许使用麦克风');
    this.dictation = dictation;
    starts++;
    await pendingStart?.future;
  }

  @override
  Future<VoiceResult> stop() async {
    stops++;
    return pendingStop?.future ?? result;
  }

  @override
  Future<void> cancel() async {
    cancels++;
  }

  @override
  Future<void> dispose() async {
    disposals++;
    await controller.close();
  }
}

class ComposerOfflineBackend extends FletBackend {
  final changes = <int>[];
  ComposerOfflineBackend() : super(
    pageUri: Uri.parse('http://127.0.0.1/offline-composer'),
    assetsDir: '', multiView: false, extensions: [],
  );
  @override
  void updateControl(int id, Map<String, dynamic> props,
      {bool dart = true, bool python = true, bool notify = false}) {
    if (dart) controlsIndex.get(id)?.update(props, shouldNotify: notify);
  }
  @override
  void triggerControlEvent(Control control, String name, [dynamic data]) {
    if (name == 'change' && data is Map && data['index'] is int) changes.add(data['index'] as int);
  }
}

class Harness {
  final engine = FakeVoiceEngine();
  final field = TextEditingController();
  final actions = <Map<String, dynamic>>[];
  String session = 'room-a:1';
  bool active = true, images = true;
  bool audio = true, video = true, files = true;
  bool voiceIntroSeen = true;
  bool mention = false;
  String mode = 'chat';
  bool hasAttachments = false;
  double textScale = 1;
  late StateSetter refresh;

  Future<void> mount(WidgetTester tester) async {
    await tester.pumpWidget(
      MaterialApp(
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(
            context,
          ).copyWith(textScaler: TextScaler.linear(textScale)),
          child: child!,
        ),
        home: Scaffold(
          body: StatefulBuilder(
            builder: (context, setState) {
              refresh = setState;
              return Align(
                alignment: Alignment.bottomCenter,
                child: SizedBox(
                  width: 390,
                  child: Padding(
                    padding: const EdgeInsets.all(12),
                    child: ChatComposer(
                      sessionKey: session,
                      active: active,
                      voiceIntroSeen: voiceIntroSeen,
                      allowImages: images,
                      allowAudio: audio, allowVideo: video, allowFiles: files,
                      mode: mode,
                      hasAttachments: hasAttachments,
                      onAction: actions.add,
                      voiceEngine: engine,
                      mention: mention
                          ? IconButton(
                              onPressed: () {},
                              icon: const Icon(Icons.alternate_email),
                            )
                          : null,
                      input: TextField(
                        controller: field,
                        key: const ValueKey('input'),
                      ),
                    ),
                  ),
                ),
              );
            },
          ),
        ),
      ),
    );
    await tester.pump();
    addTearDown(() async {
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump();
      field.dispose();
    });
  }
}

Finder get send => find.byKey(const ValueKey('composer-send'));
Finder get plus => find.byKey(const ValueKey('composer-plus'));
double rotation(WidgetTester tester) {
  final transform = tester
      .widget<Transform>(find.byKey(const ValueKey('composer-plus-rotation')))
      .transform;
  return math.atan2(transform.entry(1, 0), transform.entry(0, 0));
}

void main() {
  testWidgets('Oxygen swipes do not rebuild loaded search results or assistant rows',
      (tester) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(390, 844);
    addTearDown(tester.view.reset);
    final backend = ComposerOfflineBackend();
    Map<String, dynamic> pane(int id, String label) => {
      '_c': 'ListView', '_i': id, 'spacing': 4.0,
      'controls': [
        for (var i = 0; i < 120; i++) {
          '_c': 'Container', '_i': id + 1 + i, 'height': 56.0,
          'content': {'_c': 'Text', '_i': id + 201 + i, 'value': '$label $i'},
        },
      ],
    };
    final pager = Control.fromMap({
      '_c': 'JimiOxygenSearch', '_i': 2900, 'target': 2, 'on_change': true,
      'float_assistant_header': true,
      'search': pane(3000, '搜索结果'), 'assistant': pane(4000, '小基米对话'),
      'recent': {'_c': 'Container', '_i': 2999},
    }, backend);
    final rowBuilds = <int, int>{};
    final previousHook = debugOnRebuildDirtyWidget;
    debugOnRebuildDirtyWidget = (element, wasBuilt) {
      previousHook?.call(element, wasBuilt);
      final widget = element.widget;
      if (widget is ControlWidget) {
        final id = widget.control.id;
        if (id > 3000 && id < 4500 && id != 4000) {
          rowBuilds[id] = 1 + (rowBuilds[id] ?? 0);
        }
      }
    };
    addTearDown(() { debugOnRebuildDirtyWidget = previousHook; });
    await tester.pumpWidget(ChangeNotifierProvider<FletBackend>.value(
      value: backend, child: MaterialApp(home: Scaffold(body: OxygenSearchControl(control: pager))),
    ));
    await tester.pumpAndSettle();
    // Both full-sized panes have really mounted rows before we start counting.
    expect(rowBuilds.keys.where((id) => id < 4000).length, greaterThan(20));
    expect(rowBuilds.keys.where((id) => id > 4000).length, greaterThan(20));
    rowBuilds.clear();
    Future<void> move(TestGesture gesture, double dx, int frames) async {
      for (var frame = 0; frame < frames; frame++) {
        await gesture.moveBy(Offset(dx, 0));
        await tester.pump(const Duration(microseconds: 8333));
      }
    }
    final reversed = await tester.startGesture(const Offset(40, 320));
    await move(reversed, 12, 22);
    expect(backend.changes, isEmpty);
    await move(reversed, -12, 22);
    await reversed.up();
    await tester.pumpAndSettle();
    expect(backend.changes, isEmpty);
    final completed = await tester.startGesture(const Offset(40, 320));
    await move(completed, 12, 26);
    expect(backend.changes, isEmpty);
    await completed.up();
    await tester.pumpAndSettle();
    expect(backend.changes, [1]);
    expect(rowBuilds, isEmpty, reason: 'Dragging must only update the pager and titles');
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
    backend.dispose();
  });

  testWidgets('Oxygen search accepts two rightward swipes and returns via a native page request', (tester) async {
    final backend = ComposerOfflineBackend();
    final pager = Control.fromMap({'_c': 'JimiOxygenSearch', '_i': 67, 'target': 2,
      'on_change': true, 'allow_history': true}, backend);
    late StateSetter rebuild;
    await tester.pumpWidget(ChangeNotifierProvider<FletBackend>.value(value: backend,
      child: MaterialApp(home: Scaffold(body: StatefulBuilder(builder: (context, setState) {
        rebuild = setState;
        return OxygenSearchControl(control: pager);
      })))));
    await tester.pumpAndSettle();
    // Drag across the threshold and back without committing to a new page.
    // Python must not refresh suggestions or the glass controls mid-gesture.
    final gesture = await tester.startGesture(const Offset(70, 300));
    await gesture.moveBy(const Offset(490, 0));
    await tester.pump();
    expect(backend.changes, isEmpty);
    await gesture.moveBy(const Offset(-480, 0));
    await gesture.up();
    await tester.pumpAndSettle();
    expect(backend.changes, isEmpty);
    for (final index in [1,0]) {
      await tester.drag(find.byType(PageView), const Offset(720,0));
      await tester.pumpAndSettle();
      expect(backend.changes.last, index);
    }
    rebuild(() => pager.update({'request': 1, 'target': 1}, shouldNotify: false));
    await tester.pumpAndSettle();
    expect(backend.changes.last, 1);
    await tester.pumpWidget(const SizedBox());
    backend.dispose();
  });
  testWidgets('Oxygen chat scrolls under its title without shifting other panes',
      (tester) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = const Size(390, 844);
    addTearDown(tester.view.reset);
    final backend = ComposerOfflineBackend();
    final pager = Control.fromMap({
      '_c': 'JimiOxygenSearch',
      '_i': 2000,
      'target': 1,
      'on_change': true,
      'float_assistant_header': true,
      'recent': {'_c': 'Container', '_i': 2001},
      'assistant': {
        '_c': 'ListView',
        '_i': 2002,
        'spacing': 0.0,
        'controls': [
          for (var i = 0; i < 28; i++)
            {
              '_c': 'Container',
              '_i': 2100 + i,
              'height': 40.0,
              '_internals': {'skip_properties': ['height']},
            },
        ],
      },
      'search': {'_c': 'Container', '_i': 2003},
    }, backend);
    await tester.pumpWidget(ChangeNotifierProvider<FletBackend>.value(
      value: backend,
      child: MaterialApp(
        home: MediaQuery(
          data: const MediaQueryData(
            size: Size(390, 844),
            padding: EdgeInsets.only(top: 24, bottom: 20),
          ),
          child: OxygenSearchControl(control: pager),
        ),
      ),
    ));
    await tester.pumpAndSettle();
    final list = find.byType(ListView);
    Finder control(int id) => find.byWidgetPredicate(
      (widget) => widget is ControlWidget && widget.control.id == id,
    );
    expect(tester.getRect(list), const Rect.fromLTWH(0, 0, 390, 844));
    expect(tester.getTopLeft(control(2100)).dy, 80);
    final scroll = tester.state<ScrollableState>(
      find.descendant(of: list, matching: find.byType(Scrollable)),
    ).position;
    final title = find.text('小基米');
    await tester.dragFrom(tester.getCenter(title), const Offset(0, -36));
    await tester.pumpAndSettle();
    expect(scroll.pixels, greaterThan(0));

    // The title's interactive area remains usable over the full-height pager.
    await tester.tap(find.byTooltip('最近对话'));
    await tester.pumpAndSettle();
    expect(backend.changes.last, 0);
    expect(tester.getTopLeft(control(2001)).dy, 80);
    await tester.tap(find.byTooltip('返回小基米'));
    await tester.pumpAndSettle();
    await tester.drag(find.byType(PageView), const Offset(-360, 0));
    await tester.pumpAndSettle();
    expect(backend.changes.last, 2);
    expect(tester.getTopLeft(control(2003)).dy, 80);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
    backend.dispose();
  });
  testWidgets('closed chat upload types disappear; local dictation remains', (tester) async {
    final h = Harness()..audio = false..video = false..files = false;
    await h.mount(tester);
    await tester.tap(plus);
    await tester.pumpAndSettle();
    expect(find.byKey(const ValueKey('attachment-image')), findsOneWidget);
    for (final name in ['audio','file','video']) {
      expect(find.byKey(ValueKey('attachment-$name')), findsNothing);
    }
    await tester.tapAt(const Offset(5,5));
    await tester.pumpAndSettle();
    await tester.longPress(send);
    await tester.pump();
    expect(h.engine.starts, 0);
    await tester.tap(send);
    await tester.pump();
    expect(h.engine.dictation, true);
  });

  testWidgets('Oxygen holds to dictate without sending a voice message', (tester) async {
    final h = Harness()..mode = 'oxygen';
    await h.mount(tester);
    await tester.tap(send);
    await tester.pump();
    expect(h.engine.starts, 0);
    expect(find.byIcon(Icons.keyboard_alt_outlined), findsOneWidget);
    final gesture = await tester.startGesture(tester.getCenter(find.text('按住说话')));
    await tester.pump();
    expect(h.engine.dictation, true);
    await gesture.up();
    await tester.pump();
    expect(h.field.text, '你好世界');
    expect(h.actions.where((e) => e['action'] == 'send' || e['action'] == 'voice'), isEmpty);
    expect(find.byIcon(Icons.send_rounded), findsOneWidget);
  });
  testWidgets('real Flet field keeps caret and Chinese composing after dictation and rebuild', (tester) async {
    final backend = ComposerOfflineBackend();
    final engine = FakeVoiceEngine();
    final actions = <Map<String, dynamic>>[];
    final field = Control.fromMap({
      '_c': 'TextField', '_i': 51, 'value': '',
      'on_change': true, 'on_selection_change': true,
      'selection': {'base_offset': 0, 'extent_offset': 0},
    }, backend);
    late StateSetter rebuild;
    await tester.pumpWidget(ChangeNotifierProvider<FletBackend>.value(
      value: backend,
      child: MaterialApp(home: Scaffold(body: StatefulBuilder(builder: (context, setState) {
        rebuild = setState;
        return ChatComposer(
          sessionKey: 'flet-room:1', voiceIntroSeen: true, voiceEngine: engine,
          textValue: field.getString('value', '')!, onAction: actions.add,
          input: TextFieldControl(control: field),
        );
      }))),
    ));
    await tester.pump();
    await tester.tap(send);
    await tester.pump(); await tester.pump();
    engine.controller.add(const VoiceEvent(VoiceEventKind.partial, text: '你好🙂'));
    await tester.pump();
    expect(field.getString('value'), '你好🙂');
    engine.result = const VoiceResult(text: '你好🙂', path: '', duration: Duration(seconds: 2));
    await tester.tap(send);
    await tester.pump(); await tester.pump();
    expect(actions.single['client_applied'], isTrue);

    await tester.tap(find.byType(TextField));
    const edited = TextEditingValue(text: '你ni好🙂',
      selection: TextSelection.collapsed(offset: 3), composing: TextRange(start: 1, end: 3));
    tester.testTextInput.updateEditingValue(edited);
    await tester.pump();
    rebuild(() {});
    await tester.pump(); await tester.pump();
    final editable = tester.widget<EditableText>(find.byType(EditableText));
    expect(editable.controller.value, edited);
    expect(field.getString('value'), edited.text);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
    backend.dispose();
  });

  testWidgets('moving only the caret cancels a pending recognition result', (tester) async {
    final h = Harness();
    h.engine.pendingStop = Completer<VoiceResult>();
    await h.mount(tester);
    await tester.tap(send);
    await tester.pump(); await tester.pump();
    h.engine.controller.add(const VoiceEvent(VoiceEventKind.partial, text: '你好'));
    await tester.pump();
    await tester.tap(send);
    await tester.pump();
    h.field.selection = const TextSelection.collapsed(offset: 0);
    await tester.pump();
    h.engine.pendingStop!.complete(h.engine.result);
    await tester.pump(); await tester.pump();
    expect(h.field.text, '你好');
    expect(h.field.selection.extentOffset, 0);
    expect(h.actions, isEmpty);
    expect(h.engine.cancels, greaterThanOrEqualTo(1));
  });

  for (final selectionOnly in [false, true]) {
    testWidgets('editing during microphone setup cancels dictation (selection=$selectionOnly)', (tester) async {
      final h = Harness();
      h.mode = 'search';
      h.field.value = const TextEditingValue(text: '原草稿', selection: TextSelection.collapsed(offset: 3));
      h.engine.pendingStart = Completer<void>();
      await h.mount(tester);
      await tester.tap(send);
      await tester.pump(); await tester.pump();
      if (selectionOnly) {
        h.field.selection = const TextSelection.collapsed(offset: 1);
      } else {
        await tester.enterText(find.byKey(const ValueKey('input')), '准备期间修改');
      }
      final expected = h.field.value;
      await tester.pump();
      h.engine.pendingStart!.complete();
      await tester.pump(); await tester.pump();
      h.engine.controller.add(const VoiceEvent(VoiceEventKind.finalText, text: '迟到的识别'));
      await tester.pump();
      expect(h.field.value, expected);
      expect(h.actions, isEmpty);
      expect(h.engine.cancels, greaterThanOrEqualTo(1));
    });
  }

  testWidgets('AI attachment menu has only Plus photos and documents', (
    tester,
  ) async {
    final h = Harness()..mode = 'ai';
    await h.mount(tester);
    await tester.tap(plus);
    await tester.pumpAndSettle();
    expect(find.text('照片'), findsOneWidget);
    expect(find.text('文档'), findsOneWidget);
    expect(find.text('Plus'), findsNWidgets(2));
    expect(find.byKey(const ValueKey('attachment-audio')), findsNothing);
    expect(find.byKey(const ValueKey('attachment-video')), findsNothing);
  });

  testWidgets('AI pending attachment exposes Send without text', (
    tester,
  ) async {
    final h = Harness()
      ..mode = 'ai'
      ..hasAttachments = true;
    await h.mount(tester);
    await tester.tap(send);
    await tester.pump();
    expect(h.actions.single['action'], 'send');
    expect(h.actions.single['text'], '');
    expect(h.engine.starts, 0);
  });

  testWidgets('search always dictates, keeps existing draft and never sends', (
    tester,
  ) async {
    final h = Harness()..mode = 'search';
    h.field.text = '原有搜索';
    await h.mount(tester);
    expect(plus, findsNothing);
    await tester.tap(send);
    await tester.pump();
    expect(h.engine.dictation, true);
    await tester.tap(send);
    await tester.pump();
    expect(h.field.text, contains('原有搜索'));
    expect(h.field.text, contains('你好世界'));
    expect(h.actions.where((event) => event['action'] == 'send'), isEmpty);
  });

  testWidgets('search and AI long hold never records a voice attachment', (
    tester,
  ) async {
    for (final mode in ['search', 'ai']) {
      final h = Harness()..mode = mode;
      await h.mount(tester);
      final press = await tester.startGesture(tester.getCenter(send));
      await tester.pump(const Duration(milliseconds: 300));
      expect(h.engine.starts, 0);
      await press.up();
      await tester.pump();
      expect(h.engine.dictation, true);
      expect(h.actions.where((event) => event['action'] == 'voice'), isEmpty);
      await tester.pumpWidget(const SizedBox());
    }
  });

  void expectNoVoiceWork(Harness h) {
    expect(h.engine.readyChecks, 0);
    expect(h.engine.preparations, 0);
    expect(h.engine.starts, 0);
    expect(h.engine.stops, 0);
    expect(h.engine.cancels, 0);
    expect(h.engine.downloads, 0);
  }

  testWidgets(
    'first tap only explains gestures; acknowledgement requires a fresh tap',
    (tester) async {
      final h = Harness()..voiceIntroSeen = false;
      await h.mount(tester);
      await tester.tap(send);
      await tester.pumpAndSettle();
      expect(find.text('语音使用说明'), findsOneWidget);
      expect(find.text('点按：语音输入，自动转成文字。\n\n长按：录制并发送语音。'), findsOneWidget);
      expectNoVoiceWork(h);
      await tester.tap(find.text('我知道了'));
      await tester.pumpAndSettle();
      expect(find.text('语音使用说明'), findsNothing);
      expect(h.actions.single, {
        'action': 'voice_intro_ack',
        'session_key': h.session,
      });
      expectNoVoiceWork(h);
      // The parent can still echo the pre-acknowledgement state for one frame.
      h.refresh(() {});
      await tester.pump();
      await tester.tap(send);
      await tester.pump();
      expect(h.engine.starts, 1);
      expect(h.engine.dictation, true);
      expect(find.text('语音使用说明'), findsNothing);
    },
  );

  testWidgets(
    'first hold only explains gestures and releasing cannot start recording',
    (tester) async {
      final h = Harness()..voiceIntroSeen = false;
      await h.mount(tester);
      final press = await tester.startGesture(tester.getCenter(send));
      await tester.pump(const Duration(milliseconds: 221));
      await tester.pumpAndSettle();
      expect(find.text('语音使用说明'), findsOneWidget);
      expectNoVoiceWork(h);
      await tester.tap(find.text('我知道了'));
      await tester.pumpAndSettle();
      await press.up();
      await tester.pump(const Duration(seconds: 1));
      expectNoVoiceWork(h);
      final next = await tester.startGesture(tester.getCenter(send));
      await tester.pump(const Duration(milliseconds: 221));
      await tester.pump();
      expect(h.engine.starts, 1);
      expect(h.engine.dictation, false);
      await next.cancel();
      await tester.pump();
    },
  );

  testWidgets(
    'back dismissal does not acknowledge; the next attempt explains again',
    (tester) async {
      final h = Harness()..voiceIntroSeen = false;
      await h.mount(tester);
      await tester.tap(send);
      await tester.pumpAndSettle();
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(h.actions, isEmpty);
      expectNoVoiceWork(h);
      await tester.tap(send);
      await tester.pumpAndSettle();
      expect(find.text('语音使用说明'), findsOneWidget);
      expectNoVoiceWork(h);
    },
  );

  testWidgets(
    'room change dismisses an unacknowledged tutorial without voice work',
    (tester) async {
      final h = Harness()..voiceIntroSeen = false;
      await h.mount(tester);
      await tester.tap(send);
      await tester.pumpAndSettle();
      h.refresh(() => h.session = 'room-b:2');
      await tester.pumpAndSettle();
      expect(find.text('语音使用说明'), findsNothing);
      expect(h.actions, isEmpty);
      expectNoVoiceWork(h);
      await tester.tap(send);
      await tester.pumpAndSettle();
      expect(find.text('语音使用说明'), findsOneWidget);
      expectNoVoiceWork(h);
    },
  );

  testWidgets(
    'native field changes icon immediately and sends exact current text',
    (tester) async {
      final h = Harness();
      await h.mount(tester);
      expect(find.byIcon(Icons.mic_none_rounded), findsOneWidget);
      await tester.enterText(find.byKey(const ValueKey('input')), '你好');
      await tester.pump();
      expect(find.byIcon(Icons.send_rounded), findsOneWidget);
      await tester.tap(send);
      await tester.pump();
      expect(h.actions.single, {
        'action': 'send',
        'session_key': 'room-a:1',
        'text': '你好',
      });
      expect(h.engine.starts, 0);
      h.field.clear();
      await tester.pump();
      expect(find.byIcon(Icons.mic_none_rounded), findsOneWidget);
    },
  );

  testWidgets(
    'plus rotates counterclockwise, reverses and keeps four hit targets separate',
    (tester) async {
      final h = Harness();
      await h.mount(tester);
      final original = tester.getRect(plus);
      await tester.tap(plus);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 110));
      expect(rotation(tester), lessThan(0));
      expect(rotation(tester), greaterThan(-math.pi / 4));
      await tester.pump(const Duration(milliseconds: 120));
      expect(rotation(tester), closeTo(-math.pi / 4, .001));
      expect(tester.getRect(plus), original);
      final rects = <Rect>[];
      for (final name in ['image', 'file', 'audio', 'video']) {
        rects.add(tester.getRect(find.byKey(ValueKey('attachment-$name'))));
      }
      for (var i = 0; i < rects.length; i++) {
        expect(rects[i].bottom, lessThan(original.top));
        for (var j = i + 1; j < rects.length; j++) {
          expect(rects[i].overlaps(rects[j]), false);
        }
      }
      await tester.tapAt(const Offset(10, 10));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 110));
      expect(rotation(tester), greaterThan(-math.pi / 4));
      await tester.pump(const Duration(milliseconds: 120));
      expect(rotation(tester), closeTo(0, .001));
      expect(find.text('图片'), findsNothing);
    },
  );

  testWidgets(
    'attachment selection emits once; disabled image option is absent',
    (tester) async {
      final h = Harness();
      h.images = false;
      await h.mount(tester);
      await tester.tap(plus);
      await tester.pumpAndSettle();
      expect(find.text('图片'), findsNothing);
      await tester.tap(find.byKey(const ValueKey('attachment-video')));
      await tester.pumpAndSettle();
      expect(h.actions.single['action'], 'video');
      expect(find.text('视频'), findsNothing);
    },
  );

  testWidgets('tap starts dictation, next tap inserts, third tap sends', (
    tester,
  ) async {
    final h = Harness();
    await h.mount(tester);
    await tester.tap(send);
    await tester.pump();
    await tester.pump();
    expect(h.engine.starts, 1);
    expect(h.engine.dictation, true);
    expect(h.actions, isEmpty);
    h.engine.controller.add(
      const VoiceEvent(VoiceEventKind.partial, text: '你好'),
    );
    await tester.pump();
    expect(h.field.text, '你好');
    await tester.tap(send);
    await tester.pump();
    await tester.pump();
    expect(h.actions.map((a) => a['action']), ['text']);
    expect(h.field.text, '你好世界');
    expect(find.byIcon(Icons.send_rounded), findsOneWidget);
    await tester.tap(send);
    await tester.pump();
    expect(h.actions.last['action'], 'send');
    expect(h.actions.last['text'], '你好世界');
  });

  testWidgets('hold threshold starts voice, release sends once', (
    tester,
  ) async {
    final h = Harness();
    h.engine.result = const VoiceResult(
      text: '语音',
      path: 'private-recording.wav',
      duration: Duration(seconds: 2),
    );
    await h.mount(tester);
    final gesture = await tester.startGesture(tester.getCenter(send));
    await tester.pump(const Duration(milliseconds: 219));
    expect(h.engine.starts, 0);
    await tester.pump(const Duration(milliseconds: 2));
    await tester.pump();
    expect(h.engine.dictation, false);
    expect(find.byKey(const ValueKey('recording-wave')), findsOneWidget);
    await gesture.up();
    await tester.pump();
    await tester.pump();
    expect(h.actions.single['action'], 'voice');
    expect(h.actions.single['duration_ms'], 2000);
    expect(find.byKey(const ValueKey('recording-wave')), findsNothing);
  });

  testWidgets('sliding upper left cancels without sending or transcribing', (
    tester,
  ) async {
    final h = Harness();
    await h.mount(tester);
    final origin = tester.getCenter(send);
    final gesture = await tester.startGesture(origin);
    await tester.pump(const Duration(milliseconds: 230));
    await tester.pump();
    await gesture.moveTo(Offset(100, origin.dy - 120));
    await tester.pump();
    expect(find.text('松开取消'), findsOneWidget);
    await gesture.up();
    await tester.pump();
    expect(h.engine.cancels, 1);
    expect(h.engine.stops, 0);
    expect(h.actions, isEmpty);
  });

  testWidgets('sliding upper right converts to editable text without sending', (
    tester,
  ) async {
    final h = Harness();
    await h.mount(tester);
    final origin = tester.getCenter(send);
    final gesture = await tester.startGesture(origin);
    await tester.pump(const Duration(milliseconds: 230));
    await tester.pump();
    await gesture.moveTo(Offset(origin.dx, origin.dy - 120));
    await tester.pump();
    expect(find.text('松开转文字'), findsOneWidget);
    await gesture.up();
    await tester.pump();
    await tester.pump();
    expect(h.actions.single['action'], 'text');
    expect(h.field.text, '你好世界');
  });

  testWidgets('empty recognition never emits empty text or send', (
    tester,
  ) async {
    final h = Harness();
    h.engine.result = const VoiceResult(
      text: '',
      path: '',
      duration: Duration(seconds: 1),
    );
    await h.mount(tester);
    await tester.tap(send);
    await tester.pump();
    await tester.pump();
    await tester.tap(send);
    await tester.pump();
    await tester.pump();
    expect(h.actions.single['action'], 'error');
    expect(h.field.text, '');
    expect(find.byIcon(Icons.mic_none_rounded), findsOneWidget);
  });

  testWidgets(
    'silent model setup never resumes a released hold',
    (tester) async {
      final h = Harness();
      h.engine.ready = false;
      h.engine.pendingPreparation = Completer<void>();
      await h.mount(tester);
      final gesture = await tester.startGesture(tester.getCenter(send));
      await tester.pump(const Duration(milliseconds: 230));
      await tester.pump();
      await gesture.up();
      await tester.pump(const Duration(milliseconds: 300));
      expect(find.text('准备离线语音'), findsNothing);
      expect(h.engine.downloads, 1);
      h.engine.pendingPreparation!.complete();
      await tester.pump();
      await tester.pump();
      expect(h.engine.downloads, 1);
      expect(h.engine.starts, 0);
      expect(h.actions.every((action) => action['action'] == 'info'), isTrue);
    },
  );

  testWidgets('permission denial returns to microphone and reports error', (
    tester,
  ) async {
    final h = Harness();
    h.engine.denyPermission = true;
    await h.mount(tester);
    await tester.tap(send);
    await tester.pump();
    await tester.pump();
    expect(h.actions.single['message'], '请允许使用麦克风');
    expect(find.byIcon(Icons.mic_none_rounded), findsOneWidget);
  });

  testWidgets(
    'changing rooms during silent model setup never starts the microphone',
    (tester) async {
      final h = Harness();
      h.engine.ready = false;
      h.engine.pendingPreparation = Completer<void>();
      await h.mount(tester);
      await tester.tap(send);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expect(find.text('准备离线语音'), findsNothing);
      h.refresh(() => h.session = 'room-b:2');
      await tester.pump();
      h.engine.pendingPreparation!.complete();
      await tester.pump();
      await tester.pump();
      expect(find.text('准备离线语音'), findsNothing);
      expect(tester.takeException(), isNull);
      expect(h.engine.downloads, 1);
      expect(h.engine.starts, 0);
      expect(h.actions.length, 1);
      expect(h.actions.single['action'], 'info');
      expect(h.actions.single['message'], '正在准备离线语音模型…');
    },
  );

  testWidgets('release during delayed start cancels rather than sending', (
    tester,
  ) async {
    final h = Harness();
    h.engine.pendingStart = Completer<void>();
    await h.mount(tester);
    final gesture = await tester.startGesture(tester.getCenter(send));
    await tester.pump(const Duration(milliseconds: 230));
    await tester.pump();
    await gesture.up();
    h.engine.pendingStart!.complete();
    await tester.pump();
    await tester.pump();
    expect(h.engine.cancels, 1);
    expect(h.actions, isEmpty);
    expect(find.byKey(const ValueKey('recording-wave')), findsNothing);
  });

  testWidgets('session changes invalidate an in-flight recognition result', (
    tester,
  ) async {
    final h = Harness();
    h.engine.pendingStop = Completer<VoiceResult>();
    await h.mount(tester);
    await tester.tap(send);
    await tester.pump();
    await tester.pump();
    await tester.tap(send);
    await tester.pump();
    h.refresh(() => h.session = 'room-b:2');
    await tester.pump();
    h.engine.pendingStop!.complete(h.engine.result);
    await tester.pump();
    await tester.pump();
    expect(h.actions, isEmpty);
    expect(h.field.text, '');
  });

  testWidgets(
    'manual edit during final recognition prevents a late overwrite',
    (tester) async {
      final h = Harness();
      h.engine.pendingStop = Completer<VoiceResult>();
      await h.mount(tester);
      await tester.tap(send);
      await tester.pump();
      await tester.pump();
      await tester.tap(send);
      await tester.pump();
      await tester.enterText(find.byKey(const ValueKey('input')), '我的修正');
      await tester.pump();
      h.engine.pendingStop!.complete(h.engine.result);
      await tester.pump();
      await tester.pump();
      expect(h.field.text, '我的修正');
      expect(h.actions, isEmpty);
    },
  );

  testWidgets('slide during delayed microphone startup retains cancel intent', (
    tester,
  ) async {
    final h = Harness();
    h.engine.pendingStart = Completer<void>();
    await h.mount(tester);
    final origin = tester.getCenter(send);
    final gesture = await tester.startGesture(origin);
    await tester.pump(const Duration(milliseconds: 230));
    await tester.pump();
    await gesture.moveTo(Offset(100, origin.dy - 120));
    h.engine.pendingStart!.complete();
    await tester.pump();
    await tester.pump();
    expect(find.text('松开取消'), findsOneWidget);
    await gesture.up();
    await tester.pump();
    expect(h.engine.cancels, 1);
    expect(h.actions, isEmpty);
  });

  testWidgets(
    'narrow group composer and keyboard-to-landscape recording fit viewport',
    (tester) async {
      tester.view.physicalSize = const Size(320, 640);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      addTearDown(tester.view.resetViewInsets);
      final h = Harness();
      h.mention = true;
      h.textScale = 2;
      await h.mount(tester);
      tester.view.viewInsets = const FakeViewPadding(bottom: 280);
      await tester.pump();
      final gesture = await tester.startGesture(tester.getCenter(send));
      await tester.pump(const Duration(milliseconds: 230));
      await tester.pump();
      expect(find.byKey(const ValueKey('recording-wave')), findsOneWidget);
      expect(tester.takeException(), isNull);
      tester.view.resetViewInsets();
      tester.view.physicalSize = const Size(640, 320);
      await tester.pump();
      await tester.pump();
      expect(tester.takeException(), isNull);
      final wave = tester.getRect(find.byKey(const ValueKey('recording-wave')));
      expect(wave.top, greaterThanOrEqualTo(0));
      expect(wave.bottom, lessThanOrEqualTo(320));
      await gesture.cancel();
      await tester.pump();
    },
  );

  testWidgets('inactive chat removes menu and recording overlay', (
    tester,
  ) async {
    final h = Harness();
    await h.mount(tester);
    await tester.tap(plus);
    await tester.pumpAndSettle();
    h.refresh(() => h.active = false);
    await tester.pump();
    await tester.pump();
    expect(find.text('文件'), findsNothing);
    h.refresh(() => h.active = true);
    await tester.pump();
    final gesture = await tester.startGesture(tester.getCenter(send));
    await tester.pump(const Duration(milliseconds: 230));
    await tester.pump();
    h.refresh(() => h.active = false);
    await tester.pump();
    await tester.pump();
    expect(find.byKey(const ValueKey('recording-wave')), findsNothing);
    await gesture.up();
    expect(h.actions, isEmpty);
  });

  testWidgets('60 second limit stops and releases overlay exactly once', (
    tester,
  ) async {
    final h = Harness();
    h.engine.result = const VoiceResult(
      text: '语音',
      path: 'private-limit.wav',
      duration: Duration(seconds: 60),
    );
    await h.mount(tester);
    final gesture = await tester.startGesture(tester.getCenter(send));
    await tester.pump(const Duration(milliseconds: 230));
    await tester.pump();
    h.engine.controller.add(const VoiceEvent(VoiceEventKind.limit));
    await tester.pump();
    await tester.pump();
    await gesture.up();
    await tester.pump();
    expect(h.engine.stops, 1);
    expect(h.actions.single['action'], 'voice');
    expect(find.byKey(const ValueKey('recording-wave')), findsNothing);
  });

  testWidgets('typing during dictation cancels and retains manual correction', (
    tester,
  ) async {
    final h = Harness();
    await h.mount(tester);
    await tester.tap(send);
    await tester.pump();
    await tester.pump();
    h.engine.controller.add(
      const VoiceEvent(VoiceEventKind.partial, text: '识别草稿'),
    );
    await tester.pump();
    expect(h.field.text, '识别草稿');
    await tester.enterText(find.byKey(const ValueKey('input')), '手动修改');
    await tester.pump();
    h.engine.controller.add(
      const VoiceEvent(VoiceEventKind.finalText, text: '过期结果'),
    );
    await tester.pump();
    expect(h.engine.cancels, 1);
    expect(h.field.text, '手动修改');
    expect(find.byIcon(Icons.send_rounded), findsOneWidget);
    expect(h.actions.where((a) => a['action'] == 'send'), isEmpty);
  });

  testWidgets('transcribe-only recording deletes its temporary audio', (
    tester,
  ) async {
    final h = Harness();
    final directory = Directory(
      '${Directory.current.path}/.dart_tool/chat-composer-test',
    );
    await tester.runAsync(() async {
      await directory.create(recursive: true);
    });
    final file = File('${directory.path}/discard.wav');
    await tester.runAsync(() async {
      await file.writeAsBytes([1, 2, 3]);
    });
    h.engine.result = VoiceResult(
      text: '保留文字',
      path: file.path,
      duration: const Duration(seconds: 2),
    );
    await h.mount(tester);
    final origin = tester.getCenter(send);
    final gesture = await tester.startGesture(origin);
    await tester.pump(const Duration(milliseconds: 230));
    await tester.pump();
    await gesture.moveTo(Offset(origin.dx, origin.dy - 120));
    await gesture.up();
    await tester.pump();
    await tester.runAsync(() async {
      await Future<void>.delayed(const Duration(milliseconds: 20));
    });
    await tester.pump();
    expect(await tester.runAsync(file.exists), false);
    expect(h.actions.single['action'], 'text');
  });

  testWidgets(
    'backgrounding cancels microphone and removes recording overlay',
    (tester) async {
      final h = Harness();
      await h.mount(tester);
      final gesture = await tester.startGesture(tester.getCenter(send));
      await tester.pump(const Duration(milliseconds: 230));
      await tester.pump();
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      await tester.pump();
      await tester.pump();
      expect(h.engine.cancels, 1);
      expect(find.byKey(const ValueKey('recording-wave')), findsNothing);
      await gesture.up();
      expect(h.actions, isEmpty);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    },
  );

  testWidgets(
    'export isolated composer preview',
    (tester) async {
      const output = String.fromEnvironment('JIMI_PREVIEW_DIR');
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final oldShadows = debugDisableShadows;
      debugDisableShadows = false;
      addTearDown(() => debugDisableShadows = oldShadows);
      final preferredFont = File('C:/Windows/Fonts/NotoSansSC-VF.ttf');
      final fontFile = preferredFont.existsSync()
          ? preferredFont
          : File('C:/Windows/Fonts/msyh.ttc');
      await tester.runAsync(() async {
        if (await fontFile.exists()) {
          final loader = FontLoader('PreviewChinese');
          loader.addFont(
            Future.value(ByteData.sublistView(await fontFile.readAsBytes())),
          );
          await loader.load();
        }
        const iconPath = String.fromEnvironment('JIMI_ICON_FONT');
        if (iconPath.isNotEmpty) {
          final loader = FontLoader('MaterialIcons');
          loader.addFont(
            Future.value(
              ByteData.sublistView(await File(iconPath).readAsBytes()),
            ),
          );
          await loader.load();
        }
        await Directory(output).create(recursive: true);
      });
      final engine = FakeVoiceEngine();
      final field = TextEditingController();
      final actions = <Map<String, dynamic>>[];
      addTearDown(field.dispose);
      final capture = GlobalKey();
      await tester.pumpWidget(
        RepaintBoundary(
          key: capture,
          child: MaterialApp(
            debugShowCheckedModeBanner: false,
            theme: ThemeData(
              colorSchemeSeed: const Color(0xff2563eb),
              fontFamily: 'PreviewChinese',
              scaffoldBackgroundColor: const Color(0xfff5f7fb),
            ),
            home: Scaffold(
              appBar: AppBar(
                backgroundColor: Colors.white,
                title: const Text('聊天组件预览'),
                leading: const Icon(Icons.arrow_back_ios_new_rounded),
              ),
              body: Column(
                children: [
                  Expanded(
                    child: ListView(
                      padding: const EdgeInsets.all(20),
                      children: [
                        const Center(
                          child: Text(
                            '模拟聊天 · 仅预览输入组件',
                            style: TextStyle(color: Colors.grey, fontSize: 12),
                          ),
                        ),
                        const SizedBox(height: 28),
                        Align(
                          alignment: Alignment.centerLeft,
                          child: Container(
                            padding: const EdgeInsets.all(16),
                            decoration: BoxDecoration(
                              color: Colors.white,
                              borderRadius: BorderRadius.circular(18),
                            ),
                            child: const Text('附件和语音都在这里。'),
                          ),
                        ),
                      ],
                    ),
                  ),
                  Padding(
                    padding: const EdgeInsets.fromLTRB(12, 0, 12, 24),
                    child: Container(
                      decoration: BoxDecoration(
                        color: Colors.white,
                        borderRadius: BorderRadius.circular(30),
                      ),
                      padding: const EdgeInsets.fromLTRB(14, 6, 6, 6),
                      child: ChatComposer(
                        sessionKey: 'preview',
                        voiceIntroSeen: false,
                        onAction: actions.add,
                        voiceEngine: engine,
                        input: TextField(
                          controller: field,
                          decoration: const InputDecoration(
                            border: InputBorder.none,
                            hintText: '发一条消息…',
                          ),
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();
      Future<void> save(String name) async {
        final boundary =
            capture.currentContext!.findRenderObject()!
                as RenderRepaintBoundary;
        await tester.runAsync(() async {
          final image = await boundary.toImage(pixelRatio: 2);
          final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
          await File(
            '$output/$name.png',
          ).writeAsBytes(bytes!.buffer.asUint8List());
          image.dispose();
        });
      }

      await tester.tap(send);
      await tester.pumpAndSettle();
      expect(find.text('语音使用说明'), findsOneWidget);
      expect(engine.starts, 0);
      await save('first-use');
      await tester.tap(find.text('我知道了'));
      await tester.pumpAndSettle();
      expect(engine.starts, 0);
      expect(actions.single['action'], 'voice_intro_ack');

      await tester.tap(plus);
      await tester.pumpAndSettle();
      await save('attachments');
      await tester.tapAt(const Offset(15, 110));
      await tester.pumpAndSettle();

      await tester.tap(send);
      await tester.pump();
      await tester.pump();
      expect(engine.dictation, true);
      engine.controller.add(
        const VoiceEvent(VoiceEventKind.partial, text: '文件已经整理好了'),
      );
      engine.controller.add(const VoiceEvent(VoiceEventKind.level, level: .7));
      await tester.pump(const Duration(milliseconds: 180));
      expect(field.text, '文件已经整理好了');
      await save('dictation');

      engine.result = const VoiceResult(
        text: '文件已经整理好了，发给你。',
        path: '',
        duration: Duration(seconds: 4),
      );
      await tester.tap(send);
      await tester.pumpAndSettle();
      expect(field.text, '文件已经整理好了，发给你。');
      expect(find.byIcon(Icons.send_rounded), findsOneWidget);
      expect(actions.where((action) => action['action'] == 'send'), isEmpty);
      await save('ready-to-send');
      field.clear();
      await tester.pumpAndSettle();

      final origin = tester.getCenter(send);
      final gesture = await tester.startGesture(origin);
      await tester.pump(const Duration(milliseconds: 240));
      await tester.pump();
      engine.controller.add(const VoiceEvent(VoiceEventKind.level, level: .75));
      await tester.pump(const Duration(milliseconds: 100));
      await save('recording');
      await gesture.moveTo(Offset(70, origin.dy - 150));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 200));
      await save('cancel');
      await gesture.moveTo(Offset(310, origin.dy - 150));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 200));
      await save('transcribe');
      await gesture.up();
      await tester.pumpAndSettle();
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump();
      debugDisableShadows = oldShadows;
    },
    skip: const String.fromEnvironment('JIMI_PREVIEW_DIR').isEmpty,
  );
}
