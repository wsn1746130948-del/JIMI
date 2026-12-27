import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flet/flet.dart' show Control, ControlWidget, FletBackend;
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/extension.dart';
import 'package:jimi_liquid_glass/src/liquid_capability_probe.dart';
import 'package:jimi_liquid_glass/src/liquid_surface.dart' show LiquidProgram;
import 'package:jimi_liquid_glass/src/music/glass_light.dart';
import 'package:jimi_liquid_glass/src/music/glass_lyrics.dart';
import 'package:jimi_liquid_glass/src/music/life_music.dart';
import 'package:jimi_liquid_glass/src/music/lyric_catalog.dart';
import 'package:jimi_liquid_glass/src/music/music_deck.dart';
import 'package:jimi_liquid_glass/src/music/music_host.dart';
import 'package:jimi_liquid_glass/src/music/music_library.dart';
import 'package:jimi_liquid_glass/src/music/music_names.dart';
import 'package:jimi_liquid_glass/src/music/music_session.dart';
import 'package:jimi_liquid_glass/src/music/transport.dart';
import 'package:provider/provider.dart';

import 'flet_projection_test.dart' show OfflineBackend;

// Optional render review of the real widget on this machine. No fonts,
// recorded audio or test artwork enter the packaged app.
final _out = Platform.environment['JIMI_MUSIC_PREVIEW'];
final _font = Platform.environment['JIMI_MUSIC_FONT'];
final _icons = Platform.environment['JIMI_MUSIC_ICONS'];
final _coverPath = Platform.environment['JIMI_MUSIC_ART'];

Future<void> _fonts() async {
  for (final entry in {'TestUI': _font, 'MaterialIcons': _icons}.entries) {
    if (_out == null || entry.value == null) continue;
    final loader = FontLoader(entry.key);
    loader.addFont(File(entry.value!).readAsBytes().then((b) => ByteData.sublistView(b)));
    await loader.load();
  }
}

