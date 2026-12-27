import 'dart:math' as math;

import 'package:engine_motion/gestures.dart';
import 'package:engine_motion/glass.dart';
import 'package:flutter/material.dart';

import 'glass_chrome.dart';

const _whiteGlass = GlassControlTheme(
  foreground: Colors.white,
  tint: Color(0x36132A4B),
);

/// A scrollable destination. The outer host owns navigation and safe gestures.
class PlaygroundPanel extends StatelessWidget {
  const PlaygroundPanel({super.key, this.onGallery});
  final VoidCallback? onGallery;

  @override
  Widget build(BuildContext context) => TideScene(
    gentle: true,
    child: SafeArea(
      bottom: false,
      child: ListView(
        key: const ValueKey('playground-scroll'),
        padding: EdgeInsets.fromLTRB(
          16,
          8,
          16,
          110 + MediaQuery.paddingOf(context).bottom,
        ),
        children: [
          const Text(
            '玩具箱',
            style: TextStyle(
              color: chromeInk,
              fontWeight: FontWeight.w700,
              fontSize: 29,
              height: 1.25,
            ),
          ),
          const SizedBox(height: 18),
          const _Heading('旅行票夹', '左右甩出，轻点换一张'),
          const _Tickets(),
          const SizedBox(height: 15),
          const _Heading('潮汐镜', '拖动玻璃放大，轻点回中'),
          const SizedBox(height: 10),
          const _TideLens(),
          const SizedBox(height: 24),
          const _Heading('扇形调色盘', '展开画笔，切换天色'),
          const SizedBox(height: 10),
          const _Palette(),
          const SizedBox(height: 24),
          if (onGallery != null)
            GlassButton(
              key: const ValueKey('open-gallery-design'),
              icon: Icons.photo_library_outlined,
              label: '相册 · 自定义 UI 与动效',
              onPressed: onGallery,
              foregroundColor: chromeInk,
            ),
        ],
      ),
    ),
  );
}

class _Heading extends StatelessWidget {
  const _Heading(this.title, this.tip);
  final String title, tip;
  @override
  Widget build(BuildContext context) => Row(
    children: [
      Text(
        title,
        style: const TextStyle(
          color: chromeInk,
          fontSize: 18,
          fontWeight: FontWeight.w700,
        ),
      ),
      const SizedBox(width: 12),
      Expanded(
        child: Align(
          alignment: Alignment.centerRight,
          child: FittedBox(
            fit: BoxFit.scaleDown,
            child: Text(
              tip,
              style: const TextStyle(color: chromeMuted, fontSize: 13),
            ),
          ),
        ),
      ),
    ],
  );
}

const _trips = ['晚霞湾', '翡翠岛', '星河谷', '蓝雾岭'];
const _codes = ['SUN', 'SEA', 'SKY', 'FOG'];
const _scenes = [
  [Color(0xFF952F47), Color(0xFFEA6C44), Color(0xFFFFBD78), Color(0xFFFFF2C8)],
  [Color(0xFF07465D), Color(0xFF109D95), Color(0xFF87DEC6), Color(0xFFFFF5C0)],
  [Color(0xFF251D55), Color(0xFF5C4ABA), Color(0xFFDA86BD), Color(0xFFFBE9D4)],
  [Color(0xFF173E73), Color(0xFF3C90CD), Color(0xFFBCE6FB), Color(0xFFFFFFFF)],
];

class _Tickets extends StatelessWidget {
  const _Tickets();
  @override
  Widget build(BuildContext context) => SizedBox(
    height: 212,
    child: FlingDeck(
      key: const ValueKey('play-deck'),
      itemCount: _trips.length,
      itemBuilder:
          (_, index, advance) => DecoratedBox(
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(24),
              boxShadow: const [
                BoxShadow(
                  color: Color(0x29142949),
                  blurRadius: 10,
                  offset: Offset(0, 5),
                ),
              ],
            ),
            child: ClipRRect(
              borderRadius: BorderRadius.circular(24),
              child: GlassScene(
                theme: _whiteGlass,
                backdrop: _Landscape(index, ticket: true),
                child:
                    advance == null
                        ? const SizedBox.expand()
                        : GlassControl(
                          key: ValueKey('ticket-$index'),
                          semanticLabel: '${_trips[index]}，下一张',
                          onPressed: advance,
                          tint: const Color(0x09102139),
                          radius: 24,
                          child: _TicketFace(index),
                        ),
              ),
            ),
          ),
    ),
  );
}

