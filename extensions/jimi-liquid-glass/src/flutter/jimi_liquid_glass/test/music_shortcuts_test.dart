import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/floating_ball.dart';
import 'package:jimi_liquid_glass/src/music/life_music.dart';
import 'package:jimi_liquid_glass/src/music/music_library.dart';
import 'package:jimi_liquid_glass/src/music/music_session.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('jimi/life_music');
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  late MusicSession music;
  late List<String> actions;
  late OverlayEntry entry;
  late GlobalKey<NavigatorState> nav;
  late List<MethodCall> calls;
  late Completer<bool> request;
  setUp(() {
    nav = GlobalKey<NavigatorState>();
    actions = [];
    calls = [];
    request = Completer<bool>();
    music = MusicSession('test');
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      if (call.method == 'choose') return request.future;
      return true;
    });
  });
  tearDown(() {
    if (!request.isCompleted) request.complete(false);
    music.dispose();
    messenger.setMockMethodCallHandler(channel, null);
  });

  Future<void> frame(WidgetTester t) async {
    await t.pump();
    await t.pump(const Duration(milliseconds: 400));
    await t.pump(const Duration(milliseconds: 300));
  }

  Future<void> mount(WidgetTester t, {String query = ''}) async {
    t.view.devicePixelRatio = 1;
    t.view.physicalSize = const Size(390, 808);
    addTearDown(t.view.reset);
    await t.pumpWidget(MaterialApp(navigatorKey: nav, home: Scaffold(
      body: ListView(padding: const EdgeInsets.symmetric(horizontal: 16), children: [
        const SizedBox(height: 453),
        LifeMusicView(music: music, query: query),
        const SizedBox(height: 450),
      ]),
    )));
    entry = OverlayEntry(builder: (_) => Positioned.fill(child: FloatingBallPanel(
      targets: const [{'id':'chat','icon':'chat','label':'聊天'}], dark: false,
      accent: Colors.blue, bottomOffset: 64, onAction: actions.add,
    )));
    nav.currentState!.overlay!.insert(entry);
    await frame(t);
    addTearDown(() {
      if (entry.mounted) entry.remove();
    });
  }

  final orb = find.byIcon(Icons.home_outlined);
  final full = find.byTooltip('收起全屏');
  testWidgets('compact card and the full screen footer keep clear of the floating shortcut', (t) async {
    await mount(t);
    expect(t.getRect(orb).inflate(12).overlaps(t.getRect(find.text('全屏'))), isFalse);
    await t.tap(find.text('全屏'));
    await frame(t);
    expect(full,findsOneWidget);
    expect(orb, findsOneWidget);
    expect(t.getRect(orb).inflate(12).overlaps(t.getRect(find.byTooltip('播放列表'))),isFalse);
    await t.tap(orb);
    await frame(t);
    expect(actions,['return_home']);
    expect(full,findsNothing);
    expect(nav.currentState!.canPop(),isFalse);
    expect(music.closed.value,isFalse);
    expect(calls.where((c)=>c.method=='close'),isEmpty);
  });

  testWidgets('hold and release jumps out of fullscreen, nested music sheet yields space', (t) async {
    await mount(t);
    await t.tap(find.text('全屏'));
    await frame(t);
    await t.tap(find.byTooltip('搜歌'));
    await frame(t);
    expect(orb,findsNothing);
    expect(find.byType(MusicLibrary),findsOneWidget);
    nav.currentState!.pop();
    await frame(t);
    final finger = await t.startGesture(t.getCenter(orb));
    await t.pump(const Duration(milliseconds: 300));
    await t.pump(const Duration(milliseconds: 240));
    await finger.moveTo(t.getCenter(find.byIcon(Icons.chat_bubble_outline_rounded)));
    await finger.up();
    await frame(t);
    expect(actions,['chat']);
    expect(full,findsNothing);
    expect(nav.currentState!.canPop(),isFalse);
  });

  testWidgets('late result cannot push the player back above a shortcut destination', (t) async {
    await mount(t,query:'首曲');
    music.receive({'kind':'library','session':music.id,'index':-1,'tracks':[
      {'label':'首曲','title':'首曲','artist':'示例'},
    ]});
    await frame(t);
    await t.tap(find.text('首曲'));
    await t.pump();
    expect(calls.any((c)=>c.method=='choose'),isTrue);
    await t.tap(orb);
    request.complete(true);
    await frame(t);
    expect(actions,['return_home']);
    expect(full,findsNothing);
  });

  testWidgets('the opening animation grows from the card and shrinks on return', (t) async {
    await mount(t);
    final card = t.getRect(find.byKey(const ValueKey('music-card-swipe')));
    await t.tap(find.text('全屏'));
    await t.pump();
    // Navigator performs its first offstage layout before revealing the route.
    await t.pump();
    final window = find.byKey(const ValueKey('music-expansion-window'));
    expect(t.getRect(window),card);
    await t.pump(const Duration(milliseconds:100));
    final middle=t.getRect(window);
    expect(middle.height,inExclusiveRange(card.height,808));
    expect(middle.top,inExclusiveRange(0,card.top));
    await frame(t);
    expect(t.getRect(window),const Rect.fromLTWH(0,0,390,808));
    await t.tap(full);
    await t.pump();
    await t.pump(const Duration(milliseconds:140));
    expect(t.getRect(window).height,inExclusiveRange(card.height,808));
    await frame(t);
    expect(window,findsNothing);
    expect(calls.where((c)=>c.method=='open'),hasLength(1));
  });

  testWidgets('guard never dismisses an unrelated route', (t) async {
    await mount(t);
    nav.currentState!.push(MaterialPageRoute<void>(builder: (_) =>
      const Scaffold(body: Text('普通页面'))));
    await frame(t);
    await t.tap(orb);
    await frame(t);
    expect(actions,['return_home']);
    expect(find.text('普通页面'),findsOneWidget);
  });
}
