import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/scheduler.dart';

import 'glass_scene.dart';
import 'glass_fusion.dart' show GlassFusionSurface;

/// Two equal circular lobes in surface-local logical pixels. The blend
/// changes the optical contour, not the widget layout or gesture arena.
@immutable
class GlassFusionShape {
  const GlassFusionShape(this.anchor, this.moving, this.radius, this.blend)
      : assert(radius > 0),
        assert(blend >= 0);
  final Offset anchor, moving;
  final double radius, blend;

  // In the fallback use the same smooth-union centerline cross-sections
  // as the optical pass. Draw it once, avoiding double tint at the overlap.
  Path outline() {
    final axis = moving - anchor;
    final span = axis.distance;
    if (span < .001) {
      return Path()..addOval(Rect.fromCircle(center: anchor, radius: radius));
    }
    if (span >= radius * 2 + blend / 2) {
      return Path()
        ..addOval(Rect.fromCircle(center: anchor, radius: radius))
        ..addOval(Rect.fromCircle(center: moving, radius: radius));
    }
    final along = axis / span;
    final across = Offset(-along.dy, along.dx);
    final path = Path();
    double distance(double x, double y) {
      final a = math.sqrt(x * x + y * y) - radius;
      final b = math.sqrt((x - span) * (x - span) + y * y) - radius;
      final k = blend;
      final h = k == 0 ? 0.0 : math.max(0.0, k - (a - b).abs()) / k;
      return math.min(a, b) - k * h * h * .25;
    }

    final points = <Offset>[];
    final low = -radius - blend * .25;
    final high = span - low;
    for (var i = 0; i <= 96; i++) {
      final x = low + (high - low) * i / 96;
      if (distance(x, 0) > 0) continue;
      var lo = 0.0;
      var hi = radius + blend * .25;
      for (var j = 0; j < 12; j++) {
        final y = (lo + hi) / 2;
        if (distance(x, y) <= 0) {
          lo = y;
        } else {
          hi = y;
        }
      }
      points.add(Offset(x, lo));
    }
    final vertices = [
      for (final point in points) anchor + along * point.dx + across * point.dy,
      for (final point in points.reversed)
        anchor + along * point.dx - across * point.dy,
    ];
    return path..addPolygon(vertices, true);
  }

  @override
  bool operator ==(Object other) =>
      other is GlassFusionShape &&
      other.anchor == anchor &&
      other.moving == moving &&
      other.radius == radius &&
      other.blend == blend;
  @override
  int get hashCode => Object.hash(anchor, moving, radius, blend);
}

/// Paints the glass under [child]. Its measurements and hit testing stay with
/// the child. Give an ordinary label/icon a transparent background. The nearest
/// [GlassScene] supplies both real pixels and their coordinate system.
///
/// Pressure ranges from zero to one, contact and strain from -1 to 1 per axis.
/// Use [onRefractionChanged] to expose the effective path to an acceptance UI.
class GlassControlSurface extends StatefulWidget {
  const GlassControlSurface({
    super.key,
    required this.child,
    this.radius = 22,
    this.pressure = 0,
    this.contact = Offset.zero,
    this.strain = Offset.zero,
    this.hovered = false,
    this.focused = false,
    this.enabled = true,
    this.selected = false,
    this.tint,
    this.foregroundColor,
    this.fusion,
    this.onRefractionChanged,
  }) : assert(radius >= 0);
  final Widget child;
  final double radius;
  final double pressure;
  final Offset contact;
  final Offset strain;
  final bool hovered;
  final bool focused;
  final bool enabled;
  final bool selected;
  final Color? tint;
  final Color? foregroundColor;
  final GlassFusionShape? fusion;
  final ValueChanged<bool>? onRefractionChanged;
  @override
  State<GlassControlSurface> createState() => _GlassControlSurfaceState();
}

// Hydrogen optics reuse wired's retained backdrop, crop tracking, shader
// disposal and high-contrast fallback. Other glass controls keep their shader.
class HydrogenTabSurface extends GlassControlSurface {
  const HydrogenTabSurface({
    required super.key,
    required super.radius,
    required super.pressure,
    required super.contact,
    required super.strain,
    required super.tint,
    required super.foregroundColor,
    required super.selected,
    required super.onRefractionChanged,
  }) : super(child: const SizedBox.expand());
}

