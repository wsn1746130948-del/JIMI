import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/music/lyric_catalog.dart';
import 'package:jimi_liquid_glass/src/music/lyric_credits.dart';
import 'package:jimi_liquid_glass/src/music/music_names.dart';
import 'package:jimi_liquid_glass/src/music/music_library.dart';
import 'package:jimi_liquid_glass/src/music/music_session.dart';
import 'package:jimi_liquid_glass/src/music/timed_lyrics.dart';

void main() {
  const query = (title:'小测试',artist:'录音员',album:'',seconds:262);
  Map<String,Object?> summary(int id, {String title='小測試', String artist='錄音員',
      String album='', double duration=262,bool timed=true}) => {
    'id':id,'trackName':title,'artistName':artist,'albumName':album,
    'duration':duration,'hasPlainLyrics':true,'hasSyncedLyrics':timed,
  };

  // Optional closed-network replay. Only /api/v2/search summaries are
  // accepted. No production user, audio URL, lyric text or private file.
  final audit = Platform.environment['JIMI_MUSIC_AUDIT'];
  if (audit != null) {
    testWidgets('public metadata coverage never represents playable audio on a fresh install', (tester) async {
      final fields = <String,List>{};
      final samples = await tester.runAsync(() async {
        final lines = await File('$audit/lrclib-summary.jsonl').readAsLines();
        for (final line in lines) {
          final row = jsonDecode(line);
          if (row['status'] == 200) fields[jsonEncode(row['fields'])] = row['rows'];
        }
        return jsonDecode(await File('$audit/refs.json').readAsString()) as List;
      });
      expect(samples,hasLength(48));
      var network=0;
      final lookup=LyricCatalog(request: (uri) async {
        network++;
        expect(uri.host,'lrclib.net');
        expect(uri.path,'/api/v2/search');
        final key=jsonEncode(uri.queryParameters);
        expect(fields.containsKey(key),isTrue,reason:key);
        return fields[key]!;
      });
      final session=MusicSession('empty-library',searchCatalog:lookup)..ready=true;
      final queries=ValueNotifier('起始查询');
      await tester.pumpWidget(MaterialApp(home:Scaffold(body:ValueListenableBuilder<String>(
        valueListenable:queries, builder:(_,query,_)=>MusicMatches(music:session,query:query,
          compact:true,empty:const Text('原搜索结果'),play:(_)=>fail('no source connected'))))));
      await tester.pump(const Duration(milliseconds:500));
      expect(network,0);
      expect(find.text('原搜索结果'),findsOneWidget);
      session.songSearch=true;
      int recognised=0;
      for(final row in samples!) {
        queries.value = row['case'][1];
        await tester.pump();
        await tester.pump(const Duration(milliseconds:520));
        await tester.pump();
        final labels = find.text('音乐');
        expect(labels,findsNothing);
        expect(find.text('原搜索结果'),findsOneWidget);
        final before=network;
        if ((await session.findSongs(row['case'][1])).isNotEmpty) recognised++;
        expect(network,greaterThan(before));
        expect(find.byIcon(Icons.play_circle_outline_rounded),findsNothing);
        expect(find.byIcon(Icons.graphic_eq_rounded),findsNothing);
        expect(find.byIcon(Icons.library_music_outlined).evaluate().length,labels.evaluate().length);
        expect(session.library,isEmpty);
        expect(session.provider,isNull);
      }
      expect(network,greaterThanOrEqualTo(samples.length));
      debugPrint('JIMI_EMPTY_SHELF total=${samples.length} titleQueriesWithMetadata=$recognised playable=0');
      await tester.pumpWidget(const SizedBox.shrink());
      session.dispose();
      queries.dispose();
    });
  }

  final corpusPath = Platform.environment['JIMI_MUSIC_AUDIT'];
  if (corpusPath != null) {
    test('release-duration lyric matching on saved public index metadata with synthetic cues only',() async {
      final keys=<String,List>{};
      final candidates=<int,Map>{};
      final input=jsonDecode(await File('$corpusPath/refs.json').readAsString()) as List;
      for (final line in await File('$corpusPath/lrclib-summary.jsonl').readAsLines()) {
        final row=jsonDecode(line);
        final rows=row['rows'] as List;
        for (final item in rows.whereType<Map>()) {
          expect(item.containsKey('syncedLyrics'),isFalse);
          expect(item.containsKey('plainLyrics'),isFalse);
          candidates[item['id']]=item;
        }
        keys[jsonEncode(row['fields'])]=rows;
      }
      final catalog=LyricCatalog(request:(uri) async {
        if (uri.path.startsWith('/api/get/')) {
          final row=candidates[int.parse(uri.pathSegments.last)]!;
          return {...row,if(row['hasSyncedLyrics']==true)'syncedLyrics':'[00:01]测试',
            if(row['hasPlainLyrics']==true)'plainLyrics':'测试'};
        }
        if (uri.path=='/api/get') return null;
        if (uri.path=='/api/v2/search') return keys[jsonEncode(uri.queryParameters)] ?? [];
        return [];
      });
      final misses=<int>[];
      var synced=0,plain=0;
      for (final sample in input) {
        final found=await catalog.find((title:sample['case'][1] as String,artist:sample['case'][2] as String,
          seconds:sample['seconds'] as int,album:''));
        if (found.cues.isNotEmpty) {synced++;} else if (found.hasText) {plain++;} else {misses.add(sample['index']);}
      }
      debugPrint('JIMI_LYRIC_INDEX count=${input.length} timed=$synced plain=$plain no-match=$misses');
      expect(synced+plain+misses.length,48);
      expect(synced,48);
    });
  }

  test('catalogue spelling does not erase additional performers or version labels', () {
    expect(LyricCredits.matches('小测试','周杰伦、杨瑞代','小測試 (with 楊瑞代)','Jay Chou'),isTrue);
    expect(LyricCredits.matches('小测试','温岚、周杰伦','小測試','周杰倫 & 溫嵐'),isTrue);
    expect(LyricCredits.matches('小测试','孙燕姿','小测试','Sun, Stefanie'),isTrue);
    expect(LyricCredits.matches('小测试','周杰伦','小测试 (with 杨瑞代)','Jay Chou'),isFalse);
    expect(LyricCredits.matches('小测试','周杰伦、杨瑞代','小测试','Jay Chou'),isFalse);
    expect(LyricCredits.matches('小测试','甲、乙','小测试','甲、甲'),isFalse);
    expect(LyricCredits.matches('小测试','王菲','小测试 (Live)','Faye Wong'),isFalse);
    expect(LyricCredits.matches('小测试','甲','小测试 (吉他版)','甲',
        album:'小测试 (吉他版)',candidateAlbum:'小测试 (吉他版)'),isFalse);
    expect(LyricCredits.matches('小测试','甲','小测试 (春天的风)','甲',
        album:'小测试 (春天的风) - Single',candidateAlbum:'小测试 (春天的风)'),isTrue);
    expect(LyricCredits.matches('小测试','甲','小测试 (春天的风)','甲'),isFalse);
    expect(LyricCredits.matches('小测试','甲','小测试 (春天的风)','甲',
        album:'别的专辑',candidateAlbum:'小测试 (春天的风)'),isFalse);
  });

  test('traditional title fallback still validates key, version, artist and duration', () async {
    final hit=summary(17,title:'記得',artist:'張惠妹');
    final records=<String>[];
    final c=LyricCatalog(request:(uri) async {
      if (uri.path=='/api/v2/search') {
        if(uri.queryParameters['track_name']!='記得') return [];
        return [summary(13,title:'記得',artist:'林俊傑'),
            summary(14,title:'記得',artist:'張惠妹',duration:265),hit];
      }
      records.add(uri.path);
      return {...hit,'syncedLyrics':'[00:01.2]测试标记'};
    });
    final answer=await c.find((title:'记得',artist:'张惠妹',album:'',seconds:262));
    expect(records,['/api/get/17']);
    expect(answer.cues.single.atMs,1200);
  });

  test('every historical recording uses its own seekable sidecar and silence cues', () {
    final dir=Directory('android/src/main/assets/jimi_music');
    final catalog=jsonDecode(File('${dir.path}/open-vocals.json').readAsStringSync());
    final tracks=(catalog['tracks'] as List).where((r)=>r['genre']=='opera');
    expect(tracks.length,3);
    for(final track in tracks) {
      final name=(track['file'] as String).replaceFirst('.mp3','.lrc');
      final lrc=TimedLyrics.read(File('${dir.path}/$name').readAsStringSync());
      expect(lrc.cues.where((c)=>c.text.isNotEmpty).length,greaterThanOrEqualTo(10));
      expect(lrc.cues.any((c)=>c.text.isEmpty),isTrue);
      expect(lrc.cues.last.atMs,lessThan(track['ms'] as int));
      for(final (index,cue) in lrc.cues.indexed.toList().reversed) {
        expect(lrc.indexAt(cue.atMs),index);
        expect(lrc.indexAt(cue.atMs-1),index-1);
      }
    }
  });

  test('metadata spelling, neutral soundtrack credit and kana aliases', () {
    expect(MusicNames.sameTitle('小测试','小測試（電影《測試》主題曲）'),isTrue);
    expect(MusicNames.sameTitle('小测试','小测试-2020电影《甲》主题曲'),isTrue);
    expect(MusicNames.sameTitle('A? B','Ａ？　Ｂ'),isTrue);
    expect(MusicNames.sameArtist('あいみょん','アイミョン'),isTrue);
    expect(MusicNames.sameArtist('あいみょん','Aimyon'),isTrue);
    expect(MusicNames.sameArtist('シロネコ','Shironeko'),isTrue);
    expect(MusicNames.sameArtist('田中','tanaka'),isFalse);
    expect(MusicNames.matchesLocal('测试 录音员','小測試','錄音員',''),isTrue);
    expect(MusicNames.matchesLocal('アイミョン','録音','あいみょん',''),isTrue);
  });

  test('do not merge performances, TV cuts, covers or versions', () {
    for(final note in ['(电影《片名》主题曲 Live)','(现场版)','(Remix)','(TV Size)',
        '(movie ver.)','(Piano Ver.)',' (伴奏)','(カバー)']) {
      expect(MusicNames.sameTitle('录音','录音$note'),isFalse,reason:note);
    }
    expect(MusicNames.sameArtist('录音员A','录音员B'),isFalse);
    expect(MusicNames.conflicts('样本','','Live in Osaka'),isTrue);
  });

  test('use a romanized performer only after the original spelling fails', () async {
    final calls = <Uri>[];
    final row = summary(9,title:'星の空',artist:'Aimyon',duration:260);
    final catalog=LyricCatalog(request:(uri) async {
      calls.add(uri);
      if(uri.path=='/api/get/9')return {...row,'syncedLyrics':'[00:00.20]测试一'};
      if(uri.queryParameters['artist_name']=='aimyon') return [row];
      return [summary(10,title:'星の空 (Live)',artist:'あいみょん')];
    });
    final answer=await catalog.find((title:'星の空',artist:'あいみょん',album:'',seconds:262));
    expect(calls.map((u)=>u.queryParameters['artist_name']),['あいみょん','aimyon',null]);
    expect(answer.cues.single.atMs,200);
  });

  test('prefer the right version even when a cover claims an exact duration', () async {
    final rows = [
      summary(1,artist:'其他歌手'),summary(2,album:'Live in Tokyo'),summary(3,duration:264.1),
      summary(4,title:'小測試（電影《測試》主題曲）',duration:261),summary(5,title:'小测试 (TV size)'),
    ];
    final requested=<String>[];
    final c=LyricCatalog(request:(uri) async {
      if(uri.path=='/api/v2/search') return rows;
      requested.add(uri.path);
      return {...rows[3],'syncedLyrics':'[00:02]合成测试'};
    });
    expect((await c.find(query)).cues.single.atMs,2000);
    expect(requested,['/api/get/4']);
  });

  test('retry one broken timeline, verify the detail identity again', () async {
    final seen=<String>[];
    final c=LyricCatalog(request:(uri) async {
      if(uri.path=='/api/v2/search')return [summary(11),summary(12,duration:261),summary(13,duration:260)];
      seen.add(uri.path);
      if (uri.path=='/api/get/11') return {...summary(11,artist:'错版'),'syncedLyrics':'[00:02]错版'};
      return {...summary(12),'syncedLyrics':'[00:02.80]测试二'};
    });
    expect((await c.find(query)).cues.single.atMs,2800);
    expect(seen,['/api/get/11','/api/get/12']);
  });

  test('plain text remains readable with no timing, malformed data is ignored', () async {
    final row=summary(16,timed:false);
    final c=LyricCatalog(request:(uri) async {
      if(uri.path=='/api/v2/search')return [row];
      return {...row,'plainLyrics':'[ar:录音员]\r\n第一条测试\n第二条测试'};
    });
    final match=await c.find(query);
    expect(match.plain,['第一条测试','第二条测试']);
    expect(match.indexAt(81000),-1);
    expect(match.cues,isEmpty);
    for(final input in ['[ti:测试]', '[00:71]坏数据', '\u0000二进制','<html>错误</html>']) {
      expect(TimedLyrics.read(input).hasText,isFalse);
    }
  });

  test('catalogue rows advertise available text and prefer a timed duplicate', () async {
    final c=LyricCatalog(request:(uri) async => [
      summary(1,timed:false), summary(2),summary(3,title:'模拟二',timed:false),
      {...summary(4,title:'模拟三'),'instrumental':true}]);
    expect((await c.search('模拟')).map((x)=>x.availability),[
      LyricAvailability.synced,LyricAvailability.plain,LyricAvailability.instrumental]);
  });

  test('title plus kana credits can find a romanized listing, without broadening the artist', () async {
    final terms = <Map<String,String>>[];
    final c=LyricCatalog(request:(uri) async {
      terms.add(uri.queryParameters);
      if (uri.queryParameters.containsKey('q')) return [];
      return [summary(11,title:'夜の駅',artist:'Shironeko')];
    });
    expect((await c.search('夜の駅 しろねこ')).single.artist,'Shironeko');
    expect(terms,[{'q':'夜の駅 しろねこ'},{'track_name':'夜の駅','artist_name':'shironeko'}]);
  });

  test('cancelled alternative search cannot start another detail request', () async {
    final wait=Completer<Object?>();
    final paths=<String>[];
    final c=LyricCatalog(request:(uri) async {
      paths.add(uri.path);
      return wait.future;
    });
    final result=c.find(query);
    c.cancel();
    wait.complete([summary(1)]);
    expect((await result).hasText,isFalse);
    expect(paths,['/api/v2/search']);
  });

  test('failed album and first ID still allow a different valid timeline',() async {
    final calls=<String>[];
    final catalog=LyricCatalog(request:(uri) async {
      calls.add(uri.path);
      if (uri.path=='/api/get') throw TimeoutException('synthetic');
      if (uri.path=='/api/get/4') throw const HttpException('synthetic');
      if (uri.path=='/api/v2/search') return [summary(4),summary(5,duration:263)];
      return {...summary(5,duration:263),'syncedLyrics':'[00:02.12]合成文字'};
    });
    final r=await catalog.find((title:query.title,artist:query.artist,seconds:262,album:'模拟专辑'));
    expect(calls,['/api/get','/api/v2/search','/api/get/4','/api/get/5']);
    expect(r.cues.single.atMs,2120);
  });

  test('combined query and full performer list avoid false positives', () async {
    const query=(title:'站台',artist:'甲 & 乙',seconds:210,album:'');
    final row=summary(77,title:'站台',artist:'甲 / 乙',duration:210);
    final catalog=LyricCatalog(request:(uri) async {
      if (uri.path=='/api/get/77') return {...row,'syncedLyrics':'[00:00.50]测试'};
      if (uri.queryParameters['q']=='站台 甲 & 乙') return [row];
      return [summary(78,title:'站台',artist:'甲',duration:210)];
    });
    expect((await catalog.find(query)).cues.single.atMs,500);
    expect(MusicNames.sameArtist('甲 & 乙','甲'),isFalse);
    expect(MusicNames.credits('录音员 - 站台 (Live)','录音员').name,'站台 (Live)');
    expect(MusicNames.credits('甲 - 乙','路人').name,'甲 - 乙');
    expect(MusicNames.credits('甲 - 乙','Radio Records',public:true).name,'乙');
  });
}
