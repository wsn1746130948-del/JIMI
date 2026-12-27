import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/scheduler.dart';

/// Material and sampling settings shared by the controls in a [GlassScene].
@immutable
class GlassControlTheme {
  const GlassControlTheme({
    this.enableRefraction = true,
    this.tint = const Color(0x30478396),
    this.foreground = const Color(0xffeff9ff),
    this.sampleScale = 1,
    this.refraction = 1,
    this.specularStrength = 1,
  })  : assert(sampleScale > 0 && sampleScale <= 1),
        assert(refraction >= 0 && refraction <= 2),
        assert(specularStrength >= 0 && specularStrength <= 1);
  final bool enableRefraction;
  final Color tint;
  final Color foreground;

  /// Fraction of the device-pixel ratio to request. Each shared image is also
  /// capped at one megapixel and 1536 pixels along its longest axis.
  final double sampleScale;
  final double refraction;

  /// Intensity of the optical rim, independent of background displacement.
  /// Focus and accessibility outlines continue to use their own contrast rule.
  final double specularStrength;

  /// Override just the material attributes that a local scene needs.
  GlassControlTheme copyWith({
    bool? enableRefraction,
    Color? tint,
    Color? foreground,
    double? sampleScale,
    double? refraction,
    double? specularStrength,
  }) =>
      GlassControlTheme(
        enableRefraction: enableRefraction ?? this.enableRefraction,
        tint: tint ?? this.tint,
        foreground: foreground ?? this.foreground,
        sampleScale: sampleScale ?? this.sampleScale,
        refraction: refraction ?? this.refraction,
        specularStrength: specularStrength ?? this.specularStrength,
      );

  @override
  bool operator ==(Object other) =>
      other is GlassControlTheme &&
      other.enableRefraction == enableRefraction &&
      other.tint == tint &&
      other.foreground == foreground &&
      other.sampleScale == sampleScale &&
      other.refraction == refraction &&
      other.specularStrength == specularStrength;
  @override
  int get hashCode => Object.hash(enableRefraction, tint, foreground,
      sampleScale, refraction, specularStrength);
}

/// Install once around a bounded region. The actual [backdrop] widget is
/// displayed normally and stays interactive. Its Flutter layer is captured
/// once per change for every glass control in [child]. Child controls never
/// snapshot themselves or each other. Nested scenes select the nearest source.
///
/// Ordinary paints and updates to retained Flutter layers invalidate the source.
/// [backdropChanges] can signal custom content changes that do not dirty a
/// Flutter layer (such as an external producer). Native platform views are not
/// part of this Flutter picture; supply Flutter-rendered content for sampling.
///
/// [theme] inherits from the parent scene if omitted. [onCapture] reports a
/// per-scene revision only after the GPU image handle has been published.
class GlassScene extends StatefulWidget {
  const GlassScene({
    super.key,
    required this.backdrop,
    required this.child,
    this.theme,
    this.backdropChanges,
    this.captureRegion,
    this.sizeToChild = false,
    this.onCapture,
  });

  /// For compact cards that take their height from the foreground child.
  /// The shared source then fills just the laid-out card.
  final bool sizeToChild;
  final Widget backdrop;
  final Widget child;
  final GlassControlTheme? theme;
  final Listenable? backdropChanges;

  /// Optional crop in scene-local logical pixels. Include the whole moving
  /// lens and a guard band for edge sampling. Content outside it still paints
  /// normally and stays interactive. Cropped control surfaces and bottom tabs
  /// use one shared region from the current composition when available. Leave
  /// null to use the same path automatically on small cards (under 25% of
  /// the viewport and at most 360,000 sampled pixels). Larger uncropped
  /// backdrops retain a rate-limited post-frame capture.
  final Rect? captureRegion;
  final ValueChanged<int>? onCapture;

