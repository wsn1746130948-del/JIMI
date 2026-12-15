part of 'anime_companion.dart';

/// World-space pivots for the 1002 x 1569 standing cel. A single drawing
/// continues under the dock. No per-frame decoding or image readback.
class _Figure extends StatefulWidget {
  const _Figure(this.frame, this.mode, this.reduced, this.enabled, this.idle,
      this.bottomExtension, this.motion);
  final ValueNotifier<bool>? motion;
  final double bottomExtension;
  final int frame;
  final String mode;
  final bool reduced, enabled;
  final _IdleBeat? idle;

  @override
  State<_Figure> createState() => _FigureState();
}

class _FigureState extends State<_Figure> with SingleTickerProviderStateMixin {
  late final _pose = AnimationController.unbounded(vsync: this);

  void _syncMotion() {
    widget.motion?.value =
        widget.enabled && (widget.frame != 0 || _pose.value != 0);
  }

  @override
  void initState() {
    super.initState();
    _pose.addListener(_syncMotion);
    _syncMotion();
  }

  ImageStream? _stream;
  ImageInfo? _cel;
  late final _listener = ImageStreamListener((image, sync) {
    if (!mounted) {
      image.dispose();
      return;
    }
    final previous = _cel;
    if (sync) {
      _cel = image;
    } else {
      setState(() => _cel = image);
    }
    previous?.dispose();
  });

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final source =
        AssetImage('assets/frieren-full.png', package: rigAssetPackage)
            .resolve(createLocalImageConfiguration(context));
    if (_stream?.key == source.key) return;
    _stream?.removeListener(_listener);
    _stream = source..addListener(_listener);
  }

  @override
  void didUpdateWidget(_Figure old) {
    super.didUpdateWidget(old);
    if (!widget.enabled && old.enabled) {
      _pose.value = 0;
    }
    _syncMotion();
  }

  @override
  void dispose() {
    _stream?.removeListener(_listener);
    _cel?.dispose();
    _pose.dispose();
    super.dispose();
  }

  void _release([double velocity = 0]) {
    if (widget.reduced || !widget.enabled) {
      _pose.value = 0;
      return;
    }
    _pose
        .animateWith(SpringSimulation(
      const SpringDescription(mass: 1, stiffness: 183, damping: 15.5),
      _pose.value,
      0,
      (velocity / 310).clamp(-3.6, 3.6),
      tolerance: const Tolerance(distance: .004, velocity: .045),
    ))
        .whenComplete(() {
      if (mounted && !_pose.isAnimating) _pose.value = 0;
    });
  }

  @override
  Widget build(BuildContext context) => GestureDetector(
        key: const Key('rig-full-body'),
        behavior: HitTestBehavior.opaque,
        onHorizontalDragStart: (_) => _pose.stop(),
        onHorizontalDragUpdate: (event) {
          if (!widget.enabled) return;
          _pose.value = (_pose.value + event.delta.dx / 105).clamp(-1.0, 1.0);
        },
        onHorizontalDragEnd: (event) => _release(event.primaryVelocity ?? 0),
        onHorizontalDragCancel: _release,
        child: RepaintBoundary(
          child: ValueListenableBuilder<double>(
            key: const Key('figure-pose'),
            valueListenable: _pose,
            builder: (_, angle, child) => CustomPaint(
              painter: _FigurePainter(_cel?.image, angle, widget.frame,
                  widget.mode, widget.reduced, widget.bottomExtension,
                  idle: widget.idle, velocity: _pose.velocity),
              size: Size.infinite,
            ),
          ),
        ),
      );
}

class _FigurePainter extends CustomPainter {
  _FigurePainter(this.cel, this.angle, this.frame, this.mode, this.reduced,
      this.bottomExtension,
      {this.idle, this.velocity = 0});
  final double bottomExtension, velocity;
  final bool reduced;
  final _IdleBeat? idle;
  final ui.Image? cel;
  final double angle;
  final int frame;
  final String mode;

  // Each joint is tucked beneath the next foreground cel. The small overlaps
  // at the shoulders, belt and temples prevent gaps while swaying.
  static Path _shape(List<double> xy) {
    final path = Path()..moveTo(xy[0], xy[1]);
    for (int i = 2; i < xy.length; i += 2) {
      path.lineTo(xy[i], xy[i + 1]);
    }
    return path..close();
  }

