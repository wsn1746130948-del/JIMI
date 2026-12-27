import 'dart:async';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter/gestures.dart' show DragStartBehavior;
import 'package:flutter/services.dart' show SystemUiOverlayStyle;

import 'glass_light.dart';
import 'glass_lyrics.dart';
import 'music_session.dart';
import 'music_navigation.dart';
import 'open_sleeve.dart';
import 'transport.dart';

part 'music_fullscreen.dart';
part 'music_turntable.dart';

/// The compact and the full-screen decks share the same player and clock.
/// In the compact view the three controls really move, including hit targets.
class MusicDeck extends StatefulWidget {
  const MusicDeck({super.key, required this.music, required this.library,
    required this.settings, required this.search, required this.expand, required this.favorites, required this.sources,
    this.fullscreen = false, this.startLyrics = false});
  final MusicSession music;
  final VoidCallback library, settings, search, favorites, sources;
  final ValueChanged<bool> expand;
  final bool fullscreen, startLyrics;

  @override
  State<MusicDeck> createState() => _MusicDeckState();
}

class _MusicDeckState extends State<MusicDeck> with TickerProviderStateMixin {
  late final motion = GlassMotion(this, stage: widget.fullscreen);
  late bool reading = widget.startLyrics;
  late final move = AnimationController(vsync: this,
    duration: const Duration(milliseconds: 485), value: reading ? 1 : 0);
  late final travel = CurvedAnimation(parent: move,
    curve: const Cubic(.26, .04, .16, 1), reverseCurve: const Cubic(.83, 0, .71, .96));
  Uint8List? _image;
  String? _openCover;
  bool _gesture = false;
  MusicSession get music => widget.music;

  @override
  void initState() {
    super.initState();
    music.addListener(_sync);
    _sync();
  }

  void _sync() {
    motion.playing = music.playing;
    final item = music.currentOpen;
    if (!identical(music.cover, _image) || _openCover != item?.id) {
      _openCover = item?.id;
      _image = music.cover;
      motion.artwork(_image, fallback: item == null ? null : OpenSleeve.palette(item));
    }
  }

  void _toggle() {
    _gesture = false;
    setState(() => reading = !reading);
    music.reading = reading;
    if (reading) {
      move.forward();
    } else {
      move.reverse();
    }
  }

  // Navigation is driven directly by horizontal pointer deltas.
  // No frame is sent back to Flet. A new finger can pick up a settling slide.
  void _land(bool lyrics) {
    if (reading != lyrics) setState(() => reading = lyrics);
    music.reading = lyrics;
    final target = lyrics ? 1.0 : 0.0;
    final remaining = (move.value - target).abs();
    if (motion.reduced || remaining < .002) {
      move.value = target;
    } else {
      move.animateTo(target, duration: Duration(milliseconds: 170 + (remaining*176).round()),
          curve: const Cubic(.2,.76,.18,1));
    }
  }

  void _releaseSlide(DragEndDetails details) {
    final velocity = details.primaryVelocity ?? 0;
    if (velocity.abs() >= 480) {
      _land(velocity < 0);
    } else {
      _land(reading ? move.value > .66 : move.value >= .34);
    }
  }

  @override
  void didUpdateWidget(MusicDeck oldWidget) {
    super.didUpdateWidget(oldWidget);
    // A full screen route may have changed the player's face.
    if (!widget.fullscreen && reading != music.reading) {
      reading = music.reading;
      move.value = reading ? 1 : 0;
    }
  }

  @override
  void dispose() {
    music.removeListener(_sync);
    travel.dispose();
    move.dispose();
    motion.dispose();
    super.dispose();
  }

  Widget _transport(int direction, double extent) => TransportButton(
    key: ValueKey(direction), direction: direction, extent: extent,
    stage: widget.fullscreen,
    motion: motion, playing: music.playing || music.resolving.isNotEmpty,
    busy: (music.busy || music.resolving.isNotEmpty) && direction == 0,
    action: () {
      if (direction == 0 && music.resolving.isNotEmpty) {
        music.cancelPreparation();
        return;
      }
      if (!music.hasTrack) {
        if (music.error && !music.ready) {
          unawaited(music.retryOpen());
          return;
        }
        widget.library();
        return;
      }
      music.call(switch (direction) {
        -1 => 'previous', 1 => 'next', _ => music.playing ? 'pause' : 'play',
      });
    },
  );

