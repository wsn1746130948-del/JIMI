import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/material.dart';

import 'glass_light.dart';
import 'music_session.dart';
import 'timed_lyrics.dart';

/// Measure a small window of real lines, including translations. Its height
/// determines the next stop; a fixed row height would overlap wrapped CJK text.
class GlassLyrics extends StatefulWidget {
  const GlassLyrics({super.key, required this.music, required this.motion,
    this.expanded = false, this.onSettings});
  final MusicSession music;
  final GlassMotion motion;
  final bool expanded;
  final VoidCallback? onSettings;

  @override
  State<GlassLyrics> createState() => _GlassLyricsState();
}

class _GlassLyricsState extends State<GlassLyrics> {
  late final _Lines _lines = _Lines(widget.music, widget.motion, widget.expanded);

  @override
  void dispose() {
    _lines.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final music = widget.music;
    _lines.font = Theme.of(context).textTheme.titleLarge?.fontFamily;
    final plain = music.lyrics.plain;
    if (plain.isNotEmpty) {
      final wide = widget.expanded;
      final ink = wide ? widget.motion.ink : Colors.white;
      return Padding(padding: wide ? const EdgeInsets.symmetric(horizontal: 26)
          : const EdgeInsets.fromLTRB(78,48,12,12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('纯文字歌词 · 可上下滑动', style: TextStyle(fontSize:12,color:ink.withValues(alpha:.68))),
          const SizedBox(height:10),
          Expanded(child: ListView.builder(key:ObjectKey(plain), primary:false,
            padding: EdgeInsets.zero, itemCount:plain.length,
            itemBuilder: (_, i) => Padding(padding: EdgeInsets.only(bottom:wide ? 16 : 8),
              child: Text(plain[i],style:TextStyle(color:ink, height:1.45,
                  fontSize:wide ? 20 : 15,fontWeight:FontWeight.w600))))),
        ]));
    }
    if (music.lyrics.cues.isEmpty) {
      return Align(
        alignment: Alignment.center,
        child: Padding(
          padding: EdgeInsets.only(left: widget.expanded ? 0 : 52),
          child: TextButton(
            onPressed: music.failedSearch && music.online && !music.looking && music.taggedTitle.isNotEmpty
                ? () => music.lookup(music.title,music.artist,music.album) : widget.onSettings,
            style: TextButton.styleFrom(foregroundColor: widget.expanded ? widget.motion.ink : Colors.white),
            child: Text(music.lyricStatus, style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600)),
          ),
        ),
      );
    }
    return Semantics(
      label: '同步歌词',
      child: GestureDetector(
        behavior: HitTestBehavior.translucent,
        onTapUp: (tap) {
          if (!music.seekable) return;
          for (final target in _lines.hitAreas.entries) {
            if (target.value.contains(tap.localPosition)) {
              music.seek(target.key);
              return;
            }
          }
        },
        child: RepaintBoundary(child: CustomPaint(painter: _lines, size: Size.infinite)),
      ),
    );
  }
}

class _Lines extends CustomPainter {
  _Lines(this.music, this.motion, this.expanded) : super(repaint: Listenable.merge([motion, music]));
  final MusicSession music;
  final GlassMotion motion;
  final bool expanded;
  final Map<int, TextPainter> _text = {};
  String? _font;
  set font(String? value) {
    if (_font == value) return;
    _font = value;
    dispose();
  }
  final Map<int, Rect> hitAreas = {};
  Size _bounds = Size.zero;
  TimedLyrics _source = TimedLyrics.empty;
  int _index = -1, _before = -1, _start = 0;

  void dispose() {
    for (final paragraph in _text.values) {
      paragraph.dispose();
    }
    _text.clear();
  }

  static double _blur(int delta) => switch (delta) {
    0 => 0, -1 => .00398, 1 => .00306, 2 => .00449, _ => .006,
  };
  double _opacity(int delta) => switch (delta) {
    0 => 1, -1 => .55, 1 => .88, 2 => .76,
    _ => expanded ? .46 : delta == 3 ? .29 : 0,
  };