Future<void> _save(WidgetTester tester, String name) async {
  if (_out == null) return;
  final render = tester.renderObject<RenderRepaintBoundary>(find.byKey(const Key('screen')));
  await tester.runAsync(() async {
    final img = await render.toImage(pixelRatio: 2.0);
    final png = await img.toByteData(format: ui.ImageByteFormat.png);
    await File('$_out/$name.png').writeAsBytes(png!.buffer.asUint8List());
    img.dispose();
  });
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('jimi/life_music');
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  final calls = <MethodCall>[];
  late MusicSession s;
  setUpAll(_fonts);
  setUp(() {
    calls.clear();
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      if (call.method == 'pick' || call.method == 'pickLyrics') return null;
      return true;
    });
    s = MusicSession('demo');
  });
  tearDown(() {
    s.dispose();
    messenger.setMockMethodCallHandler(channel, null);
  });

  void event(String kind, Map<String,Object?> data) =>
      s.receive({'kind': kind, 'session': s.id, ...data});

  void sample({bool playing = false}) {
    event('library', {'tracks': [
      {'label': '试听一', 'title': '晴日列车', 'artist': '周末电台'},
      {'label': '试听二', 'title': '去山里', 'artist': '周末电台'},
      {'label': '试听三', 'title': '雾海', 'artist': '录音室'},
      {'label': '试听四', 'title': '小城夜色', 'artist': '录音室'},
    ], 'index': 0});
    event('track', {'key': 'a', 'title': '晴日列车', 'artist': '周末电台',
      'album': '六月', 'tagged': true, 'index': 0});
    event('bound', {'key': 'a', 'lrc': '[00:01]站台的风吹乱了发梢\n[00:03]云把影子留在河岸\n'
      '[00:06]车窗外是晴朗的夏天\n[00:09]山谷里一阵铃响\n[00:13]白色的小屋醒来\n'
      '[00:16]谁正推开那扇门\n[00:21]还有一站就到了'});
    event('progress', {'key': 'a', 'duration': 198000, 'position': 7500,
      'playing': playing, 'seekable': true});
  }

  Widget shell(Widget child) => RepaintBoundary(key: const Key('screen'), child: MaterialApp(
    debugShowCheckedModeBanner: false,
    theme: ThemeData(colorSchemeSeed: const Color(0xff3156b9),
        fontFamily: _font != null ? 'TestUI' : null),
    home: Scaffold(backgroundColor: const Color(0xffedf1fa),
      body: Center(child: Padding(padding: const EdgeInsets.all(16), child: child))),
  ));

  Future<void> mount(WidgetTester tester, Widget child, {Size size = const Size(393, 852)}) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = size;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(shell(child));
    await tester.pump();
  }
  Future<void> settle(WidgetTester tester) async {
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 650));
    await tester.pump();
  }

  Future<void> openShelf(WidgetTester tester) async {
    final catalogPath = Platform.environment['JIMI_OPEN_MUSIC'];
    final fixture = [
      for (final (i, label) in ['末班列车','纸灯听雨','雨中萨克斯','凌晨三点的回声'].indexed)
        {'id':'demo-$i','title':label,'original':['Last Train Home','Paper Lantern Rain',
          'Saxophone in the Rain','3 AM Echoes'][i],'duration':105000,
          'genre':['late-night','asian-lofi','jazzhop','late-night'][i],
          'group':['夜航','东方','爵士','夜航'][i],'included':i<3,'cached':false},
    ];
    var input = <Map>[...fixture];
    if (catalogPath != null) {
      final raw = await tester.runAsync(()=>File(catalogPath).readAsString());
      final songs = (jsonDecode(raw!)['tracks'] as List).cast<Map>();
      input = [for(final song in songs) {
        'id':song['sha'],'title':song['zh'],'original':song['name'],'group':song['group'],
        'genre':song['genre'],'duration':song['ms'],'included':song['asset'],'cached':false,
      }];
      expect(input.length,166);
    }
    event('openCatalog',{'rows':input});
    event('library',{'tracks':[],'index':0,'openFavorites':[]});
    event('track',{'key':input.first['id'],'title':input.first['title'],'artist':'Open Lo-Fi · Last Train Home',
      'index':-1,'album':'夜航','tagged':false});
    event('progress',{'key':s.key,'duration':input.first['duration'],'position':0,'playing':false,'seekable':true});
    for (int n=0;n<18;n++) {await tester.pump(const Duration(milliseconds:62));}
  }

  const audio = {'id':'au','name':'Audius','ordinary':false,'audius':true,'script':false,
    'count':0,'hosts':['api.audius.co']};
  const localSource = {'id':'one','name':'我的音乐库','ordinary':true,'script':false,
    'count':3,'hosts':['library.example.invalid']};
  const peer = {'id':'peer','name':'朋友的歌单','ordinary':true,'script':false,'count':4,
    'hosts':['peer.example.invalid']};
  const entry = {'ref':'demo-1','title':'纸飞机','artist':'测试歌手','identity':'demo-track',
    'seconds':198,'album':'单曲'};
  final another = {...entry,'seconds':199,'ref':'demo-2'};

  const lx = {'id':'lx','name':'自有曲库','script':true,'lx':true,
    'ordinary':false,'hosts':['library.example.invalid'],'count':0};
  testWidgets('LX needs a paired playlist and separate approval before the script runs', (tester) async {
    final paired={...lx,'count':13};
    messenger.setMockMethodCallHandler(channel,(call) async {
      calls.add(call);
      if (call.method=='pickProvider') return lx;
      if (call.method=='pickLxPlaylist') return paired;
      if (call.method=='providerChange') event('provider',{'sources':[paired]});
      if (call.method=='providerSearch') fail('no query was permitted');
      return true;
    });
    s.attach(playback:false);
    await mount(tester,Builder(builder:(ctx)=>TextButton(
      onPressed:()=>importMusicSource(ctx,s),child:const Text('选择测试文件'))));
    await settle(tester);
    await tester.tap(find.text('选择测试文件'));
    await settle(tester);
    expect(find.text('选择洛雪歌单'),findsOneWidget);
    expect(calls.where((v)=>v.method=='providerChange'),isEmpty);
    await tester.tap(find.text('选择歌单'));
    await settle(tester);
    expect(find.textContaining('歌单中有 13 条曲目'),findsOneWidget);
    expect(find.textContaining('library.example.invalid'),findsOneWidget);
    expect(calls.where((v)=>v.method=='providerChange'),isEmpty);
    await tester.tap(find.text('导入'));
    await settle(tester);
    expect(s.sources.single.lx,isTrue);
    expect(s.sources.single.ordinary,isFalse);
    expect(await s.sourceSongs('不公开',ordinary:true),isEmpty);
    expect(s.sources.single.count,13);
    expect(calls.singleWhere((v)=>v.method=='pickLxPlaylist').arguments['id'],'lx');
    await tester.pump(const Duration(seconds:3));
    expect(s.message,isEmpty);
    s.detach();
  });

  testWidgets('LX verified recordings appear once and manual search bypasses stale results', (tester) async {
    var requests=0;
    LibrarySong? hit;
    messenger.setMockMethodCallHandler(channel,(call) async {
      calls.add(call);
      if (call.method=='providerSearch') {
        requests++;
        if (requests==1) return [];
        return [{'title':'纸飞机','artist':'测试歌手','ref':'safe-id','seconds':198,'releaseKey':'same-audio'}];
      }
      return true;
    });
    s.attach(playback:false);
    Widget matches(int submit)=>MusicMatches(music:s,query:'纸飞机',submit:submit,play:(v)=>hit=v);
    await mount(tester,matches(0));
    event('openCatalog',{'rows':[
      {'id':'same-audio','title':'纸飞机','original':'测试歌手','singer':'测试歌手','album':'合成',
       'group':'人声','genre':'test','duration':198000,'included':false,'cached':false},
    ]});
    event('provider',{'sources':[lx]});
    await settle(tester);
    expect(s.sources.single.lx,isTrue);
    expect(requests,1,reason:calls.toString());
    final sent=calls.singleWhere((v)=>v.method=='providerSearch').arguments;
    expect(sent['ordinary'],false);
    expect(sent['details'],true);
    expect(find.text('纸飞机'),findsOneWidget);
    await tester.pumpWidget(shell(matches(1)));
    await settle(tester);
    expect(requests,2);
    expect(find.text('纸飞机'),findsOneWidget);
    expect(find.textContaining('自有曲库'),findsOneWidget);
    await tester.tap(find.text('纸飞机'));
    expect(hit?.ref,'safe-id');
    expect(hit?.routes,[['safe-id']]);
    s.detach();
  });

  testWidgets('LX two-file picker requires one final confirmation, cancellation does not install', (tester) async {
    messenger.setMockMethodCallHandler(channel,(call) async {
      calls.add(call);
      if (call.method=='pickProvider') return {...lx,'count':13};
      return true;
    });
    s.attach(playback:false);
    await mount(tester,Builder(builder:(ctx)=>TextButton(
      onPressed:()=>importMusicSource(ctx,s),child:const Text('选择两个文件'))));
    await settle(tester);
    await tester.tap(find.text('选择两个文件'));
    await settle(tester);
    expect(find.textContaining('歌单中有 13 条曲目'),findsOneWidget);
    expect(find.text('选择洛雪歌单'),findsNothing);
    await tester.tap(find.text('取消'));
    await settle(tester);
    expect(calls.where((v)=>v.method=='pickLxPlaylist'||v.method=='providerChange'),isEmpty);
    expect(calls.where((v)=>v.method=='forgetCandidate'),hasLength(1));
    expect(s.sources,isEmpty);
    s.detach();
  });

  testWidgets('LX delegation is opt-in and does not count as JIMI starting playback', (tester) async {
    s.attach(playback:false);
    await mount(tester,MusicMatches(music:s,query:'晚风 A + B',play:(_)=>fail('not a track')));
    await settle(tester);
    event('lxPlayer',{});
    await settle(tester);
    expect(calls.where((c)=>c.method=='playOnLx'),isEmpty);
    await tester.tap(find.text('在洛雪音乐中点播'));
    await settle(tester);
    expect(calls.singleWhere((c)=>c.method=='playOnLx').arguments,{'query':'晚风 A + B','session':s.id});
    expect(s.playing,isFalse);
    s.detach();
  });

  testWidgets('the vocal filter surfaces actual songs, cleared search keeps the filter', (tester) async {
    s.attach(playback:false);
    await mount(tester,MusicLibrary(music:s));
    await settle(tester);
    final samples=await tester.runAsync(() => File('android/src/main/assets/jimi_music/open-vocals.json').readAsString());
    final rows=(jsonDecode(samples!)['tracks'] as List).cast<Map>();
    event('openCatalog',{'rows':[
      {'id':'demo','title':'配乐测试','original':'Example','duration':112000,
        'genre':'late-night','group':'夜航','included':true,'cached':false},
      for(final item in rows)
        {'id':item['sha'],'title':item['title'],'original':item['artist'],'singer':item['artist'],
         'album':item['album'],'duration':item['ms'],'genre':item['genre'],
         'group':item['genre']=='opera'?'华语戏曲':'独立人声','included':false,'cached':false},
    ]});
    await settle(tester);
    await tester.tap(find.widgetWithText(ChoiceChip,'人声'));
    await settle(tester);
    expect(calls.where((m)=>m.method=='openMusicSite'),isEmpty);
    await tester.ensureVisible(find.widgetWithText(ActionChip,'更多歌曲'));
    await tester.tap(find.widgetWithText(ActionChip,'更多歌曲'));
    await settle(tester);
    final launch=calls.singleWhere((m)=>m.method=='openMusicSite');
    expect((launch.arguments as Map).keys,['session']);
    expect(find.text('配乐测试'),findsNothing);
    expect(find.text('奇冤报'),findsOneWidget);
    expect(find.text('Engine Jim'),findsOneWidget);
    await _save(tester,'open-vocals');
    await tester.enterText(find.byType(TextField),'三娘教子 孙菊仙');
    await settle(tester);
    expect(find.text('三娘教子'),findsOneWidget);
    expect(find.text('Engine Jim'),findsNothing);
    await _save(tester,'chinese-search');
    await tester.tap(find.byTooltip('清除'));
    await settle(tester);
    expect(find.text('配乐测试'),findsNothing);
    expect(find.text('Engine Jim'),findsOneWidget);
    s.detach();
  });

  testWidgets('vocal catalogue rows play via the verified track handle and keep the singer', (tester) async {
    s.attach(playback:false);
    LibrarySong? chosen;
    await mount(tester,MusicMatches(music:s,query:'孟小冬 奇冤报',play:(v)=>chosen=v));
    await settle(tester);
    event('openCatalog',{'rows':[
      {'id':'test-vocal','title':'奇冤报','original':'孟小冬','singer':'孟小冬','album':'1920 年录音',
        'group':'华语戏曲','genre':'opera','duration':157453,'included':false,'cached':false},
    ]});
    await settle(tester);
    expect(find.text('奇冤报'),findsOneWidget);
    expect(s.collection['test-vocal']!.matches('轻音乐'),isFalse);
    await tester.tap(find.text('奇冤报'));
    expect(chosen?.artist,'孟小冬');
    expect(chosen?.order,['test-vocal']);
    expect(chosen?.network,isTrue);
    expect(chosen?.openId,'test-vocal');
    event('track',{'key':'test-vocal','index':-1,'title':'奇冤报','artist':'孟小冬',
      'album':'1920 年录音','seconds':157,'tagged':true,'publicTrack':true});
    event('embedded',{'key':'test-vocal','lrc':'[00:03.00]测试句\n[00:05.10]'});
    event('bound',{'key':'test-vocal','lrc':''});
    expect(s.lyrics.cues.first.atMs,3000);
    expect(s.lyricStatus,'歌曲内嵌歌词');
    event('bound',{'key':'test-vocal','lrc':'[00:03.15]手动标记'});
    expect(s.lyrics.cues.first.atMs,3150);
    expect(s.lyricStatus,'本地 LRC');
    s.detach();
  });

  testWidgets('handoff is explicit, never in ordinary search, and does not mark the song as playing', (tester) async {
    s.attach(playback:false);
    final action=find.text('用手机音乐应用点播');
    Widget view(bool compact)=>MusicMatches(music:s,query:'测试歌曲 歌手',compact:compact,play:(_)=>fail('no audio'));
    await mount(tester,view(false));
    await settle(tester);
    expect(action,findsNothing);
    event('phonePlayer',{});
    await settle(tester);
    expect(action,findsOneWidget);
    expect(calls.where((v)=>v.method=='playOnPhone'),isEmpty);
    await tester.tap(action);
    await settle(tester);
    final args=calls.singleWhere((v)=>v.method=='playOnPhone').arguments as Map;
    expect(args['query'],'测试歌曲 歌手');
    expect(args.keys,unorderedEquals(['query','session']));
    expect(s.playing,isFalse);
    await tester.pumpWidget(shell(view(true)));
    await settle(tester);
    expect(action,findsNothing);
    expect(await s.pick(folder:true),isTrue);
    expect(calls.where((v)=>v.method=='pickFolder').length,1);
    s.detach();
  });

  testWidgets('a removed online source can be re-enabled without enabling general searches', (tester) async {
    messenger.setMockMethodCallHandler(channel,(call) async {
      calls.add(call);
      if (call.method=='pickAudius') return audio;
      if (call.method=='providerChange') event('provider',{'sources':[audio,localSource]});
      if (call.method=='providerSearch') return call.arguments['id']=='au' ? [entry] : [];
      return true;
    });
    await mount(tester,LifeMusicView(music:s));
    await openShelf(tester);
    event('provider',{'sources':[localSource]});
    await tester.tap(find.text('播放列表'));
    await settle(tester);
    await tester.tap(find.byTooltip('音乐来源'));
    await settle(tester);
    await tester.tap(find.text('Audius 在线音乐'));
    await settle(tester);
    expect(find.text('启用 Audius？'),findsOneWidget);
    expect(calls.where((c)=>c.method=='providerSearch'&&c.arguments['id']=='au'),isEmpty);
    await tester.tap(find.text('取消'));
    await settle(tester);
    expect(calls.last.method,'forgetCandidate');
    await tester.tap(find.text('Audius 在线音乐'));
    await settle(tester);
    await tester.tap(find.text('启用'));
    await settle(tester);
    await settle(tester);
    expect(s.sources.length,2);
    expect(s.primaryMusic?.audius,isTrue);
    expect(find.text('纸飞机'),findsOneWidget);
    expect(calls.where((c)=>c.method=='providerSearch'&&c.arguments['id']=='au'),hasLength(1));
    expect(calls.where((c)=>c.method=='providerSearch'&&c.arguments['id']=='au').first.arguments['query'],'');
    expect(await s.sourceSongs('敏感查询',ordinary:true,from:s.primaryMusic),isEmpty);
    expect(calls.where((c)=>c.method=='providerSearch'&&c.arguments['query']=='敏感查询'),isEmpty);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('merged search is incremental, respects priority, and sends only same-version fallback handles', (tester) async {
    final waiting = Completer<List<Map<String,Object>>>();
    messenger.setMockMethodCallHandler(channel,(call) async {
      calls.add(call);
      if (call.method=='providerSearch') {
        if (call.arguments['id']=='one') return waiting.future;
        if (call.arguments['id']=='peer') return [another];
        fail('private source received ordinary search');
      }
      return true;
    });
    await mount(tester,LifeMusicView(music:s,query:'纸飞机'));
    event('provider',{'sources':[localSource,audio,peer]});
    await settle(tester);
    expect(find.text('纸飞机'),findsOneWidget);
    expect(find.textContaining('朋友的歌单'),findsOneWidget);
    waiting.complete([entry]);
    await tester.pump();
    await tester.pump();
    expect(find.text('纸飞机'),findsOneWidget);
    expect(find.textContaining('2 个来源'),findsOneWidget);
    expect(find.textContaining('我的音乐库'),findsOneWidget);
    expect(calls.where((c)=>c.method=='providerSearch'),hasLength(2));
    await tester.tap(find.text('纸飞机'));
    await settle(tester);
    final args=calls.singleWhere((c)=>c.method=='providerPlay').arguments;
    expect(args,{'session':s.id,'ref':'demo-1','alternatives':['demo-2']});
    expect(find.byTooltip('收起全屏'),findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('one failure does not hide other results and a removed source cannot put rows back', (tester) async {
    final lateResult=Completer<List<Map<String,Object>>>();
    messenger.setMockMethodCallHandler(channel,(call) async {
      calls.add(call);
      if (call.method!='providerSearch') return true;
      if (call.arguments['id']=='one') throw PlatformException(code:'provider');
      if (call.arguments['id']=='late') return lateResult.future;
      return [another];
    });
    await mount(tester,LifeMusicView(music:s,query:'纸飞机'));
    event('provider',{'sources':[localSource,peer,{...peer,'id':'late'}]});
    await settle(tester);
    expect(find.text('纸飞机'),findsOneWidget);
    expect(s.message,isEmpty);
    event('provider',{'sources':[peer]});
    await settle(tester);
    lateResult.complete([{...entry,'title':'过期结果'}]);
    await settle(tester);
    expect(find.text('过期结果'),findsNothing);
    expect(find.text('纸飞机'),findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('music settings change only the targeted source and preserve search consent', (tester) async {
    await mount(tester,LifeMusicView(music:s));
    await openShelf(tester);
    event('provider',{'sources':[audio,localSource,peer]});
    await tester.tap(find.text('全屏'));
    await settle(tester);
    await tester.tap(find.byTooltip('音乐来源'));
    await settle(tester);
    await _save(tester,'multi-sources');
    expect(find.text('首选'),findsOneWidget);
    await tester.tap(find.text('设为首选').first);
    await settle(tester);
    expect(calls.last.method,'providerPrefer');
    expect(calls.last.arguments['id'],'one');
    await tester.tap(find.text('普通搜索也查这个来源').at(1));
    await settle(tester);
    expect(calls.last.arguments,{'session':s.id,'id':'one','ordinary':false});
    await tester.tap(find.byTooltip('移除来源').first);
    await settle(tester);
    expect(find.text('移除「Audius」？'),findsOneWidget);
    await tester.tap(find.text('移除'));
    await settle(tester);
    expect(calls.last.method,'providerRemove');
    expect(calls.last.arguments['id'],'au');
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('a live session alone can approve an extra media host and the dialog gives no grant automatically', (tester) async {
    late MusicSession owner;
    final app=MusicHost(scope:'local-scope',child:Builder(builder:(inner) {
      owner=MusicHost.of(inner,'local-scope')!;
      return LifeMusicView(music:owner);
    }));
    await mount(tester,app);
    await settle(tester);
    owner.receive({'session':owner.id,'kind':'provider','sources':[localSource]});
    Future<dynamic> ask(int id) {
      final result=Completer<dynamic>();
      final msg=channel.codec.encodeMethodCall(MethodCall('musicSite',
          {'source':'one','host':'cdn.example.invalid','session':id}));
      unawaited(messenger.handlePlatformMessage(channel.name,msg,(reply) {
        result.complete(reply==null ? null : channel.codec.decodeEnvelope(reply));
      }));
      return result.future;
    }
    expect(await ask(owner.id+1),isFalse);
    final decision=ask(owner.id);
    await settle(tester);
    expect(find.text('cdn.example.invalid'),findsOneWidget);
    expect(find.text('允许播放'),findsOneWidget);
    await tester.tap(find.text('不允许'));
    await settle(tester);
    expect(await decision,isFalse);
    final yes=ask(owner.id);
    await settle(tester);
    await tester.tap(find.text('允许播放'));
    await settle(tester);
    expect(await yes,isTrue);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
  });

  test('same recording excludes missing length, conflicting identifiers and a second edition', () {
    LibrarySong record(String ref,int seconds,{String identity='studio', String isrc='',String? source}) =>
        LibrarySong(-2,'','纸飞机','测试歌手',ref:ref,sourceId:source??ref,
          seconds:seconds,identity:identity,isrc:isrc);
    final grouped = mergeMusicResults([
      record('one',180,isrc:'ABC'),
      record('two',182,isrc:'ABC'),
      record('three',181,isrc:'XYZ'),
      record('four',0),
      record('five',180,identity:'live'),
      record('six',200),
      record('seven',180,source:'one'),
      record('two',182,isrc:'ABC'),
      record('sameSongDifferentId',180,source:'one',isrc:'ABC'),
    ],'纸飞机');
    expect(grouped,hasLength(6));
    expect(grouped.first.alternatives,['two']);
    expect(grouped.skip(1).every((s)=>s.alternatives.isEmpty),isTrue);
    expect(grouped.first.withQueue(grouped,true).routes,[['one','two'],['seven']]);
  });

  test('title marks, edition priority and duplicate public releases', () {
    expect(MusicNames.searchWords('歌手 - 《测试歌曲》'),'歌手 测试歌曲');
    expect(MusicNames.searchWords('MYTH & ROID'),'MYTH & ROID');
    LibrarySong row(String id,String name,String identity) =>
      LibrarySong(-2,'',name,'歌手',ref:id,sourceId:'album',seconds:180,identity:identity);
    final first=row('a','测试歌曲 (Live)','live');
    final original=row('b','测试歌曲','studio');
    final second=row('c','测试歌曲','studio');
    expect(mergeMusicResults([first,original,second],'测试歌曲').map((s)=>s.ref),['b','a']);
    expect(mergeMusicResults([first,original,second],'测试歌曲 (Live)').first.ref,'a');
  });

  testWidgets('Audius filters unrelated name hits and refuses ordinary lookup without its own opt-in', (tester) async {
    messenger.setMockMethodCallHandler(channel,(call) async {
      calls.add(call);
      if (call.method=='providerSearch') return [
        {...entry,'title':'昨日和风','artist':'示例演唱者'},
        {...entry,'title':'其他歌','artist':'同名歌手'},
        {...entry,'title':'纸飞机','artist':'示例演唱者','ref':'target'},
      ];
      return true;
    });
    await mount(tester,LifeMusicView(music:s));
    event('provider',{'sources':[audio]});
    expect(await s.sourceSongs('纸飞机',ordinary:true),isEmpty);
    expect(calls.where((c)=>c.method=='providerSearch'),isEmpty);
    final results=await s.sourceSongs('纸飞机 示例演唱者',ordinary:false);
    expect(results.single.ref,'target');
    expect(await s.sourceSongs('纸飞机 其他歌手',ordinary:false),isEmpty);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('explicit song command uses the built-in catalogue but never an unapproved plugin', (tester) async {
    final term=ValueNotifier('纸飞机');
    messenger.setMockMethodCallHandler(channel,(call) async {
      calls.add(call);
      if (call.method=='providerSearch') {
        expect(call.arguments['id'],'au');
        expect(call.arguments['query'],'纸飞机');
        expect(call.arguments['ordinary'],false);
        return [entry];
      }
      return true;
    });
    await mount(tester,ValueListenableBuilder<String>(valueListenable:term,builder:(_,v,_) =>
        LifeMusicView(music:s,query:v,empty:const Text('原搜索空状态'))));
    event('provider',{'sources':[audio,{...localSource,'ordinary':false,'script':true}]});
    await settle(tester);
    expect(calls.where((c)=>c.method=='providerSearch'),isEmpty);
    term.value='搜歌：《纸飞机》';
    await settle(tester);
    await tester.pump();
    expect(calls.where((c)=>c.method=='providerSearch'),hasLength(1));
    expect(find.text('纸飞机'),findsOneWidget);
    term.value='纸飞机';
    await settle(tester);
    expect(find.text('纸飞机'),findsNothing);
    expect(find.text('原搜索空状态'),findsOneWidget);
    expect(calls.where((c)=>c.method=='providerSearch'),hasLength(1));
    await tester.pumpWidget(const SizedBox.shrink());
    term.dispose();
  });

  testWidgets('independent lyric provider survives switching the preferred playable source', (tester) async {
    await mount(tester,LifeMusicView(music:s));
    const words={'id':'words','name':'本地词库','lyricsOnly':true,'script':true,'count':0,'hosts':<String>[]};
    event('provider',{'sources':[words,localSource,audio]});
    expect(s.primaryMusic?.id,'one');
    expect(s.lyricProvider?.id,'words');
    expect(s.audioSources,hasLength(2));
    event('provider',{'sources':[audio,words,localSource]});
    expect(s.primaryMusic?.id,'au');
    expect(s.lyricProvider?.id,'words');
    expect(await s.sourceSongs('测试',ordinary:false,from:s.lyricProvider),isEmpty);
    expect(calls.where((c)=>c.method=='providerSearch'),isEmpty);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  // Optional replay from redacted public metadata. Never access a music
  // service, load a cover, or send a streaming URL in a widget test.
  if (Platform.environment['JIMI_CATALOGUE_FIXTURE'] case final String fixture)
    testWidgets('display the public weekly selection and keep partial matches out', (tester) async {
      final json=await tester.runAsync(()=>File(fixture).readAsString());
      final data=jsonDecode(json!) as Map;
      final parsedPath=Platform.environment['JIMI_CATALOGUE_RESULTS'];
      final parsed=parsedPath==null ? null :
          jsonDecode((await tester.runAsync(()=>File(parsedPath).readAsString()))!) as Map;
      messenger.setMockMethodCallHandler(channel,(call) async {
        calls.add(call);
        if (call.method=='providerSearch') {
          final query=call.arguments['query'] as String;
          if (parsed!=null) return parsed[query.isEmpty?'week':query] ?? [];
          final raw = data[query.isEmpty ? 'week' : query]['data'] as List;
          return [for (final row in raw)
            if (row['is_available']==true && row['is_streamable']==true && row['is_stream_gated']==false &&
                row['is_scheduled_release']!=true && row['is_delete']!=true && row['is_unlisted']!=true &&
                row['access']['stream']==true && (row['stream']['url'] as String).isNotEmpty)
            {'title': row['title'],'ref':row['id'],'artist':row['user']['name'],'seconds':row['duration']}];
        }
        return true;
      });
      await mount(tester,LifeMusicView(music:s));
      await openShelf(tester);
      event('provider',{'sources':[audio]});
      await tester.tap(find.text('播放列表'));
      await settle(tester);
      await settle(tester);
      await tester.tap(find.widgetWithText(ChoiceChip,'全部'));
      await settle(tester);
      await settle(tester);
      await _save(tester,'weekly-catalogue');
      expect(await s.sourceSongs('晴天 周杰伦',ordinary:false),isEmpty);
      if (parsed!=null && parsed.containsKey('On My Way')) {
        await tester.enterText(find.byType(TextField),'On My Way');
        await settle(tester);
        await settle(tester);
        expect(find.textContaining('曲目信息'),findsNothing);
        expect(find.text('导入歌单或插件'),findsNothing);
        expect(find.byIcon(Icons.play_circle_outline_rounded),findsWidgets);
        await _save(tester,'playable-search');
        await tester.tap(find.byIcon(Icons.play_circle_outline_rounded).first);
        await settle(tester);
        final ids=(parsed['On My Way'] as List).map((s)=>s['ref']);
        expect(ids,contains(calls.singleWhere((x)=>x.method=='providerPlay').arguments['ref']));
      }
      await tester.pumpWidget(const SizedBox.shrink());
    });

  testWidgets('fresh shelf plays offline, filters and labels online tracks before allowing data', (tester) async {
    await mount(tester,LifeMusicView(music:s));
    await openShelf(tester);
    expect(s.library,isEmpty);
    expect(s.onDevice(s.currentOpen!),isTrue);
    expect(s.collection.values.where(s.onDevice),hasLength(3));
    expect(find.text('末班列车'),findsOneWidget);
    expect(calls.map((c)=>c.method), ['open']);
    await _save(tester,'ready-card');
    await tester.tap(find.byType(TransportButton).at(1));
    await tester.pump();
    expect(calls.last.method,'play');
    await tester.tap(find.text('播放列表'));
    await settle(tester);
    await _save(tester,'included-library');
    await tester.tap(find.text('离线可听'));
    await settle(tester);
    expect(find.text('雨中萨克斯'),findsOneWidget);
    expect(find.text('凌晨三点的回声'),findsNothing);
    await tester.tap(find.text('纸灯听雨'));
    await settle(tester);
    final first = calls.lastWhere((c)=>c.method=='chooseOpen').arguments;
    expect(first['network'],isFalse);
    expect(first['queue'],hasLength(3));
    await tester.tap(find.text('播放列表'));
    await settle(tester);
    await tester.tap(find.text('凌晨三点的回声'));
    await settle(tester);
    expect(find.text('联网播放这份歌单？'),findsNothing);
    expect(calls.where((c)=>c.method=='chooseOpen'),hasLength(2));
    final next = calls.lastWhere((c)=>c.method=='chooseOpen').arguments;
    expect(next['network'],isTrue);
    expect(next['queue'],hasLength(s.collection.length));
    expect(s.collection[next['key']]!.title,'凌晨三点的回声');
    event('openCached',{'keys':[next['key']]});
    expect(s.collection.values.where(s.onDevice),hasLength(4));
    event('openCached',{'keys':[]});
    expect(s.collection.values.where(s.onDevice),hasLength(3));
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('built-in Chinese and English names work without online search', (tester) async {
    final text = ValueNotifier('纸灯听雨');
    await mount(tester,ValueListenableBuilder<String>(valueListenable:text,
      builder:(_,q,_)=>LifeMusicView(music:s,query:q)));
    await openShelf(tester);
    expect(find.text('纸灯听雨'),findsOneWidget);
    expect(find.text('音乐'),findsOneWidget);
    text.value='paper lantern';
    await settle(tester);
    expect(find.text('纸灯听雨'),findsOneWidget);
    await tester.tap(find.text('纸灯听雨'));
    await settle(tester);
    expect(calls.singleWhere((c)=>c.method=='chooseOpen').arguments['network'],false);
    expect(calls.where((c)=>c.method=='providerSearch'||c.method=='launch'),isEmpty);
    expect(find.byTooltip('收起全屏'),findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
    text.dispose();
  });

  testWidgets('the packaged MusicFree provider needs no picker, opens its own list and plays inside JIMI', (tester) async {
    const spec={'id':'local-preset','name':'DURU 独立配乐','script':true,'bundled':true,
        'hosts':['raw.githubusercontent.com'],'count':0};
    messenger.setMockMethodCallHandler(channel,(call) async {
      calls.add(call);
      if (call.method=='pickDuru') return spec;
      if (call.method=='providerChange') event('provider',{'info':spec,'ordinary':false});
      if (call.method=='providerSearch') return [
        if (call.arguments['query']=='') {'ref':'duru1','title':'回旋曲','artist':'DURU-AI'},
        {'ref':'duru2','title':'星系相遇','artist':'DURU-AI'},
      ];
      return true;
    });
    await mount(tester,LifeMusicView(music:s));
    await openShelf(tester);
    await tester.tap(find.text('播放列表'));
    await settle(tester);
    await tester.tap(find.byTooltip('音乐来源'));
    await settle(tester);
    await _save(tester,'bundled-sources');
    await tester.tap(find.text('DURU 独立配乐 · 26 首'));
    await settle(tester);
    expect(find.textContaining('raw.githubusercontent.com'),findsOneWidget);
    expect(calls.where((c)=>c.method=='providerSearch'),isEmpty);
    await tester.tap(find.text('导入'));
    await settle(tester);
    await settle(tester);
    expect(calls.singleWhere((c)=>c.method=='providerChange').arguments['post'],isFalse);
    expect(calls.singleWhere((c)=>c.method=='providerSearch').arguments['query'],'');
    expect(s.ordinaryProvider,isFalse);
    expect(find.widgetWithText(ChoiceChip,'DURU'),findsNothing);
    expect(find.text('回旋曲'),findsOneWidget);
    expect(find.text('纸灯听雨'),findsOneWidget);
    await tester.enterText(find.byType(TextField),'星系');
    await settle(tester);
    await tester.pump();
    expect(find.text('回旋曲'),findsNothing);
    expect(calls.lastWhere((c)=>c.method=='providerSearch').arguments['query'],'星系');
    await tester.tap(find.text('星系相遇'));
    await settle(tester);
    expect(calls.singleWhere((c)=>c.method=='providerPlay').arguments['ref'],'duru2');
    expect(calls.where((c)=>c.method=='launch'||c.method=='pickProvider'),isEmpty);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('MusicFree backup count and optional multi-file lyrics use different actions', (tester) async {
    const spec = {'id':'musicfree','name':'MusicFree 歌单','script':false,
      'listed':8,'count':3,'hosts':['music.example.invalid']};
    messenger.setMockMethodCallHandler(channel,(call) async {
      calls.add(call);
      if (call.method == 'pickProvider') return spec;
      return true;
    });
    await mount(tester,LifeMusicView(music:s));
    sample();
    await settle(tester);
    await tester.tap(find.text('播放列表'));
    await settle(tester);
    await tester.tap(find.byTooltip('音乐来源'));
    await settle(tester);
    await tester.tap(find.descendant(of:find.byType(MusicSources),matching:find.text('导入歌单或插件')));
    await settle(tester);
    expect(find.textContaining('歌单共 8 项，可导入 3 首'),findsOneWidget);
    await tester.tap(find.text('取消'));
    await settle(tester);
    await tester.tap(find.text('一起添加歌曲和歌词'));
    await settle(tester);
    expect(calls.where((c)=>c.method=='pickPairs'),hasLength(1));
    expect(calls.where((c)=>c.method=='providerChange'||c.method=='providerSearch'),isEmpty);
    expect(find.text('一起添加歌曲和歌词'),findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('a failed online track points to playable offline tracks, no repeat download', (tester) async {
    await mount(tester,LifeMusicView(music:s));
    await openShelf(tester);
    final track=s.collection.values.firstWhere((item)=>!s.onDevice(item));
    event('track',{'key':track.id,'title':track.title,'artist':'Open Lo-Fi','index':-1,'album':'夜航','tagged':false});
    event('progress',{'key':track.id,'duration':0,'position':0,'playing':false,'seekable':false,'error':true});
    await settle(tester);
    await tester.tap(find.text('加载失败，点此选择离线音乐'));
    await settle(tester);
    expect(find.text('纸灯听雨'),findsOneWidget);
    expect(tester.widget<ChoiceChip>(find.widgetWithText(ChoiceChip,'离线可听')).selected,isTrue);
    expect(find.descendant(of:find.byType(MusicLibrary),matching:find.text(track.title)),findsNothing);
    expect(calls.where((c)=>c.method=='chooseOpen'),isEmpty);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('POST is asked separately and denying it still permits importing a GET-only plugin', (tester) async {
    const spec={'id':'script','name':'本机测试','script':true,'requestsPost':true,
        'hosts':['catalog.example.invalid'],'count':0};
    messenger.setMockMethodCallHandler(channel,(call) async {
      calls.add(call);
      if (call.method=='pickProvider') return spec;
      if (call.method=='providerChange') event('provider',{'info':spec,'ordinary':false});
      return true;
    });
    await mount(tester,LifeMusicView(music:s));
    sample();
    await settle(tester);
    await tester.tap(find.text('播放列表'));
    await settle(tester);
    await tester.tap(find.byTooltip('音乐来源'));
    await settle(tester);
    await tester.tap(find.text('导入歌单或插件'));
    await settle(tester);
    await tester.tap(find.text('导入'));
    await settle(tester);
    expect(find.text('允许插件发送 POST 请求？'),findsOneWidget);
    expect(calls.where((c)=>c.method=='providerChange'),isEmpty);
    await tester.tap(find.text('取消'));
    await settle(tester);
    final grant=calls.singleWhere((c)=>c.method=='providerChange').arguments;
    expect(grant['ordinary'],false);
    expect(grant['post'],false);
    expect(s.provider?.postAllowed,isFalse);
    await tester.pumpWidget(const SizedBox.shrink());
    s.dispose();
  });

  // Optional visual check with real, serialized Python Flet trees from the
  // offline shell fixture. No production account, location or music is read.
  if (Platform.environment['JIMI_LIFE_FIXTURE'] != null) {
    for (final name in ['scene','scene-liquid']) {
      testWidgets('life page projection $name', (tester) async {
        final data = await tester.runAsync(() => File('$_out/$name.json').readAsString());
        final bytes = await tester.runAsync(() => File(_coverPath!).readAsBytes());
        if (name.endsWith('liquid')) {
          expect((await tester.runAsync(LiquidProgram.capabilities))?['shader_ready'], true);
        }
        final backend = OfflineBackend();
        addTearDown(backend.dispose);
        final root = Control.fromMap(jsonDecode(data!), backend);
        tester.view.devicePixelRatio = 1;
        tester.view.physicalSize = const Size(393,852);
        tester.view.padding = const FakeViewPadding(top: 35, bottom: 15);
        addTearDown(tester.view.reset);
        await tester.pumpWidget(RepaintBoundary(key: const Key('screen'),
          child: ChangeNotifierProvider<FletBackend>.value(value: backend, child: MaterialApp(
            debugShowCheckedModeBanner: false, theme: ThemeData(fontFamily:'TestUI'),
            home: Scaffold(body: SizedBox.expand(child:ControlWidget(control:root)))))));
        await settle(tester);
        expect(find.text('生活'), findsWidgets);
        expect(find.text('青岛市'), findsOneWidget);
        expect(find.byType(MusicDeck), findsOneWidget);
        s.dispose();
        s = tester.widget<MusicDeck>(find.byType(MusicDeck)).music;
        sample(playing:true);
        event('cover', {'key':'a','bytes':bytes!});
        await tester.runAsync(() async {
          await precacheImage(MemoryImage(bytes), tester.element(find.byType(MusicDeck)));
        });
        for (var i=0; i<22; i++) {
          await tester.pump(const Duration(milliseconds:64));
        }
        await _save(tester, name);
        await tester.tap(find.text('词'));
        await settle(tester);
        await _save(tester, name+'-lyrics');
        await tester.pumpWidget(const SizedBox.shrink());
      });
    }
  }

  testWidgets('short pulls spring back, scrubbing stays in the same view, fast swipes change it', (tester) async {
    await mount(tester, LifeMusicView(music:s));
    sample();
    await settle(tester);
    await tester.drag(find.byType(MusicDeck),const Offset(-176,0));
    await settle(tester);
    expect(s.reading,isTrue);
    expect(find.byType(GlassLyrics),findsOneWidget);
    await tester.drag(find.byType(MusicDeck),const Offset(176,0));
    await settle(tester);
    expect(s.reading,isFalse);
    await tester.tap(find.text('全屏'));
    await settle(tester);
    await tester.timedDragFrom(const Offset(251,270),const Offset(-58,0),const Duration(milliseconds:500));
    await settle(tester);
    expect(s.reading,isFalse);
    expect(find.byType(GlassLyrics), findsNothing);
    await tester.drag(find.byType(Slider),const Offset(-110,0));
    await settle(tester);
    expect(calls.last.method,'seek');
    expect(s.reading,isFalse);
    await tester.flingFrom(const Offset(278,249),const Offset(-96,0),1500);
    await settle(tester);
    expect(s.reading,isTrue);
    expect(find.byType(GlassLyrics),findsOneWidget);
    await tester.timedDragFrom(const Offset(70,241),const Offset(237,0),const Duration(milliseconds:460));
    await settle(tester);
    expect(s.reading,isFalse);
    expect(find.byType(GlassLyrics), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  if (_out != null && _coverPath != null && Platform.environment['JIMI_MUSIC_FRAMES'] == '1') {
    testWidgets('record a continuous two-way swipe from actual rendered frames', (tester) async {
      await mount(tester, LifeMusicView(music:s));
      sample(playing:true);
      final bytes = await tester.runAsync(() => File(_coverPath!).readAsBytes());
      event('cover',{'key':'a', 'bytes':bytes!});
      event('bound', {'key':'a','lrc':'[00:46]海面浮着一片霞光\n[00:50]站台的风吹乱了发梢\n'
        '[00:54]云把影子留在河岸\n[00:59]车窗外是晴朗的夏天\n[01:02.5]山谷里一阵铃响\n'
        '[01:05]白色的小屋醒来\n[01:09]谁正推开那扇门\n[01:12]还有一站就到了'});
      await settle(tester);
      await tester.tap(find.text('全屏'));
      await settle(tester);
      await tester.runAsync(() async {
        await precacheImage(MemoryImage(bytes), tester.element(find.byType(MusicDeck)));
      });
      for (var i=0; i<19; i++) {
        await tester.pump(const Duration(milliseconds:64));
      }
      TestGesture? gesture;
      for (var frame=0; frame<174; frame++) {
        final returning = frame >= 115;
        final local = frame - (returning ? 115 : 29);
        if (local == 0) {
          gesture = await tester.startGesture(Offset(returning ? 43 : 347, 326));
        } else if (local > 0 && local <= 17) {
          final step = Curves.easeInOutSine.transform(local/17);
          await gesture!.moveTo(Offset(returning ? 43+step*241 : 347-step*241,326));
        } else if (local == 18) {
          await gesture!.up();
          gesture = null;
        }
        event('progress',{'key':'a','duration':198000,'position':59200+(frame*1000/30).round(),
            'playing':true,'seekable':true});
        await tester.pump(const Duration(microseconds:33333));
        await _save(tester, 'frames/'+frame.toString().padLeft(4,'0'));
        if (frame==82) expect(s.reading,isTrue);
      }
      expect(s.reading,isFalse);
      await tester.pumpWidget(const SizedBox.shrink());
    }, timeout:const Timeout(Duration(minutes:5)));
  }

  testWidgets('Flet bindings project the music card and search empty state in one Oxygen shell', (tester) async {
    final backend = OfflineBackend();
    addTearDown(backend.dispose);
    final extension = Extension();
    final music = Control.fromMap({'_c': 'JimiLifeMusic', '_i': 901, 'cache_scope': 'scope'}, backend);
    final search = Control.fromMap({'_c': 'JimiLifeMusic', '_i': 902, 'cache_scope': 'scope',
      'query': '没有匹配', 'empty_state': {'_c': 'Text', '_i': 903, 'value': '查询无结果'}}, backend);
    final wrong = Control.fromMap({'_c': 'JimiLifeMusic', '_i': 904, 'cache_scope': 'old'}, backend);
    await mount(tester, ChangeNotifierProvider<FletBackend>.value(value: backend,
        child: MusicHost(scope: 'scope', child: ListView(children: [
          extension.createWidget(null, music)!,
          extension.createWidget(null, search)!,
          extension.createWidget(null, wrong)!,
        ]))));
    await settle(tester);
    expect(find.byType(MusicDeck), findsOneWidget);
    expect(find.text('查询无结果'), findsOneWidget);
    expect(calls.where((call) => call.method == 'open'), hasLength(1));
    await tester.tap(find.text('搜歌'));
    await settle(tester);
    final editor=tester.state<EditableTextState>(find.byType(EditableText));
    expect(editor.widget.focusNode.hasFocus,isTrue);
    for (final height in [12.0,55.0,132.0,239.0,306.0]) {
      tester.view.viewInsets=FakeViewPadding(bottom:height);
      await tester.pump(const Duration(milliseconds:36));
      expect(tester.state<EditableTextState>(find.byType(EditableText)),same(editor));
      expect(editor.widget.focusNode.hasFocus,isTrue);
      expect(find.byType(MusicLibrary),findsOneWidget);
    }
    await tester.enterText(find.byType(TextField),'搜歌测试');
    await settle(tester);
    expect(find.text('搜歌测试'),findsOneWidget);
    expect(calls.where((call) => call.method == 'close'),isEmpty);
    await _save(tester,'keyboard-search');
    tester.view.resetViewInsets();
    await tester.pumpWidget(const SizedBox.shrink());
    expect(calls.where((call) => call.method == 'close'), hasLength(1));
  });

  testWidgets('music support is independent from browser and motion capability deadlines', (tester) async {
    final probe = probeMotionCapabilities(lifeMusic: () => Completer<bool>().future, feedVideo: () async => true);
    await tester.pump(const Duration(milliseconds: 510));
    final result = await probe;
    expect(result['life_music'], isFalse);
    expect(result['native_page_motion'], isTrue);
    expect(result['feed_video'], isTrue);
    expect((await probeMotionCapabilities(lifeMusic: () async => true))['life_music'], isTrue);
  });

  testWidgets('transport slides to a left column and full screen retains song, line and progress', (tester) async {
    await mount(tester, LifeMusicView(music: s), size: const Size(393, 330));
    expect(find.text('添加音乐'), findsOneWidget);
    sample(playing: true);
    await settle(tester);
    await _save(tester, 'card');
    final keys = find.byType(TransportButton);
    expect(keys, findsNWidgets(3));
    expect(tester.getCenter(keys.first).dy, closeTo(tester.getCenter(keys.last).dy, 1));
    await tester.tap(find.text('词'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 135));
    expect(tester.getCenter(keys.last).dx, lessThan(300));
    await settle(tester);
    expect(tester.getCenter(keys.first).dx, closeTo(tester.getCenter(keys.last).dx, 1));
    expect(tester.getCenter(keys.first).dy, lessThan(tester.getCenter(keys.last).dy));
    expect(s.cue, 2);
    await _save(tester, 'lyrics');
    await tester.tap(keys.first);
    await tester.tap(keys.at(1));
    await tester.tap(keys.last);
    await settle(tester);
    expect(calls.map((c) => c.method), containsAllInOrder(['previous', 'pause', 'next']));
    tester.view.physicalSize = const Size(393, 852);
    await tester.pump();
    await tester.tap(find.text('全屏'));
    await settle(tester);
    expect(find.byTooltip('收起全屏'), findsOneWidget);
    expect(find.byType(GlassLyrics), findsOneWidget);
    expect(find.byType(Slider), findsOneWidget);
    await _save(tester, 'fullscreen-lyrics');
    final lyricArea = tester.getRect(find.byType(GlassLyrics));
    // Target the same upper edge of the focused line after the new small
    // sleeve and song heading took over part of the lyric viewport.
    await tester.tapAt(lyricArea.topLeft + Offset(105, lyricArea.height*.36-8));
    await tester.pump();
    expect(calls.last.method, 'seek');
    expect(calls.last.arguments['position'], 6000);
    await tester.dragFrom(const Offset(90, 320), const Offset(245, 0));
    await settle(tester);
    await _save(tester, 'fullscreen-cover');
    tester.view.physicalSize = const Size(780, 350);
    await settle(tester);
    expect(tester.takeException(), isNull);
    await tester.tap(find.byTooltip('收起全屏'));
    await settle(tester);
    expect(find.text('晴日列车'), findsOneWidget);
    expect(s.cue, 2);
    expect(calls.where((c) => c.method == 'open'), hasLength(1));
    expect(calls.where((c) => c.method == 'choose'), isEmpty);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('the album follows the finger, leaving the transport fixed', (tester) async {
    await mount(tester, LifeMusicView(music: s));
    sample(playing: true);
    if (_coverPath != null) {
      final bytes = await tester.runAsync(() => File(_coverPath!).readAsBytes());
      event('cover', {'key': 'a', 'bytes': bytes!});
    }
    event('progress', {'key':'a','duration':198000,'position':93450,'playing':true,'seekable':true});
    event('bound', {'key':'a','lrc': '[01:10]海面浮着一片霞光\n[01:14]站台的风吹乱了发梢\n'
      '[01:23]云把影子留在河岸\n[01:30]车窗外是晴朗的夏天\n[01:37]山谷里一阵铃响\n'
      '[01:43]白色的小屋醒来\n[01:46]谁正推开那扇门\n[01:51]还有一站就到了'});
    Future<void> frames() async {
      if (_coverPath != null) {
        await tester.runAsync(() async {
          await precacheImage(MemoryImage(s.cover!), tester.element(find.byType(MusicDeck)));
        });
      }
      for (var i = 0; i < 22; i++) {
        await tester.pump(const Duration(milliseconds: 66));
      }
    }
    await frames();
    await tester.tap(find.text('全屏'));
    await settle(tester);
    await frames();
    await _save(tester, 'now-playing');
    final cover = find.bySemanticsLabel('选择音乐');
    final start = tester.getRect(cover);
    final play = find.byType(TransportButton).at(1);
    final center = tester.getCenter(play);
    expect(find.text('歌词'), findsNothing);
    expect(find.text('封面'), findsNothing);
    final finger = await tester.startGesture(const Offset(327, 312));
    await finger.moveBy(const Offset(-32,0));
    await tester.pump();
    await finger.moveBy(const Offset(-107,0));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 155));
    final moving = tester.getRect(cover);
    expect(moving.width, lessThan(start.width));
    expect(moving.left, lessThan(start.left-105));
    await _save(tester, 'half-swipe');
    await finger.up();
    expect(tester.getCenter(play), center);
    await settle(tester);
    expect(tester.getRect(cover).width, lessThan(moving.width));
    expect(tester.getCenter(play), center);
    expect(find.text('晴日列车'), findsOneWidget);
    expect(s.cue, 3);
    await _save(tester, 'now-lyrics');
    tester.view.physicalSize = const Size(852, 393);
    await settle(tester);
    await _save(tester, 'landscape-lyrics');
    await tester.dragFrom(const Offset(75, 180), const Offset(428, 0));
    await settle(tester);
    await _save(tester, 'landscape');
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('search results have a music label and open full screen on the selected item', (tester) async {
    await mount(tester, LifeMusicView(music: s, query: '周末电台'));
    sample();
    await settle(tester);
    expect(find.text('音乐'), findsNWidgets(2));
    expect(find.text('雾海'), findsNothing);
    await _save(tester, 'search');
    await tester.tap(find.text('去山里'));
    await settle(tester);
    expect(calls.firstWhere((c) => c.method == 'choose').arguments['index'], 1);
    expect(find.byTooltip('收起全屏'), findsOneWidget);
    await tester.binding.handlePopRoute();
    await settle(tester);
    expect(find.text('音乐'), findsNWidgets(2));
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('no music result preserves the original empty state and needs no permission', (tester) async {
    await mount(tester, LifeMusicView(music: s, query: '没有匹配项', empty: const Text('原始无结果')));
    sample();
    await settle(tester);
    expect(find.text('原始无结果'), findsOneWidget);
    expect(find.text('音乐'), findsNothing);
    expect(calls.map((c) => c.method), ['open']);
    expect(calls.single.arguments['playback'], isFalse);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('a catalogue refresh can remove the source row while a song remains in full screen', (tester) async {
    final retained = ValueNotifier(true);
    await mount(tester, ValueListenableBuilder<bool>(valueListenable: retained, builder: (_, visible, _) =>
      visible ? LifeMusicView(music: s, query: '晴日') : const Text('已刷新')));
    sample();
    await settle(tester);
    await tester.tap(find.text('晴日列车'));
    await settle(tester);
    retained.value = false;
    await settle(tester);
    await tester.tap(find.byTooltip('播放列表'));
    await settle(tester);
    await tester.tap(find.text('去山里'));
    await settle(tester);
    expect(calls.firstWhere((c) => c.method == 'choose').arguments['index'], 1);
    await tester.tap(find.byTooltip('收起全屏'));
    await settle(tester);
    expect(find.text('已刷新'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
    retained.dispose();
  });

  for (final size in [const Size(320,600),const Size(765,360)]) {
    testWidgets('search on a compact screen keeps its editor and ignores composition $size',(tester) async {
      messenger.setMockMethodCallHandler(channel,(call) async {
        calls.add(call);
        if (call.method=='providerSearch') return [entry];
        return true;
      });
      await mount(tester,LifeMusicView(music:s),size:size);
      sample();
      event('provider',{'sources':[audio]});
      await settle(tester);
      await tester.tap(find.text('搜歌'));
      await settle(tester);
      final field=find.byType(EditableText);
      final state=tester.state<EditableTextState>(field);
      expect(state.widget.focusNode.hasFocus,isTrue);
      final insets=size.height<400 ? [10.0,80.0,160.0,190.0] : [12.0,160.0,225.0,302.0];
      for (final inset in insets) {
        tester.view.viewInsets=FakeViewPadding(bottom:inset);
        await tester.pump(const Duration(milliseconds:40));
        expect(tester.state<EditableTextState>(field),same(state));
        expect(tester.takeException(),isNull);
      }
      tester.testTextInput.updateEditingValue(const TextEditingValue(text:'zhi',
        selection:TextSelection.collapsed(offset:3),composing:TextRange(start:0,end:3)));
      await settle(tester);
      expect(calls.where((c)=>c.method=='providerSearch' && c.arguments['query']=='zhi'),isEmpty);
      tester.testTextInput.updateEditingValue(const TextEditingValue(text:'纸飞机',
        selection:TextSelection.collapsed(offset:3)));
      await settle(tester);
      await settle(tester);
      expect(tester.takeException(),isNull);
      expect(calls.where((c)=>c.method=='providerSearch' && c.arguments['query']=='纸飞机'),hasLength(1));
      expect(find.text('纸飞机'),findsNWidgets(2));
      expect(state.widget.focusNode.hasFocus,isTrue);
      expect(find.text('联网搜歌'),findsNothing);
      await tester.tap(find.text('纸飞机').last);
      tester.view.resetViewInsets();
      await settle(tester);
      expect(calls.where((c)=>c.method=='providerPlay'),hasLength(1));
      expect(find.byType(MusicLibrary),findsNothing);
      await tester.pumpWidget(const SizedBox.shrink());
    });
  }

  testWidgets('music input stays attached through every keyboard inset and composing edit', (tester) async {
    await mount(tester, LifeMusicView(music:s),size:const Size(360,672));
    sample();
    await settle(tester);
    await tester.tap(find.text('播放列表'));
    await settle(tester);
    final field = find.byType(TextField);
    await tester.tap(field);
    await tester.pump();
    final original=tester.state<EditableTextState>(find.byType(EditableText));
    final focus=original.widget.focusNode;
    expect(focus.hasFocus,isTrue);
    tester.testTextInput.updateEditingValue(const TextEditingValue(text:'qu',
      selection:TextSelection.collapsed(offset:2),composing:TextRange(start:0,end:2)));
    for (final bottom in [4.0,80.0,190.0,316.0,292.0,12.0,0.0,275.0]) {
      tester.view.viewInsets=FakeViewPadding(bottom:bottom);
      await tester.pump(const Duration(milliseconds:20));
      expect(find.byType(MusicLibrary),findsOneWidget);
      expect(tester.state<EditableTextState>(find.byType(EditableText)),same(original));
      expect(focus.hasFocus,isTrue);
      expect(tester.testTextInput.isVisible,isTrue);
      expect(original.widget.controller.value.composing,const TextRange(start:0,end:2));
    }
    tester.testTextInput.updateEditingValue(const TextEditingValue(text:'去山里',
      selection:TextSelection.collapsed(offset:3)));
    await settle(tester);
    expect(find.text('去山里'),findsNWidgets(2));
    await tester.testTextInput.receiveAction(TextInputAction.search);
    await settle(tester);
    expect(find.byType(MusicLibrary),findsOneWidget);
    expect(find.text('去山里'),findsNWidgets(2));
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('song picker narrows the queue with keyboard open without configuration prompts', (tester) async {
    await mount(tester, LifeMusicView(music: s), size: const Size(360, 670));
    sample();
    await settle(tester);
    await tester.tap(find.text('搜歌'));
    await settle(tester);
    await tester.enterText(find.byType(TextField), '去山里');
    tester.view.viewInsets = const FakeViewPadding(bottom: 290);
    await settle(tester);
    expect(find.text('去山里'), findsNWidgets(2));
    expect(find.text('雾海'), findsNothing);
    expect(tester.takeException(), isNull);
    tester.view.resetViewInsets();
    await settle(tester);
    await _save(tester, 'library');
    expect(find.text('联网搜歌'), findsNothing);
    expect(find.textContaining('曲目信息'),findsNothing);
    expect(find.text('导入歌单或插件'),findsNothing);
    expect(calls.where((c) => c.method == 'songSearch'), isEmpty);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('changing the account closes only its player and library routes', (tester) async {
    final host = ValueNotifier('a');
    await mount(tester, ValueListenableBuilder<String>(valueListenable: host, builder: (_, scope, _) =>
      MusicHost(key: ValueKey(scope), scope: scope, child: Builder(builder: (context) =>
        LifeMusicView(music: MusicHost.of(context, scope)!)))));
    await tester.tap(find.text('全屏'));
    await settle(tester);
    await tester.tap(find.byTooltip('播放列表'));
    await settle(tester);
    expect(find.byType(MusicLibrary), findsOneWidget);
    host.value = 'b';
    await settle(tester);
    expect(find.byType(MusicLibrary), findsNothing);
    expect(find.byTooltip('收起全屏'), findsNothing);
    expect(find.byType(MusicDeck), findsOneWidget);
    expect(calls.where((c) => c.method == 'close'), hasLength(1));
    await tester.pumpWidget(const SizedBox.shrink());
    host.dispose();
  });

  testWidgets('only playable results are shown, even with an old songSearch preference', (tester) async {
    var catalogQueries=0;
    final catalog=LyricCatalog(request:(uri) async {
      catalogQueries++;
      return [{'trackName':'资料卡','artistName':'测试','duration':120}];
    });
    final pending=<Completer<List<Map<String,Object>>>>[];
    messenger.setMockMethodCallHandler(channel,(call) async {
      if (call.method=='providerSearch') {
        pending.add(Completer<List<Map<String,Object>>>());
        return pending.last.future;
      }
      return true;
    });
    s.dispose();
    s=MusicSession('demo',searchCatalog:catalog)..ready=true..songSearch=true;
    final typed=ValueNotifier('A');
    await mount(tester,ValueListenableBuilder<String>(valueListenable:typed,builder:(_,q,_)=>
      MusicMatches(music:s,query:q,compact:true,empty:const Text('原有结果'),
        play:(_)=>fail('nothing was tapped'))));
    await settle(tester);
    expect(find.text('原有结果'),findsOneWidget);
    expect(find.text('资料卡'),findsNothing);
    event('provider',{'sources':[localSource]});
    await settle(tester);
    typed.value='B';
    await settle(tester);
    for(final i in [1,0]) {
      pending[i].complete([{...entry,'title':'匹配$i'}]);
      await tester.pump();
    }
    expect(find.text('匹配1'),findsOneWidget);
    expect(find.text('匹配0'),findsNothing);
    expect(find.textContaining('曲目信息'),findsNothing);
    expect(find.text('选择本机音频'),findsNothing);
    expect(catalogQueries,0);
    await tester.pumpWidget(const SizedBox.shrink());
    typed.dispose();
  });

  testWidgets('import approval lists sites and keeps general search off by default', (tester) async {
    const description = {'id':'source-A','name':'示例曲库','script':true,'hosts':['media.example.invalid'],'count':0};
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      if (call.method == 'pickProvider') return description;
      if (call.method == 'providerChange') {
        event('provider', {'info': description, 'ordinary':call.arguments['ordinary']});
      }
      return true;
    });
    await mount(tester,LifeMusicView(music:s));
    sample();
    await settle(tester);
    await tester.tap(find.text('全屏'));
    await settle(tester);
    await tester.tap(find.byTooltip('音乐来源'));
    await settle(tester);
    expect(find.text('打开 MusicFree'), findsNothing);
    await _save(tester,'sources');
    await tester.tap(find.text('导入歌单或插件'));
    await settle(tester);
    expect(find.textContaining('media.example.invalid'),findsOneWidget);
    expect(s.provider,isNull);
    await tester.tap(find.text('取消'));
    await settle(tester);
    expect(calls.last.method,'forgetCandidate');
    await tester.tap(find.text('导入歌单或插件'));
    await settle(tester);
    await tester.tap(find.text('导入'));
    await settle(tester);
    expect(s.provider?.id,'source-A');
    expect(s.ordinaryProvider,isFalse);
    expect(calls.where((c)=>c.method=='launch' || c.method=='releasePage'),isEmpty);
    await tester.tap(find.text('普通搜索也查这个来源'));
    await settle(tester);
    expect(s.ordinaryProvider,isFalse);
    await tester.tap(find.text('允许'));
    await settle(tester);
    expect(s.ordinaryProvider,isTrue);
    await tester.pumpWidget(const SizedBox.shrink());
    s.dispose(); // This test owns the session instead of the real primary host.
  });

  testWidgets('ordinary search sends only the approved query and plays an opaque reference in JIMI', (tester) async {
    const description = {'id':'source-B','name':'我的歌单','script':false,'hosts':['media.example.invalid'],'count':1};
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      if (call.method == 'providerSearch') {
        return [{'ref':'track-1','title':'列车旅行','artist':'合成演示'}];
      }
      return true;
    });
    await mount(tester,LifeMusicView(music:s,query:'列车旅行',empty:const Text('无匹配')));
    event('provider',{'info':description,'ordinary':false});
    await settle(tester);
    expect(find.text('无匹配'),findsOneWidget);
    expect(calls.where((c)=>c.method=='providerSearch'),isEmpty);
    event('provider',{'info':description,'ordinary':true});
    await settle(tester);
    expect(find.text('音乐'),findsOneWidget);
    expect(find.text('列车旅行'),findsOneWidget);
    final request=calls.singleWhere((c)=>c.method=='providerSearch');
    expect(request.arguments,{'id':'source-B','session':s.id,'query':'列车旅行','ordinary':true});
    await tester.tap(find.text('列车旅行'));
    await settle(tester);
    expect(calls.singleWhere((c)=>c.method=='providerPlay').arguments,{'ref':'track-1','session':s.id});
    expect(find.byTooltip('收起全屏'),findsOneWidget);
    expect(calls.where((c)=>c.method=='launch' || c.method=='releasePage'),isEmpty);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('full screen mode change, favorite, and narrow devices remain usable', (tester) async {
    await mount(tester, LifeMusicView(music:s), size:const Size(320,568));
    sample();
    await settle(tester);
    await tester.tap(find.text('全屏'));
    await settle(tester);
    await tester.tap(find.byTooltip('喜欢'));
    await tester.pump();
    expect(calls.last.method,'favorite');
    expect(calls.last.arguments['key'],'a');
    expect(calls.last.arguments['liked'],true);
    await tester.tap(find.byTooltip('列表循环'));
    await tester.pump();
    expect(calls.last.arguments['mode'],'one');
    await tester.dragFrom(const Offset(210,215),const Offset(-195,0));
    await settle(tester);
    expect(s.reading,isTrue);
    tester.view.physicalSize=const Size(600,320);
    await settle(tester);
    expect(tester.takeException(),isNull);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('plain embedded text is readable without a fabricated seek target', (tester) async {
    await mount(tester,LifeMusicView(music:s));
    sample();
    event('bound',{'key':'a','lrc':null});
    event('embedded',{'key':'a','lrc':'第一行测试\n第二行测试'});
    await settle(tester);
    await tester.tap(find.text('全屏'));
    await settle(tester);
    await tester.dragFrom(const Offset(310,250),const Offset(-200,0));
    await settle(tester);
    expect(find.text('第一行测试'),findsOneWidget);
    expect(find.text('第二行测试'),findsOneWidget);
    expect(find.text('纯文字歌词 · 可上下滑动'),findsOneWidget);
    await _save(tester,'plain-lyrics');
    await tester.tap(find.text('第二行测试'));
    expect(calls.where((c)=>c.method=='seek'),isEmpty);
    event('track',{'key':'b','index':1,'title':'新曲目','artist':'测试员','album':''});
    await settle(tester);
    expect(find.text('第一行测试'),findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('personal library requires an explicit server confirmation and clears the key field', (tester) async {
    const secret='test-input-only';
    messenger.setMockMethodCallHandler(channel,(call) async {
      calls.add(call);
      if(call.method=='connectLibrary') return false;
      return true;
    });
    await mount(tester,LifeMusicView(music:s));
    sample();
    await settle(tester);
    await tester.tap(find.text('全屏'));
    await settle(tester);
    await tester.tap(find.byTooltip('音乐来源'));
    await settle(tester);
    await tester.tap(find.text('连接个人曲库'));
    await settle(tester);
    await _save(tester,'personal-library');
    final fields=find.byType(TextField);
    expect(tester.widget<TextField>(fields.last).obscureText,isTrue);
    await tester.enterText(fields.first,'http://library.example.invalid');
    await tester.enterText(fields.last,secret);
    await tester.tap(find.text('验证并连接'));
    await settle(tester);
    expect(calls.where((c)=>c.method=='connectLibrary'),isEmpty);
    await tester.enterText(fields.first,'https://library.example.invalid');
    await tester.tap(find.text('验证并连接'));
    await settle(tester);
    expect(find.text('连接 library.example.invalid？'),findsOneWidget);
    expect(calls.where((c)=>c.method=='connectLibrary'),isEmpty);
    await tester.tap(find.text('连接'));
    await settle(tester);
    expect(calls.where((c)=>c.method=='connectLibrary'),hasLength(1));
    expect(tester.widget<TextField>(fields.last).controller!.text,isEmpty);
    expect(s.provider,isNull);
    expect(s.ordinaryProvider,isFalse);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  test('palette reacts to real colours and the two moving fields affect the glyphs', () {
    GlassPalette palette(List<int> bytes) => GlassPalette.sample(Uint8List.fromList(bytes));
    final blue = palette([14, 13, 222, 255]);
    final warm = palette([237, 89, 21, 255]);
    expect(blue.top, isNot(warm.top));
    final a = LightField(blue, 0);
    final b = LightField(blue, 5);
    expect(a.sample(.28, .95), isNot(b.sample(.28, .95)));
    expect(a.tint(.4, .52, focus: true), isNot(b.tint(.4, .52, focus: true)));
    Color extracted(int r, int g, int b) => GlassPalette.album(
      Uint8List.fromList(List.generate(784, (_) => [r,g,b,255]).expand((p)=>p).toList())).vinyl;
    final ocean = extracted(43,112,190);
    final sunset = extracted(242,92,65);
    expect(ocean.b,greaterThan(ocean.r));
    expect(sunset.r,greaterThan(sunset.b));
  });
}
