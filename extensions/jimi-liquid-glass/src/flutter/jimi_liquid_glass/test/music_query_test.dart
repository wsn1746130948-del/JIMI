import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/music/music_names.dart';
import 'package:jimi_liquid_glass/src/music/music_session.dart';

void main() {
  const studio = LibrarySong(7, '测试甲 - 晴日', '晴日', '测试甲');
  const tagged = LibrarySong(11, '录音样本', '晴日（電影《故事》主題曲）', '測試甲');
  const live = LibrarySong(2, '', '晴日 (Live)', '测试甲');
  const cover = LibrarySong(1, '', '晴日（翻唱 测试甲）', '另一位');
  const backing = LibrarySong(8, '', '晴日', '测试甲', album: '单曲伴奏');
  const alternate = LibrarySong(3, '', '晴日', '测试甲', album: '演唱會現場版');
  const decoy = LibrarySong(5, '', '晴日出行', '测试甲');

  test('complete performer and title match in both orders without relying on the filename', () {
    const entry=LibrarySong(0,'','晴日','測試甲');
    for (final query in ['测试甲晴日','晴日測試甲','测 试 甲 晴日','測試甲《晴日》',
        '《晴日》 － 測試甲','晴日、测试甲','测试甲：晴日','测试甲-晴日','测试甲　「晴日」']) {
      expect(entry.matches(query), isTrue, reason:query);
      expect(MusicQuery(query).relevance(entry.title,entry.artist,''),
          MusicRelevance.artistAndTitle,reason:query);
    }
    expect(MusicNames.searchWords('测试甲-晴日'), '测试甲 晴日');
    expect(MusicNames.searchWords('My-Artist & B'), 'My-Artist & B');
    expect(MusicNames.songCommand('搜歌：测试甲《晴日》'), '测试甲 晴日');
    expect(MusicNames.songCommand('今天想听音乐'),isNull);
  });

  test('partial terms stay inside fields and do not ignore a wrong singer', () {
    expect(studio.matches('测试 晴'),isTrue);
    expect(studio.matches('测试乙 晴日'),isFalse);
    expect(studio.matches('试甲晴'),isFalse);
    expect(studio.matches('日测试'),isFalse);
    expect(studio.matches('.'),isFalse);
    expect(studio.matches(''),isTrue);
    expect(MusicNames.matchesLocal('A.B.C. 《One More》','One More','ABC',''),isTrue);
    expect(MusicNames.matchesLocal('艾 录音','其他','艾','录音甲'),isTrue);
    expect(MusicNames.matchesLocal('シロネコ夜駅','夜駅','しろねこ',''),isTrue);
    expect(MusicNames.matchesLocal('Shironeko夜駅','夜駅','しろねこ',''),isTrue);
  });

  test('neutral soundtrack credit still counts as a complete work, preserving raw text', () {
    expect(tagged.matches('测试甲晴日'),isTrue);
    expect(rankMusicResults([decoy,tagged],'晴日').first,same(tagged));
    expect(tagged.title, '晴日（電影《故事》主題曲）');
    expect(tagged.matches('故事'), isTrue);
  });

  test('untagged files match both orders without outranking a tagged recording', () {
    const legacy=LibrarySong(12,'02. 测试甲-晴日','','');
    const reverse=LibrarySong(13,'03 - 晴日 - 測試甲','','');
    final rows=[legacy,reverse,studio];
    for (final query in ['晴日测试甲','测试甲晴日','测试甲 《晴日》']) {
      expect(legacy.matches(query),isTrue);
      expect(reverse.matches(query),isTrue);
      expect(rankMusicResults(rows,query),[studio,legacy,reverse]);
    }
    expect(legacy.matches('测试乙晴日'),isFalse);
    expect(legacy.matches('试甲晴'),isFalse);
    expect(legacy.title,isEmpty);
    expect(legacy.artist,isEmpty);
  });

  test('unrequested covers, live tracks and backing albums lose to a matching release', () {
    final all=[live,alternate,cover,backing,decoy,studio];
    final sorted=rankMusicResults(all,'测试甲晴日');
    expect(sorted.first,same(studio));
    expect(sorted,hasLength(all.length));
    expect(all.first,same(live));
    expect(sorted.first.index,7);
    expect(rankMusicResults(all,'晴日').first,same(studio));
    expect(rankMusicResults(all,'  '),all);
    expect(MusicQuery('晴日').relevance(cover.title,cover.artist,''),
        MusicRelevance.otherEdition);
  });

  test('requesting a particular version promotes just that one', () {
    final rows=[studio,backing,live,cover];
    expect(rankMusicResults(rows,'晴日 现场').first,same(live));
    expect(rankMusicResults(rows,'晴日 伴奏').first,same(backing));
    expect(rankMusicResults(rows,'翻唱 晴日').first,same(cover));
    expect(rankMusicResults(rows,'测试甲晴日Live').first,same(live));
    expect(live.matches('测试甲 现场版 晴日'),isTrue);
    expect(backing.matches('伴奏'),isTrue);
    expect(studio.matches('伴奏'),isFalse);
    expect(studio.matches('晴日 (Live)'),isFalse);
  });

  test('optional local filtering is stable and keeps original queue handles', () {
    const other=LibrarySong(4,'','另一首','测试甲');
    final rows=[other,decoy,live,studio,tagged];
    final result=rankMusicResults(rows,'晴日',filter:true);
    expect(result,[studio,tagged,decoy,live]);
    expect(result.map((item)=>item.index),[7,11,5,2]);
    expect(rankMusicResults(rows,'测试甲晴日',filter:true),[studio,tagged,live]);
    expect(rankMusicResults(rows,'',filter:true),rows);
    expect(rankMusicResults(rows,'晴日'),hasLength(rows.length));
    expect(rankMusicResults(rows,'未收录',filter:true),isEmpty);
  });

  test('display grouping never uses normalized query text as proof of an identical recording', () {
    LibrarySong item(String ref,String name,String artist,String identity,{String album=''}) =>
        LibrarySong(-2,'',name,artist,identity:identity,ref:ref,sourceId:ref,seconds:237,album:album);
    final merged=mergeMusicResults([
      item('live','晴日 (Live)','测试甲','edition'),
      item('plain','晴日','測試甲','studio'),
      item('same','晴日','測試甲','studio'),
      item('another','晴日','测试甲','unknown'),
      item('cover','晴日','另一位','cover',album:'翻唱精选'),
    ],'测试甲晴日');
    expect(merged.first.ref,'plain');
    expect(merged.first.alternatives,['same']);
    expect(merged.map((x)=>x.ref),['plain','another','live','cover']);
    expect(merged.skip(1).every((x)=>x.alternatives.isEmpty),isTrue);
  });
}
