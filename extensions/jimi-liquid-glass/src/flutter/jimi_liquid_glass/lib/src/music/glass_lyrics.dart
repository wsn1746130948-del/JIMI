import 'dart:async';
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

ui.Shader _edges(Rect bounds, bool expanded) {
  // Sample a smoothstep ramp instead of a linear fade ending abruptly at
  // the clipping rectangle. Keep a generous clear centre on short screens.
  final bottom = expanded ? .14 : .27;
  return ui.Gradient.linear(bounds.topCenter, bounds.bottomCenter,
      const [Colors.transparent, Color(0x28ffffff), Color(0x80ffffff),
        Color(0xd7ffffff), Colors.white, Colors.white, Color(0xd7ffffff),
        Color(0x80ffffff), Color(0x28ffffff), Colors.transparent],
      [0, .03, .06, .09, .12, 1-bottom, 1-bottom*.75, 1-bottom*.5,
        1-bottom*.25, 1]);
}

class _GlassLyricsState extends State<GlassLyrics> with SingleTickerProviderStateMixin {
  late final _frames = AnimationController(vsync: this);
  late _Lines _lines;
  Timer? _resume;
  double _distance = 0, _last = 0;
  bool _dragging = false;

  @override
  void initState() {
    super.initState();
    _bind();
  }

  void _bind() {
    _lines = _Lines(widget.music, widget.motion, widget.expanded, _frames);
    widget.music.addListener(_refresh);
    widget.motion.addListener(_refresh);
  }

