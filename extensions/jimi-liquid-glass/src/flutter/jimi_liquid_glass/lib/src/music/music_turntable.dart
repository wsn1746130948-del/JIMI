part of 'music_deck.dart';

/// When a file has no picture use a pressed-paper label at the hub. Never
/// pretend the demonstration cover belongs to a user's recording.
class _BlankLabel extends StatelessWidget {
  const _BlankLabel();
  @override
  Widget build(BuildContext context) => const DecoratedBox(
    decoration: BoxDecoration(gradient: LinearGradient(
      begin:Alignment.topLeft, end:Alignment.bottomRight,
      colors:[Color(0xff1a3047),Color(0xff2c4a71),Color(0xff102640)])),
    child: SizedBox.expand(child: Stack(alignment:Alignment.center,children:[
      Align(alignment:Alignment(0,-.51),child: Text('JIMI',
        style:TextStyle(fontSize:48,height:1,fontWeight:FontWeight.w800,
          letterSpacing:2,color:Color(0xffeaf3ff)))),
      DecoratedBox(decoration:BoxDecoration(shape:BoxShape.circle,
        color:Color(0xffd0e0ef)),child:SizedBox.square(dimension:16)),
      Align(alignment:Alignment(0,.47),child:Icon(Icons.graphic_eq_rounded,
        size:48,color:Color(0x9ddcecff))),
    ])));
}

/// The texture under the highlights rotates as a retained layer. The label
/// follows the same shaft while the light and the pickup stay in room space.
class _Turntable extends StatelessWidget {
  const _Turntable({required this.motion, required this.music});
  final GlassMotion motion;
  final MusicSession music;

  @override
  Widget build(BuildContext context) => IgnorePointer(child: Stack(fit: StackFit.expand, clipBehavior: Clip.none, children: [
    RepaintBoundary(child: CustomPaint(painter: _TranslucentPressing(motion))),
    AnimatedBuilder(animation: motion,
      child: const RepaintBoundary(child: CustomPaint(painter: _VinylTexture())),
      builder: (_, child) => Transform.rotate(angle: motion.turns*math.pi*2, child: child)),
    RepaintBoundary(child: TweenAnimationBuilder<double>(
      tween: Tween(end: music.playing ? 1 : 0),
      duration: const Duration(milliseconds: 670), curve: Curves.easeInOutCubic,
      builder: (_, arm, _) => CustomPaint(painter: _Tonearm(motion, music, arm)),
    )),
  ]));
}

class _TranslucentPressing extends CustomPainter {
  _TranslucentPressing(this.motion) : super(repaint: motion);
  final GlassMotion motion;
  @override
  void paint(Canvas canvas, Size size) {
    final r = size.shortestSide/2;
    final center = size.center(Offset.zero);
    final rect = Offset.zero & size;
    final tone = motion.accent;
    final rim = motion.dark ? const Color(0xff343943) : const Color(0xfff9fafc);
    canvas.drawCircle(center, r, Paint()..shader = RadialGradient(
      colors: [mix(tone, motion.ink, .11), tone, mix(tone, rim, .12),
        mix(tone, rim, .38), mix(tone, rim, .68), mix(tone, rim, .91), rim.withValues(alpha: .4)],
      stops: const [0, .512, .571, .747, .903, .984, 1],
    ).createShader(rect));
    canvas.drawCircle(center, r*.997, Paint()..shader = SweepGradient(
      colors: [
        for (final opacity in [.03,.26,.035,.04,.15,.025,.02,.29,.04,.035,.18,.03])
          Colors.white.withValues(alpha: opacity),
      ],
      stops: const [0, .067, .14, .30, .356, .417, .51, .583, .683, .792, .867, 1],
    ).createShader(rect));
    canvas.drawCircle(center, r*.504, Paint()
      ..style = PaintingStyle.stroke..strokeWidth = r*.015
      ..maskFilter = MaskFilter.blur(BlurStyle.normal, r*.016)
      ..color = const Color(0x32041029));
    canvas.drawCircle(center, r*.99, Paint()
      ..style = PaintingStyle.stroke..strokeWidth = .6..color = const Color(0x72ffffff));
  }
  @override
  bool shouldRepaint(_TranslucentPressing oldDelegate) => oldDelegate.motion != motion;
}

