part of 'music_deck.dart';

/// The two washes are broad, soft sources under the same glass. The base
/// comes from the sleeve. No live readback or full-screen blur is necessary.
class _AlbumGlass extends CustomPainter {
  const _AlbumGlass(this.motion) : super(repaint: motion);
  final GlassMotion motion;

  @override
  void paint(Canvas canvas, Size size) {
    final bounds = Offset.zero & size;
    final t = motion.phase * .68;
    final tone = motion.accent;
    final base = motion.dark ? const Color(0xff141723) : const Color(0xfff2f3f8);
    canvas.drawRect(bounds, Paint()..color = mix(base, tone, motion.dark ? .055 : .022));
    for (final point in [
      Offset(.19 + math.sin(t)*.32, 1.11 + math.cos(.84*t)*.045),
      Offset(.78 + math.cos(t)*.17, 1.19 - math.sin(t)*.07),
    ]) {
      final center = Offset(size.width*point.dx, size.height*point.dy);
      final radius = size.height*.50;
      canvas.drawRect(bounds, Paint()..shader = RadialGradient(
        colors: [tone.withValues(alpha: .30), tone.withValues(alpha: .14), tone.withValues(alpha: 0)],
        stops: const [0, .53, 1], radius: .5,
      ).createShader(Rect.fromCircle(center: center, radius: radius)));
    }
  }

  @override
  bool shouldRepaint(_AlbumGlass oldDelegate) => oldDelegate.motion != motion;
}

/// The two pages share the same live drag position. The scrubber and queue stay still even if the next title is longer.
class _NowPlaying extends StatelessWidget {
  const _NowPlaying({required this.deck, required this.motion, required this.travel,
      required this.reading, required this.title, required this.artist,
      required this.cover, required this.transport});
  final MusicDeck deck;
  final GlassMotion motion;
  final Animation<double> travel;
  final bool reading;
  final String title, artist;
  final Widget cover;
  final Widget Function(int, double) transport;
  MusicSession get music => deck.music;

  Color get ink => motion.ink;
  Widget _button(String tip, IconData icon, VoidCallback? onTap, {double size = 25, Color? color}) =>
    IconButton(tooltip: tip, onPressed: onTap, iconSize: size, color: color ?? ink.withValues(alpha:.73),
        icon: Icon(icon), splashRadius: 22, constraints: const BoxConstraints.tightFor(width: 44, height: 44),
        padding: EdgeInsets.zero);

  Widget _header() => Stack(alignment: Alignment.center, children: [
    Align(alignment: Alignment.centerLeft, child: _button('收起全屏',
        Icons.keyboard_arrow_down_rounded, () => deck.expand(reading), size: 32)),
    Semantics(label: reading ? '歌词，向右滑回专辑' : '专辑，向左滑查看歌词',
      child: AnimatedBuilder(animation: travel, builder: (_, _) => Row(
        mainAxisSize: MainAxisSize.min, children: [
          for (final amount in [1-travel.value, travel.value])
            Container(width: 4.5+amount*7.5, height: 4.5,
              margin: const EdgeInsets.symmetric(horizontal: 2),
              decoration: BoxDecoration(borderRadius: BorderRadius.circular(8),
                color: ink.withValues(alpha: .29+.58*amount))),
        ]))),
    Align(alignment: Alignment.centerRight,
        child: _button('搜歌', Icons.search_rounded, deck.search, size: 26)),
  ]);

