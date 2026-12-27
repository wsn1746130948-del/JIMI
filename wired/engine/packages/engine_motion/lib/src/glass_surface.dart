part of '../engine_motion.dart';

/// A clipped, live optical surface. Place it above visible content. Use a zero
/// [blurSigma] for controls inside another filtered pane to avoid filtering
/// the same pixels twice. [tint] supplies the color of the glass.
class GlassSurface extends StatefulWidget {
  const GlassSurface({
    super.key,
    required this.child,
    this.radius = 24,
    this.tint = const Color(0xFFF3F8FF),
    this.padding = EdgeInsets.zero,
    this.onTap,
    this.blurSigma = 15,
    this.interactive = true,
    this.opaqueFallback,
  })  : assert(radius >= 0),
        assert(blurSigma >= 0);

  static const transformKey = ValueKey('engine_motion.glass_transform');

  final Widget child;
  final double radius;
  final Color tint;
  final EdgeInsetsGeometry padding;
  final VoidCallback? onTap;
  final double blurSigma;
  final bool interactive;
  final Color? opaqueFallback;

  @override
  State<GlassSurface> createState() => _GlassSurfaceState();
}

class _GlassSurfaceState extends State<GlassSurface>
    with SingleTickerProviderStateMixin {
  late final _pressure = AnimationController.unbounded(vsync: this);
  static const _release =
      SpringDescription(mass: 1, stiffness: 460, damping: 30);
  int? _pointer;
  Alignment _light = Alignment.topLeft;
  bool _still = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _still = MediaQuery.disableAnimationsOf(context) ||
        MediaQuery.highContrastOf(context);
    if (_still) _reset();
  }

  @override
  void didUpdateWidget(GlassSurface oldWidget) {
    super.didUpdateWidget(oldWidget);
    // A card can leave its interactive pose on the first opening frame. Let
    // an existing release run, or release the active pointer from its pose.
    if (oldWidget.interactive && !widget.interactive && _pointer != null) {
      _releasePress();
    }
  }

  void _reset() {
    _pointer = null;
    if (_pressure.isAnimating || _pressure.value != 0) _pressure.value = 0;
  }

  void _down(PointerDownEvent event) {
    if (_still || !widget.interactive || _pointer != null) return;
    final light = _lightAt(event.localPosition);
    if (light == null) return;
    _pointer = event.pointer;
    _light = light;
    _pressure.animateTo(1,
        duration: const Duration(milliseconds: 105),
        curve: Curves.easeOutCubic);
  }

  Alignment? _lightAt(Offset position) {
    final size = context.size;
    if (size == null || size.isEmpty) return null;
    return Alignment(
      (2 * position.dx / size.width - 1).clamp(-1.0, 1.0),
      (2 * position.dy / size.height - 1).clamp(-1.0, 1.0),
    );
  }

  void _move(PointerMoveEvent event) {
    if (event.pointer != _pointer || _still || !widget.interactive) return;
    final light = _lightAt(event.localPosition);
    if (light != null && light != _light) setState(() => _light = light);
  }

  void _up(PointerEvent event) {
    if (_pointer == event.pointer) _releasePress();
  }

  void _releasePress() {
    _pointer = null;
    _pressure.animateWith(SpringSimulation(
      _release,
      _pressure.value,
      0,
      0,
      snapToEnd: true,
    ));
  }

  @override
  void dispose() {
    _pressure.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final contrast = MediaQuery.highContrastOf(context);
    final isDark =
        ThemeData.estimateBrightnessForColor(widget.tint) == Brightness.dark;
    final border = BorderRadius.circular(widget.radius);
    Widget content = Padding(padding: widget.padding, child: widget.child);
    if (widget.onTap != null) {
      content = Material(
        type: MaterialType.transparency,
        child: InkWell(
          onTap: widget.onTap,
          borderRadius: border,
          splashFactory: NoSplash.splashFactory,
          child: content,
        ),
      );
    }
    return Listener(
      behavior: widget.onTap == null
          ? HitTestBehavior.deferToChild
          : HitTestBehavior.opaque,
      onPointerDown: _down,
      onPointerMove: _move,
      onPointerUp: _up,
      onPointerCancel: _up,
      child: AnimatedBuilder(
        animation: _pressure,
        child: content,
        builder: (context, child) {
          final press = _still ? 0.0 : _pressure.value.clamp(-0.12, 1.0);
          return Transform(
            key: GlassSurface.transformKey,
            alignment: Alignment.center,
            transform: Matrix4.diagonal3Values(
                1 - 0.025 * press, 1 - 0.055 * press, 1),
            child: ClipRRect(
              borderRadius: border,
              child: Stack(
                fit: StackFit.passthrough,
                children: [
                  Positioned.fill(
                    child: _GlassBackdrop(
                      radius: widget.radius,
                      blur: widget.blurSigma,
                      press: press.clamp(0.0, 1.0),
                      light: _light,
                      enabled: !contrast,
                    ),
                  ),
                  DecoratedBox(
                    decoration: contrast
                        ? BoxDecoration(
                            color: (widget.opaqueFallback ??
                                    (isDark
                                        ? const Color(0xFF132633)
                                        : const Color(0xFFF8FBFF)))
                                .withAlpha(255))
                        : BoxDecoration(
                            gradient: LinearGradient(
                            begin: Alignment.topLeft,
                            end: Alignment.bottomRight,
                            colors: [
                              widget.tint.withValues(
                                  alpha: (isDark ? .70 : .58) * widget.tint.a),
                              widget.tint.withValues(
                                  alpha: (isDark ? .48 : .29) * widget.tint.a),
                              widget.tint.withValues(
                                  alpha: (isDark ? .63 : .47) * widget.tint.a),
                            ],
                            stops: const [0, .53, 1],
                          )),
                    child: CustomPaint(
                      foregroundPainter: _GlassEdge(
                        radius: widget.radius,
                        dark: isDark,
                        contrast: contrast,
                        pressure: press.clamp(0.0, 1.0),
                        light: _light,
                      ),
                      child: child,
                    ),
                  ),
                ],
              ),
            ),
          );
        },
      ),
    );
  }
}

