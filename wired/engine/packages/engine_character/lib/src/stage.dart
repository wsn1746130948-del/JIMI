part of '../engine_character.dart';

/// One controller per mounted viewport. [onHit] receives the dominant joint
/// on the nearest visible triangle. No continuous CPU copy of GPU vertices.
class CharacterStage extends StatelessWidget {
  const CharacterStage({
    super.key,
    required this.controller,
    this.onHit,
    this.onBackend,
    this.loading = const SizedBox.shrink(),
    this.error = const SizedBox.shrink(),
    this.maxFps = 60,
    this.interactive = true,
  }) : assert(maxFps > 0 && maxFps <= 120);
  final CharacterController controller;
  final ValueChanged<String>? onHit;
  final ValueChanged<StageBackend>? onBackend;
  final Widget loading, error;
  final int maxFps;
  final bool interactive;
  @override
  Widget build(BuildContext context) => LayoutBuilder(
    builder: (context, box) {
      if (!box.hasBoundedHeight || !box.hasBoundedWidth || box.biggest.isEmpty)
        return const SizedBox.shrink();
      return _View(key: ObjectKey(controller), size: box.biggest, spec: this);
    },
  );
}

class _View extends StatefulWidget {
  const _View({super.key, required this.size, required this.spec});
  final Size size;
  final CharacterStage spec;
  @override
  State<_View> createState() => _ViewState();
}

class _Sample {
  _Sample(this.projection, this.matrices, this.expression, this.toon);
  final vm.Matrix4 projection;
  final Float32List matrices;
  final PoseFrame expression;
  final bool toon;
  Float32List packet() =>
      Float32List(19 + matrices.length)
        ..[0] = expression.smile
        ..[1] = expression.blink
        ..[2] = toon ? 1 : 0
        ..setRange(3, 19, projection.storage)
        ..setRange(19, 19 + matrices.length, matrices);
}