class _GlassControlSurfaceState extends State<GlassControlSurface> {
  static final _ready = <String, ui.FragmentProgram>{};
  static final _programs = <String, Future<ui.FragmentProgram?>>{};
  static Future<ui.FragmentProgram?> _load(String asset) async {
    try {
      return _ready[asset] =
          await ui.FragmentProgram.fromAsset('packages/engine_motion/$asset');
    } catch (_) {
      try {
        return _ready[asset] = await ui.FragmentProgram.fromAsset(asset);
      } catch (error) {
        debugPrint('Glass control shader unavailable: $error');
        return null;
      }
    }
  }

  ui.FragmentShader? _shader;
  bool _requested = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _prepare();
  }

  @override
  void didUpdateWidget(GlassControlSurface oldWidget) {
    super.didUpdateWidget(oldWidget);
    _prepare();
  }

  void _prepare() {
    if (widget.fusion != null ||
        _requested ||
        !widget.enabled ||
        GlassScene.sourceOf(context) == null ||
        !GlassScene.themeOf(context).enableRefraction ||
        MediaQuery.highContrastOf(context)) return;
    _requested = true;
    final asset = widget is HydrogenTabSurface
        ? 'shaders/hydrogen_tabs.frag'
        : 'shaders/glass_control.frag';
    final ready = _ready[asset];
    if (ready != null) {
      _shader = ready.fragmentShader();
      return;
    }
    _programs.putIfAbsent(asset, () => _load(asset)).then((result) {
      if (mounted && result != null)
        setState(() => _shader = result.fragmentShader());
    });
  }

  @override
  void dispose() {
    _shader?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final theme = GlassScene.themeOf(context);
    final contrast = MediaQuery.highContrastOf(context);
    final still =
        contrast || MediaQuery.disableAnimationsOf(context) || !widget.enabled;
    final optics = theme.enableRefraction && !contrast && widget.enabled;
    final fusion = widget.fusion;
    if (fusion != null) {
      // Preserve the two-lobe surface contract while sharing the group shader.
      final center = Offset.lerp(fusion.anchor, fusion.moving, .5)!;
      final half = Offset((center.dx - fusion.moving.dx).abs() + fusion.radius,
          (center.dy - fusion.moving.dy).abs() + fusion.radius);
      final n = still ? Offset.zero : _unit(widget.contact);
      return GlassFusionSurface.lobes(
        rectangles: [
          Rect.fromCircle(center: fusion.anchor, radius: fusion.radius),
          Rect.fromCircle(center: fusion.moving, radius: fusion.radius),
        ],
        spacing: fusion.blend / 2,
        theme: theme.copyWith(
            tint: widget.tint,
            foreground: widget.foregroundColor,
            enableRefraction: optics),
        source: optics ? GlassScene.sourceOf(context) : null,
        pressure: still ? 0 : widget.pressure.clamp(0.0, 1.0),
        contact: center + Offset(n.dx * half.dx, n.dy * half.dy),
        pull: still ? Offset.zero : _unit(widget.strain),
        onRefractionChanged: widget.onRefractionChanged,
        fallbackOutline: fusion.outline,
        child: widget.child,
      );
    }
    return _GlassPaint(
      source: optics ? GlassScene.sourceOf(context) : null,
      shader: optics ? _shader : null,
      style: _Style(
        widget.radius,
        still ? 0 : widget.pressure.clamp(0.0, 1.0),
        still ? Offset.zero : _unit(widget.contact),
        still ? Offset.zero : _unit(widget.strain),
        widget.tint ?? theme.tint,
        widget.foregroundColor ?? theme.foreground,
        theme.refraction,
        theme.specularStrength,
        widget.hovered,
        widget.focused,
        widget.selected,
        contrast,
        widget.enabled,
        widget is HydrogenTabSurface,
      ),
      onMode: widget.onRefractionChanged,
      child: widget.child,
    );
  }
}

Offset _unit(Offset value) =>
    Offset(value.dx.clamp(-1.0, 1.0), value.dy.clamp(-1.0, 1.0));

class _Style {
  const _Style(
      this.radius,
      this.pressure,
      this.contact,
      this.strain,
      this.tint,
      this.ink,
      this.strength,
      this.specular,
      this.hovered,
      this.focused,
      this.selected,
      this.contrast,
      this.enabled,
      this.hydrogen);
  final double radius, pressure, strength, specular;
  final Offset contact, strain;
  final Color tint, ink;
  final bool hovered, focused, selected, contrast, enabled, hydrogen;
  @override
  bool operator ==(Object other) =>
      other is _Style &&
      radius == other.radius &&
      pressure == other.pressure &&
      contact == other.contact &&
      strain == other.strain &&
      tint == other.tint &&
      ink == other.ink &&
      strength == other.strength &&
      specular == other.specular &&
      hovered == other.hovered &&
      focused == other.focused &&
      selected == other.selected &&
      contrast == other.contrast &&
      enabled == other.enabled &&
      hydrogen == other.hydrogen;
  @override
  int get hashCode => Object.hash(
      radius,
      pressure,
      contact,
      strain,
      tint,
      ink,
      strength,
      specular,
      hovered,
      focused,
      selected,
      contrast,
      enabled,
      hydrogen);
}