  String get _title => music.hasTrack ? music.title
      : music.external ? 'MusicFree' : '添加音乐';
  String get _artist => music.error && !music.ready ? '播放器未连接，点播放重试'
      : music.error && music.currentOpen != null ? '加载失败，点此选择离线音乐'
      : music.error ? '播放失败，点此重新选歌'
      : !widget.fullscreen && music.currentOpen != null ? music.currentOpen!.original
      : music.artist.isNotEmpty ? music.artist
      : music.external ? '打开 MusicFree 选歌' : music.hasTrack ? '本地音乐' : '从手机选择歌曲';

  Widget _metadata(double width, {bool large = false}) {
    final style = TextStyle(color: Colors.white,
      fontSize: width * (large ? .069 : .0605), height: 1.25, fontWeight: FontWeight.w700);
    return GestureDetector(
      behavior: HitTestBehavior.opaque, onTap: widget.library,
      child: AnimatedSwitcher(
        duration: const Duration(milliseconds: 180),
        layoutBuilder: (current, previous) => Stack(alignment: Alignment.centerLeft,
            children: [...previous, ?current]),
        child: Column(key: ValueKey((music.key, _title, _artist)),
          mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(_title, maxLines: large ? 2 : 1, overflow: TextOverflow.ellipsis,
              style: style.copyWith(fontSize: _title.length > 9 && !large ? width*.053 : null)),
            SizedBox(height: width * .0125),
            Text(_artist, maxLines: 2, overflow: TextOverflow.ellipsis,
              style: style.copyWith(fontWeight: FontWeight.w500,
                fontSize: width*(large ? .046 : .0386), color: const Color(0xdaeff5ff))),
          ],
        ),
      ),
    );
  }

  Widget _art(double width) => Semantics(button: true, label: '选择音乐',
    child: GestureDetector(
      onTap: widget.library,
      child: Container(
        width: width, height: width, clipBehavior: Clip.antiAlias,
        foregroundDecoration: widget.fullscreen ? BoxDecoration(
          borderRadius: BorderRadius.circular(width*.065),
          border: Border.all(color: const Color(0x32ffffff), width: 1)) : null,
        decoration: BoxDecoration(borderRadius: BorderRadius.circular(width*(widget.fullscreen ? .065 : .174)),
          boxShadow: [BoxShadow(color: const Color(0x3503062d), blurRadius: width*.06,
            offset: Offset(0, width*.018))]),
        child: AnimatedSwitcher(duration: const Duration(milliseconds: 290),
          child: _image == null ? _emptyArtwork() :
            Image.memory(_image!, key: ObjectKey(_image), fit: BoxFit.cover, width: width,
              height: width, gaplessPlayback: true, errorBuilder: (_, _, _) => _emptyArtwork())),
      ),
    ),
  );

  Widget _emptyArtwork() {
    final item = music.currentOpen;
    if (item != null) return OpenSleeve(key:ValueKey(item.id),track:item);
    return widget.fullscreen ? const ExcludeSemantics(child: _BlankLabel()) : const _Sleeve();
  }

  Widget _face(bool lyrics, Widget child) => IgnorePointer(
    ignoring: lyrics != reading,
    child: AnimatedBuilder(animation: move, child: child, builder: (context, child) {
      final t = (lyrics ? move.value : 1 - move.value);
      if (_gesture) {
        if (t == 0) return const SizedBox.expand();
        return FractionalTranslation(translation: Offset((lyrics ? 1 : -1)*(1-t),0),
            child: Opacity(opacity: math.min(1.0,t*1.65), child: child));
      }
      final incoming = lyrics == reading;
      final opacity = incoming
          ? const Cubic(.2, .62, .2, 1).transform(((t * 485 - 154) / 258).clamp(0, 1))
          : 1 - Curves.easeOut.transform(((1-t) * 485 / 180).clamp(0, 1));
      if (opacity == 0 && (t == 0 || !incoming)) return const SizedBox.expand();
      return FractionalTranslation(
        translation: Offset((lyrics ? .04 : -.015) * (1-opacity), 0),
        child: Opacity(opacity: opacity, child: child),
      );
    }),
  );

  Widget _compact(double w) {
    final h = w/1.623;
    return Stack(fit: StackFit.expand, children: [
      _face(false, Stack(fit: StackFit.expand, children: [
        Positioned(left: w*.081, top: h*.121, child: _art(w*.313)),
        Positioned(left: w*.455, right: w*.057, top: h*.418,
          child: FractionalTranslation(translation: const Offset(0, -.5), child: _metadata(w))),
      ])),
      _face(true, GlassLyrics(music: music, motion: motion, onSettings: widget.settings)),
      for (final i in [-1, 0, 1])
        AnimatedBuilder(
          animation: travel,
          child: _transport(i, w * (i == 0 ? .109 : .0994)),
          builder: (context, child) {
            final t = _gesture ? move.value : travel.value;
            final x = (.50 + .30*i) * (1-t) + .125*t;
            final y = .822 * (1-t) + (.50 + .322*i)*t;
            return Positioned(left: x*w, top: y*h,
              child: FractionalTranslation(translation: const Offset(-.5, -.5), child: child));
          },
        ),
      for (final time in [false, true])
        Positioned(left: w * ((time ? .8755 : .7265) - .071), top: h*.141 - 22,
          height: 44, width: .142*w,
          child: MusicChip(
            motion: motion, width: w, active: reading && !time, isTime: time,
            label: time ? '播放进度与歌词设置' : reading ? '显示封面' : '显示歌词',
            text: () => time ? songTime(music.position) : '词',
            onTap: time ? widget.settings : _toggle,
          )),
    ]);
  }

  Widget _swipe(BoxConstraints constraints, Widget content) => GestureDetector(
    key: ValueKey(widget.fullscreen ? 'music-swipe' : 'music-card-swipe'),
    behavior: HitTestBehavior.opaque, dragStartBehavior: DragStartBehavior.down,
    onHorizontalDragStart: (_) {
      move.stop();
      _gesture = true;
    },
    onHorizontalDragUpdate: (event) {
      move.value = (move.value - event.delta.dx / math.max(1.0,constraints.maxWidth))
          .clamp(0.0, 1.0);
    },
    onHorizontalDragEnd: _releaseSlide, onHorizontalDragCancel: () => _land(reading),
    child: content,
  );

  @override
  Widget build(BuildContext context) {
    motion.reduced = MediaQuery.disableAnimationsOf(context);
    motion.dark = Theme.of(context).brightness == Brightness.dark;
    final surface = ListenableBuilder(listenable: music, builder: (context, _) =>
      Stack(fit: StackFit.expand, children: [
        RepaintBoundary(child: CustomPaint(painter: widget.fullscreen
            ? _AlbumGlass(motion) : GlassBackdrop(motion))),
        if (widget.fullscreen)
          SafeArea(child: Padding(padding: EdgeInsets.only(bottom: MusicPlayerInsets.of(context)),
            child: LayoutBuilder(builder: (_, constraints) => _swipe(constraints, _NowPlaying(
              deck: widget, motion: motion, travel: move.view, reading: reading,
              title: _title, artist: _artist, cover: _art(360), transport: _transport)))))
        else LayoutBuilder(builder: (_, constraints) => _swipe(constraints, _compact(constraints.maxWidth))),
        if (music.message.isNotEmpty || music.resolving.isNotEmpty)
          IgnorePointer(child: Center(child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 10),
            decoration: BoxDecoration(color: const Color(0xdb171c34), borderRadius: BorderRadius.circular(24)),
            child: Text(music.message.isNotEmpty ? music.message : '正在准备播放…', textAlign: TextAlign.center,
              style: const TextStyle(color: Colors.white, fontSize: 14)),
          ))),
      ]));
    if (widget.fullscreen) {
      return AnnotatedRegion<SystemUiOverlayStyle>(value: motion.dark
          ? SystemUiOverlayStyle.light : SystemUiOverlayStyle.dark, child: surface);
    }
    return LayoutBuilder(builder: (context, constraints) {
      final radius = BorderRadius.circular(constraints.maxWidth * .067);
      return AspectRatio(aspectRatio: 1.623, child: DecoratedBox(
        decoration: BoxDecoration(borderRadius: radius, boxShadow: const [
          BoxShadow(color: Color(0x26061648), blurRadius: 16, offset: Offset(0, 7), spreadRadius: -5),
        ]),
        child: ClipRRect(borderRadius: radius, child: surface),
      ));
    });
  }
}

