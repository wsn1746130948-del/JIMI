import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'timed_lyrics.dart';
import 'lyric_credits.dart';
import 'music_han.dart';
import 'music_names.dart';

/// Only tagged music or fields explicitly typed by the user are submitted.
/// There is deliberately no account ID, path, cover, media ID or audio here.
typedef LyricQuery = ({String title, String artist, String album, int seconds});
typedef LyricFetch = Future<Object?> Function(Uri uri);

/// Summary only. A catalogue result never represents a playable media URL.
enum LyricAvailability {
  synced('同步歌词'), plain('纯文字歌词'), instrumental('纯音乐'), unknown('暂无歌词');
  const LyricAvailability(this.label);
  final String label;

  static LyricAvailability of(Map item) {
    if (item['instrumental'] == true) return instrumental;
    if (item['hasSyncedLyrics'] == true) return synced;
    if (item['hasPlainLyrics'] == true) return plain;
    return unknown;
  }
}
typedef SongInfo = ({String title, String artist, String album, int seconds, LyricAvailability availability});

class LyricCatalog {
  LyricCatalog({LyricFetch? request}) : _request = request;
  final LyricFetch? _request;
  HttpClient? _client;
  int _revision = 0;

  void cancel() {
    _revision++;
    _client?.close(force: true);
    _client = null;
  }

  // Search and lyric matching use independent clients so a search in the
  // library can never cancel the line already being resolved by the player.
  Future<List<SongInfo>> search(String query) async {
    cancel();
    final ticket = _revision;
    final text = query.trim();
    if (text.isEmpty || text.length > 120) return const [];
    final client = _request == null
        ? (HttpClient()
          ..userAgent = 'JIMI-Oxygen/1.0 (Android; music catalogue)'
          ..connectionTimeout = const Duration(seconds: 4))
        : null;
    _client = client;
    try {
      final uri = Uri.https('lrclib.net', '/api/v2/search', {'q': text});
      final response = await (_request?.call(uri) ?? _read(uri, client!))
          .timeout(const Duration(seconds: 7));
      if (response is! List || ticket != _revision) return const [];
      final results = response.take(20).toList();
      // A popular title can fill the first page with namesakes or malformed
      // tags. Query the title field once when the broad search is ambiguous.
      // Keep the first page usable if the supplementary request fails.
      final spelling = _kanaCredit(text, results);
      if (spelling != null || _ambiguous(text,results)) {
        final byTitle = Uri.https('lrclib.net','/api/v2/search',spelling ?? {'track_name':text});
        try {
          final extra = await (_request?.call(byTitle) ?? _read(byTitle,client!))
              .timeout(const Duration(seconds: 3));
          if (ticket != _revision) return const [];
          if (extra is List) results.addAll(extra.take(20));
        } on Exception {
          if (ticket != _revision) return const [];
        }
      }
      final songs = <SongInfo>[];
      final seen = <(String, String),int>{};
      for (final item in results) {
        if (item is! Map || item['trackName'] is! String || item['artistName'] is! String) continue;
        final title = (item['trackName'] as String).trim();
        final artist = (item['artistName'] as String).trim();
        final length = item['duration'];
        if (title.isEmpty || title.length > 180 || artist.length > 180) continue;
        final key = (MusicNames.key(MusicNames.title(title)),MusicNames.key(artist));
        final info = (title: title, artist: artist, availability:LyricAvailability.of(item),
            album: item['albumName'] is String && (item['albumName'] as String).length <= 180
                ? item['albumName'] as String : '',
            seconds: length is num && length.isFinite && length > 0 ? length.round() : 0);
        final previous = seen[key];
        if (previous == null) {
          seen[key] = songs.length;
          songs.add(info);
        } else if (info.availability.index < songs[previous].availability.index && info.seconds > 0) {
          songs[previous] = info;
        }
      }
      final searchKey = MusicNames.key(text);
      int rank(SongInfo row) {
        final title = MusicNames.key(MusicNames.title(row.title));
        final artist = MusicNames.key(row.artist);
        if (title == artist || artist.isEmpty || row.seconds <= 0) return 8;
        final exact = title == searchKey || title+artist == searchKey || artist+title == searchKey;
        return (exact ? 0 : 4) + row.availability.index;
      }
      final ranked = songs.indexed.toList()..sort((a,b) {
        final order = rank(a.$2).compareTo(rank(b.$2));
        return order != 0 ? order : a.$1.compareTo(b.$1);
      });
      return ranked.map((entry)=>entry.$2).toList();
    } finally {
      client?.close(force: true);
      if (_client == client) _client = null;
    }
  }

