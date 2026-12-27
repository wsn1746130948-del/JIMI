/// A musical position, never a frame counter. An empty cue is a real break
/// (e.g. an instrumental interval), so the previous line must stop glowing.
class LyricCue {
  const LyricCue(this.atMs, this.text);
  final int atMs;
  final String text;
}

/// LRC, including repeated time tags, fractional seconds and translated lines.
/// Never estimate a timeline for plain text: the user should be able to tell
/// immediately when no synchronized lyrics are available.
class TimedLyrics {
  const TimedLyrics._(this.cues, [this.plain = const []]);
  static const empty = TimedLyrics._([]);
  final List<LyricCue> cues;
  final List<String> plain;
  bool get hasText => cues.isNotEmpty || plain.isNotEmpty;

  /// Keep unsynchronized text readable without manufacturing timestamps.
  /// Invalid time tags and binary selections should still be rejected.
  static TimedLyrics read(String text, {String? plainText}) {
    final timed = parse(text);
    if (timed.cues.isNotEmpty) return timed;
    // Some catalogues store a valid LRC in the plain-text column. Accept
    // explicit time tags, but never invent timestamps for unsynced text.
    if (plainText != null && plainText != text && plainText.contains('[')) {
      final fallback = parse(plainText);
      if (fallback.cues.isNotEmpty) return fallback;
    }
    final raw = (plainText ?? text).replaceFirst('\uFEFF','').trim();
    if (raw.isEmpty || raw.length > 256*1024 ||
        RegExp(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ufffd]').hasMatch(raw) ||
        RegExp(r'\[\d{1,4}:|^\s*(?:\{|"|<\?xml|<!DOCTYPE|<html)',caseSensitive:false).hasMatch(raw)) {
      return empty;
    }
    final lines = raw.split(RegExp(r'\r\n?|\n'));
    if (lines.length > 5000 || lines.any((line) => line.length > 2048)) return empty;
    final content = lines.where((line) => !RegExp(
      r'^\s*\[(?:ar|al|ti|au|by|offset|length|re|ve|id):.*\]\s*$', caseSensitive:false
    ).hasMatch(line)).toList();
    if (!content.any((line) => line.trim().isNotEmpty)) return empty;
    return TimedLyrics._(const [], List.unmodifiable(content));
  }

  static final _stamp = RegExp(r'\[(\d{1,4}):([0-5]?\d)(?:[.:](\d{1,3}))?\]');
  static final _word = RegExp(r'<(?:\d{1,4}:\d{1,2}(?:[.:]\d{1,3})?|\d{1,8},\d{1,8})>');
  static final _offset = RegExp(r'\[offset:\s*([+-]?\d{1,7})\s*\]', caseSensitive: false);

  static TimedLyrics parse(String source) {
    if (source.isEmpty || source.length > 256 * 1024) return empty;
    final offset = int.tryParse(_offset.firstMatch(source)?[1] ?? '') ?? 0;
    final rows = <int, Set<String>>{};
    var count = 0;
    for (final line in source.split(RegExp(r'[\r\n]+'))) {
      if (line.length > 2048) continue;
      final times = <int>[];
      for (final tag in _stamp.allMatches(line)) {
        if (++count > 5000 || times.length >= 64) return empty;
        final second = int.parse(tag[1]!) * 60 + int.parse(tag[2]!);
        final ms = int.parse((tag[3] ?? '').padRight(3, '0'));
        // A positive LRC offset advances the lyric, including the first line.
        times.add(second * 1000 + ms - offset);
      }
      if (times.isEmpty) continue;
      final text = line.replaceAll(_stamp, '').replaceAll(_word, '')
          .replaceAll(_offset, '').replaceAll('\uFEFF', '').trim();
      for (final time in times) {
        final values = rows.putIfAbsent(time, () => <String>{});
        if (text.isNotEmpty && values.length < 2) values.add(text);
      }
    }
    if (!rows.values.any((lines) => lines.isNotEmpty)) return empty;
    final times = rows.keys.toList()..sort();
    return TimedLyrics._(List.unmodifiable([
      for (final time in times) LyricCue(time, rows[time]!.join('\n')),
    ]));
  }

  /// Last cue at or before the playhead. This also handles a backward seek,
  /// a pause before the intro, a long gap, and a seek across many verses.
  /// A positive manual correction delays the words ("歌词慢一点").
  int indexAt(int positionMs, {int delayMs = 0}) {
    final target = positionMs - delayMs;
    var lo = 0, hi = cues.length;
    while (lo < hi) {
      final mid = (lo + hi) ~/ 2;
      if (cues[mid].atMs <= target) {
        lo = mid + 1;
      } else {
        hi = mid;
      }
    }
    return lo - 1;
  }

  /// Start moving the *viewport* a little before a cue. The next row is in
  /// position at the timestamp, even when frames are missed. Never change
  /// the lyric clock, the seek targets or the duration of an instrumental gap.
  static const rollMs = 180;
  double rollAt(int index, int positionMs, {int delayMs = 0}) {
    if (index < 0 || index + 1 >= cues.length) return 0;
    final next = cues[index + 1].atMs;
    final window = ((next - cues[index].atMs) * .45).clamp(1.0, rollMs.toDouble());
    final left = next + delayMs - positionMs;
    if (left >= window) return 0;
    if (left <= 0) return 1;
    final t = 1 - left / window;
    return t * t * (3 - 2 * t);
  }
}

/// Media3 supplies periodic snapshots plus events for discontinuities, stalls
/// and focus changes. Interpolate for at most one missed snapshot. In a stall
/// the clock stops even if the platform channel has temporarily fallen silent.
class MusicClock {
  int _position = 0, _anchor = 0;
  double _speed = 1;
  int durationMs = 0;
  bool running = false;

  void sample({required int positionMs, required int durationMs,
      required bool running, required int nowMs, double speed = 1,
      int? sampledAtMs, int? receivedAtMs}) {
    // Use wall time only to estimate the channel transit. Keep interpolation
    // monotonic, and ignore old packets, clock jumps and pre-timestamp hosts.
    final lag = running && sampledAtMs != null && sampledAtMs > 0 && receivedAtMs != null
        ? receivedAtMs - sampledAtMs : 0;
    _speed = speed.isFinite ? speed.clamp(0.0, 4.0) : 1;
    _position = positionMs + (lag >= 0 && lag <= 500 ? (lag * _speed).round() : 0);
    _anchor = nowMs;
    this.durationMs = durationMs < 0 ? 0 : durationMs;
    this.running = running;
  }

  int at(int nowMs) {
    final delta = running ? ((nowMs - _anchor).clamp(0, 500) * _speed).round() : 0;
    return (_position + delta).clamp(0, durationMs > 0 ? durationMs : 0x7fffffff);
  }
}
