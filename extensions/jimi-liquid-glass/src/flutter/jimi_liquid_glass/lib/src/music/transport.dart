import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'glass_light.dart';

/// The triangle and stop bar have separate paths. A tap briefly moves the
/// stop bar outwards before both settle, in either transport position.
class TransportButton extends StatefulWidget {
  const TransportButton({super.key, required this.direction, required this.playing,
    required this.motion, required this.action, required this.extent, this.busy = false, this.stage = false});
  final int direction;
  final bool playing, busy, stage;
  final double extent;
  final GlassMotion motion;
  final VoidCallback action;

  @override
  State<TransportButton> createState() => _TransportButtonState();
}

class _TransportButtonState extends State<TransportButton> with TickerProviderStateMixin {
  late final AnimationController _press = AnimationController(
    vsync: this, duration: const Duration(milliseconds: 400), value: 1);
  late final AnimationController _play = AnimationController(
    vsync: this, duration: const Duration(milliseconds: 205), value: widget.playing ? 1 : 0);

  @override
  void didUpdateWidget(TransportButton oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.playing != widget.playing) {
      if (widget.playing) {
        _play.forward();
      } else {
        _play.reverse();
      }
    }
  }

  @override
  void dispose() {
    _press.dispose();
    _play.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final label = switch (widget.direction) {
      -1 => '上一首', 1 => '下一首', _ => widget.playing ? '暂停' : '播放',
    };
    final extent = widget.extent;
    final main = widget.stage && widget.direction == 0;
    return Semantics(
      button: true, label: label,
      child: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: () {
          if (widget.direction != 0) _press.forward(from: 0);
          widget.action();
        },
        child: CustomPaint(
          painter: main ? _PlayDisc(widget.motion) : null,
          child: SizedBox(
          width: math.max(44.0, extent * (main ? 1.94 : 1.52)),
          height: math.max(44.0, extent * (main ? 1.94 : 1.52)),
          child: Center(child: Stack(alignment: Alignment.center, children: [
            CustomPaint(size: Size.square(extent), painter: _Glyph(
              widget.direction, _press, _play, widget.motion, main,
            )),
            if (widget.busy) SizedBox.square(dimension: extent * 1.10,
              child: const CircularProgressIndicator(color: Color(0x99ffffff), strokeWidth: 1.4)),
          ])),
        )),
      ),
    );
  }
}

class _PlayDisc extends CustomPainter {
  _PlayDisc(this.motion) : super(repaint: motion);
  final GlassMotion motion;
  @override
  void paint(Canvas canvas, Size size) {
    final rect = Offset.zero & size;
    canvas.drawCircle(rect.center, size.width/2, Paint()..shader = LinearGradient(
      begin: Alignment.topLeft, end: Alignment.bottomRight,
      colors: [mix(motion.accent, Colors.white, .16), motion.accent],
    ).createShader(rect));
  }
  @override
  bool shouldRepaint(_PlayDisc oldDelegate) => oldDelegate.motion != motion;
}

class _Glyph extends CustomPainter {
  _Glyph(this.direction, this.press, this.play, this.motion, this.main)
      : super(repaint: Listenable.merge([press, play, motion]));
  final int direction;
  final bool main;
  final Animation<double> press, play;
  final GlassMotion motion;
  static final _play = Path()..moveTo(9, 7)..quadraticBezierTo(9, 3.5, 12, 5)
    ..lineTo(34, 18)..quadraticBezierTo(37, 20, 34, 22)
    ..lineTo(12, 35)..quadraticBezierTo(9, 36.5, 9, 33)..close();
  static final _skip = Path()..moveTo(8, 10)..quadraticBezierTo(8, 7, 11, 8.7)
    ..lineTo(27, 18)..quadraticBezierTo(30, 20, 27, 22)
    ..lineTo(11, 31.3)..quadraticBezierTo(8, 33, 8, 30)..close();
  static final _bar = Path()..addRRect(RRect.fromRectAndRadius(
      const Rect.fromLTWH(26, 8.5, 5.5, 23), const Radius.circular(2.4)));
  static final _pause = Path()
    ..addRRect(RRect.fromRectAndRadius(const Rect.fromLTWH(8, 5, 6.8, 30), const Radius.circular(2.2)))
    ..addRRect(RRect.fromRectAndRadius(const Rect.fromLTWH(25.2, 5, 6.8, 30), const Radius.circular(2.2)));

