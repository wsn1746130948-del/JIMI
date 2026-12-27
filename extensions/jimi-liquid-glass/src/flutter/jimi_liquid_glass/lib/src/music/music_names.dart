import 'music_han.dart';

/// Canonical keys are not display text. Keep the original punctuation, credits
/// and language for rendering and the first network request.
abstract final class MusicNames {
  static final _spaces = RegExp(r'[\s\u200b\ufeff]+');
  static final _subtitle = RegExp(
    r'(?:\s*[-–—:：]?\s*[\(（【\[]([^\]】)）]{1,96})[\]】)）]|\s*[-–—]\s*((?:\d{4})?(?:电影|电视剧|动画|动漫|剧集).{1,82}))\s*$');
  static final _role = RegExp(r'(?:电影|动画|动漫|电视剧|剧集|影视|剧场版|ドラマ|アニメ|映画|《[^》]+》)');
  static final _theme = RegExp(r'(?:主题曲|片头曲|片尾曲|插曲|主題歌|挿入歌|エンディング|オープニング)');
  static final _otherVersion = RegExp(
    r'\b(?:live|demo|instrumental|karaoke|cover|remix|mix|piano|edit|acoustic|unplugged|remastered|version|ver|tv\s*size|slowed|sped\s*up)\b|现场|演唱会|伴奏|翻唱|纯音乐|钢琴版|重制|音源版|清唱|日语版|中文版|英文版|カバー|ライブ|カラオケ|オルゴール',
    caseSensitive: false);

  static String _width(String value) => String.fromCharCodes(value.codeUnits.map(
    (ch) => ch >= 0xff01 && ch <= 0xff5e ? ch - 0xfee0 : ch));
  static String displayKey(String value) => simplifiedKey(_width(value).trim());

  // Require a delimited command, not a normal query mentioning music.
  static final _command = RegExp(r'^(?:搜歌|搜音乐|点歌|歌曲搜索|点播歌曲)(?:[\s:：]+|(?=[《「“]))(.+)$');
  // Only the music editor strips a request prefix. A sentence in ordinary
  // search never opts the user into an external music catalogue.
  static final _listen = RegExp(r'^(?:(?:我)?想听|来一首|播放一首|帮我播放|播放(?=[\s:：《「“]))[\s:：]*(.+)$');
  static String musicWords(String text) {
    final input = text.trim();
    final phrase = _listen.firstMatch(input)?.group(1);
    return songCommand(input) ?? searchWords(phrase ?? input);
  }
  static String? songCommand(String text) {
    final body=_command.firstMatch(text.trim())?.group(1);
    if (body==null) return null;
    final cleaned=searchWords(body);
    return cleaned.isNotEmpty && cleaned.length<=120 ? cleaned : null;
  }

  // Accept "artist - title" and book-title marks without stripping
  // punctuation inside an artist name or losing a recording suffix.
  static String searchWords(String input) => input.trim()
      .replaceAll(RegExp(r'[《》「」『』“”]'),' ')
      .replaceAll(_credited,' ').replaceAll(_hanDivider,' ').replaceAll(_spaces,' ').trim();

  // Keep Latin hyphens (e.g. an artist's stage name). Split a compact
  // Chinese artist/title separator before asking a catalogue to search.
  static final _hanDivider = RegExp(r'(?<=[\u3400-\u9fff])[-–—:：/／|｜]+(?=[\u3400-\u9fff])');

  static bool isAlternate(String value) => _otherVersion.hasMatch(simplifiedKey(value));

  static final _credited = RegExp(r'\s+[-–—]\s+');
  static final _label = RegExp(
      r'\b(records?|recordings?|entertainment|music|label|official|distribution)\b|厂牌|唱片|音樂|音乐',
      caseSensitive:false);
  static final _credits = RegExp(r'\s+(?:ft\.?|feat\.?|featuring|&|×|x)\s+|\s*[,;、，；／/]\s*',
      caseSensitive:false);
  static final _presentation = RegExp(
      r'\s*[\[(【（](?:official\s+(?:audio|lyric\s+video|visualizer)|官方音频|官方音頻)[\])】）]\s*$',
      caseSensitive:false);

  /// A distributor may publish "Performer - Title" under a label account.
  /// Never infer a credit from a filename or discard a version suffix.
  static ({String name,String singer}) credits(String title, String artist, {bool public = false}) {
    var name=title.trim().replaceFirst(_presentation,'').trim();
    var singer=artist.trim();
    final split=_credited.firstMatch(name);
    if (split != null) {
      final first=name.substring(0,split.start).trim();
      final rest=name.substring(split.end).trim();
      if (first.isNotEmpty && rest.isNotEmpty) {
        if (sameArtist(first,singer)) {
          name=rest;
        } else if (sameArtist(rest,singer)) {
          name=first;
        } else if (public && _label.hasMatch(singer) && !_otherVersion.hasMatch(rest) &&
            !_otherVersion.hasMatch(first) && first.length<100) {
          singer=first;
          name=rest;
        }
      }
    }
    return (name:name,singer:singer);
  }