  static final _hair = _shape([
    199,
    190,
    329,
    188,
    387,
    224,
    386,
    282,
    398,
    287,
    396,
    339,
    367,
    356,
    342,
    391,
    293,
    494,
    289,
    515,
    272,
    584,
    292,
    603,
    268,
    667,
    206,
    661
  ]);
  static final _arm = _shape([
    309,
    559,
    377,
    579,
    345,
    771,
    312,
    846,
    260,
    987,
    168,
    955,
    173,
    780,
    249,
    728,
    276,
    657,
    299,
    595
  ]);
  static final _mirror = Matrix4.identity()
    ..translateByDouble(995, 0, 0, 1)
    ..scaleByDouble(-1, 1, 1, 1);
  static final _hairRight = _hair.transform(_mirror.storage);
  static final _armRight = _arm.transform(_mirror.storage);
  static final _fill = _shape([
    335,
    198,
    383,
    210,
    401,
    335,
    392,
    414,
    358,
    545,
    282,
    636,
    263,
    612,
    271,
    526,
    299,
    410,
    324,
    312
  ]);
  static final _fillRight = _fill.transform(_mirror.storage);
  static final _tips = Path()
    ..moveTo(266, 555)
    ..quadraticBezierTo(252, 646, 292, 719)
    ..quadraticBezierTo(278, 650, 323, 554)
    ..close();
  static final _tipsRight = _tips.transform(_mirror.storage);
  // A single cut from the standing artwork keeps the face, chin, neck
  // and collar together. Only the hair, earrings and limbs swing separately.
  static final _upperBody = _shape([
    211,
    0,
    790,
    0,
    787,
    186,
    658,
    199,
    604,
    231,
    586,
    234,
    586,
    280,
    566,
    291,
    566,
    333,
    628,
    350,
    650,
    370,
    700,
    492,
    705,
    543,
    721,
    587,
    689,
    602,
    622,
    614,
    591,
    632,
    405,
    632,
    372,
    618,
    301,
    601,
    273,
    591,
    280,
    547,
    293,
    494,
    346,
    374,
    366,
    353,
    430,
    332,
    430,
    291,
    410,
    280,
    407,
    240,
    390,
    232,
    343,
    216,
    269,
    194
  ]);
  static final _skirt = _shape([
    395,
    649,
    598,
    649,
    604,
    652,
    644,
    743,
    699,
    924,
    609,
    980,
    340,
    979,
    289,
    918,
    364,
    696
  ]);
  static final _belt = Path()..addRect(const Rect.fromLTWH(387, 611, 219, 41));
  static final _jewelL =
      _shape([389, 221, 400, 223, 405, 272, 402, 285, 389, 284]);
  static final _jewelR =
      _shape([598, 221, 610, 224, 607, 283, 592, 284, 592, 267]);
  static final _backLegs = Path()
    ..addRect(const Rect.fromLTWH(350, 925, 280, 635));

  // Each tail hangs from its own pivot behind the ear. A gust reaches the
  // windward side first. Offset the two damped swings and smoothly return
  // both to zero before yielding to the system's static artwork.
  double _tail(double progress, bool right, double wind) {
    if (wind == 0 || progress == 0) return 0;
    final delay = right == (wind > 0) ? 0.0 : .095;
    final phase = (progress - delay) / (1 - delay);
    if (phase <= 0) return 0;
    final envelope = math.sin(math.pi * phase);
    return wind *
        envelope *
        envelope *
        math.sin((right ? 2.35 : 2.15) * math.pi * phase - .63);
  }