  // Some labels distribute artist names in kana while catalogues index the
  // Latin spelling. Limit this retry to an artist token we can independently
  // read and a separate title. A full result must preserve both credits.
  static Map<String,String>? _kanaCredit(String text,List<dynamic> rows) {
    final parts = text.split(RegExp(r'\s+'));
    if (parts.length < 2) return null;
    final typed = MusicNames.key(text);
    for (final row in rows.whereType<Map>()) {
      if (row['artistName'] is! String || row['trackName'] is! String) continue;
      final title = MusicNames.key(MusicNames.title(row['trackName']));
      final artist = MusicNames.key(row['artistName']);
      if (typed == title+artist || typed == artist+title) return null;
    }
    for (final last in [true,false]) {
      final name = last ? parts.last : parts.first;
      final roman = MusicNames.romanArtist(name);
      if (roman == null) continue;
      if (!last && !rows.whereType<Map>().any((row) => row['artistName'] is String &&
          MusicNames.sameArtist(row['artistName'],name))) continue;
      final title = (last ? parts.take(parts.length-1) : parts.skip(1)).join(' ');
      final resolved = rows.whereType<Map>().any((row) =>
          row['artistName'] is String && row['trackName'] is String &&
          MusicNames.sameArtist(row['artistName'],name) && MusicNames.sameTitle(row['trackName'],title));
      if (resolved) return null;
      return {'track_name':title,'artist_name':roman};
    }
    return null;
  }

  static bool _ambiguous(String query, List<dynamic> rows) {
    if (rows.length < 16 || query.length < 3) return false;
    final q = MusicNames.key(query);
    final artists = <String,int>{};
    var noise = 0;
    for (final row in rows.whereType<Map>()) {
      if (row['trackName'] is! String || row['artistName'] is! String) continue;
      final title = MusicNames.key(row['trackName']);
      final artist = MusicNames.key(row['artistName']);
      if (q == artist+title || q == title+artist) return false;
      if (q == title && artist != q) artists[artist] = (artists[artist] ?? 0)+1;
      if (title == artist) noise++;
    }
    return artists.isEmpty || noise >= 3 ||
        (artists.length >= 4 && artists.values.every((count)=>count==1));
  }

  Future<Object?> _read(Uri uri, HttpClient client) async {
    final request = await client.getUrl(uri);
    request.followRedirects = false;
    request.headers.set(HttpHeaders.acceptHeader, 'application/json');
    final response = await request.close();
    if (response.statusCode == 404) return null;
    if (response.statusCode != 200) throw const HttpException('lyrics');
    const limit = 1536 * 1024;
    if (response.contentLength > limit) throw const FormatException('lyrics');
    final out = BytesBuilder(copy: false);
    await for (final bytes in response) {
      if (out.length + bytes.length > limit) throw const FormatException('lyrics');
      out.add(bytes);
    }
    return jsonDecode(utf8.decode(out.takeBytes()));
  }

