import 'music_names.dart';

/// Only for matching lyrics to an existing recording. These aliases must not
/// be used to identify the account uploading audio or to grant a stream.
abstract final class LyricCredits {
  // Explicit catalogue credits. Never infer artists from generic pinyin:
  // two artists can share syllables, and an ambiguous result is best skipped.
  static const _alternate = <String,String>{
    'jaychou':'周杰伦', 'easonchan':'陈奕迅', 'jjlin':'林俊杰',
    'stefaniesun':'孙燕姿', 'sun,stefanie':'孙燕姿', 'yanzisun':'孙燕姿',
    'fayewong':'王菲', 'wong,faye':'王菲', 'ronghaoli':'李荣浩',
    'lironghao':'李荣浩', 'li,ronghao':'李荣浩', 'davidtao':'陶喆',
    'xuwei':'许巍', 'alantam':'谭咏麟', 'accusefive':'告五人',
    'laraliang':'梁心颐', 'landywen':'温岚', 'garyyang':'杨瑞代',
    'silencewang':'汪苏泷', 'jolintsai':'蔡依林',
  };
  static final _feature = RegExp(
      r'\s*[\(（\[]\s*(?:feat\.?|ft\.?|with|featuring)\s+([^\]\)）]{1,80})\s*[\)）\]]\s*$',
      caseSensitive:false);
  static final _join = RegExp(
      r'\s+(?:ft\.?|feat\.?|featuring|with|&|×|x)\s+|\s*[,;、，；／/]\s*',caseSensitive:false);
  static final _single = RegExp(r'\s*-\s*single$',caseSensitive:false);
  static final _subtitle = RegExp(r'^(.+?)\s*[(（]([\u4e00-\u9fff]{2,28})[)）]$');

  // The artist field of an index may name just the primary performer.
  // Use this spelling to retrieve candidates only. Acceptance still demands
  // all the performers (including a guest listed in the title).
  static String? leadSpelling(String artist) {
    final names=artist.split(_join);
    if(names.length<2 || names.first.isEmpty) return null;
    return _spellings[MusicNames.key(names.first)];
  }

  /// Search the other official spelling for a sole artist as well. These
  /// are the same explicit credits already accepted by the match gate;
  /// never invent an ambiguous romanisation for an unknown Chinese name.
  static String? alternateSpelling(String artist) {
    final key = MusicNames.key(artist);
    return _alternate[key] ?? _spellings[key];
  }

  static const _spellings = <String,String>{
    '周杰伦':'Jay Chou','陈奕迅':'Eason Chan','林俊杰':'JJ Lin','陶喆':'David Tao',
    '王菲':'Faye Wong','温岚':'Landy Wen','汪苏泷':'Silence Wang','蔡依林':'Jolin Tsai',
    '孙燕姿':'Stefanie Sun','李荣浩':'Ronghao Li','许巍':'Xu Wei','谭咏麟':'Alan Tam',
    '告五人':'Accusefive','梁心颐':'Lara Liang','杨瑞代':'Gary Yang',
  };

  // A subtitle can only expand a single's short title if BOTH releases
  // independently carry the same complete record name. Keep edition markers.
  static bool _sameSingle(String short,String full,String album,String otherAlbum) {
    final match=_subtitle.firstMatch(full);
    if (match==null || !MusicNames.sameTitle(short,match[1]!) ||
        match[2]!.contains('版') || MusicNames.isAlternate(full)) return false;
    String edition(String x) => MusicNames.key(x.replaceFirst(_single,''));
    final key=edition(full);
    return edition(album)==key && edition(otherAlbum)==key;
  }

  static (String,List<String>) _parts(String song,String artist) {
    final title=MusicNames.title(song);
    final extra=_feature.firstMatch(title);
    final names=<String>[];
    for(final line in [artist,if(extra!=null) extra[1]!]) {
      final whole=_alternate[MusicNames.key(line)];
      if(whole!=null) {
        names.add(whole);
        continue;
      }
      for(final name in line.split(_join)) {
        final folded=MusicNames.key(name);
        if (folded.isNotEmpty) names.add(_alternate[folded] ?? folded);
      }
    }
    names.sort();
    return (extra==null ? title : title.substring(0,extra.start).trimRight(),names);
  }

  static bool matches(String title,String artist,String candidate,String credit,
      {String album='',String candidateAlbum=''}) {
    if(MusicNames.sameTitle(title,candidate) && MusicNames.sameArtist(artist,credit)) return true;
    final first=_parts(title,artist), other=_parts(candidate,credit);
    // Never strip a guest to obtain a hit. Even if it is printed next to the
    // song title, that guest must occur on the other recording as well.
    return first.$2.isNotEmpty && first.$2.length==other.$2.length &&
        (MusicNames.sameTitle(first.$1,other.$1) ||
          _sameSingle(first.$1,other.$1,album,candidateAlbum)) &&
        first.$2.indexed.every((pair)=>other.$2[pair.$1]==pair.$2);
  }
}
