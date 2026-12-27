import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/physics.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/scheduler.dart';
import 'package:flutter/services.dart';

import 'glass_scene.dart';

/// One foreground action and the two poses of its glass surface. Both [Rect]s
/// use local logical coordinates in [GlassFusionGroup]. Keep visible hit areas
/// separate. A null callback disables just this action.
@immutable
class GlassFusionAction {
  const GlassFusionAction({
    required this.id,
    required this.compactRect,
    required this.expandedRect,
    required this.label,
    required this.child,
    required this.onPressed,
    this.key,
    this.radius,
  }) : assert(radius == null || radius >= 0);

  final Object id;
  final Rect compactRect;
  final Rect expandedRect;
  final String label;
  final Widget child;
  final VoidCallback? onPressed;
  final Key? key;
  final double? radius;
}

/// One optical contour for two to four independently actionable foregrounds.
///
/// Place in a bounded [SizedBox] inside a [GlassScene]. Give each action a
/// stable identity and two non-overlapping touch targets (at least 48 logical
/// pixels per side). Leave room for the shadow and the brief spring overshoot.
/// A separation smaller than [spacing] lets neighboring glass surfaces blend.
/// The group accepts a common horizontal or vertical drag along the dominant
/// movement axis. Set [expanded] in response to [onExpansionChanged] to commit.
/// An external change of target can interrupt either a drag or a spring.
///
/// Without a runtime effect the targets remain operable on a solid material.
/// [onRefractionChanged] reports the actual path.
class GlassFusionGroup extends StatefulWidget {
  const GlassFusionGroup({
    super.key,
    required this.actions,
    required this.expanded,
    this.compactActionId,
    this.onExpansionChanged,
    this.draggable = true,
    this.spacing = 18,
    this.tint,
    this.foregroundColor,
    this.onRefractionChanged,
  }) : assert(spacing >= 0 && spacing < double.infinity);

  final List<GlassFusionAction> actions;
  final bool expanded;

  /// The one action left after merging. Give the other actions compact
  /// rectangles centered under it. They keep their elements but relinquish
  /// pointer, semantics and focus until clear of the primary action.
  /// Omit this to keep each action available on a shared compact toolbar.
  final Object? compactActionId;
  final ValueChanged<bool>? onExpansionChanged;
  final bool draggable;
  final double spacing;
  final Color? tint;
  final Color? foregroundColor;
  final ValueChanged<bool>? onRefractionChanged;

  @override
  State<GlassFusionGroup> createState() => _GlassFusionGroupState();
}