  static GlassControlTheme themeOf(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<_GlassScope>()?.theme ??
      const GlassControlTheme();

  /// An optional, borrowed source. Most consumers only need [themeOf].
  static GlassSceneSource? sourceOf(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<_GlassScope>()?.source;

  @override
  State<GlassScene> createState() => _GlassSceneState();
}

class _GlassSceneState extends State<GlassScene> {
  late final _source = GlassSceneSource._();

  @override
  void initState() {
    super.initState();
    widget.backdropChanges?.addListener(_source._invalidate);
  }

  @override
  void didUpdateWidget(GlassScene oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.backdropChanges != widget.backdropChanges) {
      oldWidget.backdropChanges?.removeListener(_source._invalidate);
      widget.backdropChanges?.addListener(_source._invalidate);
      _source._invalidate();
    }
  }

  @override
  void dispose() {
    widget.backdropChanges?.removeListener(_source._invalidate);
    _source._close();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final theme = widget.theme ?? GlassScene.themeOf(context);
    final enabled =
        theme.enableRefraction && !MediaQuery.highContrastOf(context);
    final scale = MediaQuery.devicePixelRatioOf(context) * theme.sampleScale;
    final viewport = MediaQuery.sizeOf(context);
    return LayoutBuilder(builder: (context, constraints) {
      final size = constraints.biggest;
      final area = size.width * size.height;
      // Standalone small cards may use this path too. Do not promote an
      // entire page, or an expensive high-density surface, on a small device.
      final small = size.isFinite &&
          !size.isEmpty &&
          area < viewport.width * viewport.height * .25 &&
          area * scale * scale <= 360000;
      final region =
          widget.captureRegion ?? (small ? Offset.zero & size : null);
      _source._configure(enabled, scale, widget.onCapture, region);
      final source = _SourceBoundary(
          source: _source,
          child:
              _GlassScope(theme: theme, source: null, child: widget.backdrop));
      return Stack(
          fit: widget.sizeToChild ? StackFit.passthrough : StackFit.expand,
          children: [
            if (widget.sizeToChild) Positioned.fill(child: source) else source,
            _GlassScope(
                theme: theme,
                source: _source,
                cropped: region != null,
                child: widget.child),
          ]);
    });
  }
}

class _GlassScope extends InheritedWidget {
  const _GlassScope(
      {required this.theme,
      required this.source,
      this.cropped = false,
      required super.child});
  final GlassControlTheme theme;
  final GlassSceneSource? source;
  final bool cropped;
  @override
  bool updateShouldNotify(_GlassScope old) =>
      old.theme != theme || old.source != source || old.cropped != cropped;
}

/// Read-only source diagnostics and paint access. The scene owns the texture.
/// Callers can observe the shared revision without owning the image.
class GlassSceneSource implements Listenable {
  GlassSceneSource._();
  final _signals = _SceneSignals();
  final _targets = <GlassCropLayer>{};
  _RenderSource? _boundary;
  ui.Image? _image;
  ui.Image? _tabImage;
  int _revision = 0;
  bool _enabled = false;
  bool _closed = false;
  bool _queued = false;
  static int _snapshotDepth = 0;
  bool _failed = false;
  double _requestedScale = 1;
  Duration? _lastCapture;
  Size _logicalSize = Size.zero;
  Rect? _requestedRegion;
  Offset _origin = Offset.zero;
  ValueChanged<int>? _onCapture;
  static const _period = Duration(microseconds: 33333);

  bool get hasImage => _image != null;
  bool get isCropped => _requestedRegion != null;
  void bindSampler(ui.FragmentShader shader) {
    shader.setImageSampler(0, _image!, filterQuality: ui.FilterQuality.low);
  }

  // Adapted from JIMI liquid_surface.dart (Kyant, Apache-2.0, see NOTICE).
  // Hydrogen uses the same vibrant, blurred source for track and active map.
  // Filter the already captured texture once per revision. A moving lens on a
  // stationary page does not trigger new captures, GPU blur or CPU readback.
  void bindTabSampler(ui.FragmentShader shader) {
    final image = _tabImage ??= _filterTabs(_image!);
    shader.setImageSampler(0, image, filterQuality: ui.FilterQuality.low);
  }