  Future<TimedLyrics> find(LyricQuery query) async {
    cancel();
    final revision = _revision;
    if (query.title.trim().isEmpty || query.artist.trim().isEmpty || query.seconds <= 0) {
      return TimedLyrics.empty;
    }
    final client = _request == null
        ? (HttpClient()
          ..userAgent = 'JIMI-Oxygen/1.0 (Android; synchronized lyrics)'
          ..connectionTimeout = const Duration(seconds: 4))
        : null;
    _client = client;
    // Bound the whole lookup, including any alternate spelling and details.
    // A stalled provider must not occupy a separate seven seconds per step.
    final elapsed = Stopwatch()..start();
    Exception? failed;
    Future<Object?> get(Uri uri) async {
      if (revision != _revision) return null;
      final left = 10000 - elapsed.elapsedMilliseconds;
      if (left <= 0) throw TimeoutException('lyrics');
      try {
        return await (_request?.call(uri) ?? _read(uri, client!))
            .timeout(Duration(milliseconds:left.clamp(1,uri.path=='/api/get' ? 2400 : 3400)));
      } on Exception catch (error) {
        // A failed album query or a broken detail record must not prevent
        // a different matching ID from supplying its timed lyrics.
        failed=error;
        return null;
      }
    }
    final fields = {'track_name': query.title.trim(), 'artist_name': query.artist.trim()};
    TimedLyrics plain = TimedLyrics.empty;
    final visited = <int>{};
    final searches = <Uri>{};
    final candidates = <int,({double rank,bool synced})>{};
    var detailsFetched = 0;
    Future<void> checkIndex(Map<String,String> terms) async {
      if (revision != _revision) return;
      final uri = Uri.https('lrclib.net', '/api/v2/search', terms);
      if (!searches.add(uri)) return;
      final hits = await get(uri);
      if (revision != _revision || hits is! List) return;
      for (final row in hits.take(20)) {
        if (row is! Map || row['instrumental'] == true) continue;
        final id = row['id'];
        final synced = row['hasSyncedLyrics'] == true || row['hasWordSync'] == true;
        if (id is! int || id <= 0 || visited.contains(id) ||
            (!synced && row['hasPlainLyrics'] != true)) continue;
        final gap = _difference(query,row);
        if (!gap.isFinite) continue;
        final sameAlbum = query.album.isNotEmpty && row['albumName'] is String &&
            MusicNames.key(row['albumName']) == MusicNames.key(query.album);
        final rank = gap - (sameAlbum ? .35 : 0.0) - (row['hasWordSync'] == true ? .10 : 0.0);
        candidates[id] = (rank:rank,synced:synced);
      }
    }
    Future<TimedLyrics?> details({required bool timed}) async {
      final ordered = candidates.keys.where((id) => candidates[id]!.synced == timed &&
          !visited.contains(id)).toList()..sort((x,y) => candidates[x]!.rank.compareTo(candidates[y]!.rank));
      for (final id in ordered) {
        if (revision != _revision || detailsFetched >= 3) return null;
        visited.add(id);
        detailsFetched++;
        final item = await get(Uri.https('lrclib.net', '/api/get/$id'));
        if (revision != _revision) return TimedLyrics.empty;
        if (item is! Map || item['id'] != id) continue;
        final result = _pick(query,item);
        if (result.cues.isNotEmpty) return result;
        if (result.plain.isNotEmpty) plain = result;
        if (!timed && plain.hasText) break;
      }
      return null;
    }
    try {
      if (query.album.trim().isNotEmpty) {
        final exact = await get(Uri.https('lrclib.net', '/api/get', {
          ...fields, 'album_name': query.album.trim(), 'duration': '${query.seconds}',
        }));
        if (revision != _revision) return TimedLyrics.empty;
        final lyrics = _pick(query, exact);
        if (lyrics.cues.isNotEmpty) return lyrics;
        if (lyrics.hasText) plain = lyrics;
        if (exact is Map && exact['id'] is int && lyrics.hasText) visited.add(exact['id']);
      }
      // Prefer the full spelling. Only probe alternate metadata when no
      // compatible timeline was found, never broaden the duration gate.
      await checkIndex(fields);
      if (revision != _revision) return TimedLyrics.empty;
      final first = await details(timed:true);
      if (first != null) return first;
      final title = MusicNames.title(query.title);
      final artist = MusicNames.romanArtist(query.artist) ?? MusicNames.displayKey(query.artist);
      final alternate = title != query.title || artist != query.artist
          ? {'track_name':title,'artist_name':artist} : {'track_name':title};
      if (detailsFetched < 3 && title.isNotEmpty) {
        await checkIndex(alternate);
        if (revision != _revision) return TimedLyrics.empty;
        final retry = await details(timed:true);
        if (retry != null) return retry;
      }
      if (revision != _revision) return TimedLyrics.empty;
      if (detailsFetched<3 && title.isNotEmpty) {
        await checkIndex({'q':'$title $artist'});
        final combined=await details(timed:true);
        if (combined!=null) return combined;
      }
      // Some indexes return an empty result for simplified names even when
      // the traditional record exists. The same deadline and version checks
      // apply. This query sends no extra fields or private library data.
      if (detailsFetched<3 && revision==_revision && _hanTitle.hasMatch(title) &&
          !_kanaTitle.hasMatch(title)) {
        final other=traditionalLookup(title);
        if (other!=title && other!=query.title.trim()) {
          await checkIndex({'track_name':other});
          final timed=await details(timed:true);
          if (timed!=null) return timed;
        }
      }
      // A catalogue may put a Chinese recording under its international
      // artist credit only. Re-query the same authorised index, keeping the
      // complete singer list, edition and duration checks on both responses.
      final lead=LyricCredits.alternateSpelling(query.artist) ??
          LyricCredits.leadSpelling(query.artist);
      if (lead!=null && detailsFetched<3 && revision==_revision &&
          title.isNotEmpty && elapsed.elapsedMilliseconds<9000) {
        await checkIndex({'track_name':title,'artist_name':lead});
        final alias=await details(timed:true);
        if (alias!=null) return alias;
      }
      if (!plain.hasText) {
        final mislabeled = await details(timed:false);
        if (mislabeled != null) return mislabeled;
      }
      if (revision == _revision && !plain.hasText && failed!=null) throw failed!;
      return revision == _revision ? plain : TimedLyrics.empty;
    } on Exception {
      if (revision != _revision) return TimedLyrics.empty;
      if (plain.hasText) return plain;
      rethrow;
    } finally {
      client?.close(force: true);
      if (_client == client) _client = null;
    }
  }