class _GlassFusionGroupState extends State<GlassFusionGroup>
    with TickerProviderStateMixin {
  static const _spring =
      SpringDescription(mass: 1, stiffness: 335, damping: 26);
  static const _press = SpringDescription(mass: 1, stiffness: 500, damping: 31);
  late final _open = AnimationController.unbounded(
      vsync: this, value: widget.expanded ? 1 : 0);
  late final _load = AnimationController.unbounded(vsync: this);
  late final _motion = Listenable.merge([_open, _load]);
  bool _still = false;
  Object? _focus;
  Object? _holding;
  Object? _pressed;
  int? _pointer;
  Offset _contact = Offset.zero;
  Offset _origin = Offset.zero;
  Offset _pull = Offset.zero;
  double? _start;
  double _dragPosition = 0;
  double _travel = 1;
  bool _chooseDirection = false;
  int _keyGeneration = 0;

  double get _target => widget.expanded ? 1 : 0;
  bool get _canDrag => widget.draggable && widget.onExpansionChanged != null;
  double get _position => _open.value.clamp(0.0, 1.0);

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final still = MediaQuery.disableAnimationsOf(context) ||
        MediaQuery.highContrastOf(context);
    if (still && !_still) {
      _start = null;
      _pointer = null;
      _open.value = _target;
      _load.value = 0;
    }
    _still = still;
  }

  @override
  void didUpdateWidget(GlassFusionGroup oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.expanded != widget.expanded ||
        (_start != null && !_canDrag)) {
      _start = null;
      _settle();
    }
    if (_holding != null &&
        !widget.actions.any((a) => a.id == _holding && a.onPressed != null)) {
      _start = null;
      _release();
      _settle();
    }
  }

  void _springTo(
      AnimationController controller, double target, SpringDescription spring,
      [double? velocity]) {
    if (_still || (controller.value - target).abs() < 0.0001) {
      controller.value = target;
      return;
    }
    final speed = (velocity ?? controller.velocity).clamp(-6.0, 6.0);
    controller.animateWith(SpringSimulation(
        spring, controller.value, target, speed,
        snapToEnd: true));
  }

  void _settle([double? velocity]) =>
      _springTo(_open, _target, _spring, velocity);

  void _release() {
    _pointer = null;
    _holding = null;
    _springTo(_load, 0, _press);
  }

  void _down(PointerDownEvent event) {
    if (_pointer != null || event.buttons & kPrimaryButton == 0) return;
    final at = event.localPosition;
    final index = widget.actions.indexWhere(
        (a) => _available(a, _position) && _rect(a, _position).contains(at));
    if (index == -1 || widget.actions[index].onPressed == null) return;
    _keyGeneration++;
    _pointer = event.pointer;
    _pressed = _holding = widget.actions[index].id;
    _origin = _contact = at;
    _pull = Offset.zero;
    if (!_still) _springTo(_load, 1, _press);
  }

  void _move(PointerMoveEvent event) {
    if (_still || event.pointer != _pointer) return;
    final delta = event.localPosition - _origin;
    setState(() {
      _contact = event.localPosition;
      _pull = Offset(
          (delta.dx / 34).clamp(-1.0, 1.0), (delta.dy / 34).clamp(-1.0, 1.0));
    });
  }

  void _up(PointerEvent event) {
    if (_pointer != event.pointer) return;
    // An accepted drag may deliver onDragEnd even on pointer cancellation.
    // The raw event arrives first. Invalidate that drag before it can commit.
    if (event is PointerCancelEvent) _cancelDrag();
    _release();
  }

  Offset _shift(GlassFusionAction a) =>
      a.expandedRect.center - a.compactRect.center;

  Rect _rect(GlassFusionAction a, double progress) =>
      Rect.lerp(a.compactRect, a.expandedRect, progress)!;

  bool _secondary(GlassFusionAction a) =>
      widget.compactActionId != null && widget.compactActionId != a.id;

  bool _available(GlassFusionAction a, double progress) {
    if (!_secondary(a)) return true;
    if (!widget.expanded || progress < .5) return false;
    final rect = _rect(a, progress);
    return !widget.actions.any(
        (other) => a.id != other.id && rect.overlaps(_rect(other, progress)));
  }

  double _visibility(GlassFusionAction a, double progress) {
    if (!_secondary(a)) return 1;
    final anchor =
        widget.actions.firstWhere((v) => v.id == widget.compactActionId);
    final main = _rect(anchor, progress);
    final box = _rect(a, progress);
    final dx = (box.center.dx - main.center.dx).abs() - main.width / 2;
    final dy = (box.center.dy - main.center.dy).abs() - main.height / 2;
    final t = (2.0 * math.max(dx / box.width, dy / box.height)).clamp(0.0, 1.0);
    return t * t * (3 - 2 * t);
  }

  Offset get _largestShift => widget.actions
      .map(_shift)
      .reduce((a, b) => a.distanceSquared > b.distanceSquared ? a : b);

  void _beginDrag(DragStartDetails details) {
    if (_pointer == null || !_canDrag) return;
    final max = _largestShift;
    final horizontal = max.dx.abs() >= max.dy.abs();
    final moving = _shift(widget.actions.firstWhere((a) => a.id == _holding));
    _travel = horizontal ? moving.dx : moving.dy;
    _chooseDirection = _holding == widget.compactActionId && !widget.expanded;
    if (_travel.abs() < 1) {
      // A fixed anchor opens in the direction in which its neighbors move.
      _travel = horizontal ? max.dx : max.dy;
    }
    if (_travel.abs() < 1) return;
    _open.stop();
    _start = _dragPosition = _position;
  }

  void _drag(DragUpdateDetails details) {
    final from = _start;
    if (from == null) return;
    final delta = details.localPosition - _origin;
    final max = _largestShift;
    final change = max.dx.abs() >= max.dy.abs() ? delta.dx : delta.dy;
    if (_chooseDirection && change != 0) {
      // A centered split button can be pulled towards either satellite.
      if (widget.actions.any((a) =>
          ((max.dx.abs() >= max.dy.abs() ? _shift(a).dx : _shift(a).dy) *
              change) >
          0)) {
        _travel = _travel.abs() * change.sign;
      }
      _chooseDirection = false;
    }
    _dragPosition = (from + change / _travel).clamp(0.0, 1.0);
    if (!_still) _open.value = _dragPosition;
  }

  void _endDrag(DragEndDetails details) {
    if (_start == null) return;
    _start = null;
    final speed = (details.primaryVelocity ?? 0) / _travel;
    final next = (_dragPosition + speed.clamp(-3.0, 3.0) * 0.08) > .5;
    // If the owner declines an intent, return to its declared pose. Otherwise
    // didUpdateWidget retargets the same spring, preserving the current frame.
    if (widget.expanded != next) widget.onExpansionChanged?.call(next);
    if (mounted) _settle(speed);
  }

  void _cancelDrag() {
    if (_start == null) return;
    _start = null;
    _settle();
  }

  void _keyboardPress(GlassFusionAction item, Rect rect) {
    if (!_still && _pointer == null) {
      final generation = ++_keyGeneration;
      _pressed = item.id;
      _contact = rect.center;
      _pull = Offset.zero;
      _load
          .animateTo(.8, duration: const Duration(milliseconds: 80))
          .whenCompleteOrCancel(() {
        if (mounted && _keyGeneration == generation && _pointer == null) {
          _release();
        }
      });
    }
    item.onPressed?.call();
  }

  // The lens and its foreground share one affine pose. Keep the semantics and
  // hit box outside this transform and the foreground out of the optical pass.
  Rect _lens(GlassFusionAction item, Rect rect, double pressure) {
    if (item.id != _pressed || pressure == 0) return rect;
    final scale = 1 - .036 * pressure;
    return Rect.fromCenter(
      center: rect.center +
          Offset(1.7 * _pull.dx, 1.75 + 1.2 * _pull.dy) * pressure,
      width: rect.width * scale,
      height: rect.height * scale,
    );
  }

  Widget _action(GlassFusionAction item, Rect rect, Rect lens, Color ink,
      double progress) {
    final visible = _available(item, progress);
    final enabled = visible && item.onPressed != null;
    final color = item.onPressed != null ? ink : ink.withValues(alpha: .5);
    final action = Semantics(
      key: item.key,
      container: true,
      button: true,
      enabled: enabled,
      label: item.label,
      onTap: enabled ? item.onPressed : null,
      excludeSemantics: true,
      child: FocusableActionDetector(
        enabled: enabled,
        mouseCursor: enabled ? SystemMouseCursors.click : MouseCursor.defer,
        onShowFocusHighlight: (value) {
          if (mounted && (value || _focus == item.id)) {
            setState(() => _focus = value ? item.id : null);
          }
        },
        shortcuts: const {
          SingleActivator(LogicalKeyboardKey.enter): ActivateIntent(),
          SingleActivator(LogicalKeyboardKey.space): ActivateIntent(),
        },
        actions: {
          ActivateIntent: CallbackAction<ActivateIntent>(
            onInvoke: (_) {
              if (enabled) _keyboardPress(item, rect);
              return null;
            },
          ),
        },
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          excludeFromSemantics: true,
          onTap: enabled ? item.onPressed : null,
          child: Transform.translate(
            offset: lens.center - rect.center,
            transformHitTests: false,
            child: Transform.scale(
              scale: lens.width / rect.width,
              transformHitTests: false,
              child: DecoratedBox(
                decoration: BoxDecoration(
                  borderRadius: BorderRadius.circular(
                      item.radius ?? rect.shortestSide / 2),
                  border: enabled && _focus == item.id
                      ? Border.all(width: 2, color: ink)
                      : null,
                ),
                child: Center(
                  child: DefaultTextStyle.merge(
                    style: TextStyle(color: color),
                    child: IconTheme.merge(
                      data: IconThemeData(color: color),
                      child: item.child,
                    ),
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
    return Positioned.fromRect(
      key: ValueKey(item.id),
      rect: rect,
      child: IgnorePointer(
        ignoring: !visible,
        child: ExcludeFocus(
          excluding: !visible,
          child: ExcludeSemantics(
            excluding: !visible,
            child: Opacity(opacity: _visibility(item, progress), child: action),
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final items = widget.actions;
    final compactIndex =
        items.indexWhere((a) => a.id == widget.compactActionId);
    if (widget.compactActionId != null && compactIndex == -1) {
      throw ArgumentError.value(widget.compactActionId, 'compactActionId',
          'The compact action must belong to this group.');
    }
    if (items.length < 2 ||
        items.length > 4 ||
        items.map((item) => item.id).toSet().length != items.length ||
        items.any((item) =>
            item.compactRect.isEmpty ||
            item.expandedRect.isEmpty ||
            !item.compactRect.isFinite ||
            !item.expandedRect.isFinite)) {
      throw ArgumentError(
          'Provide 2–4 actions with unique IDs and finite, non-empty rectangles.');
    }
    final theme = GlassScene.themeOf(context);
    final ink = widget.foregroundColor ?? theme.foreground;
    final axis = _largestShift;
    final horizontal = _canDrag && axis.dx.abs() >= axis.dy.abs();
    final vertical = _canDrag && !horizontal;
    // Drag distances are often only 30–50 points. An app-wide drag threshold
    // would skip the whole visible bridge before motion even begins.
    final media = MediaQuery.of(context);
    return MediaQuery(
        data: media.copyWith(
            gestureSettings: DeviceGestureSettings(
          touchSlop: math.min(4, media.gestureSettings.touchSlop ?? kTouchSlop),
        )),
        child: Listener(
          onPointerDown: _down,
          onPointerMove: _move,
          onPointerUp: _up,
          onPointerCancel: _up,
          child: GestureDetector(
            dragStartBehavior: DragStartBehavior.down,
            excludeFromSemantics: true,
            onHorizontalDragStart: horizontal ? _beginDrag : null,
            onHorizontalDragUpdate: horizontal ? _drag : null,
            onHorizontalDragEnd: horizontal ? _endDrag : null,
            onHorizontalDragCancel: horizontal ? _cancelDrag : null,
            onVerticalDragStart: vertical ? _beginDrag : null,
            onVerticalDragUpdate: vertical ? _drag : null,
            onVerticalDragEnd: vertical ? _endDrag : null,
            onVerticalDragCancel: vertical ? _cancelDrag : null,
            child: AnimatedBuilder(
              animation: _motion,
              builder: (context, _) {
                final progress = _position;
                final rects = [
                  for (final a in items) _rect(a, progress),
                ];
                final pressure = _still ? 0.0 : _load.value.clamp(0.0, 1.0);
                final lenses = [
                  for (var i = 0; i < items.length; i++)
                    _lens(items[i], rects[i], pressure),
                ];
                return GlassFusionSurface._(
                  compactIndex: compactIndex,
                  lensRectangles: List.unmodifiable(lenses),
                  rectangles: List.unmodifiable(rects),
                  radii: [
                    for (var i = 0; i < items.length; i++)
                      math.min(items[i].radius ?? double.infinity,
                          lenses[i].shortestSide * .5),
                  ],
                  pressure: pressure,
                  contact: _contact,
                  pull: _pull,
                  progress: progress,
                  spacing: widget.spacing,
                  source: theme.enableRefraction &&
                          !MediaQuery.highContrastOf(context)
                      ? GlassScene.sourceOf(context)
                      : null,
                  theme: theme.copyWith(tint: widget.tint, foreground: ink),
                  onMode: widget.onRefractionChanged,
                  child: Stack(
                    fit: StackFit.expand,
                    children: [
                      for (var i = 0; i < items.length; i++)
                        _action(items[i], rects[i], lenses[i], ink, progress),
                    ],
                  ),
                );
              },
            ),
          ),
        ));
  }

  @override
  void dispose() {
    _keyGeneration++;
    _pointer = null;
    _start = null;
    _open.dispose();
    _load.dispose();
    super.dispose();
  }
}

/// Read-only presentation of the current frame. Created by [GlassFusionGroup].
/// [rectangles] are local hit boxes in declaration order, independent of the
/// smooth contours. [progress] is zero at compact, one at expanded.
class GlassFusionSurface extends StatefulWidget {
  const GlassFusionSurface._({
    this.compactIndex = -1,
    required this.rectangles,
    required this.lensRectangles,
    this.fallbackOutline,
    required this.radii,
    required this.pressure,
    required this.contact,
    required this.pull,
    required this.progress,
    required this.spacing,
    required this.source,
    required this.theme,
    required this.onMode,
    required this.child,
  });

  /// Render circular lobes for the low-level glass surface and dock.
  /// Coordinates (including contact) are local to the surface, in logical pixels.
  factory GlassFusionSurface.lobes({
    required List<Rect> rectangles,
    required double spacing,
    required GlassControlTheme theme,
    required GlassSceneSource? source,
    required Widget child,
    ValueChanged<bool>? onRefractionChanged,
    Path Function()? fallbackOutline,
    Offset contact = Offset.zero,
    Offset pull = Offset.zero,
    double pressure = 0,
  }) {
    if (rectangles.length < 2 ||
        rectangles.length > 4 ||
        rectangles.any((r) => r.isEmpty || !r.isFinite)) {
      throw ArgumentError('Provide 2–4 finite non-empty lobes.');
    }
    final boxes = List<Rect>.unmodifiable(rectangles);
    return GlassFusionSurface._(
      rectangles: boxes,
      lensRectangles: boxes,
      radii: [for (final box in boxes) box.shortestSide / 2],
      pressure: pressure,
      progress: 0,
      spacing: spacing,
      contact: contact,
      pull: pull,
      source: source,
      theme: theme,
      onMode: onRefractionChanged,
      fallbackOutline: fallbackOutline,
      child: child,
    );
  }
  final Path Function()? fallbackOutline;
  final int compactIndex;

  // A rounded solid owns the settled contour. Only interpolate into a
  // smooth union during separation, so even concentric lobes never inflate.
  // Non-collinear layouts keep their independent silhouettes.
  ({Rect box, double radius, double weight}) get _body {
    final boxes = lensRectangles;
    final bounds = boxes.reduce((a, b) => a.expandToInclude(b));
    final horizontal = bounds.width >= bounds.height;
    double start(Rect r) => horizontal ? r.left : r.top;
    double end(Rect r) => horizontal ? r.right : r.bottom;
    double transverse(Rect r) => horizontal ? r.center.dy : r.center.dx;
    final axis = List<Rect>.of(rectangles)
      ..sort((a, b) => start(a).compareTo(start(b)));
    double gap = double.negativeInfinity;
    double far = end(axis.first);
    double deviation = 0;
    for (final next in axis.skip(1)) {
      gap = math.max(gap, start(next) - far);
      far = math.max(far, end(next));
      deviation = math.max(
          deviation, (transverse(next) - transverse(axis.first)).abs());
    }
    double ramp(double value) {
      final x = value.clamp(0.0, 1.0);
      return x * x * (3 - 2 * x);
    }

    final regularity =
        1 - ramp(deviation / math.max(1, bounds.shortestSide * .24));
    final join =
        regularity * (1 - ramp((gap / math.max(spacing, .001) - .18) / .69));
    if (compactIndex >= 0) {
      final anchor = boxes[compactIndex];
      final spread = ramp(progress / .33);
      final box = Rect.lerp(anchor, bounds, spread)!;
      return (
        box: box,
        radius: radii[compactIndex],
        weight: 1 - spread * (1 - join)
      );
    }
    return (box: bounds, radius: radii.reduce(math.min), weight: join);
  }

  final List<Rect> rectangles;

  /// Actual optical bounds after press. The hit regions stay unchanged.
  final List<Rect> lensRectangles;
  final List<double> radii;
  final double pressure, progress, spacing;
  final Offset contact, pull;
  final GlassSceneSource? source;
  final GlassControlTheme theme;
  final ValueChanged<bool>? onMode;
  final Widget child;
  @override
  State<GlassFusionSurface> createState() => _GlassFusionSurfaceState();
}

class _GlassFusionSurfaceState extends State<GlassFusionSurface> {
  static ui.FragmentProgram? _ready;
  static final _program = _load();
  static Future<ui.FragmentProgram?> _load() async {
    const asset = 'shaders/glass_fusion.frag';
    try {
      return _ready =
          await ui.FragmentProgram.fromAsset('packages/engine_motion/$asset');
    } catch (_) {
      try {
        return _ready = await ui.FragmentProgram.fromAsset(asset);
      } catch (error) {
        debugPrint('Glass fusion shader unavailable: $error');
        return null;
      }
    }
  }

  ui.FragmentShader? _shader;
  bool _requested = false;

  void _prepare() {
    if (_requested || widget.source == null) return;
    _requested = true;
    if (_ready != null) {
      _shader = _ready!.fragmentShader();
    } else {
      _program.then((program) {
        if (mounted && program != null) {
          setState(() => _shader = program.fragmentShader());
        }
      });
    }
  }

  @override
  void initState() {
    super.initState();
    _prepare();
  }

  @override
  void didUpdateWidget(GlassFusionSurface oldWidget) {
    super.didUpdateWidget(oldWidget);
    _prepare();
  }

  @override
  void dispose() {
    _shader?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) =>
      _FusionCanvas(widget, _shader, MediaQuery.highContrastOf(context));
}

class _FusionCanvas extends SingleChildRenderObjectWidget {
  _FusionCanvas(this.surface, this.shader, this.contrast)
      : super(child: surface.child);
  final bool contrast;
  final GlassFusionSurface surface;
  final ui.FragmentShader? shader;
  @override
  _RenderFusion createRenderObject(BuildContext context) =>
      _RenderFusion(surface, shader, contrast);
  @override
  void updateRenderObject(BuildContext context, _RenderFusion renderObject) =>
      renderObject.configure(surface, shader, contrast);
}

class _RenderFusion extends RenderProxyBox {
  _RenderFusion(this.surface, this.shader, this.contrast)
      : _crop = surface.source?.isCropped ?? false;
  bool _crop;
  int? _submittedRevision;
  @override
  bool get alwaysNeedsCompositing => _crop;

  void _imageChanged() {
    if (!_crop || surface.source?.revision != _submittedRevision)
      markNeedsPaint();
  }

  bool contrast;
  GlassFusionSurface surface;
  ui.FragmentShader? shader;
  Matrix4? _lastMapping;
  VoidCallback? _cancelCheck;
  bool _scheduled = false;
  bool? _previousMode;

  void configure(
      GlassFusionSurface next, ui.FragmentShader? effect, bool highContrast) {
    contrast = highContrast;
    final crop = next.source?.isCropped ?? false;
    if (_crop != crop) {
      _crop = crop;
      markNeedsCompositingBitsUpdate();
    }
    if (next.source != surface.source && attached) {
      surface.source?.removeListener(_imageChanged);
      next.source?.addListener(_imageChanged);
    }
    if (next.onMode != null && surface.onMode == null) _previousMode = null;
    surface = next;
    shader = effect;
    markNeedsPaint();
  }

  @override
  void attach(PipelineOwner owner) {
    super.attach(owner);
    surface.source?.addListener(_imageChanged);
  }

  @override
  void detach() {
    _cancelCheck?.call();
    _cancelCheck = null;
    surface.source?.removeListener(_imageChanged);
    super.detach();
  }

  // A retained layer can move relative to the source without repainting its
  // contents. Reproject only when the relative transform actually changed.
  void _composition(Layer layer) {
    if (!attached ||
        !layer.attached ||
        _scheduled ||
        surface.source?.transformFrom(this) == _lastMapping) return;
    _scheduled = true;
    SchedulerBinding.instance.addPostFrameCallback((_) {
      _scheduled = false;
      if (attached) markNeedsPaint();
    });
    SchedulerBinding.instance.ensureVisualUpdate();
  }

  void _report(bool active) {
    if (surface.onMode == null || _previousMode == active) return;
    _previousMode = active;
    SchedulerBinding.instance.addPostFrameCallback((_) {
      if (attached && _previousMode == active) surface.onMode?.call(active);
    });
  }

  bool _valid(Matrix4 transform) {
    final m = transform.storage;
    if (!m.every((v) => v.isFinite) || transform.determinant() == 0)
      return false;
    final w = m[15], x = m[3] * size.width, y = m[7] * size.height;
    return [w, w + x, w + y, w + x + y]
        .every((v) => v.abs() > .000001 && v.sign == w.sign);
  }

  void _paintGlass(Canvas canvas, ui.FragmentShader effect,
      GlassSceneSource source, Matrix4 mapping) {
    final m = mapping.storage;
    final b = source.logicalSize;
    int index = 0;
    void put(double value) => effect.setFloat(index++, value);
    put(m[0] / b.width);
    put(m[4] / b.width);
    put(m[12] / b.width);
    put(m[1] / b.height);
    put(m[5] / b.height);
    put(m[13] / b.height);
    put(m[3]);
    put(m[7]);
    put(m[15]);
    final boxes = surface.lensRectangles;
    for (int i = 0; i < 4; ++i) {
      final box = i < boxes.length ? boxes[i] : Rect.zero;
      put(box.center.dx);
      put(box.center.dy);
      put(box.width * .5);
      put(box.height * .5);
    }
    for (int i = 0; i < 4; ++i) {
      put(i < boxes.length ? surface.radii[i] : -1);
    }
    final theme = surface.theme;
    put(theme.tint.r);
    put(theme.tint.g);
    put(theme.tint.b);
    put(theme.tint.a);
    put(surface.contact.dx);
    put(surface.contact.dy);
    put(surface.pull.dx * surface.pressure);
    put(surface.pull.dy * surface.pressure);
    put(surface.pressure);
    put(surface.spacing);
    put(theme.refraction);
    put(theme.specularStrength);
    put(ThemeData.estimateBrightnessForColor(theme.foreground) ==
            Brightness.dark
        ? 1
        : 0);
    final body = surface._body;
    put(body.box.center.dx);
    put(body.box.center.dy);
    put(body.box.width * .5);
    put(body.box.height * .5);
    put(body.radius);
    put(body.weight);
    source.bindSampler(effect);
    final paintArea = boxes
        .reduce((a, b) => a.expandToInclude(b))
        .inflate(10)
        .intersect(Offset.zero & size);
    if (!paintArea.isEmpty)
      canvas.drawRect(paintArea, Paint()..shader = effect);
  }

  void _paintFallback(Canvas canvas) {
    final ink = surface.theme.foreground;
    final dark = ThemeData.estimateBrightnessForColor(ink) == Brightness.light;
    final fill = Paint()
      ..color = dark ? const Color(0xff203342) : const Color(0xffedf4fc);
    final stroke = Paint()
      ..color = ink.withValues(alpha: .68)
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.25;
    final body = surface._body;
    final shape =
        RRect.fromRectAndRadius(body.box, Radius.circular(body.radius));
    if (body.weight >= .9999) {
      canvas.drawRRect(shape, fill);
      if (contrast) canvas.drawRRect(shape.deflate(.65), stroke);
      return;
    }
    final custom = surface.fallbackOutline?.call();
    var outline = custom ?? Path();
    if (custom == null) {
      for (int i = 0; i < surface.lensRectangles.length; i++) {
        final box = surface.lensRectangles[i];
        final part = Path()
          ..addRRect(
              RRect.fromRectAndRadius(box, Radius.circular(surface.radii[i])));
        outline = Path.combine(PathOperation.union, outline, part);
      }
    }
    if (body.weight > 0) {
      final bridge = Path()
        ..addRRect(
            shape.deflate((1 - body.weight) * body.box.shortestSide * .5));
      outline = Path.combine(PathOperation.union, outline, bridge);
    }
    canvas.drawPath(outline, fill);
    if (contrast) canvas.drawPath(outline, stroke);
  }

  @override
  void paint(PaintingContext context, Offset offset) {
    _cancelCheck?.call();
    _cancelCheck = null;
    final source = surface.source;
    if (_crop && source != null) {
      context.addLayer(GlassCropLayer(source, this, offset, (canvas) {
        _paintMaterial(canvas, Offset.zero);
        _submittedRevision = source.revision;
      }));
    } else {
      _paintMaterial(context.canvas, offset, context);
    }
    super.paint(context, offset);
  }

  void _paintMaterial(Canvas canvas, Offset offset,
      [PaintingContext? context]) {
    final source = surface.source;
    final effect = shader;
    final mapping = effect != null && source != null && source.hasImage
        ? source.transformFrom(this)
        : null;
    final active = !size.isEmpty &&
        effect != null &&
        source != null &&
        mapping != null &&
        _valid(mapping);
    _report(active);
    canvas.save();
    canvas.translate(offset.dx, offset.dy);
    if (active) {
      _lastMapping = mapping;
      _cancelCheck = context?.addCompositionCallback(_composition);
      _paintGlass(canvas, effect, source, mapping);
    } else {
      _paintFallback(canvas);
    }
    canvas.restore();
  }
}