  ui.Image _filterTabs(ui.Image input) {
    const r = -.5 * .213, g = -.5 * .715, b = -.5 * .072;
    const vibrancy = ui.ColorFilter.matrix([
      r + 1.5,
      g,
      b,
      0,
      0,
      r,
      g + 1.5,
      b,
      0,
      0,
      r,
      g,
      b + 1.5,
      0,
      0,
      0,
      0,
      0,
      1,
      0,
    ]);
    final blur = ui.ImageFilter.blur(
      sigmaX: 8 * .57735 * input.width / _logicalSize.width + .5,
      sigmaY: 8 * .57735 * input.height / _logicalSize.height + .5,
      tileMode: ui.TileMode.clamp,
    );
    final recorder = ui.PictureRecorder();
    Canvas(recorder).drawImage(
      input,
      Offset.zero,
      Paint()
        ..imageFilter = ui.ImageFilter.compose(outer: blur, inner: vibrancy),
    );
    final picture = recorder.endRecording();
    try {
      return picture.toImageSync(input.width, input.height);
    } catch (error) {
      debugPrint('Tab blur unavailable: $error');
      return input.clone();
    } finally {
      picture.dispose();
    }
  }

  int get revision => _revision;
  Size get logicalSize => _logicalSize;
  Matrix4? transformFrom(RenderBox box) {
    final boundary = _boundary;
    if (boundary == null || !boundary.attached || !box.attached) return null;
    final local = box.getTransformTo(boundary);
    if (_origin == Offset.zero) return local;
    return Matrix4.translationValues(-_origin.dx, -_origin.dy, 0)
      ..multiply(local);
  }

  @override
  void addListener(VoidCallback listener) {
    _signals.addListener(listener);
    if (_image == null) _invalidate();
  }

  @override
  void removeListener(VoidCallback listener) {
    _signals.removeListener(listener);
    if (!_signals.listening) {
      _releaseImage();
      _lastCapture = null;
    }
  }

  void _configure(
      bool enabled, double scale, ValueChanged<int>? onCapture, Rect? region) {
    _onCapture = onCapture;
    if (_enabled == enabled &&
        _requestedScale == scale &&
        _requestedRegion == region) return;
    _requestedRegion = region;
    _failed = false;
    _enabled = enabled;
    _requestedScale = scale;
    if (enabled) {
      _invalidate();
    } else {
      _releaseImage();
    }
  }

  void _releaseImage() {
    _tabImage?.dispose();
    _tabImage = null;
    _image?.dispose();
    _image = null;
    _logicalSize = Size.zero;
  }

  void _bind(_RenderSource boundary) {
    _failed = false;
    _boundary = boundary;
    _invalidate();
  }

  void _unbind(_RenderSource boundary) {
    if (_boundary == boundary) {
      _boundary = null;
      _releaseImage();
    }
  }

  void _invalidate() {
    if (_closed ||
        _queued ||
        _snapshotDepth > 0 ||
        _failed ||
        !_enabled ||
        !_signals.listening) return;
    _queued = true;
    final scheduler = SchedulerBinding.instance;
    scheduler.addPostFrameCallback(_capture);
    scheduler.ensureVisualUpdate();
  }

