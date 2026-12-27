part of 'music_session.dart';

/// One short-lived lookup per source, local to the current account. Native
/// code validates the handles again before resolving any alternative.
typedef _SourceLookup = ({
  String query, bool ordinary, int started, Future<List<LibrarySong>> task
});

/// Never merge by display label alone. The native identity includes title,
/// artist and edition; duration and ISRC protect similarly named releases.
List<LibrarySong> mergeMusicResults(Iterable<LibrarySong> candidates, String query) {
  final buckets = <String,List<_RecordingGroup>>{};
  final ordered = <_RecordingGroup>[];
  final seen = <String>{};
  final releases = <(String,String,String,int,String)>{};
  for (final item in candidates) {
    if (item.ref.isEmpty || !seen.add(item.ref)) continue;
    final canGroup = item.identity.isNotEmpty && item.seconds > 0 &&
        item.title.trim().isNotEmpty && item.artist.trim().isNotEmpty && item.sourceId.isNotEmpty;
    // Different catalogue IDs can describe an identical release. Keep one
    // row per source, without throwing away an independent fallback source.
    if (canGroup && !releases.add((item.sourceId,item.identity,
        MusicNames.key(item.album),item.seconds,item.isrc))) continue;
    final possible = canGroup ? buckets.putIfAbsent(item.identity, () => []) : null;
    // An unlabelled recording may match two incompatible releases. In
    // that case keep it separate instead of linking the editions by accident.
    final matches = possible?.where((candidate) => candidate.compatible(item)).take(2).toList();
    final match = matches?.length == 1 ? matches!.first : null;
    if (match != null && !match.sources.contains(item.sourceId)) {
      match.add(item);
    } else {
      final entry = _RecordingGroup(item);
      ordered.add(entry);
      possible?.add(entry);
    }
  }
  return rankMusicResults(ordered.map((group)=>group.value()),query);
}

/// Stable across equal matches so a preferred source stays first. This also
/// accepts local rows with no provider ref and never changes queue indices.
/// Local search can request filtering in the same pass. A provider may support
/// additional names, so do not filter the provider's result set by default.
List<LibrarySong> rankMusicResults(Iterable<LibrarySong> candidates, String query,
    {bool filter = false}) {
  final lookup=MusicQuery(query);
  if (lookup.isEmpty) return candidates.toList();
  final groups=List.generate(MusicRelevance.values.length,(_) => <LibrarySong>[]);
  for (final song in candidates) {
    final rank=lookup.relevance(song.title,song.artist,song.searchLabel);
    if (filter && rank==MusicRelevance.unrelated) continue;
    groups[rank.index].add(song);
  }
  return [for(final group in groups) ...group];
}

class _RecordingGroup {
  _RecordingGroup(this.first) : sources = {first.sourceId}, isrc = first.isrc,
      shortest = first.seconds, longest = first.seconds;
  final LibrarySong first;
  final Set<String> sources;
  final List<String> others = [];
  String isrc;
  int shortest, longest;

  bool compatible(LibrarySong row) =>
      row.seconds >= longest-2 && row.seconds <= shortest+2 &&
      (isrc.isEmpty || row.isrc.isEmpty || isrc == row.isrc);

  void add(LibrarySong row) {
    sources.add(row.sourceId);
    if (isrc.isEmpty) isrc=row.isrc;
    if (row.seconds < shortest) shortest=row.seconds;
    if (row.seconds > longest) longest=row.seconds;
    others.add(row.ref);
  }

  LibrarySong value() => others.isEmpty ? first : LibrarySong(first.index,first.label,
    first.title,first.artist,ref:first.ref,source:first.source,sourceId:first.sourceId,
    seconds:first.seconds,album:first.album,identity:first.identity,isrc:first.isrc,
    releaseKey:first.releaseKey,alternatives:List.unmodifiable(others));
}