class _ViewState extends State<_View>
    with SingleTickerProviderStateMixin, WidgetsBindingObserver {
  CharacterController get c => widget.spec.controller;
  late final Ticker _ticker;
  AvatarSurface? _surface;
  ui.Image? _image;
  _Sample? _visible;
  StageBackend _backend = StageBackend.loading;
  bool _appActive = true,
      _enabled = false,
      _reduced = false,
      _busy = false,
      _dirty = false;
  int _generation = 0;
  Duration _previous = Duration.zero;
  (int, int) _resolution = (1, 1), _allocated = (0, 0);
  bool get _alive => mounted && !c.isClosed;
  bool get _active => _enabled && _appActive && _alive;
  bool _current(int token) => _active && _generation == token;
  bool get _ready =>
      _backend == StageBackend.gpu || _backend == StageBackend.portable;

  @override
  void initState() {
    super.initState();
    _ticker = createTicker(_tick);
    _appActive =
        WidgetsBinding.instance.lifecycleState == null ||
        WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed;
    WidgetsBinding.instance.addObserver(this);
    c.addListener(_command);
  }

  void _dimensions() {
    final size = widget.size;
    final factor = math.min(
      MediaQuery.devicePixelRatioOf(context),
      math.min(
        2048 / size.longestSide,
        math.sqrt(1600000 / (size.width * size.height)),
      ),
    );
    _resolution = (
      math.max(1, (size.width * factor).round()),
      math.max(1, (size.height * factor).round()),
    );
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _dimensions();
    final reduced = MediaQuery.disableAnimationsOf(context);
    if (!c.isClosed) c._session.setReduced(reduced);
    _reduced = reduced;
    final enabled = TickerMode.valuesOf(context).enabled;
    if (enabled != _enabled) {
      _enabled = enabled;
      _visibility();
    } else {
      _clock();
      _schedule();
    }
  }

  @override
  void didUpdateWidget(_View oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.size != oldWidget.size) {
      _dimensions();
      _schedule();
    }
  }

  void _schedule() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_active) _command();
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final value = state == AppLifecycleState.resumed;
    if (value != _appActive) {
      _appActive = value;
      _visibility();
      if (mounted) setState(() {});
    }
  }

  void _visibility() {
    _retire();
    if (!_active) return;
    final token = _generation;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_current(token)) unawaited(_open(token));
    });
    WidgetsBinding.instance.ensureVisualUpdate();
  }

  void _retire() {
    _generation++;
    _ticker.stop();
    _busy = _dirty = false;
    final old = _surface;
    _surface = null;
    if (old != null) unawaited(old.dispose());
    _visible = null;
    _image?.dispose();
    _image = null;
    _backend = StageBackend.loading;
  }

  Future<void> _open(int token) async {
    final dim = _resolution;
    AvatarSurface? next;
    try {
      next = await c._director.renderer.open(c.rig, c.atlas, dim.$1, dim.$2);
    } on Exception {
      next = null;
    }
    if (!_current(token)) {
      await next?.dispose();
      return;
    }
    if (next == null) {
      await _fallback(token);
      return;
    }
    _surface = next;
    _allocated = dim;
    _backend = StageBackend.gpu;
    _command();
  }

  Future<void> _fallback(int token) async {
    if (!_current(token)) return;
    _backend = StageBackend.loading;
    _clock();
    final old = _surface;
    _surface = null;
    if (old != null) {
      setState(() {
        _visible = null;
      });
      await old.dispose();
    }
    if (!_current(token)) return;
    ui.Codec? codec;
    try {
      codec = await ui.instantiateImageCodec(c.atlas);
      final image = (await codec.getNextFrame()).image;
      if (!_current(token)) {
        image.dispose();
        return;
      }
      _image = image;
      _backend = StageBackend.portable;
    } catch (_) {
      if (_current(token)) {
        setState(() => _backend = StageBackend.unavailable);
        widget.spec.onBackend?.call(_backend);
      }
      return;
    } finally {
      codec?.dispose();
    }
    _command();
    widget.spec.onBackend?.call(_backend);
  }

  void _clock() {
    if (!_active || !_ready || _reduced || c.paused) {
      _ticker.stop();
    } else if (!_ticker.isActive) {
      _previous = Duration.zero;
      _ticker.start();
    }
  }

  void _tick(Duration now) {
    if (!_active) {
      _ticker.stop();
      return;
    }
    final fps = math.min(widget.spec.maxFps, _surface == null ? 24 : 120);
    final step = now - _previous;
    if (step.inMicroseconds + 500 < 1000000 / fps) return;
    _previous = now;
    c._session.advance(
      step > const Duration(milliseconds: 100)
          ? const Duration(milliseconds: 100)
          : step,
    );
    _draw();
  }

  void _command() {
    if (!_active || !_ready) return;
    _clock();
    _draw();
  }

  void _draw() {
    if (_busy) {
      _dirty = true;
      return;
    }
    final pose = c.pose;
    final sample = _Sample(
      c.framing.projection(widget.size, c.zoom, c.yaw, c.pitch),
      c.rig.matrices(c.bind(pose)),
      pose,
      c.toon,
    );
    final surface = _surface;
    if (surface == null) {
      setState(() => _visible = sample);
    } else {
      _busy = true;
      unawaited(_send(_generation, surface, sample));
    }
  }

  Future<void> _send(int token, AvatarSurface surface, _Sample sample) async {
    final dim = _resolution;
    try {
      if (dim != _allocated) {
        await surface.resize(dim.$1, dim.$2);
        if (!_current(token)) return;
        _allocated = dim;
      }
      await surface.present(sample.packet());
    } on Exception {
      if (_current(token)) {
        _busy = _dirty = false;
        await _fallback(token);
      }
      return;
    }
    if (!_current(token)) return;
    _busy = false;
    final first = _visible == null;
    _visible = sample;
    if (first) {
      setState(() {});
      widget.spec.onBackend?.call(_backend);
    }
    // Keep only the most recent target while the GPU is presenting the last.
    if (_dirty && _current(token)) {
      _dirty = false;
      _draw();
    }
  }

  void _hit(TapUpDetails event) {
    final sample = _visible;
    if (sample == null || !_active || widget.spec.onHit == null) return;
    final p = c.rig.deform(
      sample.matrices,
      sample.expression.smile,
      sample.expression.blink,
    );
    final bone = c.rig.pick(
      p,
      sample.projection,
      widget.size,
      event.localPosition,
    );
    if (bone != null) widget.spec.onHit!(bone);
  }

  bool _multi = false;
  double _zoom = 1;
  void _start(ScaleStartDetails d) {
    _multi = d.pointerCount > 1;
    _zoom = c.zoom;
  }

  void _drag(ScaleUpdateDetails d) {
    if (d.pointerCount > 1) {
      if (!_multi) {
        c.releaseLook();
        _multi = true;
        _zoom = c.zoom;
      }
      c.camera(
        yaw: c.yaw + d.focalPointDelta.dx * .012,
        pitch: c.pitch - d.focalPointDelta.dy * .009,
        zoom: _zoom * d.scale,
      );
    } else if (!_multi) {
      final p = d.localFocalPoint;
      c.look(
        (p.dx / widget.size.width * 2 - 1).clamp(-1, 1),
        (p.dy / widget.size.height * 2 - 1).clamp(-1, 1),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    final sample = _visible;
    if (_backend == StageBackend.unavailable) return widget.spec.error;
    if (sample == null) return widget.spec.loading;
    final surface = _surface;
    final image =
        surface != null
            ? Texture(textureId: surface.textureId)
            : CustomPaint(
              painter: PortableAvatarPainter(
                rig: c.rig,
                atlas: _image!,
                positions: c.rig.deform(
                  sample.matrices,
                  sample.expression.smile,
                  sample.expression.blink,
                ),
                projection: sample.projection,
                smile: sample.expression.smile,
                toon: sample.toon,
              ),
            );
    final view = RepaintBoundary(
      child: ClipRect(child: SizedBox.expand(child: image)),
    );
    if (!widget.spec.interactive) return view;
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTapUp: _hit,
      onScaleStart: _start,
      onScaleUpdate: _drag,
      onScaleEnd: (_) {
        if (_alive) c.releaseLook();
      },
      child: view,
    );
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    c.removeListener(_command);
    _retire();
    _ticker.dispose();
    super.dispose();
  }
}
