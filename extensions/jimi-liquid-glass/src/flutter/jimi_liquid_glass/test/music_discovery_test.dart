import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/music/life_music.dart';
import 'package:jimi_liquid_glass/src/music/music_library.dart';
import 'package:jimi_liquid_glass/src/music/music_names.dart';
import 'package:jimi_liquid_glass/src/music/music_session.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('jimi/life_music');
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  late MusicSession music;
  late List<MethodCall> calls;
  late Future<Object?> Function(MethodCall) respond;

  setUp(() {
    music = MusicSession('offline-test');
    calls = [];
    respond = (call) async => true;
    messenger.setMockMethodCallHandler(channel, (call) {
      calls.add(call);
      return respond(call);
    });
  });
  tearDown(() {
    music.dispose();
    messenger.setMockMethodCallHandler(channel,null);
  });
  void emit(String kind, Map<String,Object> content) =>
      music.receive({'session':music.id, 'kind':kind, ...content});
  void connected() => emit('provider',{'sources':[
    {'id':'fixture','name':'测试曲库','server':true,'hosts':['audio.invalid'],'count':0}
  ]});
  Future<void> settle(WidgetTester t) async {
    await t.pump();
    await t.pump(const Duration(milliseconds: 420));
    await t.pump();
  }
  Widget app(Widget child) => MaterialApp(home: Scaffold(body:child));

  test('listening requests strip their prefix in the music editor only', () {
    expect(MusicNames.musicWords('我想听《海风》'), '海风');
    expect(MusicNames.musicWords('来一首 测试甲 - 晴日'), '测试甲 晴日');
    expect(MusicNames.songCommand('我想听《海风》'),isNull);
    expect(MusicNames.songCommand('点播歌曲：晴日'),'晴日');
  });

  testWidgets('a failed open can retry in the same session and cannot open twice', (t) async {
    final again = Completer<bool>();
    respond=(c) async {
      if (c.method!='open') return true;
      return calls.where((v)=>v.method=='open').length==1 ? false : again.future;
    };
    music.attach();
    await t.pumpWidget(app(MusicLibrary(music:music)));
    await settle(t);
    expect(music.ready,isFalse);
    await t.tap(find.text('重新连接播放器'));
    await t.pump();
    expect(calls.where((v)=>v.method=='open'),hasLength(2));
    again.complete(true);
    await settle(t);
    expect(music.ready,isTrue);
    expect(music.error,isFalse);
    music.detach();
  });

  testWidgets('a late remote listing does not displace an offline recording', (t) async {
    music.attach();
    final slow = Completer<List<Object>>();
    respond=(c) async => c.method=='providerSearch' ? slow.future : true;
    emit('openCatalog',{'rows':[
      for(final item in ['待联网','离线测试'])
        {'id':item,'title':item,'original':item,'duration':96000,
         'genre':'chillhop','group':'测试','included':item=='离线测试'}
    ]});
    connected();
    LibrarySong? selected;
    await t.pumpWidget(app(MusicMatches(music:music,query:'',play:(s)=>selected=s)));
    await settle(t);
    final before=t.getTopLeft(find.text('离线测试'));
    slow.complete([{'title':'在线测试','artist':'测试者','ref':'ref-1'}]);
    await settle(t);
    expect(t.getTopLeft(find.text('离线测试')),before);
    expect(before.dy,lessThan(t.getTopLeft(find.text('在线测试')).dy));
    await t.tap(find.text('离线测试'));
    expect(selected!.network,isFalse);
    expect(selected!.order,['离线测试']);
    music.detach();
  });

  testWidgets('preconfigured sources search concurrently and keep the matching recording visible', (t) async {
    music.attach();
    respond = (call) async {
      if (call.method != 'providerSearch') return true;
      final args = call.arguments as Map;
      expect(args['ordinary'],isFalse);
      expect(args['query'],'晚风');
      if (args['id']=='au') return [
        {'title':'晚风', 'artist':'演示', 'ref':'song'},
        {'title':'长路', 'artist':'另一首', 'ref':'irrelevant'},
      ];
      return [];
    };
    emit('provider',{'sources':[
      {'id':'au','name':'Audius','audius':true,'ordinary':false,'hosts':[],'count':0},
      {'id':'du','name':'DURU','bundled':true,'script':true,'ordinary':true,'hosts':[],'count':26},
      {'id':'lx','name':'歌单','script':true,'lx':true,'lxBuiltin':true,'hosts':[],'count':1},
    ]});
    LibrarySong? picked;
    await t.pumpWidget(app(MusicMatches(music:music,query:'我想听《晚风》',play:(s)=>picked=s)));
    await settle(t);
    expect(calls.where((c)=>c.method=='providerSearch').map((c)=>c.arguments['id']),
        unorderedEquals(['au','du','lx']));
    expect(find.text('长路'),findsNothing);
    await t.tap(find.text('晚风'));
    expect(picked?.ref,'song');
    expect(music.sources.last.lxBuiltin,isTrue);
    music.detach();
  });

  testWidgets('Chinese vocals are discoverable with a language request in airplane mode', (t) async {
    music.attach();
    emit('openCatalog',{'rows':[
      {'id':'synthetic','title':'测试录音','original':'甲','singer':'甲','genre':'opera',
       'duration':92000,'group':'华语戏曲','included':true,'cached':false},
    ]});
    LibrarySong? picked;
    await t.pumpWidget(app(MusicMatches(music:music,query:'中文歌',play:(s)=>picked=s)));
    await settle(t);
    await t.tap(find.text('测试录音'));
    expect(picked?.network,isFalse);
    expect(picked?.order,['synthetic']);
    expect(calls.any((c)=>c.method=='providerSearch'),isFalse);
    music.detach();
  });

  testWidgets('native LX directory auto searches without a playlist and respects normal search privacy', (t) async {
    music.attach();
    respond = (call) async => call.method == 'providerSearch' ? [
      {'title':'小码头','artist':'示例','ref':'played','seconds':162},
      {'title':'其他歌曲','artist':'示例','ref':'wrong','seconds':182}
    ] : true;
    emit('provider',{'sources':[
      {'id':'lx-native','name':'洛雪 · 酷狗','script':true,'lx':true,
       'lxOnline':true,'lxBuiltin':true,'ordinary':false,'hosts':[],'count':0},
    ]});
    LibrarySong? picked;
    Widget view(String text, bool compact) => app(MusicMatches(music:music,
        query:text,compact:compact,play:(s)=>picked=s));
    await t.pumpWidget(view('小码头',true));
    await settle(t);
    expect(calls.where((c)=>c.method=='providerSearch'),isEmpty);
    await t.pumpWidget(view('小码头',false));
    await settle(t);
    expect(find.text('其他歌曲'),findsNothing);
    await t.tap(find.text('小码头'));
    await t.pump();
    expect(picked!.ref,'played');
    expect(picked!.routes, [['played']]);
    expect(calls.where((c)=>c.method.startsWith('pick')),isEmpty);
    await t.pumpWidget(view('搜歌 小码头',true));
    await settle(t);
    expect(find.text('小码头'),findsOneWidget);
    music.detach();
  });

  testWidgets('a failed provider leaves an explicit folder search available for that title', (t) async {
    music.attach();
    respond=(c) async {
      if (c.method=='providerSearch') throw PlatformException(code:'library');
      if (c.method=='pickFolder') throw PlatformException(code:'folderNoMatch');
      return true;
    };
    connected();
    await t.pumpWidget(app(MusicLibrary(music:music,query:'歌手 《海风》')));
    await settle(t);
    expect(calls.where((v)=>v.method=='pickFolder'),isEmpty);
    expect(find.text('重试'),findsOneWidget);
    await t.tap(find.text('在文件夹中查找并播放'));
    await settle(t);
    final args = calls.singleWhere((c)=>c.method=='pickFolder').arguments as Map;
    expect(args['query'],'歌手 海风');
    expect(music.message,contains('文件名'));
    expect(find.byType(MusicLibrary),findsOneWidget);
    expect(music.playing,isFalse);
    await t.pump(const Duration(seconds: 4));
    music.detach();
  });

  testWidgets('empty search can reach local music while waiting, and retains the query', (t) async {
    music.attach();
    final slow = Completer<List<Object>>();
    respond = (c) async => c.method=='providerSearch' ? slow.future : true;
    connected();
    await t.pumpWidget(app(MusicLibrary(music:music,query:'测试乐曲')));
    await settle(t);
    expect(find.text('在文件夹中查找并播放'),findsOneWidget);
    expect(calls.any((v)=>v.method=='pickFolder'),isFalse);
    slow.complete([]);
    await settle(t);
    expect(find.text('测试乐曲'),findsOneWidget);
    expect(find.text('音乐来源'),findsOneWidget);
    music.detach();
  });

  testWidgets('cancel then retry of the same song ignores the first playback result', (t) async {
    music.attach();
    await t.pump();
    connected();
    final replies = [Completer<bool>(), Completer<bool>()];
    int index = 0;
    respond = (c) async => c.method == 'providerPlay' ? replies[index++].future : true;
    const song = LibrarySong(-2,'','样本','测试',ref:'same');
    final old = music.playSource(song);
    await t.pump();
    expect(music.resolving, 'same');
    music.cancelPreparation();
    final current = music.playSource(song);
    await t.pump();
    expect(calls.where((c)=>c.method=='pause'), hasLength(1));
    replies[0].complete(false);
    await t.pump();
    expect(await old,isFalse);
    expect(music.message,isEmpty);
    expect(music.resolving,'same');
    replies[1].complete(true);
    await t.pump();
    expect(await current,isTrue);
    expect(music.resolving,isEmpty);
    music.detach();
  });

  testWidgets('choosing the current track can still narrow the queue to offline', (t) async {
    music.attach();
    await t.pump();
    emit('openCatalog',{'rows':[
      {'id':'one','title':'测试曲','original':'测试曲','duration':92000,
       'genre':'test','group':'测试','included':true},
    ]});
    emit('track',{'key':'one','title':'测试曲','artist':'示例','index':-1,'album':'测试'});
    final selected = music.playOpen(const LibrarySong(-3,'','测试曲','示例',
        openId:'one',order:['one']));
    await t.pump();
    expect(await selected,isTrue);
    expect(calls.last.method,'chooseOpen');
    expect(calls.last.arguments['network'],isFalse);
    expect(calls.last.arguments['queue'],['one']);
    music.detach();
  });

  testWidgets('explicit music miss can open the dedicated library without querying unapproved sources', (t) async {
    music.attach(playback:false);
    connected();
    await t.pumpWidget(app(LifeMusicView(music:music,query:'搜歌 《小夜灯》')));
    await settle(t);
    expect(calls.any((v)=>v.method=='providerSearch'),isFalse);
    await t.tap(find.text('在音乐中搜索'));
    await settle(t);
    expect(find.byType(MusicLibrary),findsOneWidget);
    expect(calls.where((v)=>v.method=='providerSearch').single.arguments['query'],'小夜灯');
    music.detach();
  });
}
