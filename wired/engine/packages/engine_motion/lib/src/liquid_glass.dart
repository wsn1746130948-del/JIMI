part of '../engine_motion.dart';

/// Paints an elastic lens over a texture, in a single local coordinate space.
///
/// [texture] is borrowed. The caller owns its lifetime. The image is stretched
/// to fill this widget and is also bound to the lens as its optical source.
/// Leaving it null selects a reproducible grid with an asymmetric signal line.
/// [value] moves the lens along the track. [contact] is the normalized contact
/// point on the lens, and [strain] its signed horizontal / vertical pull.
/// [visible] can hide the lens while keeping exactly the same reference image.
class LiquidGlassLens extends StatefulWidget {
  const LiquidGlassLens({
    super.key,
    this.texture,
    this.value = .5,
    this.pressure = 0,
    this.strain = Offset.zero,
    this.contact = Offset.zero,
    this.enableRefraction = true,
    this.visible = true,
    this.onRefractionChanged,
  })  : assert(value >= 0 && value <= 1),
        assert(pressure >= 0 && pressure <= 1);

  final ui.Image? texture;
  final double value;
  final double pressure;
  final Offset strain;
  final Offset contact;
  final bool enableRefraction;
  final bool visible;

  /// Reports whether the lens actually used the texture sampler for a frame.
  /// This also reports opting into the lightweight matte path or high contrast.
  final ValueChanged<bool>? onRefractionChanged;

  static const backdropKey = ValueKey('engine_motion.liquid_backdrop');
  static const lensKey = ValueKey('engine_motion.liquid_lens');

  @override
  State<LiquidGlassLens> createState() => _LiquidGlassLensState();
}

class _LiquidGlassLensState extends State<LiquidGlassLens> {
  static ui.FragmentProgram? _readyProgram;
  static final Future<ui.FragmentProgram?> _program =
      _loadMotionShader('shaders/liquid_glass.frag')
          .then((program) => _readyProgram = program);

  ui.Image? _ownedGrid;
  ui.FragmentShader? _shader;
  bool _requested = false;
  bool? _reported;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _prepare();
  }

  @override
  void didUpdateWidget(LiquidGlassLens oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.onRefractionChanged == null &&
        widget.onRefractionChanged != null) {
      _reported = null;
    }
    _prepare();
  }

  void _prepare() {
    if (!widget.visible ||
        !widget.enableRefraction ||
        MediaQuery.highContrastOf(context) ||
        _requested) {
      return;
    }
    _requested = true;
    final ready = _readyProgram;
    if (ready != null) {
      _shader = ready.fragmentShader();
      return;
    }
    _program.then((program) {
      if (mounted && program != null) {
        setState(() => _shader = program.fragmentShader());
      }
    });
  }

  @override
  void dispose() {
    _shader?.dispose();
    _ownedGrid?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final src = widget.texture ?? (_ownedGrid ??= _makeGlassGrid());
    final contrast = MediaQuery.highContrastOf(context);
    final still = MediaQuery.disableAnimationsOf(context) || contrast;
    final shader = widget.enableRefraction && !contrast ? _shader : null;
    final refracting = shader != null && widget.visible;
    if (widget.onRefractionChanged != null && _reported != refracting) {
      _reported = refracting;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && _reported == refracting) {
          widget.onRefractionChanged?.call(refracting);
        }
      });
    }
    return Stack(
      fit: StackFit.expand,
      children: [
        RepaintBoundary(
          child: CustomPaint(
            key: LiquidGlassLens.backdropKey,
            painter: _GlassTexturePainter(src),
          ),
        ),
        if (widget.visible)
          CustomPaint(
            key: LiquidGlassLens.lensKey,
            painter: _LiquidLensPainter(
              src,
              shader,
              widget.value,
              still ? 0 : widget.pressure,
              still ? Offset.zero : _limitedOffset(widget.strain),
              still ? Offset.zero : _limitedOffset(widget.contact),
              contrast,
            ),
          ),
      ],
    );
  }
}

Offset _limitedOffset(Offset p) => Offset(
      p.dx.clamp(-1.0, 1.0),
      p.dy.clamp(-1.0, 1.0),
    );

