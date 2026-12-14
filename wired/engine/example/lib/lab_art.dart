import 'dart:math' as math;
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

class ReliefArt extends StatelessWidget {
  const ReliefArt();
  @override
  Widget build(BuildContext context) => const IgnorePointer(
    child: ClipRect(
      child: RepaintBoundary(child: CustomPaint(painter: _ReliefPainter())),
    ),
  );
}

// Luminous stacked contours render the sample subject at both endpoints.
class _ReliefPainter extends CustomPainter {
  const _ReliefPainter();
  @override
  void paint(Canvas canvas, Size size) {
    final field = Offset.zero & size;
    final w = size.width;
    final h = size.height;
    final fill = Paint();
    final stroke = Paint()..style = PaintingStyle.stroke;
    final shadow =
        Paint()
          ..color = const Color(0x494D61A8)
          ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 11);
    canvas.drawOval(
      Rect.fromCenter(
        center: Offset(w * .54, h * .86),
        width: w * .94,
        height: h * .13,
      ),
      shadow,
    );
    for (var level = 0; level < 34; level++) {
      final t = level / 34;
      final scale = 1 - t;
      final path = Path();
      for (var step = 0; step <= 128; step++) {
        final a = step * math.pi / 64;
        final ripple =
            1 +
            .095 * math.sin(3 * a + .38 * t) +
            .1 * math.cos(2 * a - .72) +
            .065 * math.sin(5 * a + .4);
        final x = w * (.48 + .17 * t + .43 * scale * ripple * math.cos(a));
        final y =
            h *
            (.72 -
                .47 * t +
                .205 * scale * ripple * math.sin(a) -
                .10 * scale * math.cos(a));
        if (step == 0) {
          path.moveTo(x, y);
        } else {
          path.lineTo(x, y);
        }
      }
      path.close();
      fill.shader = LinearGradient(
        begin: const Alignment(-.8, -.45),
        end: const Alignment(.78, .72),
        colors: [
          Color.lerp(const Color(0xFF817AC5), const Color(0xFFE7DFFF), t)!,
          Color.lerp(const Color(0xFF528AB5), const Color(0xFFBEEAFF), t)!,
          Color.lerp(const Color(0xFF265486), const Color(0xFFA4BADF), t)!,
        ],
        stops: const [0, .57, 1],
      ).createShader(field);
      canvas.drawPath(path, fill);
      stroke.color =
          level % 5 == 0 ? const Color(0xDDFFFFFF) : const Color(0xABADECF1);
      stroke.strokeWidth = level % 5 == 0 ? 1.15 : .7;
      canvas.drawPath(path, stroke);
    }
  }

  @override
  bool shouldRepaint(_ReliefPainter oldDelegate) => false;
}

/// Original artwork for the simulated track, rendered from the same widget
/// throughout the player's mini, full and lyric states.
class CoastSleeve extends StatelessWidget {
  const CoastSleeve({super.key});
  @override
  Widget build(BuildContext context) =>
      const RepaintBoundary(child: CustomPaint(painter: _SleevePainter()));
}

class _SleevePainter extends CustomPainter {
  const _SleevePainter();
  @override
  void paint(Canvas canvas, Size size) {
    canvas.save();
    canvas.scale(size.width / 256, size.height / 256);
    const field = Rect.fromLTWH(0, 0, 256, 256);
    final brush =
        Paint()
          ..shader = const LinearGradient(
            begin: Alignment.topLeft,
            end: Alignment.bottomRight,
            colors: [Color(0xFF2C1B43), Color(0xFF834357), Color(0xFFD67962)],
            stops: [0, .6, 1],
          ).createShader(field);
    canvas.drawRect(field, brush);
    final orb = Rect.fromCircle(center: const Offset(164, 100), radius: 53);
    canvas.drawOval(
      orb,
      Paint()
        ..shader = const LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: [Color(0xFFFFDE9A), Color(0xFFFF966C)],
        ).createShader(orb),
    );
    for (var i = 0; i < 15; i++) {
      final y = 127.0 + i * 8;
      final ridge =
          Path()
            ..moveTo(0, y)
            ..cubicTo(69, y - 31 + i * 1.3, 171, y + 31 - i, 256, y - 12)
            ..lineTo(256, 260)
            ..lineTo(0, 260)
            ..close();
      canvas.drawPath(
        ridge,
        Paint()
          ..color =
              Color.lerp(
                const Color(0xFFDD8C96),
                const Color(0xFF35213F),
                i / 14,
              )!,
      );
      canvas.drawPath(
        ridge,
        Paint()
          ..style = PaintingStyle.stroke
          ..color = const Color(0x55FBD7B7)
          ..strokeWidth = .7,
      );
    }
    canvas.restore();
  }

  @override
  bool shouldRepaint(_SleevePainter oldDelegate) => false;
}