class _VinylTexture extends CustomPainter {
  const _VinylTexture();
  @override
  void paint(Canvas canvas, Size size) {
    final center = size.center(Offset.zero);
    final r = size.shortestSide/2;
    final seed = math.Random(462);
    final brush = Paint()..style = PaintingStyle.stroke;
    for (int i=0; i<104; i++) {
      final radius = r*(.522 + .00443*i);
      brush.strokeWidth = .22+seed.nextDouble()*.42;
      brush.color = (i%5 == 0 ? Colors.black : Colors.white)
          .withValues(alpha: i%5 == 0 ? .026 : .042+seed.nextDouble()*.09);
      canvas.drawCircle(center, radius, brush);
    }
    brush.style = PaintingStyle.fill;
    for (int i=0; i<580; i++) {
      final angle = seed.nextDouble()*math.pi*2;
      final p = center + Offset.fromDirection(angle, r*(.525+.435*seed.nextDouble()));
      brush.color = Colors.white.withValues(alpha: .15 + seed.nextDouble()*.56);
      canvas.drawCircle(p, r*(.00065 + .0019*seed.nextDouble()), brush);
    }
  }
  @override
  bool shouldRepaint(_VinylTexture oldDelegate) => false;
}

/// Coordinates are in a 380-unit record square. The pickup pivots about the
/// bearing; its needle moves inward over the playing side of the record.
class _Tonearm extends CustomPainter {
  _Tonearm(this.motion, this.music, this.lowered) : super(repaint: motion);
  final GlassMotion motion;
  final MusicSession music;
  final double lowered;
  static final _shaft = Path()..moveTo(0, 0)..lineTo(0, 182)
      ..cubicTo(0, 208, -5, 225, -17, 249);
  @override
  void paint(Canvas canvas, Size size) {
    final fraction = music.duration > 0 ? (music.position/music.duration).clamp(0.0, 1.0) : 0;
    final accent = motion.accent;
    final plastic = mix(accent, Colors.white, .70);
    final bright = mix(accent, Colors.white, .88);
    final steel = mix(accent, const Color(0xff61616a), .88);
    final shadow = Paint()..color = const Color(0x3b101425)
        ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 7);
    final tube = Paint()..style = PaintingStyle.stroke..strokeCap = StrokeCap.round;
    void bar(double x, double y, double w, double h, Paint paint) {
      canvas.drawRRect(RRect.fromRectAndRadius(Rect.fromCenter(
          center: Offset(x,y), width: w, height: h), const Radius.circular(2)), paint);
    }
    canvas.save();
    canvas.scale(size.width/380);
    canvas.translate(396, 55);
    canvas.drawCircle(const Offset(6, 5), 24, shadow);
    canvas.drawCircle(Offset.zero, 28, Paint()..color = steel.withValues(alpha: .045));
    canvas.save();
    canvas.rotate(lowered*(.181+.274*fraction));
    canvas.save();
    canvas.translate(7, 4);
    canvas.drawPath(_shaft, Paint()..style=PaintingStyle.stroke..strokeWidth=7
        ..maskFilter=const MaskFilter.blur(BlurStyle.normal, 5)..color=const Color(0x45141325));
    canvas.restore();
    // Multiple aligned strokes give the bent chrome tube a continuous
    // specular highlight even as its angle changes.
    for (final step in [(0.0,6.6,0xffb0b0b7),(.15,5.6,0xffe0e0e4),
        (1.05,2.7,0xfffcfcff),(-1.35,1.75,0xffa7a7af),(-.37,.92,0xfffdfdff)]) {
      canvas.save();
      canvas.translate(step.$1, 0);
      canvas.drawPath(_shaft, tube..strokeWidth=step.$2..color=Color(step.$3));
      canvas.restore();
    }
    final shell = Paint()..shader = LinearGradient(colors: [plastic, bright, plastic,
        mix(accent, Colors.white, .54), bright]).createShader(const Rect.fromLTWH(-7, 0, 14, 16));
    bar(0, -5, 11, 70, shell);
    bar(0, -34, 10, 1, Paint()..color = const Color(0x82ffffff));
    canvas.save();
    canvas.translate(-17, 249);
    canvas.rotate(.46);
    bar(3, 20, 19, 41, shadow);
    bar(0, 1, 9, 13, shell);
    bar(0, 42, 13, 8, shell);
    bar(0, 22, 20, 40, Paint()..shader = LinearGradient(
        colors: [bright, plastic, bright]).createShader(const Rect.fromLTWH(-10,0,20,40)));
    bar(-7, 20, 1, 35, Paint()..color = const Color(0xaaffffff));
    canvas.restore();
    canvas.restore();
    const bearing = Rect.fromLTWH(-20,-20,40,40);
    canvas.drawCircle(Offset.zero, 20, Paint()..shader =
      LinearGradient(begin: Alignment.topLeft, end: Alignment.bottomRight,
          colors: [Colors.white, bright, plastic]).createShader(bearing));
    canvas.drawCircle(Offset.zero, 9.5, Paint()..color = plastic);
    canvas.drawCircle(Offset.zero, 8.8, Paint()..color = bright.withValues(alpha: .4));
    canvas.restore();
  }
  @override
  bool shouldRepaint(_Tonearm oldDelegate) =>
      oldDelegate.lowered != lowered || oldDelegate.music != music || oldDelegate.motion != motion;
}
