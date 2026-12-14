part of '../engine_3d.dart';

/// Camera angles in radians, zoom is a dimensionless factor.
class ModelController extends ChangeNotifier {
  ModelController(
      {double yaw = .73,
      double pitch = .16,
      double zoom = 1,
      this.maxZoom = 2.8})
      : _initialYaw = yaw,
        _initialPitch = pitch,
        _initialZoom = zoom,
        _yaw = yaw,
        _pitch = pitch,
        _zoom = zoom {
    if (!yaw.isFinite ||
        !pitch.isFinite ||
        !zoom.isFinite ||
        !maxZoom.isFinite ||
        pitch.abs() > 1.39 ||
        zoom < .65 ||
        zoom > maxZoom) {
      throw ArgumentError('Invalid model camera parameters.');
    }
  }

  /// A host may allow more magnification for a high-resolution detail view.
  final double maxZoom;
  final double _initialYaw, _initialPitch, _initialZoom;
  double _yaw, _pitch, _zoom;
  double get yaw => _yaw;
  double get pitch => _pitch;
  double get zoom => _zoom;
  void rotateBy(double dx, double dy) => _set(_yaw + dx, _pitch + dy, _zoom);
  void zoomBy(double factor) => _set(_yaw, _pitch, _zoom * factor);
  void reset() => _set(_initialYaw, _initialPitch, _initialZoom);
  void _set(double x, double y, double scale) {
    if (!x.isFinite || !y.isFinite || !scale.isFinite || scale <= 0) return;
    final angle = y.clamp(-1.39, 1.39), factor = scale.clamp(.65, maxZoom);
    if (x == _yaw && angle == _pitch && factor == _zoom) return;
    _yaw = x;
    _pitch = angle;
    _zoom = factor;
    notifyListeners();
  }
}

class ModelViewport extends StatefulWidget {
  const ModelViewport(
      {super.key,
      required this.renderer,
      required this.mesh,
      this.controller,
      this.preparing,
      this.wireframe = false,
      this.semanticLabel = '三维模型'});
  final ModelRenderer renderer;
  final Mesh mesh;
  final ModelController? controller;

  /// If present, show this widget while a [PreparedModelRenderer] builds
  /// the visibility tree. Gestures remain active. Other renderers and
  /// callers omitting this widget continue to paint synchronously.
  final Widget? preparing;
  final bool wireframe;
  final String semanticLabel;
  @override
  State<ModelViewport> createState() => _ViewportState();
}