class TideArt extends StatelessWidget {
  const TideArt({super.key, required this.drift, this.gentle = false});
  final ValueListenable<double> drift;
  final bool gentle;

  @override
  Widget build(BuildContext context) => CustomPaint(
    painter: _TideBackdrop(
      drift: drift,
      gentle: gentle,
      highContrast: MediaQuery.highContrastOf(context),
    ),
  );
}

class _TideBackdrop extends CustomPainter {
  _TideBackdrop({
    required this.drift,
    required this.gentle,
    required this.highContrast,
  }) : super(repaint: drift);

  final ValueListenable<double> drift;
  final bool gentle;
  final bool highContrast;

  @override
  void paint(Canvas canvas, Size size) {
    final bounds = Offset.zero & size;
    if (highContrast) {
      canvas.drawRect(bounds, Paint()..color = const Color(0xFFF5F7FC));
      return;
    }
    canvas.drawRect(
      bounds,
      Paint()
        ..shader = const LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [Color(0xFFF6F5FF), Color(0xFFDBE5F9), Color(0xFFD0F2EE)],
          stops: [0, .48, 1],
        ).createShader(bounds),
    );
    canvas.save();
    canvas.scale(size.width / 500, size.height / 830);
    const field = Rect.fromLTWH(0, 0, 500, 830);
    final far =
        Path()
          ..moveTo(-50, 434)
          ..cubicTo(94, 318, 243, 541, 560, 173)
          ..lineTo(560, 870)
          ..lineTo(-50, 870)
          ..close();
    canvas.drawPath(
      far,
      Paint()
        ..shader = const LinearGradient(
          begin: Alignment.topRight,
          end: Alignment.bottomLeft,
          colors: [Color(0xFF92A7F3), Color(0xFFCCD4F8), Color(0xFFC5E9EE)],
        ).createShader(field),
    );
    final swell =
        Path()
          ..moveTo(-50, 690)
          ..cubicTo(98, 427, 338, 691, 550, 352)
          ..lineTo(550, 870)
          ..lineTo(-50, 870)
          ..close();
    canvas.drawPath(
      swell,
      Paint()
        ..shader = const LinearGradient(
          begin: Alignment(.02, -.10),
          end: Alignment(.28, .93),
          colors: [
            Color(0xFFF7EFE8),
            Color(0xFFDFE6FF),
            Color(0xFF839EE0),
            Color(0xFF8BB8D6),
          ],
          stops: [0, .36, .67, 1],
        ).createShader(field),
    );
    final near =
        Path()
          ..moveTo(-50, 760)
          ..cubicTo(118, 580, 316, 817, 550, 511)
          ..lineTo(550, 900)
          ..lineTo(-50, 900)
          ..close();
    canvas.drawPath(
      near,
      Paint()
        ..shader = const LinearGradient(
          begin: Alignment(.45, .25),
          end: Alignment(-.35, 1),
          colors: [
            Color(0xFFC8F7F2),
            Color(0xFFADD4DE),
            Color(0xFFCBDCF0),
            Color(0xFFE2EAF5),
          ],
        ).createShader(field),
    );
    // A coastal shelf crosses the top action bar. Dragging the artwork changes
    // which real contour is behind the stationary buttons.
    final travel = drift.value * 500 / size.width;
    canvas.save();
    canvas.translate(travel, 0);
    final ink = Paint()..style = PaintingStyle.stroke;
    for (int i = 0; i < 14; i++) {
      final offset = i * 14.0;
      final contour =
          Path()
            ..moveTo(240 + offset, -120)
            ..cubicTo(620 + offset, 80, 150 + offset, 10, 205 + offset, 168)
            ..cubicTo(242 + offset, 227, 284 + offset, 235, 312 + offset, 275);
      ink
        ..strokeWidth = i % 4 == 0 ? 3.2 : 1.5
        ..color =
            i % 4 == 0 ? const Color(0x9890A8CE) : const Color(0xA589BDCA);
      canvas.drawPath(contour, ink);
    }
    canvas.restore();
    if (gentle)
      canvas.drawRect(field, Paint()..color = const Color(0x8DF7F9FE));
    canvas.restore();
  }

  @override
  bool shouldRepaint(_TideBackdrop oldDelegate) =>
      drift != oldDelegate.drift ||
      gentle != oldDelegate.gentle ||
      highContrast != oldDelegate.highContrast;
}