class MusicProgress extends StatefulWidget {
  const MusicProgress({super.key, required this.music, this.motion});
  final MusicSession music;
  final GlassMotion? motion;
  @override
  State<MusicProgress> createState() => _MusicProgressState();
}

class _MusicProgressState extends State<MusicProgress> {
  double? _drag;
  String? _dragKey;
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    if (widget.motion == null) {
      _timer = Timer.periodic(const Duration(milliseconds: 250), (_) {
        if (widget.music.playing && _drag == null && TickerMode.valuesOf(context).enabled) setState(() {});
      });
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }
  @override
  Widget build(BuildContext context) {
    final music = widget.music;
    final fg = widget.motion?.ink ?? Theme.of(context).colorScheme.primary;
    final style = TextStyle(color: fg, fontFeatures: const [FontFeature.tabularFigures()], fontSize: 13);
    return AnimatedBuilder(animation: widget.motion ?? music, builder: (context, _) {
      final duration = music.duration;
      final position = ((_dragKey == music.key ? _drag : null) ?? music.position.toDouble())
          .clamp(0.0, duration.toDouble());
      final enabled = music.seekable && duration > 0;
      final stage = widget.motion != null;
      final slider = SliderTheme(data: SliderTheme.of(context).copyWith(
          trackHeight: stage ? 1.6 : 3.5, trackGap: 0,
          thumbShape: RoundSliderThumbShape(enabledThumbRadius: stage && _drag == null ? 5.2 : 6.5,
            elevation: 0, pressedElevation: 1),
          overlayShape: const RoundSliderOverlayShape(overlayRadius: 18),
          overlayColor: fg.withValues(alpha: .13),
          trackShape: const RoundedRectSliderTrackShape(),
        ), child: Slider(
          padding: stage ? const EdgeInsets.symmetric(vertical: 10) : null,
          activeColor: fg, inactiveColor: fg.withValues(alpha: .24),
          value: position, max: math.max(1, duration).toDouble(),
          onChangeStart: (_) => _dragKey = music.key,
          onChanged: enabled ? (value) => setState(() => _drag = value) : null,
          onChangeEnd: (value) async {
            if (_dragKey == music.key) await music.seek(value.round());
            if (mounted) setState(() => _drag = null);
          },
        ));
      if (stage) {
        final time = style.copyWith(fontSize: 12, height: 1.1, fontWeight: FontWeight.w500,
          color: fg.withValues(alpha: .65));
        return Column(mainAxisSize: MainAxisSize.min, children: [
          slider,
          Row(mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
            Text(songTime(position.round()), style: time),
            Text(songTime(duration), style: time),
          ]),
        ]);
      }
      return Row(children: [
        Text(songTime(position.round()), style: style),
        Expanded(child: slider),
        Text(songTime(duration), style: style),
      ]);
    });
  }
}