class _GlassTexturePainter extends CustomPainter {
  const _GlassTexturePainter(this.image);
  final ui.Image image;

  @override
  void paint(Canvas canvas, Size size) {
    final src =
        Rect.fromLTWH(0, 0, image.width.toDouble(), image.height.toDouble());
    canvas.drawImageRect(
      image,
      src,
      Offset.zero & size,
      Paint()..filterQuality = FilterQuality.low,
    );
  }

  @override
  bool shouldRepaint(_GlassTexturePainter old) => image != old.image;
}

class _LensGeometry {
  _LensGeometry(Size size, double value, double pressure, Offset strain) {
    final baseX = math.min(56.0, size.width * .17);
    final baseY = math.min(32.0, size.height * .20);
    final margin = marginFor(size.width);
    final travel = math.max(0.0, size.width - 2 * margin);
    radii = Offset(
        baseX * (1 + .17 * strain.dx.abs() + .08 * pressure),
        baseY *
            (1 -
                .12 * strain.dx.abs() +
                .10 * strain.dy.abs() -
                .07 * pressure));
    center = Offset(margin + value * travel,
        size.height * .5 + strain.dy * math.min(15.0, size.height * .07));
  }
  static double marginFor(double width) =>
      math.min(width * .33, math.min(56.0, width * .17) * 1.42 + 3);
  late final Offset center;
  late final Offset radii;
}

class _LiquidLensPainter extends CustomPainter {
  const _LiquidLensPainter(this.image, this.shader, this.value, this.pressure,
      this.strain, this.contact, this.contrast);
  final ui.Image image;
  final ui.FragmentShader? shader;
  final double value;
  final double pressure;
  final Offset strain;
  final Offset contact;
  final bool contrast;

  @override
  void paint(Canvas canvas, Size size) {
    if (size.isEmpty) return;
    final g = _LensGeometry(size, value, pressure, strain);
    final c = g.center;
    final r = g.radii;
    final program = shader;
    if (program != null) {
      program
        ..setFloat(0, size.width)
        ..setFloat(1, size.height)
        ..setFloat(2, c.dx)
        ..setFloat(3, c.dy)
        ..setFloat(4, r.dx)
        ..setFloat(5, r.dy)
        ..setFloat(6, strain.dx)
        ..setFloat(7, strain.dy)
        ..setFloat(8, contact.dx)
        ..setFloat(9, contact.dy)
        ..setFloat(10, pressure)
        ..setImageSampler(0, image, filterQuality: FilterQuality.low);
      // Only shade the live lens footprint (including its bent shoulder).
      final region = Rect.fromCenter(
          center: c, width: r.dx * 2.55 + 4, height: r.dy * 3.24 + 4);
      canvas.drawRect(
          region.intersect(Offset.zero & size), Paint()..shader = program);
      return;
    }

    final shape = RRect.fromRectAndRadius(
        Rect.fromCenter(center: c, width: r.dx * 2, height: r.dy * 2),
        Radius.circular(r.dy));
    canvas.drawRRect(
        shape,
        Paint()
          ..color =
              contrast ? const Color(0xff182943) : const Color(0x88456b83));
    if (contrast) {
      canvas.drawRRect(
        shape.deflate(1),
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 3
          ..color = Colors.white,
      );
    }
  }

  @override
  bool shouldRepaint(_LiquidLensPainter old) =>
      old.image != image ||
      old.shader != shader ||
      old.value != value ||
      old.pressure != pressure ||
      old.strain != strain ||
      old.contact != contact ||
      old.contrast != contrast;
}