/// Stable, high-detail artwork for the glass. The three palettes and the
/// crossing paths let a user follow one line through the moving boundary.
class TideRibbons extends StatelessWidget {
  const TideRibbons({super.key, required this.index});
  final int index;

  @override
  Widget build(BuildContext context) =>
      RepaintBoundary(child: CustomPaint(painter: _RibbonPainter(index)));
}

class _RibbonPainter extends CustomPainter {
  const _RibbonPainter(this.index);
  final int index;

  static const _colors = [
    [
      Color(0xFF111940),
      Color(0xFF2755A5),
      Color(0xFF57EAD7),
      Color(0xFF8567E2),
      Color(0xFF152445),
    ],
    [
      Color(0xFF391743),
      Color(0xFF9A325E),
      Color(0xFFFFC58B),
      Color(0xFFEF6685),
      Color(0xFF55203C),
    ],
    [
      Color(0xFF092E39),
      Color(0xFF0F7080),
      Color(0xFFA1EBB9),
      Color(0xFF599CBF),
      Color(0xFF123054),
    ],
  ];

  @override
  void paint(Canvas canvas, Size size) {
    // The field extends past the crop to preserve parallel, continuous lines
    // through each corner of both the portrait tile and landscape demo image.
    final palette = _colors[index];
    final width = size.width;
    final height = size.height;
    final rect = Offset.zero & size;
    canvas.drawRect(
      rect,
      Paint()
        ..shader = LinearGradient(
          begin: const Alignment(-.8, -.4),
          end: const Alignment(.7, 1),
          colors: [palette[0], palette[1], palette[4]],
        ).createShader(rect),
    );
    final brush = Paint();
    final line = Paint()..style = PaintingStyle.stroke;
    for (var i = 0; i < 3; ++i) {
      final lift = (i - 1) * .26 + .06 * index;
      final tone = palette[i == 1 ? 2 : 3];
      final crest =
          Path()
            ..moveTo(-.05 * width, (.72 + lift) * height)
            ..cubicTo(
              width * .34,
              height * (.82 + lift),
              width * (.52 - .09 * index),
              height * (.02 + lift),
              width * 1.06,
              height * (.32 + lift),
            );
      final ribbon =
          Path.from(crest)
            ..lineTo(1.06 * width, height * 1.35)
            ..lineTo(-.05 * width, height * 1.35)
            ..close();
      brush.shader = LinearGradient(
        begin: Alignment(-.15, -.33 + 2 * lift),
        end: Alignment(.3, .49 + 2 * lift),
        stops: const [0, .39, .85, 1],
        colors: [
          tone.withValues(alpha: i == 1 ? .91 : .75),
          palette[1].withValues(alpha: .83),
          palette[4].withValues(alpha: .95),
          palette[4],
        ],
      ).createShader(rect);
      canvas.drawPath(ribbon, brush);
      for (var j = 0; j < 8; ++j) {
        final dy = height * (.007 + .027 * j);
        line
          ..strokeWidth = j % 4 == 0 ? 1.25 : .65
          ..color = Color.lerp(tone, Colors.white, .65)!.withValues(
            alpha:
                j == 0
                    ? .84
                    : j % 4 == 0
                    ? .63
                    : .30,
          );
        canvas.drawPath(crest.shift(Offset(0, dy)), line);
      }
    }
    brush.shader = const LinearGradient(
      begin: Alignment.topCenter,
      end: Alignment.bottomCenter,
      colors: [Color(0x30101737), Color(0x0809132C), Color(0x8A0B1327)],
      stops: [0, .55, 1],
    ).createShader(rect);
    canvas.drawRect(rect, brush);
  }

  @override
  bool shouldRepaint(_RibbonPainter oldDelegate) => oldDelegate.index != index;
}