class _ViewportState extends State<ModelViewport>
    with SingleTickerProviderStateMixin {
  late final Ticker _ticker;
  final _local = ModelController();
  ModelController get _camera => widget.controller ?? _local;
  Offset _velocity = Offset.zero;
  double _baseZoom = 1;
  Duration _elapsed = Duration.zero;
  bool _cancelled = false, _moving = false, _reduce = false;
  int _fingers = 0;

  @override
  void initState() {
    super.initState();
    _ticker = createTicker(_tick);
    _camera.addListener(_changed);
    _prepare();
  }

  Future<void>? _waiting;

  void _prepare() {
    _waiting = null;
    final renderer = widget.renderer;
    if (widget.preparing == null ||
        renderer is! PreparedModelRenderer ||
        renderer.isPrepared(widget.mesh)) return;
    final job = _waiting = renderer.prepare(widget.mesh);
    void complete() {
      if (mounted && identical(job, _waiting)) setState(() => _waiting = null);
    }

    job.then((_) => complete(), onError: (Object error, StackTrace stack) {
      // The normal synchronous path can handle custom vertex subclasses
      // that a particular host cannot transfer to a worker.
      complete();
    });
  }

  void _changed() {
    if (!_moving) _ticker.stop();
  }

  void _tick(Duration time) {
    final seconds = (time - _elapsed).inMicroseconds / 1e6;
    _elapsed = time;
    if (seconds <= 0) return;
    final decay = math.exp(-4.45 * seconds);
    final delta = _velocity * ((1 - decay) / 4.45);
    _moving = true;
    _camera.rotateBy(delta.dx, delta.dy);
    _moving = false;
    _velocity *= decay;
    if (_velocity.distance < .035) _ticker.stop();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _reduce = MediaQuery.disableAnimationsOf(context) ||
        !TickerMode.valuesOf(context).enabled;
    if (_reduce) _ticker.stop();
  }

  @override
  void didUpdateWidget(ModelViewport oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.renderer != widget.renderer ||
        oldWidget.mesh != widget.mesh ||
        (oldWidget.preparing == null) != (widget.preparing == null)) {
      _prepare();
    }
    if (oldWidget.controller != widget.controller) {
      (oldWidget.controller ?? _local).removeListener(_changed);
      _camera.addListener(_changed);
    }
    if (oldWidget.controller != widget.controller ||
        oldWidget.mesh != widget.mesh) {
      _cancelled = true;
      _ticker.stop();
    }
  }

  void _reset() {
    _ticker.stop();
    _camera.reset();
  }

  @override
  void dispose() {
    _camera.removeListener(_changed);
    _ticker.dispose();
    _local.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => LayoutBuilder(builder: (context, c) {
        if (!c.hasBoundedWidth || !c.hasBoundedHeight) {
          throw FlutterError(
              'ModelViewport requires bounded width and height.');
        }
        final ratio = math.pi / math.max(c.biggest.shortestSide * .85, 1.0);
        return Semantics(
          label: widget.semanticLabel,
          hint: '拖动旋转，双指缩放，双击复原',
          onIncrease: () => _camera.zoomBy(1.2),
          onDecrease: () => _camera.zoomBy(1 / 1.2),
          onTap: _reset,
          child: CallbackShortcuts(
            bindings: {
              const SingleActivator(LogicalKeyboardKey.arrowLeft): () =>
                  _camera.rotateBy(-.24, 0),
              const SingleActivator(LogicalKeyboardKey.arrowRight): () =>
                  _camera.rotateBy(.24, 0),
              const SingleActivator(LogicalKeyboardKey.arrowUp): () =>
                  _camera.rotateBy(0, -.17),
              const SingleActivator(LogicalKeyboardKey.arrowDown): () =>
                  _camera.rotateBy(0, .17),
              const SingleActivator(LogicalKeyboardKey.home): _reset,
              const SingleActivator(LogicalKeyboardKey.equal): () =>
                  _camera.zoomBy(1.2),
              const SingleActivator(LogicalKeyboardKey.minus): () =>
                  _camera.zoomBy(1 / 1.2),
            },
            child: Focus(
                child: Listener(
              behavior: HitTestBehavior.opaque,
              onPointerDown: (_) {
                _ticker.stop();
                _cancelled = false;
              },
              onPointerCancel: (_) {
                _cancelled = true;
                _ticker.stop();
              },
              child: GestureDetector(
                excludeFromSemantics: true,
                behavior: HitTestBehavior.opaque,
                onDoubleTap: _reset,
                onScaleStart: (d) {
                  _ticker.stop();
                  _baseZoom = _camera.zoom;
                  _fingers = d.pointerCount;
                },
                onScaleUpdate: (d) {
                  if (_cancelled) return;
                  if (d.pointerCount != _fingers) {
                    _fingers = d.pointerCount;
                    _baseZoom = _camera.zoom / math.max(.001, d.scale);
                    return;
                  }
                  if (_fingers >= 2) {
                    _camera._set(
                        _camera.yaw, _camera.pitch, _baseZoom * d.scale);
                  } else {
                    final delta = d.focalPointDelta * ratio;
                    _camera.rotateBy(delta.dx, delta.dy);
                  }
                },
                onScaleEnd: (d) {
                  if (_reduce ||
                      _cancelled ||
                      _fingers != 1 ||
                      d.pointerCount != 0) return;
                  final fling = d.velocity.pixelsPerSecond * ratio;
                  if (!fling.isFinite || fling.distance < .4) return;
                  _velocity =
                      fling * (math.min(8.0, fling.distance) / fling.distance);
                  _elapsed = Duration.zero;
                  _ticker.start();
                },
                child: ClipRect(
                    child: RepaintBoundary(
                        child: _waiting != null
                            ? SizedBox.fromSize(
                                size: c.biggest, child: widget.preparing)
                            : CustomPaint(
                                size: c.biggest,
                                painter: _ModelPainter(widget.renderer,
                                    widget.mesh, _camera, widget.wireframe),
                              ))),
              ),
            )),
          ),
        );
      });
}

class _ModelPainter extends CustomPainter {
  _ModelPainter(this.renderer, this.mesh, this.camera, this.wireframe)
      : super(repaint: camera);
  final ModelRenderer renderer;
  final Mesh mesh;
  final ModelController camera;
  final bool wireframe;
  @override
  void paint(Canvas canvas, Size size) =>
      renderer.paint(canvas, size, mesh, camera, wireframe: wireframe);
  @override
  bool shouldRepaint(_ModelPainter old) =>
      renderer != old.renderer ||
      mesh != old.mesh ||
      camera != old.camera ||
      wireframe != old.wireframe;
}