// The reference scene is rasterized once per field and is unchanged through a
// gesture. Paint and shader consume the very same ui.Image, including its grid.
ui.Image _makeGlassGrid() {
  const w = 720.0;
  const h = 400.0;
  final recorder = ui.PictureRecorder();
  final canvas = Canvas(recorder);
  final paint = Paint()
    ..shader = ui.Gradient.linear(
        const Offset(0, 0),
        const Offset(w, h),
        const [Color(0xff0d595e), Color(0xff133c50), Color(0xff172a46)],
        const [0, .53, 1]);
  canvas.drawRect(const Rect.fromLTWH(0, 0, w, h), paint);
  paint.shader = null;
  for (var i = 0; i <= 36; i++) {
    final x = i * 20.0;
    final major = i % 3 == 0;
    paint
      ..strokeWidth = major ? 2.3 : 1.35
      ..color = major ? const Color(0xff84b5b6) : const Color(0xff4c818b);
    canvas.drawLine(Offset(x, 0), Offset(x, h), paint);
    if (x <= h) canvas.drawLine(Offset(0, x), Offset(w, x), paint);
  }
  final trace = Path()
    ..moveTo(-10, 249)
    ..lineTo(108, 249)
    ..lineTo(146, 210)
    ..lineTo(261, 210)
    ..lineTo(305, 166)
    ..lineTo(402, 166)
    ..lineTo(465, 228)
    ..lineTo(572, 228)
    ..lineTo(620, 180)
    ..lineTo(730, 180);
  paint
    ..style = PaintingStyle.stroke
    ..strokeWidth = 6
    ..strokeJoin = StrokeJoin.round
    ..color = const Color(0xffffbf74);
  canvas.drawPath(trace, paint);
  paint
    ..style = PaintingStyle.fill
    ..color = const Color(0xffffe4ac);
  for (final point in const [
    Offset(146, 210),
    Offset(402, 166),
    Offset(572, 228)
  ]) {
    canvas.drawCircle(point, 5, paint);
  }
  final picture = recorder.endRecording();
  final image = picture.toImageSync(w.toInt(), h.toInt());
  picture.dispose();
  return image;
}

/// A detented lens that follows a finger, deforms in two axes and settles with
/// a spring. It owns gestures starting in the field, including vertical pulls.
/// The slider has no running ticker while idle. Give it bounded width/height.
/// [onChanged] reports direct manipulation and the chosen detent; frame-by-
/// frame deformation is internal. [onChangeEnd] reports committed selections.
class LiquidGlassSlider extends StatefulWidget {
  const LiquidGlassSlider({
    super.key,
    this.texture,
    this.initialValue = .5,
    this.divisions = 4,
    this.onChanged,
    this.onChangeEnd,
    this.onRefractionChanged,
    this.enableRefraction = true,
    this.useSceneMaterial = false,
    this.semanticLabel = '玻璃滑块',
  })  : assert(initialValue >= 0 && initialValue <= 1),
        assert(divisions >= 1);

  final ui.Image? texture;
  final double initialValue;
  final int divisions;
  final ValueChanged<double>? onChanged;
  final ValueChanged<double>? onChangeEnd;
  final ValueChanged<bool>? onRefractionChanged;
  final bool enableRefraction;

  /// Use the same live scene renderer as [GlassButton] on the displayed track.
  /// The default preserves the optical appearance of a v0.2 texture lens.
  final bool useSceneMaterial;
  final String semanticLabel;

  @override
  State<LiquidGlassSlider> createState() => _LiquidGlassSliderState();
}