class _TicketFace extends StatelessWidget {
  const _TicketFace(this.index);
  final int index;

  @override
  Widget build(BuildContext context) => MediaQuery.withClampedTextScaling(
    maxScaleFactor: 1.25,
    child: FittedBox(
      fit: BoxFit.contain,
      child: SizedBox(
        width: 312,
        height: 170,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(21, 18, 20, 16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  const Icon(
                    Icons.flight_takeoff_rounded,
                    color: Colors.white,
                    size: 20,
                  ),
                  const SizedBox(width: 9),
                  Expanded(
                    child: Align(
                      alignment: Alignment.centerLeft,
                      child: FittedBox(
                        fit: BoxFit.scaleDown,
                        child: Text(
                          'JMI  /  ${_codes[index]}',
                          style: _type(13, spacing: 2),
                        ),
                      ),
                    ),
                  ),
                  Text('0${index + 1} / 04', style: _type(13)),
                ],
              ),
              const Spacer(),
              Text(_trips[index], style: _type(33, spacing: 1)),
              const SizedBox(height: 8),
              Row(
                children: [
                  for (var i = 0; i < 34; i++)
                    Container(
                      width: i % 5 == 2 ? 3 : 1.2,
                      height: 15,
                      margin: const EdgeInsets.only(right: 1.7),
                      color: const Color(0xE6FFFFFF),
                    ),
                  const Spacer(),
                  const Icon(Icons.swipe_rounded, color: Colors.white),
                ],
              ),
            ],
          ),
        ),
      ),
    ),
  );
}

TextStyle _type(double size, {double spacing = 0}) => TextStyle(
  color: Colors.white,
  fontSize: size,
  height: 1.1,
  letterSpacing: spacing,
  fontWeight: FontWeight.w600,
  shadows: const [
    Shadow(color: Color(0x990B1631), blurRadius: 8, offset: Offset(0, 1)),
  ],
);

class _TideLens extends StatefulWidget {
  const _TideLens();
  @override
  State<_TideLens> createState() => _TideLensState();
}

class _TideLensState extends State<_TideLens> {
  bool? optical;
  @override
  Widget build(BuildContext context) => SizedBox(
    height: 211,
    child: ClipRRect(
      borderRadius: BorderRadius.circular(26),
      child: GlassScene(
        theme: const GlassControlTheme(tint: Color(0x0AC5F0FF), refraction: 2),
        backdrop: const CustomPaint(painter: _Spectrum()),
        child: Stack(
          fit: StackFit.expand,
          children: [
            GlassLoupe(
              key: const ValueKey('play-loupe'),
              onRefractionChanged: (active) {
                if (mounted && optical != active)
                  setState(() => optical = active);
              },
            ),
            if (optical == false)
              const Positioned(
                left: 14,
                bottom: 12,
                child: IgnorePointer(
                  child: Text('轻量材质', style: TextStyle(color: Colors.white)),
                ),
              ),
          ],
        ),
      ),
    ),
  );
}

class _Palette extends StatefulWidget {
  const _Palette();
  @override
  State<_Palette> createState() => _PaletteState();
}

class _PaletteState extends State<_Palette> {
  static const names = ['落日', '月夜', '晴空'];
  static const icons = [
    Icons.wb_twilight_rounded,
    Icons.nightlight_round,
    Icons.wb_sunny_rounded,
  ];
  int selected = 1;
  @override
  Widget build(BuildContext context) => SizedBox(
    height: 224,
    child: ClipRRect(
      borderRadius: BorderRadius.circular(26),
      child: GlassScene(
        theme: _whiteGlass,
        backdrop: _Landscape(const [0, 2, 3][selected]),
        child: Stack(
          fit: StackFit.expand,
          children: [
            Positioned(
              left: 18,
              top: 15,
              child: Text(
                names[selected],
                key: const ValueKey('play-sky'),
                style: _type(17),
              ),
            ),
            FanMenu(
              key: const ValueKey('play-fan'),
              icon: Icons.brush_rounded,
              actions: [
                for (var i = 0; i < 3; i++)
                  FanAction(
                    key: ValueKey('play-fan-$i'),
                    label: names[i],
                    icon: icons[i],
                    onPressed: () => setState(() => selected = i),
                  ),
              ],
            ),
          ],
        ),
      ),
    ),
  );
}

