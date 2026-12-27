import 'dart:math' as math;

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';

import '../glass.dart';
import 'motion_flow.dart';

/// Aspect ratio is width / height after applying image orientation.
/// Use the same image for the thumbnail and the viewer. Flutter reuses its
/// decoded frame. With a [preview] the catalog and filmstrip stay smaller,
/// and the preview stays visible until the full-resolution frame arrives.
@immutable
class ViewerPhoto {
  const ViewerPhoto({
    required this.image,
    required this.title,
    required this.aspectRatio,
    this.caption = '',
    this.preview,
  }) : assert(aspectRatio > 0 && aspectRatio < double.infinity);
  final ImageProvider image;
  final ImageProvider? preview;
  final String title, caption;
  final double aspectRatio;
}

/// Complete application-owned thumbnail. The callback owns focus, semantics
/// and tap handling. Mount the supplied image once and invoke [open] on tap.
typedef PhotoThumbnailBuilder = Widget Function(BuildContext context, int index,
    ViewerPhoto photo, Widget image, VoidCallback open);

/// Viewer actions with no dependency on the host's route or its private state.
@immutable
class PhotoControls {
  const PhotoControls._(this.index, this.length, this.photo, this.fitted,
      this.close, this.toggleFit, this.select);
  final int index, length;
  final ViewerPhoto photo;
  final bool fitted;
  final VoidCallback close, toggleFit;
  final ValueChanged<int> select;
}

/// The replacement is laid out above the full image. Leave space for photo
/// gestures and handle display insets in your own buttons.
typedef PhotoControlsBuilder = Widget Function(
    BuildContext context, PhotoControls controls);

/// Geometry for a single frame, in local logical pixels. The same progression
/// drives opening, closing, and a cancelled pull. Do not retain [media] across
/// frames. Give it a positive finite size and mount the result once.
@immutable
class PhotoTransition {
  const PhotoTransition._(this.index, this.progress, this.source, this.viewport,
      this.sourceRadius, this.media);
  final int index;
  final double progress, sourceRadius;
  final Rect source, viewport;

  /// A cropped sheet including the current page, pan and zoom. The application
  /// supplies placement, transform, shape and any other transition decoration.
  final Widget Function(Size size) media;
}

/// Build the entire photo motion in a viewport-sized box. At progress 0 match
/// the source thumbnail and at 1 fill the viewport. Use a pure projection so
/// a system back or a cancelled drag retraces the same path.
typedef PhotoTransitionBuilder = Widget Function(
    BuildContext context, PhotoTransition frame);

/// Public catalog slot builder. Put each index in exactly one bounded box.
/// Keep slots mounted (e.g. SingleChildScrollView) for off-screen returns.
class PhotoCatalog {
  const PhotoCatalog._(this._build, this._photos, this._open);
  final List<ViewerPhoto> _photos;
  final ValueChanged<int> _open;

  /// The same source and action can also drive an app-owned text row.
  ViewerPhoto photoAt(int index) => _photos[index];
  void open(int index) {
    RangeError.checkValidIndex(index, _photos, 'index');
    _open(index);
  }

  final Widget Function(int, double, Widget?, PhotoThumbnailBuilder?) _build;
  int get length => _photos.length;

  /// Use [overlay] on the default glass thumbnail, or take ownership of
  /// its whole surface with [builder]. Both share the same measured anchor.
  Widget thumbnail(int index,
      {double radius = 22, Widget? overlay, PhotoThumbnailBuilder? builder}) {
    if (builder != null && overlay != null) {
      throw ArgumentError('Choose overlay or builder, not both.');
    }
    return _build(index, radius, overlay, builder);
  }
}

/// A two-stop binding: the collection at 0, the viewer at 1. The host owns
/// route history, including system back. The stage owns local paging and zoom.
/// The source and destination share a clip and a centered cover crop. Source
/// anchors are measured in the stage's coordinates, including scroll offsets.
class PhotoViewerStage extends StatefulWidget {
  const PhotoViewerStage({
    super.key,
    required this.binding,
    required this.photos,
    required this.catalogBuilder,
    this.initialIndex = 0,
    this.onClose,
    this.onPhotoChanged,
    this.controlsBuilder,
    this.transitionBuilder,
  });
  final MotionBinding binding;
  final List<ViewerPhoto> photos;
  final Widget Function(BuildContext, PhotoCatalog) catalogBuilder;
  final int initialIndex;
  final VoidCallback? onClose;
  final ValueChanged<int>? onPhotoChanged;