class _GlassPaint extends SingleChildRenderObjectWidget {
  const _GlassPaint(
      {required this.source,
      required this.shader,
      required this.style,
      required this.onMode,
      required super.child});
  final GlassSceneSource? source;
  final ui.FragmentShader? shader;
  final _Style style;
  final ValueChanged<bool>? onMode;
  @override
  _RenderGlass createRenderObject(BuildContext context) =>
      _RenderGlass(source, shader, style, onMode);
  @override
  void updateRenderObject(BuildContext context, _RenderGlass r) =>
      r.configure(source, shader, style, onMode);
}

class _RenderGlass extends RenderProxyBox {
  _RenderGlass(this._source, this._shader, this._style, this._onMode);
  GlassSceneSource? _source;
  ui.FragmentShader? _shader;
  _Style _style;
  ValueChanged<bool>? _onMode;
  bool? _reported;
  Matrix4? _paintedTransform;
  VoidCallback? _cancelComposition;
  bool _refreshQueued = false;
  late bool _crop = _source?.isCropped ?? false;
  int? _submittedRevision;

  @override
  bool get alwaysNeedsCompositing => _crop;

  void _imageChanged() {
    if (!_crop || _source?.revision != _submittedRevision) markNeedsPaint();
  }

  void configure(GlassSceneSource? source, ui.FragmentShader? shader,
      _Style style, ValueChanged<bool>? onMode) {
    bool changed = false;
    final crop = source?.isCropped ?? false;
    if (crop != _crop) {
      _crop = crop;
      markNeedsCompositingBitsUpdate();
      changed = true;
    }
    if (source != _source) {
      if (attached) _source?.removeListener(_imageChanged);
      _source = source;
      if (attached) _source?.addListener(_imageChanged);
      changed = true;
    }
    if (_onMode == null && onMode != null) {
      _reported = null;
      changed = true;
    }
    _onMode = onMode;
    if (changed || shader != _shader || style != _style) {
      _shader = shader;
      _style = style;
      markNeedsPaint();
    }
  }

  @override
  void attach(PipelineOwner owner) {
    super.attach(owner);
    _source?.addListener(_imageChanged);
  }

  @override
  void detach() {
    _source?.removeListener(_imageChanged);
    _cancelComposition?.call();
    _cancelComposition = null;
    super.detach();
  }

  Matrix4? _localToSource() {
    final m = _source?.transformFrom(this);
    if (m == null) return null;
    if (!m.storage.every((v) => v.isFinite)) return null;
    // Reject a singular/horizon-crossing perspective mapping before dividing.
    final w0 = m.storage[15];
    final w1 = w0 + m.storage[3] * size.width;
    final w2 = w0 + m.storage[7] * size.height;
    final w3 = w1 + w2 - w0;
    if ([w0, w1, w2, w3].any((w) => w.abs() < .000001 || w.sign != w0.sign))
      return null;
    return m;
  }

  void _checkRetainedTransform(Layer layer) {
    if (!layer.attached ||
        !attached ||
        _refreshQueued ||
        _paintedTransform == null) return;
    if (_localToSource() == _paintedTransform) return;
    // A scrolling/repositioned ancestor can reuse our recorded display list
    // without asking us to paint. Only a changed relative transform needs a
    // fresh sample mapping; a stationary retained layer schedules no frames.
    _refreshQueued = true;
    SchedulerBinding.instance.addPostFrameCallback((_) {
      _refreshQueued = false;
      if (attached) markNeedsPaint();
    });
    SchedulerBinding.instance.ensureVisualUpdate();
  }

  void _report(bool active) {
    if (_onMode == null || _reported == active) return;
    _reported = active;
    SchedulerBinding.instance.addPostFrameCallback((_) {
      if (attached && _reported == active) _onMode?.call(active);
    });
  }

  // Bound the penumbra to the control's own paint layer. Hit testing and
  // foreground geometry never grow with it.
  static const _shadowExtent = 7.0;

  @override
  Rect get paintBounds => super.paintBounds.inflate(_shadowExtent);

