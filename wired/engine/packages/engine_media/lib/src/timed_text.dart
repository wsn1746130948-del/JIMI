/// Display starts at [start] and stops just before [end].
/// A final LRC cue has no end.
final class TimedCue {
  const TimedCue._(this.start, this.end, this.text);

  final Duration start;
  final Duration? end;

  /// Render as plain text. An empty LRC cue clears the previous line.
  final String text;
}

/// In-memory timeline for host-provided text. No file access or timers.
///
/// Lookup uses the playback position, so seeking in either direction does
/// not require a reset. Use [nextChangeAfter] to avoid polling on every frame.
final class TimedText {
  const TimedText._(this.cues);

  static const empty = TimedText._([]);
  final List<TimedCue> cues;

  static const _maxSource = 256 * 1024;
  static const _maxExpanded = _maxSource * 4;
  static const _maxRecords = 5000;
  static const _maxLine = 2048;
  static final _stamp = RegExp(r'\[(\d{1,4}):([0-5]?\d)(?:[.:](\d{1,3}))?\]');
  static final _word = RegExp(r'<\d{1,4}:[0-5]?\d(?:[.:]\d{1,3})?>');
  static final _offset =
      RegExp(r'\[offset:\s*([+-]?\d{1,7})\s*\]', caseSensitive: false);

  static int _fraction(String? digits) =>
      int.parse((digits ?? '').padRight(3, '0'));

  /// Parses repeated time tags and up to two distinct lines per timestamp.
  /// A positive file offset advances the text, even before the first frame.
  static TimedText parseLrc(String source) {
    if (source.isEmpty || source.length > _maxSource) return empty;
    final offset = int.tryParse(_offset.firstMatch(source)?[1] ?? '') ?? 0;
    final rows = <int, Set<String>>{};
    var count = 0;
    var expanded = 0;
    for (final line in source.split(RegExp(r'[\r\n]+'))) {
      if (line.length > _maxLine) continue;
      final starts = <int>[];
      for (final tag in _stamp.allMatches(line)) {
        if (++count > _maxRecords || starts.length >= 64) return empty;
        final seconds = int.parse(tag[1]!) * 60 + int.parse(tag[2]!);
        starts.add(seconds * 1000 + _fraction(tag[3]) - offset);
      }
      if (starts.isEmpty) continue;
      final text = line
          .replaceAll(_stamp, '')
          .replaceAll(_word, '')
          .replaceAll(_offset, '')
          .replaceAll('\uFEFF', '')
          .trim();
      for (final time in starts) {
        final lines = rows.putIfAbsent(time, () => <String>{});
        if (text.isNotEmpty && lines.length < 2 && lines.add(text)) {
          expanded += text.length + lines.length - 1;
          if (expanded > _maxExpanded) return empty;
        }
      }
    }
    if (!rows.values.any((lines) => lines.isNotEmpty)) return empty;
    final times = rows.keys.toList()..sort();
    return TimedText._(List.unmodifiable([
      for (var i = 0; i < times.length; i++)
        TimedCue._(
          Duration(milliseconds: times[i]),
          i + 1 < times.length ? Duration(milliseconds: times[i + 1]) : null,
          rows[times[i]]!.join('\n'),
        ),
    ]));
  }

  static const _srtTime = r'(\d{1,4}):([0-5]\d):([0-5]\d)[,.](\d{1,3})';
  static final _srtRange =
      RegExp('^$_srtTime' r'[ \t]*-->[ \t]*' '$_srtTime\$');
  static final _sequence = RegExp(r'^\d{1,10}$');

  static int _srtMs(RegExpMatch stamp, int first) {
    final minutes =
        int.parse(stamp[first]!) * 60 + int.parse(stamp[first + 1]!);
    final seconds = minutes * 60 + int.parse(stamp[first + 2]!);
    return seconds * 1000 + _fraction(stamp[first + 3]);
  }

  /// Parse SRT blocks, with or without sequence numbers. Overlapping
  /// captions form disjoint intervals so earlier text resumes after a
  /// shorter caption ends. Limits bound expansion from nested captions.
  static TimedText parseSrt(String source) {
    if (source.isEmpty || source.length > _maxSource) return empty;
    final input = source.replaceAll('\r\n', '\n').replaceAll('\r', '\n');
    final edges = <int, List<(int, String?)>>{};
    var id = 0;
    for (final block in input.split(RegExp(r'\n[ \t]*\n'))) {
      final lines = block.trim().split('\n');
      final header = _sequence.hasMatch(lines.first.trim()) ? 1 : 0;
      if (lines.length < header + 2) continue;
      final range = _srtRange.firstMatch(lines[header].trim());
      if (range == null) continue;
      final start = _srtMs(range, 1);
      final end = _srtMs(range, 5);
      if (start >= end) continue;
      final text = lines.skip(header + 1).join('\n').trim();
      if (text.isEmpty || text.length > _maxLine) continue;
      if (++id > _maxRecords) return empty;
      (edges[start] ??= []).add((id, text));
      (edges[end] ??= []).add((id, null));
    }
    if (edges.isEmpty) return empty;
    final times = edges.keys.toList()..sort();
    final active = <int, String>{};
    final result = <TimedCue>[];
    var total = 0;
    for (var i = 0; i + 1 < times.length; i++) {
      final start = times[i];
      for (final (id, text) in edges[start]!) {
        if (text == null) {
          active.remove(id);
        } else {
          active[id] = text;
        }
      }
      if (active.isEmpty) continue;
      if (active.length > 8) return empty;
      final text = active.values.toSet().join('\n');
      total += text.length;
      if (total > _maxExpanded) return empty;
      result.add(TimedCue._(
        Duration(milliseconds: start),
        Duration(milliseconds: times[i + 1]),
        text,
      ));
    }
    return TimedText._(List.unmodifiable(result));
  }

  /// First start strictly after [time].
  int _upperBound(Duration time) {
    var lo = 0, hi = cues.length;
    while (lo < hi) {
      final mid = (lo + hi) ~/ 2;
      if (cues[mid].start <= time) {
        lo = mid + 1;
      } else {
        hi = mid;
      }
    }
    return lo;
  }

  /// Returns -1 in a gap. Positive [delay] postpones display.
  int indexAt(Duration position, {Duration delay = Duration.zero}) {
    final time = position - delay;
    final index = _upperBound(time) - 1;
    if (index < 0) return -1;
    final end = cues[index].end;
    return end == null || time < end ? index : -1;
  }

  /// Returns null in a gap. Positive [delay] postpones display.
  TimedCue? cueAt(Duration position, {Duration delay = Duration.zero}) {
    final index = indexAt(position, delay: delay);
    return index < 0 ? null : cues[index];
  }

  /// Next boundary on the media clock, or null if nothing else will change.
  /// Recalculate after a seek, pause, playback speed or delay change.
  Duration? nextChangeAfter(Duration position,
      {Duration delay = Duration.zero}) {
    final time = position - delay;
    final next = _upperBound(time);
    if (next > 0) {
      final end = cues[next - 1].end;
      if (end != null && time < end) return end + delay;
    }
    return next == cues.length ? null : cues[next].start + delay;
  }
}