  Widget _details(double scale, {bool small = false}) {
    final style = TextStyle(color: ink, fontSize: (small ? 17.5 : 25.5)*scale,
        fontWeight: FontWeight.w600, letterSpacing: .03, height: 1.24);
    return Row(children: [
      Expanded(child: GestureDetector(onTap: deck.library, behavior: HitTestBehavior.opaque,
        child: AnimatedSwitcher(duration: const Duration(milliseconds: 220),
          layoutBuilder: (current, previous) => Stack(alignment: Alignment.centerLeft,
              children: [...previous, ?current]),
          child: Column(key: ValueKey((music.key, title, artist)),
            mainAxisAlignment: MainAxisAlignment.center, crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(title, maxLines: 1, overflow: TextOverflow.ellipsis, style: style),
              SizedBox(height: small ? 3 : 9),
              Row(children: [
                Flexible(child: Text(artist, maxLines: 1, overflow: TextOverflow.ellipsis,
                  style: style.copyWith(fontWeight: FontWeight.w400, fontSize: (small ? 13 : 16)*scale,
                      color: ink.withValues(alpha: .69)))),
                if (music.hasTrack && !small) ...[
                  const SizedBox(width: 9),
                  Container(constraints:const BoxConstraints(maxWidth:100),
                    padding: const EdgeInsets.symmetric(horizontal: 7,vertical: 2),
                    decoration: BoxDecoration(color: Colors.white.withValues(alpha: motion.dark ? .12 : .84),
                        borderRadius: BorderRadius.circular(9)),
                    child: Text(music.origin, maxLines:1, overflow:TextOverflow.ellipsis, style: TextStyle(
                      fontSize: 10.5*scale, fontWeight: FontWeight.w500, color: ink.withValues(alpha:.68)))),
                ],
              ]),
            ],
          ),
        ),
      )),
      if (music.hasTrack && !music.external)
        _button(music.liked ? '取消喜欢' : '喜欢', music.liked ? Icons.favorite_rounded : Icons.favorite_border_rounded,
          music.toggleFavorite, size: 28, color: music.liked ? const Color(0xfffa5259) : ink.withValues(alpha:.68)),
    ]);
  }

  Widget _page(bool lyrics, Widget child) => AnimatedBuilder(
    animation: travel, child: RepaintBoundary(child: child), builder: (_, content) {
      final dx = (lyrics ? 1.0 : 0.0) - travel.value;
      if (dx.abs() >= 1) return const SizedBox.expand();
      return FractionalTranslation(translation: Offset(dx, 0),
        child: ExcludeSemantics(excluding: lyrics != reading, child: content));
    },
  );

  Widget _disc(Rect disc, Rect label) => Stack(clipBehavior: Clip.none, children: [
    Positioned.fromRect(rect: disc, child: _Turntable(motion: motion, music: music)),
    Positioned.fromRect(rect: label,
      child: AnimatedBuilder(animation: Listenable.merge([motion,travel]),
        child: _sleeve(), builder: (_, child) => Transform.scale(scale: 1-.06*travel.value,
          child: ClipOval(child: Transform.rotate(angle: motion.turns*math.pi*2,child: child))))),
  ]);

  Widget _tools() => Row(mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
    _button('添加歌曲', Icons.add_circle_outline_rounded, () => music.pick(), size: 23),
    _button('歌词设置', Icons.tune_rounded, deck.settings, size: 24),
    _button('导入歌词', Icons.lyrics_outlined, music.hasTrack ? () => music.pick(lrc: true) : deck.library, size: 22),
    _button('我喜欢的音乐', Icons.library_music_outlined, deck.favorites, size: 23),
    _button('音乐来源', Icons.more_horiz_rounded, deck.sources, size: 26),
  ]);

  Widget _controls(double width) {
    final scale = (width/332).clamp(.75, 1.06);
    return Row(mainAxisAlignment: MainAxisAlignment.spaceBetween, children: [
      if (!music.external)
        _button(switch(music.mode) {'one'=>'单曲循环', 'shuffle'=>'随机播放', _=>'列表循环'},
          switch(music.mode) {'one'=>Icons.repeat_one_rounded, 'shuffle'=>Icons.shuffle_rounded, _=>Icons.repeat_rounded},
          music.cycleMode, size: 24)
      else _button('选择本机歌曲', Icons.audio_file_outlined, deck.library),
      transport(-1, scale*33),
      transport(0, scale*33),
      transport(1, scale*33),
      _button('播放列表', Icons.queue_music_rounded, deck.library, size: 27),
    ]);
  }

  Widget _sleeve() => RepaintBoundary(child: FittedBox(fit: BoxFit.contain, child: cover));

  Widget _portrait(double w, double h) {
    final margin = w*.075;
    final inner = w-2*margin;
    final scale = (w/393).clamp(.81, 1.15);
    final head = h < 585 ? 44.0 : 54.0;
    final bottom = (h*.056).clamp(12.0, 64.0);
    final buttons = (inner/332).clamp(.75, 1.06)*65;
    final controlsY = h-bottom-buttons;
    final seekY = controlsY - (h*.062).clamp(43.0, 52.0);
    final toolsY = seekY - (h*.071).clamp(43.0, 58.0);
    final detailsY = toolsY - (h*.139).clamp(94.0, 120.0);
    final tiny = 48*scale;
    final diameter = math.min(w*.97, math.max(10.0, detailsY-head-7));
    final middle = Offset(w*.50-diameter*.142, head+(detailsY-head)*.48);
    final disc = Rect.fromCenter(center: middle, width: diameter, height: diameter);
    final label = Rect.fromCenter(center: middle, width: diameter*.505, height: diameter*.505);
    final small = Rect.fromLTWH(margin, head+6, tiny, tiny);
    final miniY = small.center.dy - 31;
    final lyricY = small.bottom+16;
    return Stack(clipBehavior: Clip.none, children: [
      Positioned(top: (head-44)/2, left: margin-10, right: margin-10, height: 44, child: _header()),
      Positioned(left: 0, right: 0, top: head, bottom: h-toolsY, child: ClipRect(child: Stack(
        fit: StackFit.expand, children: [
          _page(false, Stack(fit: StackFit.expand, children: [
            _disc(disc.translate(0,-head), label.translate(0,-head)),
            Positioned(left: margin, right: margin-5, height: 62, top: detailsY-head,
                child: _details(scale)),
            Positioned(left: margin, right: margin, top: detailsY-head+63, bottom: 0,
                child: _CurrentLine(music, motion, deck.settings)),
          ])),
          _page(true, Stack(fit: StackFit.expand, children: [
            Positioned.fromRect(rect: small.translate(0,-head), child: ClipRRect(
              borderRadius: BorderRadius.circular(9), child: _sleeve())),
            Positioned(left: small.right + 12, right: margin-5, height: 62, top: miniY-head,
                child: _details(scale, small: true)),
            Positioned(left: 0, right: 0, top: lyricY-head, bottom: 3,
              child: GlassLyrics(music: music, motion: motion, expanded: true,
                  onSettings: music.hasTrack ? deck.settings : deck.library)),
          ])),
        ]))),
      Positioned(left: margin-9, right: margin-9, top: toolsY, height: 44, child: _tools()),
      Positioned(left: margin, right: margin, top: seekY,
          child: MusicProgress(music: music, motion: motion)),
      Positioned(left: margin-8, right: margin-8, top: controlsY, height: buttons,
          child: _controls(inner)),
    ]);
  }

  Widget _wide(double w, double h) {
    final pad = math.max(12.0, w*.045);
    final left = math.max(120.0, math.min(w*.47, h*1.12));
    final d = math.min(left*.94, h-76);
    final mid = Offset(left*.41, (h-60)*.49);
    return Padding(padding: EdgeInsets.symmetric(horizontal: pad), child: Column(children: [
      SizedBox(height: 48, child: _header()),
      Expanded(child: Row(children: [
        SizedBox(width: left, child: ClipRect(child: Stack(fit: StackFit.expand, children: [
          _page(false, _disc(Rect.fromCenter(center: mid, width: d, height: d),
              Rect.fromCenter(center: mid, width: d*.505, height: d*.505))),
          _page(true,GlassLyrics(music: music, motion: motion, expanded: true,onSettings:deck.settings)),
        ]))),
        SizedBox(width: w*.035),
        Expanded(child: LayoutBuilder(builder: (_, body) {
          final inner = body.maxWidth;
          return Center(child: FittedBox(fit: BoxFit.scaleDown, child: SizedBox(width: math.max(282, inner),
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              SizedBox(height: 62, child: _details(.93)),
              _tools(),
              MusicProgress(music: music, motion: motion),
              const SizedBox(height: 10), _controls(inner),
            ]),
          )));
        })),
      ])),
      const SizedBox(height: 12),
    ]));
  }

  @override
  Widget build(BuildContext context) => MediaQuery.withClampedTextScaling(
    maxScaleFactor: 1.13,
    child: LayoutBuilder(builder: (_, constraints) {
      final w = constraints.maxWidth, h = constraints.maxHeight;
      if (w > h*1.15 && w >= 510) return _wide(w, h);
      final width = w.clamp(300.0, 530.0);
      return Center(child: FittedBox(fit: BoxFit.scaleDown, child: SizedBox(
          width: width, height: math.max(h, 460), child: _portrait(width, math.max(h,460)))));
    }),
  );
}