  static String key(String text) => simplifiedKey(_width(text)).toLowerCase()
      .replaceAll(_spaces, '').replaceAll('’', "'").replaceAll('‘', "'");

  // Only remove explicit film/TV theme credits. In particular "(movie ver.)",
  // "(TV size)", "(Live ...)" and "(Remix)" are part of the recording.
  static String title(String original) {
    final text = simplifiedKey(_width(original).trim());
    final caption = _subtitle.firstMatch(text);
    if (caption == null || caption.start == 0) return text;
    final note = (caption[1] ?? caption[2])!;
    if (!_role.hasMatch(note) || !_theme.hasMatch(note) || _otherVersion.hasMatch(note)) return text;
    return text.substring(0, caption.start).trimRight();
  }

  static String kana(String name) => String.fromCharCodes(name.codeUnits.map(
      (c) => c >= 0x30a1 && c <= 0x30f6 ? c - 0x60 : c));

  // Restricted kana reading for all-kana artist tags. Do not guess kanji
  // readings, drop featured performers, or substitute title translations.
  static const _kanaRows = [
    'あいうえお','かきくけこ','さしすせそ','たちつてと','なにぬねの','はひふへほ',
    'まみむめも','らりるれろ','がぎぐげご','ざじずぜぞ','だぢづでど','ばびぶべぼ','ぱぴぷぺぽ',
  ];
  static const _initials = ['','k','s','t','n','h','m','r','g','z','d','b','p'];
  static final _readings = <String,String>{
    for (int row=0; row<_kanaRows.length; row++)
      for (int i=0; i<5; i++) _kanaRows[row][i]: _initials[row]+'aiueo'[i],
    'や':'ya','ゆ':'yu','よ':'yo','わ':'wa','を':'wo','ん':'n','し':'shi',
    'ち':'chi','つ':'tsu','ふ':'fu','じ':'ji','ぢ':'ji','づ':'zu',
  };
  static String? romanArtist(String original) {
    final text = kana(key(original));
    if (text.length < 3 || text.length > 45 || !RegExp(r'^[ぁ-ん]+$').hasMatch(text)) return null;
    final out = StringBuffer();
    for (var i=0; i<text.length; i++) {
      var syllable = _readings[text[i]];
      if (syllable == null) return null;
      if (i+1 < text.length && syllable.length > 1 && syllable.endsWith('i')) {
        final small = 'ゃゅょ'.indexOf(text[i+1]);
        if (small != -1) {
          final root = syllable.substring(0,syllable.length-1);
          syllable = root + (const {'sh','ch','j'}.contains(root) ? '' : 'y') + 'auo'[small];
          i++;
        }
      }
      out.write(syllable);
    }
    return out.toString();
  }

  static bool sameArtist(String a, String b) {
    final x = kana(key(a)), y = kana(key(b));
    if (x.isEmpty || y.isEmpty) return false;
    if (x == y) return true;
    final left=a.split(_credits).where((v)=>v.trim().isNotEmpty).map((s)=>kana(key(s))).toList();
    final right=b.split(_credits).where((v)=>v.trim().isNotEmpty).map((s)=>kana(key(s))).toList();
    if (left.length>1 && left.length==right.length &&
        left.indexed.every((p)=>p.$2==right[p.$1])) return true;
    return romanArtist(x) == y || romanArtist(y) == x;
  }

  static bool sameTitle(String a, String b) {
    final x = key(title(a));
    return x.isNotEmpty && x == key(title(b));
  }

  static bool conflicts(String name, String album, String candidateAlbum) {
    if (candidateAlbum.isEmpty || candidateAlbum == album) return false;
    final special = _otherVersion.hasMatch(simplifiedKey('$name $album'));
    return !special && _otherVersion.hasMatch(simplifiedKey(candidateAlbum));
  }

  static bool matchesLocal(String query, String title, String artist, String label) =>
      MusicQuery(query).matches(title,artist,label);
}

/// Ordering for display only. Neither a title nor an uploader proves a
/// recording's identity. Playback alternatives still require native handles.
enum MusicRelevance { artistAndTitle, title, artist, partial, metadata, otherEdition, unrelated }

/// Prepare the user's input once when filtering a library. Keep the individual
/// fields separate: a substring that straddles two unrelated metadata fields
/// is not a match. Only the complete title + performer may be joined.
class MusicQuery {
  MusicQuery(String query) : _text=MusicNames.displayKey(MusicNames.searchWords(query)).toLowerCase();