  static final _hanTitle = RegExp(r'[\u4e00-\u9fff]');
  static final _kanaTitle = RegExp(r'[\u3040-\u30ff]');

  static double _difference(LyricQuery query, Map row) {
    if (row['trackName'] is! String || row['artistName'] is! String || row['duration'] is! num ||
        (row['duration'] as num) <= 0 || (row['trackName'] as String).length > 240 ||
        (row['artistName'] as String).length > 240 ||
        !LyricCredits.matches(query.title,query.artist,row['trackName'],row['artistName'],
          album:query.album,candidateAlbum:row['albumName'] is String ? row['albumName'] : '') ||
        MusicNames.conflicts(query.title,query.album,row['albumName'] is String ? row['albumName'] : '')) {
      return double.infinity;
    }
    final gap = ((row['duration'] as num).toDouble() - query.seconds).abs();
    return gap.isFinite && gap <= 2 ? gap : double.infinity;
  }

  static TimedLyrics _pick(LyricQuery query, Object? row) {
    if (row is! Map || row['instrumental'] == true || !_difference(query, row).isFinite) return TimedLyrics.empty;
    return TimedLyrics.read(row['syncedLyrics'] is String ? row['syncedLyrics'] : '',
        plainText: row['plainLyrics'] is String ? row['plainLyrics'] : '');
  }
}
