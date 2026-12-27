import 'music_names.dart';

/// Metadata for a fixed CC0 catalogue. Only a catalogue key crosses back to
/// Android. A search result, script or Flet control cannot choose a media URL.
class OpenTrack {
  OpenTrack._(this.id,this.title,this.original,this.group,this.genre,this.duration,this.included,
      this.initiallyCached,this.singer,this.album);
  final String id,title,original,group,genre,singer,album;
  bool get vocal => singer.isNotEmpty;
  final int duration;
  final bool included,initiallyCached;
  late final String _search = MusicNames.key(
      vocal ? '$title $singer $album $group ${_keywords[genre] ?? ""}'
          : '$title $original $group $genre Open Lo-Fi 原创 轻音乐 ${_keywords[genre] ?? ""}');
  bool matches(String text) => text.isEmpty ||
      text.trim().split(RegExp(r'\s+')).every((term) => _search.contains(MusicNames.key(term)));

  static const _keywords = {
    'opera':'中文 中文歌 华语 华语歌 京剧 戏曲 老唱片 人声 有歌词 同步歌词',
    'indie-vocal':'英语 英文 英文歌 英语歌 独立民谣 歌曲 folk',
    'chillhop':'放松 舒缓 休闲',
    'jazzhop':'爵士乐 咖啡 萨克斯',
    'ambient-lofi':'安静 空灵 睡眠',
    'soul-rnb':'灵魂乐 R&B',
    'asian-lofi':'亚洲 东方 竹林',
    'funk-soul':'律动 放克',
    'seasonal-weather':'春夏秋冬 天气',
    'late-night':'夜晚 深夜 夜跑 通勤',
    'activities':'学习 工作 阅读',
    'hybrid':'电影 配乐',
  };

  static OpenTrack? decode(Map row) {
    final id=row['id'],title=row['title'],original=row['original'];
    final group=row['group'],genre=row['genre'],ms=row['duration'];
    if (id is! String || id.isEmpty || title is! String || original is! String ||
        group is! String || genre is! String || ms is! int || ms<=0) return null;
    return OpenTrack._(id,title,original,group,genre,ms,row['included']==true,row['cached']==true,
      row['singer'] is String ? row['singer'] : '',row['album'] is String ? row['album'] : '');
  }
}