class _CurrentLine extends StatelessWidget {
  const _CurrentLine(this.music, this.motion, this.toggle);
  final MusicSession music;
  final GlassMotion motion;
  final VoidCallback toggle;

  @override
  Widget build(BuildContext context) => GestureDetector(onTap: toggle,
    behavior: HitTestBehavior.opaque, child: Align(alignment: Alignment.centerLeft,
      child: AnimatedBuilder(animation: motion, builder: (_, _) {
        final rows = music.lyrics.cues;
        final i = music.cue;
        final label = rows.isEmpty ? music.lyricStatus : rows[i < 0 ? 0 : i].text.split('\n').first;
        final sung = i >= 0 && label.isNotEmpty;
        final focus = mix(motion.accent, motion.ink, motion.dark ? .02 : .23);
        return AnimatedSwitcher(duration: const Duration(milliseconds: 240),
          layoutBuilder: (current, previous) => Stack(alignment: Alignment.centerLeft,
              children: [...previous, ?current]),
          transitionBuilder: (child, animation) => FadeTransition(opacity: animation,
            child: SlideTransition(position: Tween(begin: const Offset(0,.24), end: Offset.zero)
                .animate(animation), child: child)),
          child: Text(label, key: ValueKey((music.key, i, label)), maxLines: 1, overflow: TextOverflow.ellipsis,
            style: TextStyle(fontSize: 15, color: sung ? focus : motion.ink.withValues(alpha:.55))),
        );
      }),
    ));
}
