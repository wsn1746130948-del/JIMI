import 'dart:math' as math;
import 'package:flutter/material.dart';

/// Drawn once per viewport. The glass material samples these pixels directly,
/// including the fine lines that bend near the edge of the navigation lens.
class Aurora extends CustomPainter {
  const Aurora();

  @override
  void paint(Canvas canvas, Size size) {
    final frame = Offset.zero & size;
    canvas.drawRect(
        frame,
        Paint()
          ..shader = const LinearGradient(
            begin: Alignment.topLeft,
            end: Alignment.bottomRight,
            colors: [
              Color(0xff071327),
              Color(0xff0a203c),
              Color(0xff091227),
              Color(0xff121339)
            ],
          ).createShader(frame));
    canvas.save();
    canvas.scale(size.width / 430, size.height / 860);
    void glow(double x, double y, double r, int color) {
      final bounds = Rect.fromCircle(center: Offset(x, y), radius: r);
      canvas.drawOval(
          bounds,
          Paint()
            ..shader = RadialGradient(
                    colors: [Color(color), Color(color).withAlpha(0)])
                .createShader(bounds));
    }

    glow(375, 110, 270, 0x562b6fc3);
    glow(58, 358, 256, 0x743aa2cd);
    glow(350, 479, 218, 0x9a5356d8);
    glow(355, 850, 206, 0x805d59da);
    glow(66, 863, 190, 0x7042c7cb);
    final random = math.Random(31);
    final fine = Paint()..isAntiAlias = true;
    for (int i = 0; i < 210; i++) {
      canvas.drawCircle(
          Offset(random.nextDouble() * 430, random.nextDouble() * 860),
          random.nextDouble() * .92 + .15,
          fine..color = Colors.white.withAlpha(20 + random.nextInt(124)));
    }
    const mint = Color(0xff81ffef);
    const sky = Color(0xff79bcff);
    const lilac = Color(0xffae92ff);
    final ribbon = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.24;
    for (int i = 0; i <= 144; i++) {
      final t = i / 144;
      final p = Path()
        ..moveTo(-20, 276 + 184 * t)
        ..cubicTo(170, 280 + 230 * t, 174, 575 - 210 * t, 326, 385 - 123 * t)
        ..cubicTo(400, 291 - 98 * t, 411, 160 - 82 * t, 490, 135 - 108 * t);
      final peak = math.pow(1 - t, 7).toDouble();
      final sheen = math.pow(math.sin(3.14159 * t), 10).toDouble();
      final opacity = (.06 + peak * .66 + sheen * .18 + .075 * math.cos(38 * t))
          .clamp(0.012, 1.0);
      ribbon.shader = LinearGradient(colors: [
        sky.withValues(alpha: opacity * .42),
        mint.withValues(alpha: opacity),
        Color.lerp(sky, lilac, 1 - t)!.withValues(alpha: opacity * .92),
        sky.withValues(alpha: opacity * .16),
      ], stops: const [
        0,
        .36,
        .76,
        1
      ]).createShader(const Rect.fromLTWH(0, 0, 430, 860));
      canvas.drawPath(p, ribbon);
    }
    for (int i = 0; i < 60; i++) {
      final t = i / 60;
      final path = Path()
        ..moveTo(-30, 176 + 91 * t)
        ..cubicTo(115, 513 + 70 * t, 251, 284 + 74 * t, 473, 569 - 27 * t);
      canvas.drawPath(
          path,
          ribbon
            ..shader = null
            ..strokeWidth = .7
            ..color = mint.withValues(alpha: .19 * (1 - t) * (1 - t)));
    }
    for (int i = 0; i < 40; i++) {
      final t = i / 40;
      canvas.drawPath(
          Path()
            ..moveTo(-20, 746 + 120 * t)
            ..cubicTo(160, 832 + 99 * t, 255, 925 - 85 * t, 466, 647 + 88 * t),
          ribbon..color = sky.withValues(alpha: .22 * (1 - t)));
    }
    canvas.restore();
  }

  @override
  bool shouldRepaint(Aurora oldDelegate) => false;
}

class RigMark extends CustomPainter {
  const RigMark();
  @override
  void paint(Canvas canvas, Size size) {
    final p = Paint()
      ..style = PaintingStyle.stroke
      ..strokeCap = StrokeCap.round
      ..strokeWidth = size.width * .081
      ..shader = const LinearGradient(
        colors: [Color(0xffa1fff1), Color(0xffecf9ff), Color(0xffc0aeff)],
        begin: Alignment.topLeft,
        end: Alignment.bottomRight,
      ).createShader(Offset.zero & size);
    canvas.translate(size.width / 2, size.height / 2);
    for (final a in [-.7, .7]) {
      canvas.save();
      canvas.rotate(a);
      canvas.drawOval(
          Rect.fromCenter(
              center: Offset.zero,
              width: size.width * .44,
              height: size.height * .91),
          p);
      canvas.restore();
    }
    canvas.drawCircle(
        Offset.zero, size.width * .065, Paint()..color = Colors.white);
  }

  @override
  bool shouldRepaint(RigMark oldDelegate) => false;
}