  @override
  void paint(Canvas canvas, Size size) {
    canvas.save();
    canvas.scale(size.width / 40);
    if (direction < 0) {
      canvas.translate(40, 0);
      canvas.scale(-1, 1);
    }
    final color = main ? Colors.white : motion.stage ? motion.ink
        : mix(motion.field.sample(.5 + .3 * direction, .82), Colors.white, .94);
    void symbol(Path shape, double scale, double dx, double alpha) {
      if (alpha <= 0) return;
      canvas.save();
      canvas.translate(20 + dx, 20);
      canvas.scale(scale);
      canvas.translate(-20, -20);
      if (!motion.stage) canvas.drawShadow(shape, const Color(0x50182268).withValues(alpha: .27 * alpha), 1.6, false);
      canvas.drawPath(shape, Paint()..color = color.withValues(alpha: alpha));
      canvas.restore();
    }
    if (direction == 0) {
      final a = ((.55 - play.value) / .55).clamp(0.0, 1.0);
      final b = ((play.value - .38) / .62).clamp(0.0, 1.0);
      symbol(_play, .55 + .45*a, 0, a);
      symbol(_pause, .55 + .45*b, 0, b);
    } else {
      final t = Curves.easeInOut.transform(press.value);
      final pulse = math.sin(math.pi*t);
      symbol(_skip, 1 - .15*pulse, -pulse, 1);
      symbol(_bar, 1 - .15*pulse, 4.2*pulse, 1);
    }
    canvas.restore();
  }

  @override
  bool shouldRepaint(_Glyph old) => direction != old.direction || motion != old.motion;
}

String songTime(int ms) {
  final seconds = math.max(0, ms ~/ 1000);
  return (seconds ~/ 60).toString() + ':' + (seconds % 60).toString().padLeft(2, '0');
}

/// A coloured lens sampled from the moving surface behind both chips.
class MusicChip extends StatelessWidget {
  const MusicChip({super.key, required this.motion, required this.width,
    required this.onTap, required this.label, required this.active,
    required this.text, required this.isTime});
  final GlassMotion motion;
  final double width;
  final VoidCallback onTap;
  final String label;
  final String Function() text;
  final bool active, isTime;

  @override
  Widget build(BuildContext context) => Semantics(
    button: true, label: label, toggled: isTime ? null : active,
    child: GestureDetector(
      onTap: onTap, behavior: HitTestBehavior.opaque,
      child: Center(
        child: AnimatedBuilder(
          animation: motion,
          builder: (context, _) {
            final x = isTime ? .8755 : .7265;
            final base = motion.field.sample(x, .14);
            final tint = mix(mix(base, motion.field.sample(x, .934), .84), Colors.white, .12);
            final rim = mix(tint, Colors.white, .5);
            return Container(
              width: width*(isTime ? .1285 : .09), height: width * .0572,
              alignment: Alignment.center,
              decoration: BoxDecoration(
                borderRadius: BorderRadius.circular(width),
                border: isTime || active ? null : Border.all(color: rim, width: width*.0051),
                gradient: LinearGradient(begin: Alignment.topLeft, end: Alignment.bottomRight,
                    colors: [
                      mix(tint, Colors.white, active ? .56 : .21).withValues(alpha: active ? .97 : .75),
                      tint.withValues(alpha: active ? .93 : isTime ? .54 : .21),
                      mix(tint, Colors.white, .13).withValues(alpha: active ? .98 : .51),
                    ]),
              ),
              padding: EdgeInsets.symmetric(horizontal: width*.009),
              child: FittedBox(fit: BoxFit.scaleDown, child: Text(text(),
                style: TextStyle(
                  fontFeatures: const [FontFeature.tabularFigures()],
                  fontSize: width * (isTime ? .0358 : .0346),
                  color: active ? base : isTime ? Colors.white : rim, height: 1,
                  fontWeight: FontWeight.w700, decoration: TextDecoration.none,
                ))),
            );
          },
        ),
      ),
    ),
  );
}