/// Only Impeller supports using a fragment shader as an image filter. The
/// rounded ancestor clips both the shader snapshot and the Gaussian fallback.
class _GlassBackdrop extends StatefulWidget {
  const _GlassBackdrop(
      {required this.radius,
      required this.blur,
      required this.press,
      required this.light,
      required this.enabled});
  final double radius;
  final double blur;
  final double press;
  final Alignment light;
  final bool enabled;

  @override
  State<_GlassBackdrop> createState() => _GlassBackdropState();
}

class _GlassBackdropState extends State<_GlassBackdrop> {
  static final Future<ui.FragmentProgram?> _program =
      _loadMotionShader('shaders/glass_lens.frag');

  ui.FragmentShader? _shader;
  bool _requested = false;

  @override
  void initState() {
    super.initState();
    _prepare();
  }

  @override
  void didUpdateWidget(_GlassBackdrop oldWidget) {
    super.didUpdateWidget(oldWidget);
    _prepare();
  }

  void _prepare() {
    if (_requested ||
        !widget.enabled ||
        widget.blur == 0 ||
        !ui.ImageFilter.isShaderFilterSupported) return;
    _requested = true;
    _program.then((program) {
      if (mounted && program != null) {
        setState(() => _shader = program.fragmentShader());
      }
    });
  }

  @override
  void dispose() {
    _shader?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (!widget.enabled || widget.blur == 0) return const SizedBox.expand();
    final shader = _shader;
    final ui.ImageFilter filter;
    if (shader == null) {
      filter = ui.ImageFilter.blur(sigmaX: widget.blur, sigmaY: widget.blur);
    } else {
      shader
        ..setFloat(2, MediaQuery.devicePixelRatioOf(context))
        ..setFloat(3, widget.radius)
        ..setFloat(4, widget.blur)
        ..setFloat(5, widget.press)
        ..setFloat(6, widget.light.x)
        ..setFloat(7, widget.light.y);
      filter = ui.ImageFilter.shader(shader);
    }
    return BackdropFilter(filter: filter, child: const SizedBox.expand());
  }
}

/// Soft reflections occupy opposite corners of the glass. The touch
/// highlight moves to the contact position and decays with the pressure spring.
class _GlassEdge extends CustomPainter {
  const _GlassEdge(
      {required this.radius,
      required this.dark,
      required this.contrast,
      required this.pressure,
      required this.light});
  final double radius;
  final bool dark;
  final bool contrast;
  final double pressure;
  final Alignment light;

  @override
  void paint(Canvas canvas, Size size) {
    if (size.width < 4 || size.height < 4) return;
    final bounds = Offset.zero & size;
    final rim = RRect.fromRectAndRadius(bounds, Radius.circular(radius));
    final line = Paint()..style = PaintingStyle.stroke;
    if (contrast) {
      line
        ..color = dark ? Colors.white70 : Colors.black87
        ..strokeWidth = 2;
      canvas.drawRRect(rim.deflate(1), line);
      return;
    }
    if (pressure > .001) {
      final glow = RadialGradient(center: light, radius: .82, colors: [
        Colors.white.withValues(alpha: pressure * .23),
        Colors.transparent,
      ]);
      canvas.drawRRect(rim, Paint()..shader = glow.createShader(bounds));
    }
    // Feather into the material instead of tracing the perimeter.
    for (final corner in [Alignment.topLeft, Alignment.bottomRight]) {
      final lightPatch = RadialGradient(
        center: Alignment(corner.x * .81, corner.y * .88),
        radius: .6,
        colors: [
          Colors.white
              .withValues(alpha: corner == Alignment.topLeft ? .14 : .07),
          Colors.white.withValues(alpha: 0),
        ],
      );
      canvas.drawRRect(rim, Paint()..shader = lightPatch.createShader(bounds));
    }
  }

  @override
  bool shouldRepaint(_GlassEdge old) =>
      old.radius != radius ||
      old.dark != dark ||
      old.contrast != contrast ||
      old.pressure != pressure ||
      old.light != light;
}

Future<ui.FragmentProgram?> _loadMotionShader(String asset) async {
  try {
    return await ui.FragmentProgram.fromAsset('packages/engine_motion/$asset');
  } catch (_) {
    // Package-root widget tests resolve the same asset without a prefix.
    try {
      return await ui.FragmentProgram.fromAsset(asset);
    } catch (error) {
      debugPrint('Glass shader $asset unavailable: $error');
      return null;
    }
  }
}
