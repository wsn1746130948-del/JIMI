import 'package:engine_media/engine_media.dart';
import 'package:test/test.dart';

Duration ms(int n) => Duration(milliseconds: n);

void main() {
  group('LRC', () {
    test('mixed line endings, repeated tags and translations', () {
      final track = TimedText.parseLrc(
        '\uFEFF[ti:操作说明]\r\n[0:03.5][0:05:500]开启\r'
        '[00:01.04]待机\n[00:03.50]开启\n[00:03.500]Start\n'
        '[00:03.5]第三行\n[01:00]<01:00.000>结束',
      );
      expect(track.cues.map((c) => c.start.inMilliseconds),
          [1040, 3500, 5500, 60000]);
      expect(track.cues.map((c) => c.text), ['待机', '开启\nStart', '开启', '结束']);
      expect(track.cues.first.end, ms(3500));
      expect(track.cues.last.end, isNull);
      expect(track.cueAt(ms(1039)), isNull);
      expect(track.cueAt(ms(1040))?.text, '待机');
      expect(track.cueAt(ms(99999))?.text, '结束');
      expect(track.indexAt(ms(3500)), 1);
      expect(track.indexAt(ms(3499)), 0);
      expect(track.cues.clear, throwsUnsupportedError);
    });

    test('file offset, user delay, backward seek and explicit blank', () {
      final track = TimedText.parseLrc(
        '[0:00.010]一楼\n[0:01]\n[0:02]二楼\n[Offset:+200]',
      );
      expect(track.cues.first.start, ms(-190));
      expect(track.cueAt(Duration.zero)?.text, '一楼');
      expect(track.cueAt(ms(800))?.text, isEmpty);
      expect(track.cueAt(ms(1800))?.text, '二楼');
      expect(track.cueAt(ms(1800), delay: ms(1))?.text, isEmpty);
      expect(track.cueAt(ms(1799), delay: ms(-1))?.text, '二楼');
      expect(track.nextChangeAfter(ms(800), delay: ms(100)), ms(900));
      expect(track.nextChangeAfter(ms(900), delay: ms(100)), ms(1900));
      expect(track.nextChangeAfter(ms(1900), delay: ms(100)), isNull);
      final delayed = TimedText.parseLrc('[offset:-100]\n[0:00]测试');
      expect(delayed.indexAt(ms(99)), -1);
      expect(delayed.indexAt(ms(100)), 0);
    });

    test('rejects invalid timing and excessive expansion', () {
      final expanded = StringBuffer();
      for (var row = 0; row < 20; row++) {
        for (var col = 0; col < 64; col++) {
          expanded.write('[${row * 64 + col}:00]');
        }
        expanded.writeln('长' * 1000);
      }
      for (final text in [
        '',
        '没有时间码',
        '[ar:说明]',
        '[00:00]',
        '[00:60.1]越界',
        '[00:01]' + '长' * 2049,
        '[00:01]' * 65 + '过多',
        '[00:01]重复\n' * 5001,
        '[00:01]正常\n' + 'a' * (256 * 1024),
        expanded.toString(),
      ]) {
        expect(TimedText.parseLrc(text), same(TimedText.empty));
      }
    });
  });

  group('SRT', () {
    test('mixed numbering, out-of-order blocks and gaps', () {
      final track = TimedText.parseSrt(
        '\uFEFF2\r\n00:00:04,000 --> 00:00:05,000\r\n完成\r\n \r\n'
        '00:00:00.5 --> 00:00:02.01\n请确认\nConfirm',
      );
      expect(track.cues.length, 2);
      expect(track.nextChangeAfter(Duration.zero), ms(500));
      expect(track.cueAt(ms(500))?.text, '请确认\nConfirm');
      expect(track.nextChangeAfter(ms(500)), ms(2010));
      expect(track.cueAt(ms(2010) - const Duration(microseconds: 1))?.text,
          '请确认\nConfirm');
      expect(track.cueAt(ms(2010)), isNull);
      expect(track.nextChangeAfter(ms(2010)), ms(4000));
      expect(track.indexAt(ms(4000), delay: ms(100)), -1);
      expect(track.nextChangeAfter(ms(4000), delay: ms(100)), ms(4100));
      expect(track.nextChangeAfter(ms(4000), delay: ms(-100)), ms(4900));
      expect(track.cueAt(ms(4100), delay: ms(100))?.text, '完成');
      expect(track.cueAt(ms(5000)), isNull);
      expect(track.nextChangeAfter(ms(5000)), isNull);
      expect(track.indexAt(ms(4999)), 1);
    });

    test('restores overlapping captions at exact boundaries', () {
      final track = TimedText.parseSrt(
        '00:00:01,000 --> 00:00:05,000\n施工\n\n'
        '00:00:02,000 --> 00:00:03,000\n左转\n\n'
        '00:00:03,000 --> 00:00:04,000\n右转\n\n'
        '00:00:03,000 --> 00:00:04,000\n右转',
      );
      expect(track.cues.map((c) => c.text), ['施工', '施工\n左转', '施工\n右转', '施工']);
      expect(track.cueAt(ms(3000))?.text, '施工\n右转');
      expect(track.cueAt(ms(4000))?.text, '施工');
      expect(track.cueAt(ms(2999))?.text, '施工\n左转');
      expect(track.nextChangeAfter(ms(3000)), ms(4000));
    });

    test('skips malformed blocks without extending an earlier interval', () {
      final track = TimedText.parseSrt(
        '1\n00:00:01,000 --> 00:00:02,000\n第一步\n\n'
                '2\n00:00:04,000 --> 00:00:03,000\n反向\n\n'
                '00:00:03,000 --> 00:00:03,000\n零时长\n\n'
                '00:00:60,000 --> 00:02:00,000\n越界\n\n'
                '00:00:04,000 --> 00:00:05,000\n' +
            '长' * 2049 +
            '\n\n3\n00:00:05,000 --> 00:00:06,000\n第二步',
      );
      expect(track.cues.map((c) => c.text), ['第一步', '第二步']);
      expect(track.indexAt(ms(3000)), -1);
      expect(track.indexAt(ms(60000)), -1);
    });

    test('caps block count, overlapping captions and expanded text', () {
      const span = '00:00:00,000 --> 00:00:02,000\n';
      final nested = StringBuffer('00:00:00,000 --> 00:10:00,000\n')
        ..write('长' * 2000)
        ..write('\n\n');
      for (var i = 0; i < 600; i += 2) {
        final start = i.toString().padLeft(3, '0');
        final end = (i + 1).toString().padLeft(3, '0');
        nested.write('00:00:00,$start --> 00:00:00,$end\n提示\n\n');
      }
      for (final text in [
        '',
        '没有时间码',
        (span + '说明\n\n') * 9,
        (span + '甲\n\n') * 5001,
        span + '检查\n\n' + 'a' * (256 * 1024),
        nested.toString(),
      ]) {
        expect(TimedText.parseSrt(text), same(TimedText.empty));
      }
      expect(TimedText.empty.indexAt(Duration.zero), -1);
      expect(TimedText.empty.cueAt(Duration.zero), isNull);
      expect(TimedText.empty.nextChangeAfter(Duration.zero), isNull);
    });
  });
}