  @override
  void paint(Canvas canvas, Size size) {
    if (size.isEmpty || !size.isFinite) return;
    final current = music.cue, now = motion.elapsed.inMilliseconds;
    if (music.lyrics != _source || _bounds != size) {
      dispose();
      _bounds = size;
      _source = music.lyrics;
      _before = _index = current;
    }
    if (current != _index) {
      _before = (current - _index).abs() == 1 && !motion.reduced ? _index : current;
      _index = current;
      _start = now;
    }
    final elapsed = now - _start;
    if (elapsed >= 400) _before = _index;
    final width = size.width;
    final lineWidth = width * (expanded ? .86 : .71);
    final left = width * (expanded ? .07 : .2525);
    final em = expanded ? math.min(29.0, width * .064) : width * .0521;
    final anchor = expanded ? size.height * .36 : size.height * .2455 + .033*width;
    final spacing = expanded ? .065*width : .0511*width;
    final limit = expanded ? (size.height / (em * 1.25 + spacing)).ceil() + 2 : 5;
    final first = math.max(0, _index - (expanded ? limit : 2));
    final end = math.min(_source.cues.length, _index + limit + 1);
    _text.removeWhere((i, p) {
      if (i >= first && i < end) return false;
      p.dispose();
      return true;
    });
    final tops = <int, double>{};
    var y = 0.0;
    for (int i = first; i < end; i++) {
      tops[i] = y;
      final paragraph = _text.putIfAbsent(i, () {
        final line = _source.cues[i].text;
        final p = TextPainter(
          text: TextSpan(text: line.isEmpty ? ' ' : line, style: TextStyle(
            color: Colors.white, fontFamily: _font, fontSize: em, height: 1.25,
            fontWeight: FontWeight.w700, letterSpacing: em * .032,
          )),
          textDirection: TextDirection.ltr,
          maxLines: expanded ? 12 : 3,
          ellipsis: '…',
        );
        p.layout(maxWidth: lineWidth);
        return p;
      });
      y += paragraph.height + spacing;
    }
    // Before the first cue no line is sung yet. Keep the first line dim.
    double origin(int index) => tops[index] ?? -(em * 1.25 + spacing);
    hitAreas.clear();
    final bounds = Offset.zero & size;
    canvas.saveLayer(bounds, Paint());
    for (int i = first; i < end; i++) {
      if (_source.cues[i].text.isEmpty) continue;
      final to = i - _index, from = i - _before;
      final delay = to <= 0 ? 0 : (to == 1 ? 22 : to == 2 ? 66 : 98);
      final move = _before == _index ? 1.0 : const Cubic(.22, .6, .19, 1)
          .transform(((elapsed - delay) / 295).clamp(0, 1));
      final focus = _before == _index ? 1.0 : Curves.easeInOut.transform(
          ((elapsed - (to < 2 ? 0 : delay)) / (to == 0 ? 138 : 210)).clamp(0, 1));
      final top = anchor + tops[i]! - ui.lerpDouble(origin(_before), origin(_index), move)!;
      final p = _text[i]!;
      final rect = Rect.fromLTWH(left, top, lineWidth, p.height);
      if (!rect.overlaps(bounds)) continue;
      final opacity = ui.lerpDouble(_opacity(from), _opacity(to), focus)!;
      if (opacity < .02) continue;
      final blur = ui.lerpDouble(_blur(from), _blur(to), focus)! * width * (expanded ? .65 : 1);
      final strength = ui.lerpDouble(from == 0 ? 1 : 0, to == 0 ? 1 : 0, focus)!;
      // Divide the whitespace between neighbours, too. A tap on the top or
      // bottom of a blurred glyph should not land in a dead strip.
      hitAreas[_source.cues[i].atMs + music.delayMs] = rect.inflate(spacing * .5);
      final mask = Paint()..color = Colors.white.withValues(alpha: opacity);
      if (blur > .08) mask.imageFilter = ui.ImageFilter.blur(sigmaX: blur, sigmaY: blur);
      canvas.saveLayer(rect.inflate(3*blur + 2), mask);
      p.paint(canvas, rect.topLeft);
      final field = motion.field;
      final colors = <Color>[];
      for (int j = 0; j <= 12; j++) {
        final x = (left + lineWidth*j/12) / width;
        final h = rect.center.dy / size.height;
        if (expanded && !motion.dark) {
          final color = mix(motion.ink, motion.accent, .38 + .17*math.sin(x*3+motion.phase));
          colors.add(mix(color, motion.ink, strength*.89));
        } else {
          colors.add(mix(field.tint(x, h, focus: false), field.tint(x, h, focus: true), strength));
        }
      }
      // srcIn clips the moving light to the actual glyphs. The second pass
      // reflects a little extra white along their upper and lower surfaces.
      canvas.drawRect(rect.inflate(2), Paint()
        ..blendMode = BlendMode.srcIn
        ..shader = ui.Gradient.linear(rect.centerLeft, rect.centerRight, colors,
            [for (int j = 0; j <= 12; j++) j / 12]));
      if (!expanded || motion.dark) canvas.drawRect(rect.inflate(2), Paint()
        ..blendMode = BlendMode.srcATop
        ..shader = ui.Gradient.linear(rect.topCenter, rect.bottomCenter,
            const [Color(0x66ffffff), Color(0x00ffffff), Color(0x27ffffff)], const [0, .53, 1]));
      canvas.restore();
    }
    canvas.drawRect(bounds, Paint()..blendMode = BlendMode.dstIn
      ..shader = ui.Gradient.linear(bounds.topCenter, bounds.bottomCenter,
          const [Colors.transparent, Colors.white, Colors.white, Colors.transparent],
          [0, .10, expanded ? .86 : .73, .99]));
    if (!expanded) {
      canvas.drawRect(bounds, Paint()..blendMode = BlendMode.dstIn
        ..shader = ui.Gradient.radial(Offset(width * .85, size.height * .045), width*.31,
            const [Colors.transparent, Colors.white], const [.44, .87]));
    }
    canvas.restore();
  }

  @override
  bool shouldRepaint(_Lines oldDelegate) => oldDelegate != this;
}