  /// Replaces all viewer chrome, including its glass backdrop and gradient.
  /// Pan, zoom, paging, visibility toggle and dismiss gestures stay available.
  final PhotoControlsBuilder? controlsBuilder;

  /// Optional, independent of [controlsBuilder] and [catalogBuilder]. When
  /// supplied the built-in trajectory is skipped, not applied underneath.
  final PhotoTransitionBuilder? transitionBuilder;

  @override
  State<PhotoViewerStage> createState() => _PhotoViewerStageState();
}

enum _Operation { undecided, paging, zoom, dismiss }

class _PhotoViewerStageState extends State<PhotoViewerStage>
    with SingleTickerProviderStateMixin {
  final _root = GlobalKey();
  final _anchors = <int, GlobalKey>{};
  final _radius = <int, double>{};
  final _film = ScrollController();
  // A catalog can be removed before the first viewer animation. A lazy
  // initializer accessed by dispose would attempt to find TickerMode too late.
  AnimationController? _clock;
  late double _page = widget.initialIndex.toDouble();
  double _zoom = 1;
  Offset _pan = Offset.zero;
  bool _clean = false;
  late double _fromPage, _toPage, _fromZoom, _toZoom;
  late Offset _fromPan, _toPan;
  Size _size = Size.zero;
  int _pointCount = 0;
  bool _cancelled = false;
  Offset _origin = Offset.zero;
  Offset _lastTap = Offset.zero;
  Offset _zoomOrigin = Offset.zero, _panStart = Offset.zero;
  double _startPage = 0, _startZoom = 1, _startScale = 1;
  _Operation _operation = _Operation.undecided;
  int get _index => _page.round().clamp(0, widget.photos.length - 1);
  bool get _still => MediaQuery.disableAnimationsOf(context);
  MotionBinding get _route => widget.binding;

  @override
  void initState() {
    super.initState();
    _validate();
    _route.addListener(_routeChange);
  }

  void _validate() {
    if (_route.levels != 2) throw ArgumentError('Expected two photo stops.');
    RangeError.checkValidIndex(
        widget.initialIndex, widget.photos, 'initialIndex');
  }

  @override
  void didUpdateWidget(PhotoViewerStage old) {
    super.didUpdateWidget(old);
    if (old.binding != _route) {
      old.binding.removeListener(_routeChange);
      _route.addListener(_routeChange);
    }
    _validate();
    if (_page > widget.photos.length - 1) {
      _clock?.stop();
      _page = (widget.photos.length - 1).toDouble();
      _zoom = 1;
      _pan = Offset.zero;
    }
  }

  void _routeChange() {
    if (!mounted || _route.detached) return;
    if (_route.targetLevel == 0) _clock?.stop();
    if (_route.targetLevel == 0 && _route.position == 0) {
      _page = _index.toDouble();
      _zoom = 1;
      _pan = Offset.zero;
      _clean = false;
    }
  }

  @override
  void dispose() {
    _route.removeListener(_routeChange);
    _clock?.dispose();
    _film.dispose();
    super.dispose();
  }

  void _reveal(int index, {bool moveGrid = true}) {
    // Only move the underlying grid behind an opaque viewer. This also
    // centers off-screen sources before a later drag back to a different tile.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted ||
          index != _index ||
          _route.position < .999 ||
          _route.targetLevel != 1) return;
      final ctx = _anchors[index]?.currentContext;
      final rect = _source(index);
      if (moveGrid &&
          ctx != null &&
          rect != null &&
          (rect.top < 0 || rect.bottom > _size.height - 100)) {
        Scrollable.ensureVisible(ctx, alignment: .38);
      }
      if (_film.hasClients) {
        final position = _film.position;
        final distance = (index + .5) * 54 - position.viewportDimension / 2;
        final target = distance.clamp(0.0, position.maxScrollExtent);
        if (_still || _route.settledLevel == 0) {
          _film.jumpTo(target);
        } else if ((target - position.pixels).abs() > 1) {
          _film.animateTo(target,
              duration: const Duration(milliseconds: 220),
              curve: Curves.easeOutCubic);
        }
      }
    });
  }

  void _open(int index) {
    if (!mounted || _route.detached || _route.targetLevel == 1) return;
    _clock?.stop();
    setState(() {
      _page = index.toDouble();
      _zoom = 1;
      _pan = Offset.zero;
      _clean = false;
    });
    widget.onPhotoChanged?.call(index);
    _route.select(1).then((result) {
      if (mounted && result == MotionOutcome.settled) {
        _reveal(index, moveGrid: false);
        WidgetsBinding.instance.scheduleFrame();
      }
    });
  }

  void _close() {
    _clock?.stop();
    if (widget.onClose case final close?) {
      close();
    } else {
      _route.select(0);
    }
  }

  Rect? _source(int index) {
    final anchor = _anchors[index]?.currentContext?.findRenderObject();
    final root = _root.currentContext?.findRenderObject();
    if (anchor is! RenderBox ||
        root is! RenderBox ||
        !anchor.hasSize ||
        !root.hasSize) return null;
    return anchor.localToGlobal(Offset.zero, ancestor: root) & anchor.size;
  }

  void _update(double page, double zoom, Offset pan) {
    final old = _index;
    setState(() {
      _page = page;
      _zoom = zoom;
      _pan = pan;
    });
    if (old != _index) {
      widget.onPhotoChanged?.call(_index);
      _reveal(_index);
    }
  }

  void _tick() {
    final t = Curves.easeOutCubic.transform(_clock!.value);
    _update(
      _fromPage + (_toPage - _fromPage) * t,
      _fromZoom + (_toZoom - _fromZoom) * t,
      Offset.lerp(_fromPan, _toPan, t)!,
    );
  }

  void _moveTo(int index, {double zoom = 1, Offset pan = Offset.zero}) {
    _clock?.stop();
    final target = index.clamp(0, widget.photos.length - 1).toDouble();
    if (_still) {
      _update(target, zoom, pan);
      return;
    }
    _fromPage = _page;
    _toPage = target;
    _fromZoom = _zoom;
    _toZoom = zoom;
    _fromPan = _pan;
    _toPan = pan;
    final clock =
        _clock ??= AnimationController(vsync: this)..addListener(_tick);
    clock.duration = Duration(
        milliseconds: 260 + math.min(120, (_page - target).abs().round() * 25));
    clock.forward(from: 0);
  }

  Size _cover(Size viewport, int i) {
    final ratio = widget.photos[i].aspectRatio;
    return Size(math.max(viewport.width, viewport.height * ratio),
        math.max(viewport.height, viewport.width / ratio));
  }

  double get _fit {
    final image = _cover(_size, _index);
    return math.min(_size.width / image.width, _size.height / image.height);
  }

  Offset _constrain(Offset pan, double zoom) {
    final content = _cover(_size, _index) * zoom;
    final dx = math.max(0.0, (content.width - _size.width) / 2);
    final dy = math.max(0.0, (content.height - _size.height) / 2);
    return Offset(pan.dx.clamp(-dx, dx), pan.dy.clamp(-dy, dy));
  }

  void _doubleTap() {
    if (_zoom > 1.01) {
      _moveTo(_index);
    } else {
      const target = 2.25;
      final focus = _lastTap - _size.center(Offset.zero);
      _moveTo(_index,
          zoom: target,
          pan: _constrain(focus - (focus - _pan) * (target / _zoom), target));
    }
  }

  void _begin(ScaleStartDetails details) {
    _clock?.stop();
    _startPage = _page;
    _startZoom = _zoom;
    _panStart = _pan;
    _zoomOrigin = details.localFocalPoint;
    _startScale = 1;
    _operation = _pointCount >= 2 || _zoom > 1.01
        ? _Operation.zoom
        : _Operation.undecided;
  }

  void _gesture(ScaleUpdateDetails event) {
    if (_cancelled || _route.targetLevel != 1) return;
    final focal = event.localFocalPoint;
    final delta = focal - _origin;
    if (event.pointerCount >= 2 && _operation != _Operation.zoom) {
      if (_route.dragging) _route.endReturn(confirm: false);
      _operation = _Operation.zoom;
      _zoomOrigin = focal;
      _startScale = event.scale;
      _startZoom = _zoom;
      _panStart = _pan;
    }
    if (_operation == _Operation.undecided) {
      if (delta.distance < 4) return;
      if (delta.dy.abs() > delta.dx.abs()) {
        if (delta.dy < 0) return;
        _operation = _Operation.dismiss;
        _route.beginReturn();
      } else {
        _operation = _Operation.paging;
      }
    }
    switch (_operation) {
      case _Operation.undecided:
        break;
      case _Operation.dismiss:
        final travel = delta.dy / (_size.height * .74);
        _route.dragBy(travel - _route.returnDistance);
      case _Operation.paging:
        var page = _startPage - delta.dx / (_size.width + 12);
        final edge = page.clamp(0.0, widget.photos.length - 1.0);
        page = edge + (page - edge) * .18;
        _update(page, _startZoom, Offset.zero);
      case _Operation.zoom:
        final zoom = (_startZoom * event.scale / math.max(.01, _startScale))
            .clamp(_fit, 3.5);
        final center = _size.center(Offset.zero);
        final pan = focal -
            center -
            (_zoomOrigin - center - _panStart) * (zoom / _startZoom);
        _update(_index.toDouble(), zoom, _constrain(pan, zoom));
    }
  }

  void _end(ScaleEndDetails details) {
    if (_cancelled || _route.targetLevel != 1) return;
    final velocity = details.velocity.pixelsPerSecond;
    switch (_operation) {
      case _Operation.dismiss:
        final d = _route.returnDistance;
        _route.endReturn(
            confirm: velocity.dy > -350 &&
                (d > .32 || (d > .12 && velocity.dy > 850)));
      case _Operation.paging:
        final speed = velocity.dx;
        final next = speed.abs() > 550
            ? (speed < 0 ? _startPage.floor() + 1 : _startPage.ceil() - 1)
            : _page.round();
        _moveTo(next);
      case _Operation.zoom:
        if (details.pointerCount == 0 && (_zoom - 1).abs() < .045)
          _moveTo(_index);
      case _Operation.undecided:
        break;
    }
    _operation = _Operation.undecided;
  }

  void _cancel() {
    _cancelled = true;
    _pointCount = 0;
    if (_route.dragging) _route.endReturn(confirm: false);
    if (_operation == _Operation.paging) _moveTo(_startPage.round());
    _operation = _Operation.undecided;
  }

  Widget _thumbnail(int index, double radius, Widget? overlay,
      PhotoThumbnailBuilder? builder) {
    final photo = widget.photos[index];
    _radius[index] = radius;
    return ClipRRect(
      key: _anchors.putIfAbsent(index, GlobalKey.new),
      borderRadius: BorderRadius.circular(radius),
      child: Opacity(
        opacity: _route.position > 0 && _index == index ? 0 : 1,
        child: builder != null
            ? Builder(
                builder: (context) => builder(context, index, photo,
                    _image(photo.preview ?? photo.image), () => _open(index)))
            : GlassScene(
                theme: const GlassControlTheme(
                    tint: Color(0x3D162336), sampleScale: .42, refraction: .65),
                backdrop: _image(photo.preview ?? photo.image),
                child: Stack(fit: StackFit.expand, children: [
                  if (overlay != null) overlay,
                  GlassControl(
                    key: ValueKey('gallery-thumbnail-$index'),
                    onPressed: () => _open(index),
                    semanticLabel: '查看照片，${photo.title}',
                    surfaceSize: const Size.square(34),
                    surfaceAlignment: const Alignment(.84, -.82),
                    radius: 17,
                    child: const Icon(Icons.open_in_full_rounded, size: 16),
                  ),
                ]),
              ),
      ),
    );
  }

  Widget _image(ImageProvider image, {ImageProvider? preview}) => Image(
        image: image,
        fit: BoxFit.cover,
        excludeFromSemantics: true,
        filterQuality: FilterQuality.medium,
        frameBuilder: preview == null
            ? null
            : (_, child, frame, synchronous) =>
                frame != null ? child : _image(preview),
      );

  Widget _media(BuildContext context, double p) {
    final viewport = Offset.zero & _size;
    final index = _index;
    final anchor = _source(index) ?? viewport;
    final radius = _radius[index] ?? 22;
    Widget media(Size size) => SizedBox.fromSize(
          size: size,
          child: ColoredBox(
            color: Colors.black,
            child: Stack(clipBehavior: Clip.hardEdge, children: [
              for (int i = math.max(0, _page.floor());
                  i <= math.min(_page.ceil(), widget.photos.length - 1);
                  i++)
                _sheet(i, size, p),
            ]),
          ),
        );
    final transition = widget.transitionBuilder;
    final opacity = ((p - .58) / .42).clamp(0.0, 1.0);
    return Stack(fit: StackFit.expand, children: [
      if (transition != null)
        transition(context,
            PhotoTransition._(index, p, anchor, viewport, radius, media))
      else ...[
        ColoredBox(color: Colors.black.withValues(alpha: p)),
        _defaultFlight(p, viewport, anchor, radius, media),
      ],
      if (widget.controlsBuilder == null && !_clean && opacity > 0)
        DecoratedBox(
            decoration: BoxDecoration(
                gradient: LinearGradient(
          begin: Alignment.topCenter,
          end: Alignment.bottomCenter,
          colors: [
            Colors.black.withValues(alpha: .48 * opacity),
            Colors.transparent,
            Colors.transparent,
            Colors.black.withValues(alpha: .75 * opacity),
          ],
          stops: const [0, .23, .63, 1],
        ))),
    ]);
  }

  Widget _defaultFlight(double p, Rect viewport, Rect anchor, double radius,
      Widget Function(Size) media) {
    final target = Rect.lerp(anchor, viewport, p)!;
    final rect = p >= 1
        ? viewport
        : target.translate(0, _size.height * .065 * math.sin(math.pi * p));
    return Positioned.fromRect(
      rect: rect,
      child: ClipRRect(
        key: const ValueKey('photo-viewer-frame'),
        borderRadius: BorderRadius.circular(radius * (1 - p)),
        child: media(rect.size),
      ),
    );
  }

  Widget _sheet(int i, Size viewport, double p) {
    final selected = i == _index;
    final imageSize =
        _cover(viewport, i) * (selected ? 1 + (_zoom - 1) * p : 1);
    final offset = selected ? _pan * p : Offset.zero;
    // While returning mid-swipe, move the nearest page into the anchor.
    // Its neighbor stays outside the clipping rectangle at the endpoint.
    final projected = _index + (_page - _index) * p;
    final left = (i - projected) * (viewport.width + 12);
    return Positioned(
      key: ValueKey('photo-viewer-item-$i'),
      left: left,
      top: 0,
      width: viewport.width,
      height: viewport.height,
      child: ClipRect(
        child: Stack(children: [
          Positioned.fromRect(
            rect: Rect.fromCenter(
                center: viewport.center(offset),
                width: imageSize.width,
                height: imageSize.height),
            child: _image(widget.photos[i].image,
                preview: widget.photos[i].preview),
          ),
        ]),
      ),
    );
  }

  Widget _gestures() => Listener(
        onPointerDown: (e) {
          if (_pointCount++ == 0) {
            _cancelled = false;
            _origin = e.localPosition;
          }
        },
        onPointerUp: (_) => _pointCount = math.max(0, _pointCount - 1),
        onPointerCancel: (_) => _cancel(),
        child: GestureDetector(
          key: const ValueKey('photo-viewer-surface'),
          dragStartBehavior: DragStartBehavior.down,
          behavior: HitTestBehavior.opaque,
          onTap: () {
            setState(() => _clean = !_clean);
            if (!_clean) _reveal(_index);
          },
          onDoubleTapDown: (d) => _lastTap = d.localPosition,
          onDoubleTap: _doubleTap,
          onScaleStart: _begin,
          onScaleUpdate: _gesture,
          onScaleEnd: _end,
        ),
      );

  Widget _chrome() {
    final photo = widget.photos[_index];
    final safe = MediaQuery.paddingOf(context);
    final compact = _size.height - safe.vertical < 480;
    return Padding(
      padding: EdgeInsets.fromLTRB(
          safe.left, safe.top + 7, safe.right, safe.bottom + 12),
      child: Column(children: [
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16),
          child: Row(children: [
            GlassIconButton(
              key: const ValueKey('photo-viewer-close'),
              icon: Icons.keyboard_arrow_down_rounded,
              iconSize: 28,
              tooltip: '收回照片',
              onPressed: _close,
            ),
            Expanded(
                child: Center(
                    child: Text(
              '${_index + 1}  /  ${widget.photos.length}',
              key: const ValueKey('photo-viewer-count'),
              style: const TextStyle(
                  fontSize: 15,
                  fontWeight: FontWeight.w600,
                  color: Colors.white,
                  fontFeatures: [FontFeature.tabularFigures()]),
            ))),
            GlassIconButton(
              key: const ValueKey('photo-viewer-fit'),
              icon: _zoom < .99
                  ? Icons.fullscreen_rounded
                  : Icons.fit_screen_rounded,
              tooltip: _zoom < .99 ? '铺满屏幕' : '查看全图',
              onPressed: () => _moveTo(_index, zoom: _zoom < .99 ? 1 : _fit),
            ),
          ]),
        ),
        const Spacer(),
        if (!compact)
          Padding(
            padding: const EdgeInsets.fromLTRB(22, 0, 18, 17),
            child:
                Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              SizedBox(
                  width: double.infinity,
                  child: Text(photo.title,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                          color: Colors.white,
                          fontSize: 27,
                          letterSpacing: -.8,
                          fontWeight: FontWeight.w700))),
              if (photo.caption.isNotEmpty) ...[
                const SizedBox(height: 4),
                Text(photo.caption,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                        color: Color(0xD9FFFFFF), fontSize: 14)),
              ],
            ]),
          ),
        SizedBox(
          height: 58,
          child: ListView.builder(
            controller: _film,
            padding: const EdgeInsets.symmetric(horizontal: 13),
            scrollDirection: Axis.horizontal,
            itemExtent: 54,
            itemCount: widget.photos.length,
            itemBuilder: (_, index) {
              final item = widget.photos[index];
              final selected = index == _index;
              return Padding(
                padding: const EdgeInsets.symmetric(horizontal: 3),
                child: GlassControl(
                  key: ValueKey('photo-viewer-film-$index'),
                  semanticLabel: '第 ${index + 1} 张，${item.title}',
                  radius: 13,
                  selected: selected,
                  onPressed: () => _moveTo(index),
                  child: Container(
                    padding: EdgeInsets.all(selected ? 3.0 : 1.5),
                    decoration: BoxDecoration(
                      color: selected ? Colors.white : Colors.transparent,
                      borderRadius: BorderRadius.circular(13),
                    ),
                    child: ClipRRect(
                        borderRadius: BorderRadius.circular(10),
                        child: _image(item.preview ?? item.image)),
                  ),
                ),
              );
            },
          ),
        ),
      ]),
    );
  }

  Widget _viewer(BuildContext context, double p) {
    final controls = widget.controlsBuilder;
    final backdrop = _media(context, p);
    final content = Stack(fit: StackFit.expand, children: [
      Semantics(
        label: widget.photos[_index].title,
        onIncrease: _index + 1 < widget.photos.length
            ? () => _moveTo(_index + 1)
            : null,
        onDecrease: _index > 0 ? () => _moveTo(_index - 1) : null,
        child: _gestures(),
      ),
      if (!_clean)
        Opacity(
          opacity: ((p - .55) / .45).clamp(0.0, 1.0),
          child: controls == null
              ? _chrome()
              : controls(
                  context,
                  PhotoControls._(
                    _index,
                    widget.photos.length,
                    widget.photos[_index],
                    _zoom < .99,
                    _close,
                    () => _moveTo(_index, zoom: _zoom < .99 ? 1 : _fit),
                    (index) => _moveTo(index),
                  )),
        ),
    ]);
    if (controls != null) {
      return Stack(fit: StackFit.expand, children: [backdrop, content]);
    }
    return GlassScene(
      theme: const GlassControlTheme(
          tint: Color(0x4D142030),
          foreground: Colors.white,
          sampleScale: .6,
          refraction: .65),
      backdrop: backdrop,
      child: content,
    );
  }

  @override
  Widget build(BuildContext context) =>
      LayoutBuilder(builder: (_, constraints) {
        _size = constraints.biggest;
        return AnimatedBuilder(
          animation: _route,
          builder: (context, _) {
            final p = _route.position.clamp(0.0, 1.0);
            final open = _route.targetLevel == 1;
            return Stack(key: _root, fit: StackFit.expand, children: [
              ExcludeSemantics(
                excluding: open,
                child: IgnorePointer(
                  ignoring: open,
                  child: ExcludeFocus(
                    excluding: open,
                    child: Opacity(
                      opacity: p >= 1 ? 0 : 1,
                      child: widget.catalogBuilder(context,
                          PhotoCatalog._(_thumbnail, widget.photos, _open)),
                    ),
                  ),
                ),
              ),
              if (p > 0 || open)
                IgnorePointer(
                  ignoring: !open,
                  child: _viewer(context, p),
                ),
            ]);
          },
        );
      });
}