class _LiquidGlassSliderState extends State<LiquidGlassSlider>
    with TickerProviderStateMixin {
  static const _snap = SpringDescription(mass: 1, stiffness: 320, damping: 25);
  static const _material =
      SpringDescription(mass: 1, stiffness: 410, damping: 23);
  late final _position = AnimationController.unbounded(vsync: this);
  late final _pressure = AnimationController.unbounded(vsync: this);
  late final _strainX = AnimationController.unbounded(vsync: this);
  late final _strainY = AnimationController.unbounded(vsync: this);
  late final _motion =
      Listenable.merge([_position, _pressure, _strainX, _strainY]);
  late double _committed;
  int? _pointer;
  double _startValue = 0;
  Offset _downAt = Offset.zero;
  Offset _contact = Offset.zero;
  bool _dragged = false;
  bool _still = false;
  VelocityTracker? _velocity;
  double? _lastNotification;
  ui.Image? _grid;
  bool _focused = false;

  @override
  void initState() {
    super.initState();
    _committed = _detent(widget.initialValue);
    _position.value = _committed;
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final still = MediaQuery.disableAnimationsOf(context) ||
        MediaQuery.highContrastOf(context);
    if (still && !_still) {
      if (_pointer == null) _position.value = _committed;
      _pressure.value = 0;
      _strainX.value = 0;
      _strainY.value = 0;
    }
    _still = still;
  }

  @override
  void didUpdateWidget(LiquidGlassSlider oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.divisions != widget.divisions) {
      _committed = _detent(_committed);
      if (_pointer == null) _settle(_committed);
    }
  }

  double _detent(double value) =>
      (value.clamp(0.0, 1.0) * widget.divisions).round() / widget.divisions;

  double get _value => _position.value.clamp(0.0, 1.0);

  double _travel(Size size) =>
      math.max(1.0, size.width - 2 * _LensGeometry.marginFor(size.width));

  void _spring(AnimationController c, SpringDescription spring, double target,
      {double? velocity}) {
    final v = velocity ?? c.velocity;
    if (_still || ((target - c.value).abs() < .001 && v.abs() < .01)) {
      c.value = target;
    } else {
      c.animateWith(SpringSimulation(spring, c.value, target, v,
          tolerance: const Tolerance(distance: .001, velocity: .005),
          snapToEnd: true));
    }
  }

  void _settle(double target, {double? velocity}) {
    _spring(_position, _snap, target, velocity: velocity);
    _spring(_pressure, _material, 0);
    _spring(_strainX, _material, 0);
    _spring(_strainY, _material, 0);
  }

  void _notify(double value) {
    if (_lastNotification != value) widget.onChanged?.call(value);
    _lastNotification = value;
  }

  Offset _relativeContact(Size size, Offset point, double value) {
    final g = _LensGeometry(size, value, 0, Offset.zero);
    return _limitedOffset(Offset(
        (point.dx - g.center.dx) / math.max(1.0, g.radii.dx),
        (point.dy - g.center.dy) / math.max(1.0, g.radii.dy)));
  }

  void _down(PointerDownEvent event) {
    if (_pointer != null || (event.buttons & kPrimaryButton) == 0) return;
    final size = context.size;
    if (size == null || size.isEmpty) return;
    _pointer = event.pointer;
    _velocity = VelocityTracker.withKind(event.kind)
      ..addPosition(event.timeStamp, event.localPosition);
    _position.stop();
    _startValue = _value;
    _downAt = event.localPosition;
    _dragged = false;
    _lastNotification = _startValue;
    _contact = _relativeContact(size, _downAt, _value);
    if (!_still) _spring(_pressure, _material, 1);
  }

  void _move(PointerMoveEvent event) {
    if (_pointer != event.pointer) return;
    final size = context.size;
    if (size == null || size.isEmpty) return;
    final point = event.localPosition;
    _velocity?.addPosition(event.timeStamp, point);
    final delta = point - _downAt;
    _dragged = _dragged || delta.distanceSquared > 9;
    if (!_dragged) return;
    final target = _startValue + delta.dx / _travel(size);
    final value = target.clamp(0.0, 1.0);
    _contact = _relativeContact(size, point, value);
    // The optical center stays under the horizontal gesture. Excess travel at
    // an end stop is converted to strain instead of moving the lens off-screen.
    _position.value = value;
    if (!_still) {
      final speed = _velocity?.getVelocity().pixelsPerSecond ?? Offset.zero;
      final edgePull = (target - value) * 2;
      final sx = (.75 * delta.dx / 72 + .25 * speed.dx / 650 + edgePull)
          .clamp(-1.0, 1.0);
      final sy = (.80 * delta.dy / 46 + .20 * speed.dy / 420).clamp(-1.0, 1.0);
      _spring(_strainX, _material, sx);
      _spring(_strainY, _material, sy);
    }
    _notify(value);
  }

  void _up(PointerUpEvent event) {
    if (_pointer != event.pointer) return;
    final size = context.size;
    if (size == null) {
      _cancel();
      return;
    }
    final travel = _travel(size);
    final g = _LensGeometry(size, _value, 0, Offset.zero);
    final touchedLens = (_downAt.dx - g.center.dx).abs() < g.radii.dx &&
        (_downAt.dy - g.center.dy).abs() < g.radii.dy;
    final tap =
        (event.localPosition.dx - _LensGeometry.marginFor(size.width)) / travel;
    final target = _detent(_dragged || touchedLens ? _value : tap);
    final speed = _velocity?.getVelocity().pixelsPerSecond.dx ?? 0;
    _pointer = null;
    _velocity = null;
    _commit(target, velocity: _dragged ? (speed / travel).clamp(-2.0, 2.0) : 0);
  }

  void _commit(double target, {double velocity = 0}) {
    _committed = target;
    _settle(target, velocity: velocity);
    _notify(target);
    widget.onChangeEnd?.call(target);
  }

  void _cancel() {
    _pointer = null;
    _velocity = null;
    _settle(_committed);
    _notify(_committed);
  }

  void _step(int direction) {
    if (_pointer != null) return;
    final target = _detent(_committed + direction / widget.divisions);
    if (target != _committed) _commit(target);
  }

  @override
  void dispose() {
    _grid?.dispose();
    _position.dispose();
    _pressure.dispose();
    _strainX.dispose();
    _strainY.dispose();
    super.dispose();
  }

  Widget _opticalTrack() {
    final strain = _limitedOffset(Offset(_strainX.value, _strainY.value));
    final pressure = _pressure.value.clamp(0.0, 1.0);
    if (!widget.useSceneMaterial) {
      return LiquidGlassLens(
        texture: widget.texture,
        value: _value,
        strain: strain,
        pressure: pressure,
        contact: _contact,
        enableRefraction: widget.enableRefraction,
        onRefractionChanged: widget.onRefractionChanged,
      );
    }
    final theme = GlassScene.themeOf(context);
    return GlassScene(
      theme: widget.enableRefraction
          ? theme
          : GlassControlTheme(
              enableRefraction: false,
              tint: theme.tint,
              foreground: theme.foreground,
              sampleScale: theme.sampleScale,
              refraction: theme.refraction,
            ),
      backdrop: CustomPaint(
          painter: _GlassTexturePainter(
              widget.texture ?? (_grid ??= _makeGlassGrid()))),
      child: LayoutBuilder(builder: (context, constraints) {
        final g = _LensGeometry(constraints.biggest, _value, pressure, strain);
        final rect = Rect.fromCenter(
            center: g.center, width: g.radii.dx * 2, height: g.radii.dy * 2);
        return Stack(children: [
          Positioned.fromRect(
            rect: rect,
            child: GlassControlSurface(
              radius: g.radii.dy,
              pressure: pressure,
              contact: _contact,
              strain: strain,
              focused: _focused,
              onRefractionChanged: widget.onRefractionChanged,
              child: const SizedBox.expand(),
            ),
          )
        ]);
      }),
    );
  }

  @override
  Widget build(BuildContext context) {
    return CallbackShortcuts(
      bindings: {
        const SingleActivator(LogicalKeyboardKey.arrowLeft): () => _step(-1),
        const SingleActivator(LogicalKeyboardKey.arrowRight): () => _step(1),
        const SingleActivator(LogicalKeyboardKey.arrowDown): () => _step(-1),
        const SingleActivator(LogicalKeyboardKey.arrowUp): () => _step(1),
      },
      child: Focus(
          onFocusChange: (focused) {
            if (mounted) setState(() => _focused = focused);
          },
          child: RawGestureDetector(
            behavior: HitTestBehavior.opaque,
            gestures: {
              EagerGestureRecognizer:
                  GestureRecognizerFactoryWithHandlers<EagerGestureRecognizer>(
                EagerGestureRecognizer.new,
                (_) {},
              ),
            },
            child: Listener(
              behavior: HitTestBehavior.opaque,
              onPointerDown: _down,
              onPointerMove: _move,
              onPointerUp: _up,
              onPointerCancel: (event) {
                if (_pointer == event.pointer) _cancel();
              },
              child: AnimatedBuilder(
                animation: _motion,
                builder: (context, _) => Semantics(
                  slider: true,
                  label: widget.semanticLabel,
                  value: '${(_value * 100).round()}%',
                  increasedValue: _committed < 1
                      ? '${(_detent(_committed + 1 / widget.divisions) * 100).round()}%'
                      : null,
                  decreasedValue: _committed > 0
                      ? '${(_detent(_committed - 1 / widget.divisions) * 100).round()}%'
                      : null,
                  onIncrease: _committed < 1 ? () => _step(1) : null,
                  onDecrease: _committed > 0 ? () => _step(-1) : null,
                  child: _opticalTrack(),
                ),
              ),
            ),
          )),
    );
  }
}