  final String _text;
  bool get isEmpty => _text.isEmpty;
  late final _wanted = _edition(_text);
  late final _special = MusicNames.isAlternate(_text);
  late final _base = _wanted==0 ? _text : _text.replaceAll(_markers,' ');
  late final _needle = _key(_base);
  late final _terms = _base.split(_dividers).where((v)=>v.isNotEmpty).map(_key).toList();

  // Only search keys are punctuation-insensitive; never apply these rules to
  // stream identity, lyric selection or the text sent to a music service.
  static final _dividers = RegExp(
      r'''[\s\u200b\ufeff,;、:|/\\·._—–\-「」『』“”《》【】()\[\]!?。"'’‘]+''');
  static final _fieldBoundary = RegExp(r'\n|\s+[-–—]\s+');
  static final _trackNumber = RegExp(r'^\s*\d{1,3}\s*(?:[._]|\s[-–—])\s*');
  static String _key(String value) =>
      MusicNames.kana(value.replaceAll(_dividers,''));

  // A title and a request can use different spellings of the same edition,
  // e.g. "现场" and "(Live)". Never treat those words as filler.
  static final _markers=RegExp(
    r'(\b(?:live|concert)\b|现场版?|演唱会|ライブ)|'
    r'(\bcover\b|翻唱版?|翻自|カバー)|'
    r'(\b(?:instrumental|karaoke)\b|伴奏版?|纯音乐|卡拉ok|カラオケ)');
  static int _edition(String value) {
    var mask=0;
    for (final match in _markers.allMatches(value)) {
      mask |= match[1]!=null ? 1 : match[2]!=null ? 2 : 4;
    }
    return mask;
  }

  bool matches(String title, String artist, String label) =>
      relevance(title,artist,label)!=MusicRelevance.unrelated;

  MusicRelevance relevance(String title, String artist, String label) {
    if (isEmpty) return MusicRelevance.partial;
    final name=MusicNames.displayKey(title).toLowerCase();
    final performer=MusicNames.displayKey(artist).toLowerCase();
    final extra=MusicNames.displayKey(label).toLowerCase();
    final version=_edition(name) | _edition(extra);
    if ((version & _wanted)!=_wanted) return MusicRelevance.unrelated;

    final track=_key(name);
    final singer=_key(performer);
    late final roman=MusicNames.romanArtist(artist);
    // Strip only neutral credits and recognised version words for finding
    // the song. The edition mask still affects ranking and requested versions.
    late final core=_key(MusicNames.title(name).replaceAll(_markers,' '));
    late final info=extra.replaceAll(MusicNames._hanDivider,'\n').split(_fieldBoundary)
        .map(_key).where((part)=>part.isNotEmpty).toList();
    bool pair(String t,String a) => t.isNotEmpty && a.isNotEmpty &&
        _needle.length==t.length+a.length && (_needle==a+t || _needle==t+a);
    bool includes(String term) => track.contains(term) || singer.contains(term) ||
        roman?.contains(term)==true || core.contains(term);

    MusicRelevance rank;
    if (_needle.isEmpty) {
      // "伴奏" alone is a valid edition filter. A punctuation-only input
      // must never turn into an unfiltered query.
      if (_wanted==0 && ![name,performer,extra].any((s)=>s.contains(_text))) {
        return MusicRelevance.unrelated;
      }
      rank=MusicRelevance.partial;
    } else if (pair(track,singer) || pair(core,singer) ||
        (roman!=null && (pair(track,roman) || pair(core,roman)))) {
      rank=MusicRelevance.artistAndTitle;
    } else if (_needle==track || _needle==core) {
      rank=MusicRelevance.title;
    } else if (_needle==singer || _needle==roman) {
      rank=MusicRelevance.artist;
    } else if (_terms.every(includes)) {
      rank=MusicRelevance.partial;
    } else if ((title.isEmpty && artist.isEmpty && _matchesFile(extra)) ||
        _terms.every((t)=>includes(t) || info.any((field)=>field.contains(t)))) {
      rank=MusicRelevance.metadata;
    } else {
      return MusicRelevance.unrelated;
    }
    if (version!=_wanted || (!_special && MusicNames._otherVersion.hasMatch(name+' '+extra))) {
      return MusicRelevance.otherEdition;
    }
    return rank;
  }

  // Unlabelled folder imports often only have "01. artist - title". Accept
  // either full order as a filename match, never as proof of the performer.
  bool _matchesFile(String name) {
    final filename=name.split('\n').first.replaceFirst(_trackNumber,'');
    final parts=filename.replaceAll(MusicNames._hanDivider,'\n').split(_fieldBoundary);
    if (parts.length!=2) return false;
    final a=_key(parts.first), b=_key(parts.last);
    return a.isNotEmpty && b.isNotEmpty && (_needle==a+b || _needle==b+a);
  }
}