  // For a cropped control the first optical layer consumes this request during
  // composition. The post-frame callback remains a fallback for listeners
  // without an optical layer. It must never issue a second read.
  void _capture(Duration now, {bool composing = false}) {
    if (!_queued) return;
    _queued = false;
    final boundary = _boundary;
    if (_closed ||
        !_enabled ||
        _failed ||
        !_signals.listening ||
        boundary == null ||
        !boundary.attached ||
        !boundary.hasSize ||
        boundary.size.isEmpty ||
        !boundary.hasPaintedLayer) return;
    final previous = _lastCapture;
    if (!composing && previous != null && now - previous < _period) {
      // A trailing sample is taken even when this was the final changed frame.
      _invalidate();
      return;
    }
    final bounds = Offset.zero & boundary.size;
    final region = (_requestedRegion ?? bounds).intersect(bounds);
    if (!region.isFinite || region.isEmpty) {
      if (_image != null) {
        _releaseImage();
        _publish(composing);
      }
      return;
    }
    final size = region.size;
    final limit = math.min(
        _requestedScale,
        math.min(
          (1536.0 - 1e-7) / math.max(size.width, size.height),
          math.sqrt(1000000.0 / (size.width * size.height)),
        ));
    // OffsetLayer rounds each image dimension up. Budget for that rounding.
    final columns = math.max(1, (size.width * limit).ceil());
    final rows = 1000000 ~/ columns;
    final scale = math.min(limit, (rows - 1e-7) / size.height);
    _snapshotDepth++;
    late final ui.Image next;
    try {
      // The handle is returned synchronously; rasterization is still engine
      // work. No CPU byte readback/PNG encoding or overlapping Future results.
      next = boundary.capture(region, scale, composing);
    } catch (error) {
      _failed = true;
      _releaseImage();
      _publish(composing);
      debugPrint(
          'GlassScene capture unavailable; using local material: $error');
      return;
    } finally {
      _snapshotDepth--;
    }

    final old = _image;
    _tabImage?.dispose();
    _tabImage = null;
    _image = next;
    _origin = region.topLeft;
    _logicalSize = size;
    _revision++;
    _lastCapture = now;
    old?.dispose();
    _publish(composing, revision: _revision);
  }

  void _publish(bool composing, {int? revision}) {
    void send() {
      if (_closed) return;
      _signals.changed();
      if (revision != null && !_closed) _onCapture?.call(revision);
    }

    // Never call application code or mark a render object dirty while the
    // framework is assembling the layer tree.
    if (composing) {
      SchedulerBinding.instance.addPostFrameCallback((_) => send());
    } else {
      send();
    }
  }

  void _close() {
    _closed = true;
    _releaseImage();
    _boundary = null;
    _signals.dispose();
  }
}

class _SceneSignals extends ChangeNotifier {
  bool get listening => hasListeners;
  void changed() => notifyListeners();
}

class _SourceBoundary extends SingleChildRenderObjectWidget {
  const _SourceBoundary({required this.source, required super.child});
  final GlassSceneSource source;
  @override
  _RenderSource createRenderObject(BuildContext context) =>
      _RenderSource(source);
}

class _RenderSource extends RenderRepaintBoundary {
  _RenderSource(this.source);
  final GlassSceneSource source;
  bool _painted = false;
  bool get hasPaintedLayer => _painted && layer != null;
  ui.Image capture(Rect region, double scale, bool composing) {
    final sourceLayer = layer! as _SourceLayer;
    return composing
        ? sourceLayer.readSubmittedRegion(region, scale)
        : sourceLayer.toImageSync(region, pixelRatio: scale);
  }

  @override
  void markNeedsPaint() {
    _painted = false;
    super.markNeedsPaint();
  }

  @override
  void attach(PipelineOwner owner) {
    super.attach(owner);
    source._bind(this);
  }

  @override
  void detach() {
    source._unbind(this);
    super.detach();
  }

  @override
  OffsetLayer updateCompositedLayer({required OffsetLayer? oldLayer}) =>
      oldLayer ?? _SourceLayer(source);

  @override
  void paint(PaintingContext context, Offset offset) {
    super.paint(context, offset);
    _painted = true;
    source._invalidate();
  }
}

// Flutter calls addToScene when this subtree needs recomposition. Unchanged
// retained layers use addRetained instead, so moving a foreground button alone
// does not recapture its background. Snapshot builds suppress their own signal.
class _SourceLayer extends OffsetLayer {
  _SourceLayer(this.source);
  final GlassSceneSource source;