  @override
  void didUpdateWidget(GlassLyrics oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.music == widget.music && oldWidget.motion == widget.motion &&
        oldWidget.expanded == widget.expanded) return;
    _unbind(oldWidget);
    _bind();
  }

  void _unbind(GlassLyrics old) {
    old.music.removeListener(_refresh);
    old.motion.removeListener(_refresh);
    _reset();
    _lines.dispose();
  }

  void _reset() {
    _resume?.cancel();
    _frames.stop();
    _frames.removeListener(_coast);
    _dragging = false;
    _lines.follow();
  }

  void _refresh() {
    final music = widget.music;
    if (_lines.source != music.lyrics || _lines.track != music.key) {
      _reset();
      _lines.changeSource();
      return;
    }
    if (!music.playing || widget.motion.reduced || _lines.browsing || _frames.isAnimating) {
      return;
    }
    // Ambient light is intentionally throttled. Only wake this repaint
    // boundary at display refresh rate for the approach to the next line.
    final cues = music.lyrics.cues;
    final next = music.cue + 1;
    if (next > 0 && next < cues.length &&
        cues[next].atMs + music.delayMs - music.position <= TimedLyrics.rollMs + 45) {
      _frames.value = 0;
      _frames.animateTo(1, duration: const Duration(milliseconds: 240));
    }
  }

  void _begin(DragStartDetails details) {
    _reset();
    _dragging = _lines.grab();
    _frames.value = 0;
  }

  void _drag(DragUpdateDetails details) {
    if (!_dragging) return;
    _lines.shift(-details.delta.dy);
    _frames.value = 0;
  }

  void _coast() {
    _lines.shift((_frames.value - _last) * _distance);
    _last = _frames.value;
  }

  void _release([DragEndDetails? details]) {
    if (!_dragging) return;
    _dragging = false;
    final velocity = -(details?.primaryVelocity ?? 0.0);
    if (velocity.abs() > 80 && !widget.motion.reduced) {
      _last = 0;
      _distance = velocity.clamp(-4800.0, 4800.0) * .14;
      _frames.addListener(_coast);
      _frames.animateTo(1, duration: const Duration(milliseconds: 420),
          curve: Curves.easeOutCubic).whenComplete(_stopCoast);
    }
    // Browsing never seeks. Give the user time to read or tap a row, then
    // return to the live playhead, which may have advanced during the drag.
    _resume = Timer(const Duration(milliseconds: 2800), () {
      if (!_lines.browsing) return;
      if (widget.motion.reduced) {
        _reset();
        _frames.value = 0;
        return;
      }
      _lines.returning = true;
      _frames.value = 0;
      _frames.animateTo(1, duration: const Duration(milliseconds: 320),
          curve: Curves.easeInOutCubic).whenComplete(_lines.follow);
    });
  }

  void _stopCoast() => _frames.removeListener(_coast);

  @override
  void dispose() {
    _unbind(widget);
    _frames.dispose();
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
          Expanded(child: ShaderMask(blendMode: BlendMode.dstIn,
            shaderCallback: (bounds) => _edges(bounds, true),
            child: ListView.builder(key:ObjectKey(plain), primary:false,
            padding: EdgeInsets.symmetric(vertical: wide ? 26 : 12), itemCount:plain.length,
            itemBuilder: (_, i) => Padding(padding: EdgeInsets.only(bottom:wide ? 16 : 8),
              child: Text(plain[i],style:TextStyle(color:ink, height:1.45,
                  fontSize:wide ? 20 : 15,fontWeight:FontWeight.w600)))))),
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
        onVerticalDragStart: widget.expanded ? _begin : null,
        onVerticalDragUpdate: widget.expanded ? _drag : null,
        onVerticalDragEnd: widget.expanded ? _release : null,
        onVerticalDragCancel: widget.expanded ? _release : null,
        onTapUp: (tap) {
          if (!music.seekable) return;
          for (final target in _lines.hitAreas.entries) {
            if (target.value.contains(tap.localPosition)) {
              _reset();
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
  _Lines(this.music, this.motion, this.expanded, this.frames)
      : super(repaint: Listenable.merge([motion, music, frames]));
  final MusicSession music;
  final GlassMotion motion;
  final bool expanded;
  final Animation<double> frames;
  static final _stops = List<double>.generate(13, (i) => i / 12, growable: false);
  final Map<int, TextPainter> _text = {};
  String? _font;
  set font(String? value) {
    if (_font == value) return;
    _font = value;
    dispose();
  }
  final Map<int, Rect> hitAreas = {};
  Size _bounds = Size.zero;
  TimedLyrics source = TimedLyrics.empty;
  String track = '';
  // A fractional row is measured in that row's actual height, including
  // translated text and spacing. There is no song-sized layout or scroll map.
  double _cursor = 0;
  double? _held;
  bool returning = false;
  bool get browsing => _held != null;
  void follow() {
    _held = null;
    returning = false;
  }

  void changeSource() {
    // A plain-text or missing track removes the painter altogether. Release
    // the previous account's layouts even if paint won't be called again.
    dispose();
    follow();
    source = music.lyrics;
    track = music.key;
    _cursor = 0;
  }

  bool grab() {
    if (source.cues.isEmpty || _bounds.isEmpty) return false;
    _held = math.max(0, _cursor);
    return true;
  }

  double get _em => expanded ? math.min(29.0, _bounds.width * .064) : _bounds.width * .0521;
  double get _spacing => _bounds.width * (expanded ? .065 : .0511);
  double get _lineWidth => _bounds.width * (expanded ? .86 : .71);

  TextPainter _paragraph(int i) => _text.putIfAbsent(i, () {
    final line = source.cues[i].text;
    final p = TextPainter(
      text: TextSpan(text: line.isEmpty ? ' ' : line, style: TextStyle(
        color: Colors.white, fontFamily: _font, fontSize: _em, height: 1.25,
        fontWeight: FontWeight.w700, letterSpacing: _em * .032,
      )),
      textDirection: TextDirection.ltr,
      maxLines: expanded ? 12 : 3,
      ellipsis: '…',
    );
    p.layout(maxWidth: _lineWidth);
    return p;
  });

  void shift(double delta) {
    if (_held == null || !delta.isFinite || source.cues.isEmpty) return;
    var x = _held!;
    final last = source.cues.length - 1;
    // Consume only the rows crossed by the pointer. In particular, a 3-line
    // translation should take 3 lines of travel rather than jump one slot.
    delta = delta.clamp(-2 * _bounds.height, 2 * _bounds.height);
    while (delta.abs() > .001) {
      final forward = delta > 0;
      final row = forward ? x.floor() : x.ceil() - 1;
      if (row < 0 || row >= last) break;
      final stride = _paragraph(row).height + _spacing;
      final next = forward ? row + 1.0 : row.toDouble();
      final step = (next - x) * stride;
      if (step.abs() > delta.abs()) {
        x += delta / stride;
        break;
      }
      x = next;
      delta -= step;
    }
    _held = x.clamp(0, last.toDouble());
  }

  void dispose() {
    for (final paragraph in _text.values) {
      paragraph.dispose();
    }
    _text.clear();
    hitAreas.clear();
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
    if (music.lyrics != source || track != music.key) changeSource();
    if (_bounds != size) {
      dispose();
      _bounds = size;
    }
    if (source.cues.isEmpty) return;
    final position = music.position, delay = music.delayMs;
    final current = source.indexAt(position, delayMs: delay);
    final roll = music.playing && !motion.reduced
        ? source.rollAt(current, position, delayMs: delay) : 0.0;
    // The first row is dim during the intro but already at the correct Y.
    final live = math.max(0.0, current + roll);
    _cursor = _held == null ? live
        : returning ? ui.lerpDouble(_held, live, frames.value)! : _held!;
    final base = _cursor.floor();
    final width = size.width;
    final lineWidth = _lineWidth;
    final left = width * (expanded ? .07 : .2525);
    final em = _em;
    final anchor = expanded ? size.height * .36 : size.height * .2455 + .033*width;
    final spacing = _spacing;
    final stride = em * 1.25 + spacing;
    final first = math.max(0, base - (expanded ? (anchor/stride).ceil()+1 : 2));
    final end = math.min(source.cues.length,
        base + (expanded ? ((size.height-anchor)/stride).ceil()+3 : 6));
    _text.removeWhere((i, p) {
      if (i >= first && i < end) return false;
      p.dispose();
      return true;
    });
    var y = anchor - (_cursor - base) * (_paragraph(base).height + spacing);
    for (int i = first; i < base; i++) {
      y -= _paragraph(i).height + spacing;
    }
    hitAreas.clear();
    final bounds = Offset.zero & size;
    canvas.save();
    canvas.clipRect(bounds);
    canvas.saveLayer(bounds, Paint());
    // Lit album text only varies along X in light mode. All non-focused
    // rows can share one gradient, even as their Y positions change.
    final light = expanded && !motion.dark;
    ui.Shader? ambient;
    final glow = Paint()..blendMode = BlendMode.srcIn;
    for (int i = first; i < end; i++) {
      final p = _paragraph(i);
      final top = y;
      y += p.height + spacing;
      if (source.cues[i].text.isEmpty) continue;
      final from = i - current, to = from - 1;
      final focus = roll * .45;
      final rect = Rect.fromLTWH(left, top, lineWidth, p.height);
      if (!rect.overlaps(bounds)) continue;
      final opacity = browsing ? (from == 0 ? 1.0 : .75)
          : ui.lerpDouble(_opacity(from), _opacity(to), focus)!;
      if (opacity < .02) continue;
      final blur = browsing ? 0.0
          : ui.lerpDouble(_blur(from), _blur(to), focus)! * width * (expanded ? .65 : 1);
      final strength = ui.lerpDouble(from == 0 ? 1 : 0, to == 0 ? 1 : 0, focus)!;
      // Divide the whitespace between neighbours, too. A tap on the top or
      // bottom of a blurred glyph should not land in a dead strip.
      hitAreas[source.cues[i].atMs + delay] = rect.inflate(spacing * .5);
      // During touch scrolling all rows are sharp. Only real blur requires
      // an additional offscreen layer per row, cropped to its text width.
      final isolate = blur > .08;
      if (isolate) {
        final mask = Paint()
          ..color = Colors.white.withValues(alpha: opacity)
          ..imageFilter = ui.ImageFilter.blur(sigmaX: blur, sigmaY: blur);
        canvas.saveLayer((rect.topLeft & p.size).inflate(3*blur + 2), mask);
      }
      p.paint(canvas, rect.topLeft);
      ui.Shader? shader = light && strength == 0 ? ambient : null;
      if (shader == null) {
        final field = motion.field;
        final colors = <Color>[];
        final h = rect.center.dy / size.height;
        for (int j = 0; j <= 12; j++) {
          final x = (left + lineWidth*j/12) / width;
          if (light) {
            final color = mix(motion.ink, motion.accent, .38 + .17*math.sin(x*3+motion.phase));
            colors.add(mix(color, motion.ink, strength*.89));
          } else if (strength == 0 || strength == 1) {
            colors.add(field.tint(x, h, focus: strength == 1));
          } else {
            colors.add(mix(field.tint(x, h, focus: false), field.tint(x, h, focus: true), strength));
          }
        }
        shader = ui.Gradient.linear(rect.centerLeft, rect.centerRight, colors, _stops);
        if (light && strength == 0) ambient = shader;
      }
      // srcIn clips the moving light to the actual glyphs. The second pass
      // reflects a little extra white along their upper and lower surfaces.
      canvas.drawRect(rect.inflate(2), glow
        ..color = Colors.white.withValues(alpha: isolate ? 1 : opacity)
        ..shader = shader);
      if (!expanded || motion.dark) canvas.drawRect(rect.inflate(2), Paint()
        ..blendMode = BlendMode.srcATop
        ..shader = ui.Gradient.linear(rect.topCenter, rect.bottomCenter,
            const [Color(0x66ffffff), Color(0x00ffffff), Color(0x27ffffff)], const [0, .53, 1]));
      if (isolate) canvas.restore();
    }
    canvas.drawRect(bounds, Paint()..blendMode = BlendMode.dstIn
      ..shader = _edges(bounds, expanded));
    if (!expanded) {
      canvas.drawRect(bounds, Paint()..blendMode = BlendMode.dstIn
        ..shader = ui.Gradient.radial(Offset(width * .85, size.height * .045), width*.31,
            const [Colors.transparent, Colors.white], const [.44, .87]));
    }
    canvas.restore();
    canvas.restore();
  }

  @override
  bool shouldRepaint(_Lines oldDelegate) => oldDelegate != this;
}
