import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/music/timed_lyrics.dart';

void main() {
  test('seconds, tenths, centiseconds, milliseconds, repeated timestamps', () {
    final lrc = TimedLyrics.parse('\uFEFF[ti:测试]\r\n[00:02.1][00:04.100]甲\r'
        '[00:01.23]乙\n[01:12]丙\n[00:04.10]甲\n[00:04.1]译文');
    expect(lrc.cues.map((c) => c.atMs), [1230, 2100, 4100, 72000]);
    expect(lrc.cues[2].text, '甲\n译文');
    expect(lrc.indexAt(0), -1);
    expect(lrc.indexAt(1229), -1);
    expect(lrc.indexAt(1230), 0);
    expect(lrc.indexAt(90000), 3);
    expect(lrc.indexAt(2100), 1);
    expect(lrc.indexAt(2099), 0);
  });

  test('tag offset, manual correction, empty breaks and enhanced LRC', () {
    final lrc = TimedLyrics.parse('[00:00.05]<00:00.05>开头\n[00:02.5]\n'
        '[00:05.001]结束\n[offset:+100]');
    expect(lrc.cues.first.text, '开头');
    expect(lrc.indexAt(0), 0);
    expect(lrc.cues[lrc.indexAt(2400)].text, '');
    expect(lrc.indexAt(4901), 2);
    expect(lrc.indexAt(4901, delayMs: 100), 1);
    expect(lrc.indexAt(4801, delayMs: -100), 2);
    expect(TimedLyrics.parse('[offset:-500]\n[00:01]甲').indexAt(1499), -1);
  });

  test('do not fake timing for plain text or accept unbounded input', () {
    for (final data in ['', '说明', '[ar:测试]', '[00:01]', '[00:71.1]甲',
        '[00:01]甲\n' * 5001, 'a' * 262145]) {
      expect(TimedLyrics.parse(data).cues, isEmpty);
    }
  });

  test('pause, resume, interrupt, backward seek and end use player snapshots', () {
    final time = MusicClock();
    final lyrics = TimedLyrics.parse('[00:01]甲\n[00:02]乙\n[00:03]丙');
    void update(int position, int now, bool running) => time.sample(
      positionMs: position, durationMs: 3600, running: running, nowMs: now);
    update(1950, 10, true);
    expect(lyrics.indexAt(time.at(59)), 0);
    expect(lyrics.indexAt(time.at(60)), 1);
    update(1980, 65, false);
    expect(lyrics.indexAt(time.at(9999)), 0);
    update(3000, 10001, false);
    expect(lyrics.indexAt(time.at(12151)), 2);
    update(0, 12200, true);
    expect(lyrics.indexAt(time.at(14200)), -1);
    update(3500, 14300, true);
    expect(time.at(14600), 3600);
  });
}