  // The backdrop is a preceding sibling. Its engine layer already contains
  // this frame's nested repaint boundaries. Reuse it in a separate, cropped
  // scene, without recursively composing the tree or firing its callbacks.
  ui.Image readSubmittedRegion(Rect region, double scale) {
    final builder = ui.SceneBuilder();
    final transform = Matrix4.diagonal3Values(scale, scale, 1)
      ..translateByDouble(
          -region.left - offset.dx, -region.top - offset.dy, 0, 1);
    builder.pushTransform(transform.storage);
    builder.addRetained(engineLayer!);
    builder.pop();
    final scene = builder.build();
    try {
      return scene.toImageSync(
          (region.width * scale).ceil(), (region.height * scale).ceil());
    } finally {
      scene.dispose();
    }
  }

  @override
  void addToScene(ui.SceneBuilder builder) {
    super.addToScene(builder);
    source._invalidate();
    if (!source._queued ||
        source._targets.isEmpty ||
        GlassSceneSource._snapshotDepth != 0) return;
    // A nested repaint boundary can dirty itself without repainting its
    // parent. The initial layer-tree walk may then have visited a clean
    // foreground. Recheck only its later sibling branch(es) before Flutter
    // decides whether to reuse their prior display lists.
    final roots = <Layer>{};
    for (final target in source._targets) {
      Layer? branch = target;
      while (branch != null && branch.parent != parent) {
        branch = branch.parent;
      }
      if (branch != null && branch != this) roots.add(branch);
    }
    for (final root in roots) {
      root.updateSubtreeNeedsAddToScene();
    }
  }
}

// A foreground's recorded display list can outlive several background
// repaints. Submit only its optical part late, in source-before-lens order.
// This layer never schedules a frame. The texture and the display list are
// reused until the source, local mapping or the widget's own paint changes.
class GlassCropLayer extends Layer {
  GlassCropLayer(this.source, this.ownerBox, this.offset, this.paintGlass);
  final GlassSceneSource source;
  final RenderBox ownerBox;
  final Offset offset;
  final void Function(Canvas canvas) paintGlass;
  ui.Picture? _picture;
  Matrix4? _mapping;
  int? _revision;
  bool _sampled = false;

  @override
  void attach(Object owner) {
    super.attach(owner);
    source._targets.add(this);
  }

  @override
  void detach() {
    source._targets.remove(this);
    super.detach();
  }

  @override
  void updateSubtreeNeedsAddToScene() {
    super.updateSubtreeNeedsAddToScene();
    if (source._queued ||
        _revision != source.revision ||
        _sampled != source.hasImage ||
        _mapping != source.transformFrom(ownerBox)) {
      markNeedsAddToScene();
    }
  }

  @override
  void addToScene(ui.SceneBuilder builder) {
    if (source._closed || !ownerBox.attached) return;
    final clock = SchedulerBinding.instance;
    if (source._queued &&
        source.isCropped &&
        GlassSceneSource._snapshotDepth == 0 &&
        clock.schedulerPhase == SchedulerPhase.persistentCallbacks) {
      source._capture(clock.currentFrameTimeStamp, composing: true);
    }
    final mapping = source.transformFrom(ownerBox);
    if (_picture == null ||
        _mapping != mapping ||
        _revision != source.revision ||
        _sampled != source.hasImage) {
      final recorder = ui.PictureRecorder();
      paintGlass(Canvas(recorder, ownerBox.paintBounds));
      _picture?.dispose();
      _picture = recorder.endRecording();
      _mapping = mapping;
      _revision = source.revision;
      _sampled = source.hasImage;
    }
    builder.addPicture(offset, _picture!);
  }

  @override
  void dispose() {
    _picture?.dispose();
    super.dispose();
  }
}