  @override
  void paint(PaintingContext context, Offset offset) {
    _cancelComposition?.call();
    _cancelComposition = null;
    if (_crop && _source != null) {
      context.addLayer(GlassCropLayer(_source!, this, offset, (canvas) {
        _paintMaterial(canvas, Offset.zero);
        _submittedRevision = _source?.revision;
      }));
    } else {
      _paintMaterial(context.canvas, offset, context);
    }
    super.paint(context, offset);
  }

  void _paintMaterial(Canvas canvas, Offset offset,
      [PaintingContext? context]) {
    final src = _source;
    final hasImage = src?.hasImage ?? false;
    final shader = _shader;
    final transform = hasImage && shader != null ? _localToSource() : null;
    final active = !size.isEmpty &&
        shader != null &&
        src != null &&
        hasImage &&
        transform != null;
    _paintedTransform = transform;
    _report(active);
    if (!size.isEmpty) {
      canvas.save();
      canvas.translate(offset.dx, offset.dy);
      final rect = Offset.zero & size;
      final radius = Radius.circular(_style.radius);
      if (active) {
        _cancelComposition =
            context?.addCompositionCallback(_checkRetainedTransform);
        final m = transform.storage;
        final b = src.logicalSize;
        shader
          ..setFloat(0, size.width)
          ..setFloat(1, size.height)
          ..setFloat(2, m[0] / b.width)
          ..setFloat(3, m[4] / b.width)
          ..setFloat(4, m[12] / b.width)
          ..setFloat(5, m[1] / b.height)
          ..setFloat(6, m[5] / b.height)
          ..setFloat(7, m[13] / b.height)
          ..setFloat(8, m[3])
          ..setFloat(9, m[7])
          ..setFloat(10, m[15])
          ..setFloat(11, _style.contact.dx)
          ..setFloat(12, _style.contact.dy)
          ..setFloat(13, _style.strain.dx)
          ..setFloat(14, _style.strain.dy)
          ..setFloat(15, _style.tint.r)
          ..setFloat(16, _style.tint.g)
          ..setFloat(17, _style.tint.b)
          ..setFloat(18, _style.tint.a)
          ..setFloat(19, _style.pressure)
          ..setFloat(20, _style.radius)
          ..setFloat(21, _style.strength)
          ..setFloat(22, _style.hovered ? 1 : 0)
          ..setFloat(23, _style.selected ? 1 : 0)
          ..setFloat(24, _style.specular)
          ..setFloat(25, _style.ink.computeLuminance() < .43 ? 1 : 0);
        if (_style.hydrogen) {
          src.bindTabSampler(shader);
        } else {
          src.bindSampler(shader);
        }
        canvas.drawRect(rect.inflate(_shadowExtent), Paint()..shader = shader);
      } else {
        final dark = ThemeData.estimateBrightnessForColor(_style.ink) ==
            Brightness.light;
        final base = dark ? const Color(0xff1b3442) : const Color(0xffe1ebf4);
        final color = Color.lerp(
            base, _style.tint.withValues(alpha: 1), _style.contrast ? 0 : .23)!;
        // The active Hydrogen map replaces the neutral glyphs underneath.
        // It must stay opaque even while its shader is loading.
        final fill = _style.hydrogen
            ? _style.tint.withValues(alpha: 1)
            : _style.contrast
                ? color
                : color.withValues(alpha: _style.enabled ? .64 : .78);
        final shape = RRect.fromRectAndRadius(rect, radius);
        final selectedFill = _style.selected
            ? Color.alphaBlend(_style.ink.withValues(alpha: .12), fill)
            : fill;
        canvas.drawRRect(shape, Paint()..color = selectedFill);
        if (_style.contrast && !_style.focused && !_style.selected) {
          canvas.drawRRect(
              shape.deflate(.7),
              Paint()
                ..style = PaintingStyle.stroke
                ..strokeWidth = 1.4
                ..color = _style.ink.withValues(alpha: .85));
        }
      }
      if (_style.focused || (_style.selected && _style.contrast)) {
        final focusStroke = _style.focused ? 2.2 : 1.4;
        final shape = RRect.fromRectAndRadius(rect, radius)
            .deflate(math.min(focusStroke, size.shortestSide * .25));
        canvas.drawRRect(
            shape,
            Paint()
              ..style = PaintingStyle.stroke
              ..strokeWidth = focusStroke
              ..color =
                  _style.ink.withValues(alpha: _style.focused ? .95 : .6));
      }
      canvas.restore();
    }
  }
}