/// The analogue sleeve is drawn locally for a file with no embedded artwork.
class _Sleeve extends StatelessWidget {
  const _Sleeve();
  @override
  Widget build(BuildContext context) => const SizedBox.expand(
    child: CustomPaint(painter: _Record()),
  );
}

class _Record extends CustomPainter {
  const _Record();

  @override
  void paint(Canvas canvas, Size size) {
    final rect = Offset.zero & size;
    canvas.drawRect(rect, Paint()..shader = const LinearGradient(
      begin: Alignment.topLeft, end: Alignment.bottomRight,
      colors: [Color(0xffc2ddff), Color(0xff829fe2), Color(0xffb5a6d1)]).createShader(rect));
    final center = rect.center, r = size.width * .422;
    canvas.drawCircle(center, r, Paint()..shader = const SweepGradient(colors: [
      Color(0xff111936), Color(0xff465172), Color(0xff151a31), Color(0xff0a0e1c),
      Color(0xff4c5272), Color(0xff151a31), Color(0xff111936),
    ]).createShader(rect));
    final stroke = Paint()..color = const Color(0x1affffff)..style = PaintingStyle.stroke..strokeWidth = .55;
    for (int i = 0; i < 10; i++) {
      canvas.drawCircle(center, r * (.45 + i*.055), stroke);
    }
    canvas.drawCircle(center, r*.32, Paint()..color = const Color(0xffeef2f4));
    canvas.drawCircle(center, r*.048, Paint()..color = const Color(0xff191939));
  }

  @override
  bool shouldRepaint(_Record oldDelegate) => false;
}