  @override
  void paint(Canvas c, Size size) {
    final image = cel;
    if (image == null || size.isEmpty) return;
    final framingHeight = size.height - bottomExtension;
    if (framingHeight <= 0) return;
    final s = math.min(size.width / 635, framingHeight / 824);
    c.save();
    c.clipRect(Offset.zero & size);
    c.translate(size.width / 2 - 498 * s, 0);
    c.scale(s);
    final paint = Paint()..filterQuality = FilterQuality.low;
    final active = mode == 'speaking';
    final beat = idle;
    final progress = beat == null ? 0.0 : frame / _IdleBeat.frames;
    final weight = .5 - .5 * math.cos(2 * math.pi * progress);
    final breath = beat == _IdleBeat.breath;
    final t = frame * (active ? .14 : math.pi / 10);
    final quiet = beat == null
        ? math.sin(t) * (1 - math.cos(t)) * .5
        : breath
            ? weight
            : 0.0;
    final swing = angle.clamp(-1.12, 1.12);
    final shift = (beat?.lean ?? 0) * weight;
    final lean = (swing * .038 + shift + (beat == null ? quiet * .01 : 0))
        .clamp(-.04, .04);
    final sway = swing * .045 - quiet * .031 + shift * .65;
    // The drag spring gives its velocity to loose hair and jewellery on
    // release. No separate ticker needs to run while a gesture is held.
    final lag = reduced ? 0.0 : (velocity * .0032).clamp(-.032, .032);
    void joint(double x, double y, double a) {
      c.translate(x, y);
      c.rotate(a);
      c.translate(-x, -y);
    }

    void layer(Path path) {
      final bounds = path.getBounds();
      c.save();
      c.clipPath(path);
      c.drawImageRect(image, bounds, bounds, paint);
      c.restore();
    }

    void sides(Path shape, double x, double y, double a, {bool right = false}) {
      c.save();
      joint(right ? 995 - x : x, y, a);
      final hair = shape == _hair;
      if (hair) {
        c.drawPath(right ? _tipsRight : _tips,
            Paint()..color = const Color(0xffa89bb1));
        c.drawPath(right ? _fillRight : _fill,
            Paint()..color = const Color(0xffb0a4b9));
      }
      layer(!right
          ? shape
          : hair
              ? _hairRight
              : _armRight);
      c.restore();
    }

    if (size.height / s > 920) layer(_backLegs);
    c.save();
    c.drawRect(const Rect.fromLTWH(399, 635, 196, 32),
        Paint()..color = const Color(0xffd5cbd8));
    joint(498, 635, -lean * .19);
    layer(_skirt);
    c.restore();
    if (breath) c.translate(0, -3.2 * weight);
    joint(498, 632, lean);
    // Silver tails and cuffs rotate from different joints. The lower hem
    // counterbalances the upper body while the belt stays at the waist.
    for (final right in [false, true]) {
      final side = right ? 1 : -1;
      final wind = _tail(progress, right, beat?.wind ?? 0);
      final hair = -lean * .75 + sway * .26 - side * quiet * .027 + lag + wind;
      sides(_hair, 351, 208, hair.clamp(-.055, .055), right: right);
      sides(_arm, 341, 567,
          -lean * .5 - side * (.034 * swing.abs() + .024 * quiet + shift.abs()),
          right: right);
    }
    layer(_upperBody);
    c.drawRRect(
        RRect.fromRectAndRadius(
            const Rect.fromLTWH(392, 621, 207, 30), const Radius.circular(4)),
        Paint()..color = const Color(0xff43353a));
    layer(_belt);
    for (final right in [false, true]) {
      c.save();
      joint(right ? 602 : 395, 231, -lean - sway * .85 + lag * .6);
      layer(right ? _jewelR : _jewelL);
      c.restore();
    }
    final blink = beat == null ? frame % 78 : frame - (beat.blink ?? 78) + 6;
    if (blink >= 6 && blink <= 11 && swing.abs() < .04) {
      final amount = const [.3, .8, 1.0, 1.0, .65, .2][blink - 6];
      for (final x in [454.0, 543.0]) {
        c.save();
        c.translate(x, 186);
        if (x > 500) c.scale(-1, 1);
        final skin = Paint()..color = const Color(0xfff5d9cb);
        final y = -9 + 16 * amount;
        final arch = -15 + 32 * amount;
        final lid = Path()
          ..moveTo(-31, -11)
          ..quadraticBezierTo(0, -22, 21, -10)
          ..lineTo(24, 4)
          ..quadraticBezierTo(0, arch + 2, -26, y + 2)
          ..close();
        c.drawPath(lid, skin);
        if (amount >= .79)
          c.drawOval(const Rect.fromLTWH(-26, -8, 49, 22), skin);
        c.drawPath(
            Path()
              ..moveTo(-31, y - 1)
              ..quadraticBezierTo(-1, arch, 23, 4)
              ..quadraticBezierTo(0, arch + 5, -26, y + 3)
              ..close(),
            Paint()..color = const Color(0xff372a2d));
        c.restore();
      }
    }
    if (active && frame != 0) {
      final open = math.max(
          0.0, math.sin(frame * .93) * .56 + math.sin(frame * .35) * .24 + .34);
      c.drawOval(
          Rect.fromCenter(
              center: Offset(500, 246 + open * 3),
              width: 26,
              height: 1 + open * 12),
          Paint()..color = const Color(0xff8f4843));
      if (open > .42)
        c.drawOval(
            Rect.fromCenter(
                center: Offset(500, 246 + open * 7),
                width: 17,
                height: open * 4),
            Paint()..color = const Color(0xffef9990));
    }
    c.restore();
  }

  @override
  bool shouldRepaint(_FigurePainter old) =>
      cel != old.cel ||
      bottomExtension != old.bottomExtension ||
      angle != old.angle ||
      velocity != old.velocity ||
      mode != old.mode ||
      frame != old.frame ||
      reduced != old.reduced ||
      idle != old.idle;
}
