import 'dart:ui' as ui;

import 'package:engine_motion/glass.dart';
import 'package:flutter/material.dart';

void main() => runApp(const OpticsConsumerApp());

/// The consumer only installs the scene and wires its own application state.
/// The backdrop is ordinary Flutter painting, shared by all three controls.
class OpticsConsumerApp extends StatelessWidget {
  const OpticsConsumerApp({
    super.key,
    this.controlTheme = const GlassControlTheme(),
    this.onCapture,
  });

  final GlassControlTheme controlTheme;
  final ValueChanged<int>? onCapture;

  @override
  Widget build(BuildContext context) => MaterialApp(
    debugShowCheckedModeBanner: false,
    theme: ThemeData(
      brightness: Brightness.dark,
      useMaterial3: true,
      scaffoldBackgroundColor: const Color(0xff111e2a),
    ),
    home: _OpticalBench(controlTheme: controlTheme, onCapture: onCapture),
  );
}

class _OpticalBench extends StatefulWidget {
  const _OpticalBench({required this.controlTheme, this.onCapture});

  final GlassControlTheme controlTheme;
  final ValueChanged<int>? onCapture;

  @override
  State<_OpticalBench> createState() => _OpticalBenchState();
}

class _OpticalBenchState extends State<_OpticalBench>
    with SingleTickerProviderStateMixin {
  late final _offset = AnimationController.unbounded(vsync: this);
  int _target = 0;
  bool _lines = true;

  void _moveTo(int pixels) {
    setState(() => _target = pixels);
    if (MediaQuery.disableAnimationsOf(context)) {
      _offset.value = pixels.toDouble();
      return;
    }
    _offset.animateTo(
      pixels.toDouble(),
      duration: const Duration(milliseconds: 460),
      curve: Curves.easeInOut,
    );
  }

  @override
  void dispose() {
    _offset.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final text = Theme.of(context).textTheme;
    return Scaffold(
      body: RepaintBoundary(
        key: const ValueKey('consumer-frame'),
        child: GlassScene(
          theme: widget.controlTheme,
          onCapture: widget.onCapture,
          backdrop: CustomPaint(
            key: const ValueKey('consumer-artwork'),
            painter: _CalibrationArtwork(_offset, _lines),
          ),
          child: SafeArea(
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 18),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(
                    '光栅校准',
                    style: text.headlineMedium?.copyWith(
                      color: const Color(0xffeefaff),
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const SizedBox(height: 6),
                  Text('移动光栅，观察玻璃内外的线条。', style: text.bodyMedium),
                  const Spacer(),
                  Center(
                    child: ConstrainedBox(
                      constraints: const BoxConstraints(maxWidth: 332),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Row(
                            children: [
                              Expanded(
                                child: SizedBox(
                                  height: 78,
                                  child: GlassButton(
                                    key: const ValueKey('consumer-step'),
                                    label: '平移光栅',
                                    icon: Icons.east_rounded,
                                    onPressed:
                                        () => _moveTo((_target + 7) % 28),
                                  ),
                                ),
                              ),
                              const SizedBox(width: 14),
                              SizedBox(
                                width: 66,
                                height: 66,
                                child: GlassControl(
                                  key: const ValueKey('consumer-reset'),
                                  semanticLabel: '复位光栅',
                                  onPressed: () => _moveTo(0),
                                  child: const Icon(
                                    Icons.replay_rounded,
                                    size: 25,
                                  ),
                                ),
                              ),
                            ],
                          ),
                          const SizedBox(height: 18),
                          GlassChoice(
                            key: const ValueKey('consumer-lines'),
                            label: '校准线',
                            value: _lines,
                            icon: Icons.grid_3x3_rounded,
                            onChanged:
                                (selected) => setState(() => _lines = selected),
                          ),
                        ],
                      ),
                    ),
                  ),
                  const Spacer(),
                  Text(
                    '光栅位移  $_target px',
                    style: text.titleSmall?.copyWith(
                      letterSpacing: 1,
                      fontFeatures: const [ui.FontFeature.tabularFigures()],
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _CalibrationArtwork extends CustomPainter {
  _CalibrationArtwork(this.offset, this.lines) : super(repaint: offset);

  final Animation<double> offset;
  final bool lines;

  @override
  void paint(Canvas canvas, Size size) {
    final bounds = Offset.zero & size;
    final brush = Paint()..isAntiAlias = false;
    brush.shader = ui.Gradient.linear(
      bounds.topLeft,
      bounds.bottomRight,
      const [Color(0xff172c36), Color(0xff213948), Color(0xff352e4d)],
      const [0, .52, 1],
    );
    canvas.drawRect(bounds, brush);
    brush.shader = null;
    brush.color = const Color(0xff5a7385);
    for (double y = 8; y < size.height; y += 24) {
      canvas.drawRect(Rect.fromLTWH(0, y, size.width, 1), brush);
    }
    if (!lines) return;
    final center = size.height * .5;
    for (double x = 8 + offset.value % 28 - 28; x < size.width; x += 28) {
      brush.color = const Color(0xff75ded2);
      canvas.drawRect(Rect.fromLTWH(x, 0, 3, center), brush);
      brush.color = const Color(0xfff7ac83);
      canvas.drawRect(Rect.fromLTWH(x, center, 3, size.height - center), brush);
    }
  }

  @override
  bool shouldRepaint(_CalibrationArtwork oldDelegate) =>
      oldDelegate.lines != lines || oldDelegate.offset != offset;
}