class _Landscape extends StatelessWidget {
  const _Landscape(this.index, {this.ticket = false});
  final int index;
  final bool ticket;
  @override
  Widget build(BuildContext context) =>
      CustomPaint(painter: _Horizon(index, ticket));
}

class _Horizon extends CustomPainter {
  const _Horizon(this.index, this.ticket);
  final int index;
  final bool ticket;
  @override
  void paint(Canvas canvas, Size size) {
    final colors = _scenes[index];
    final bounds = Offset.zero & size;
    final w = size.width, h = size.height;
    final fill =
        Paint()
          ..shader = LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: [colors[0], colors[1], colors[2]],
            stops: const [0, .36, .63],
          ).createShader(bounds);
    canvas.drawRect(bounds, fill);
    final sun = Offset(w * (ticket ? .70 : .75), h * .40);
    final disk = h * (ticket ? .19 : .14);
    fill.shader = RadialGradient(
      colors: [colors[3].withAlpha(100), colors[3].withAlpha(0)],
    ).createShader(Rect.fromCircle(center: sun, radius: disk * 2.2));
    canvas.drawCircle(sun, disk * 2.2, fill);
    fill.shader = null;
    if (index == 2) {
      final seed = math.Random(123);
      for (var i = 0; i < 48; i++) {
        canvas.drawCircle(
          Offset(seed.nextDouble() * w, seed.nextDouble() * h * .6),
          seed.nextDouble() * 1.1,
          fill..color = Colors.white70,
        );
      }
    }
    canvas.drawCircle(sun, disk, fill..color = colors[3]);
    for (var layer = 0; layer < 6; layer++) {
      final t = layer / 5;
      final path = Path()..moveTo(0, h);
      for (var i = 0; i <= 96; i++) {
        final x = i / 96;
        final y =
            .51 +
            .077 * layer +
            .093 * math.sin(7 * x + 1.5 * layer + index) +
            .037 * math.sin(18 * x - layer) +
            .010 * math.sin(44 * x + layer);
        path.lineTo(x * w, h * y);
      }
      path.lineTo(w, h);
      path.close();
      canvas.drawPath(
        path,
        fill
          ..color =
              Color.lerp(colors[1], const Color(0xFF111B3B), .22 + .77 * t)!,
      );
      canvas.drawPath(
        path,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = .7
          ..color = const Color(0x47FFFFFF),
      );
    }
    if (ticket) {
      canvas.drawRect(
        bounds,
        Paint()
          ..shader = const LinearGradient(
            colors: [Color(0x69121C3C), Color(0x00121C3C)],
          ).createShader(bounds),
      );
    }
  }

  @override
  bool shouldRepaint(_Horizon oldDelegate) =>
      index != oldDelegate.index || ticket != oldDelegate.ticket;
}

class _Spectrum extends CustomPainter {
  const _Spectrum();
  @override
  void paint(Canvas canvas, Size size) {
    final bounds = Offset.zero & size;
    canvas.drawRect(
      bounds,
      Paint()
        ..shader = const LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors: [Color(0xFF131C45), Color(0xFF451C66), Color(0xFF102553)],
        ).createShader(bounds),
    );
    const spectrum = LinearGradient(
      colors: [
        Color(0xFF84FFF0),
        Color(0xFF5CC3FF),
        Color(0xFFB190FC),
        Color(0xFFFF8AB7),
        Color(0xFFFFDB98),
      ],
    );
    final brush =
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeCap = StrokeCap.round;
    final w = size.width, h = size.height;
    for (var i = 0; i < 41; i++) {
      final t = i / 40.0;
      final band =
          Path()
            ..moveTo(-5, h * (.26 + .52 * t))
            ..cubicTo(
              .24 * w,
              h * (-.32 + 1.82 * t),
              .64 * w,
              h * (.89 - .85 * t),
              w + 5,
              h * (.15 + .76 * t),
            );
      brush.shader = spectrum.createShader(bounds);
      brush.strokeWidth = i % 5 == 0 ? 2.5 : .75;
      canvas.drawPath(band, brush);
    }
    final points = math.Random(18);
    for (var i = 0; i < 55; i++) {
      final p = Offset(points.nextDouble() * w, points.nextDouble() * h);
      canvas.drawCircle(
        p,
        .4 + points.nextDouble() * 1.35,
        Paint()..color = Colors.white70,
      );
    }
  }

  @override
  bool shouldRepaint(_Spectrum oldDelegate) => false;
}
