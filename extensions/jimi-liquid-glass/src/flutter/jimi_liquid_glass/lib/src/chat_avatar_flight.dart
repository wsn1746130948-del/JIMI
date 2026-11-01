import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flet/flet.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/widgets.dart';
import 'scene_snapshot.dart';

class ChatAvatarAnchorControl extends StatelessWidget {
  const ChatAvatarAnchorControl({super.key, required this.control});
  final Control control;

  @override
  Widget build(BuildContext context) => LayoutControl(
    control: control,
    child: ChatAvatarAnchor(
      flightId: control.getString('flight_id', '')!,
      destination: control.getBool('destination', false)!,
      child: control.buildWidget('content') ?? const SizedBox.shrink(),
    ),
  );
}

class ChatAvatarScope extends InheritedWidget {
  const ChatAvatarScope({
    super.key,
    required this.registry,
    required super.child,
  });
  final ChatAvatarRegistry registry;
  static ChatAvatarRegistry? of(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<ChatAvatarScope>()?.registry;
  @override
  bool updateShouldNotify(ChatAvatarScope old) => registry != old.registry;
}

class ChatAvatarScene extends InheritedWidget {
  const ChatAvatarScene({
    super.key,
    required this.id,
    required this.previous,
    required super.child,
  });
  final int id;
  final int? previous;
  static ChatAvatarScene? of(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<ChatAvatarScene>();
  @override
  bool updateShouldNotify(ChatAvatarScene old) =>
      old.id != id || old.previous != previous;
}

class ChatAvatarAnchor extends SingleChildRenderObjectWidget {
  const ChatAvatarAnchor({
    super.key,
    required this.flightId,
    required this.destination,
    required super.child,
  });
  final String flightId;
  final bool destination;

  @override
  RenderObject createRenderObject(BuildContext context) => _AvatarAnchor(
    ChatAvatarScope.of(context),
    ChatAvatarScene.of(context)?.id,
    flightId,
    destination,
    context,
  );

  @override
  void updateRenderObject(
    BuildContext context,
    covariant _AvatarAnchor renderObject,
  ) => renderObject.update(
    ChatAvatarScope.of(context),
    ChatAvatarScene.of(context)?.id,
    flightId,
    destination,
  );
}

class _AvatarAnchor extends RenderRepaintBoundary {
  _AvatarAnchor(
    this.registry,
    this.scene,
    this.id,
    this.destination,
    this.context,
  );
  ChatAvatarRegistry? registry;
  int? scene;
  String id;
  bool destination;
  final BuildContext context;

  void update(ChatAvatarRegistry? value, int? sceneId, String key, bool dest) {
    if (registry == value &&
        scene == sceneId &&
        id == key &&
        destination == dest)
      return;
    if (attached) registry?._remove(this);
    registry = value;
    scene = sceneId;
    id = key;
    destination = dest;
    if (attached) registry?._add(this);
    markNeedsPaint();
  }

  @override
  void attach(PipelineOwner owner) {
    super.attach(owner);
    registry?._add(this);
  }

  @override
  void detach() {
    registry?._remove(this);
    super.detach();
  }

  @override
  void paint(PaintingContext context, Offset offset) {
    if (registry?._isMasked(this) == true) return;
    super.paint(context, offset);
  }

  ui.Image? capture(double devicePixelRatio) {
    final visual = layer;
    if (visual is! OffsetLayer || visual.firstChild == null) return null;
    return visual.toImageSync(Offset.zero & size, pixelRatio: devicePixelRatio);
  }

  RenderObject? get sceneRoot {
    RenderObject? root;
    context.visitAncestorElements((element) {
      if (element.widget is ChatAvatarScope) return false;
      if (element is StatefulElement && element.state is SceneSnapshotState) {
        root = element.findRenderObject();
      }
      return true;
    });
    return root;
  }

  void invalidate() {
    markNeedsPaint();
    // An ancestor's frozen GPU texture can still contain the old avatar even
    // after its child stops painting. Re-capture only on handover, never per tick.
    context.visitAncestorElements((element) {
      if (element is StatefulElement && element.state is SceneSnapshotState) {
        (element.state as SceneSnapshotState).invalidate();
      }
      return true;
    });
  }
}

class ChatAvatarRegistry {
  final _anchors = <String, Set<_AvatarAnchor>>{};
  final _masked = <String, ({int source, int header})>{};
  bool _isMasked(_AvatarAnchor anchor) {
    final pair = _masked[anchor.id];
    return pair != null &&
        (anchor.destination ? pair.header : pair.source) == anchor.scene;
  }

  void _add(_AvatarAnchor anchor) =>
      (_anchors[anchor.id] ??= <_AvatarAnchor>{}).add(anchor);
  void _remove(_AvatarAnchor anchor) {
    final entries = _anchors[anchor.id];
    entries?.remove(anchor);
    if (entries?.isEmpty ?? false) _anchors.remove(anchor.id);
  }

  void _mask(String id, ({int source, int header})? pair) {
    final affected = pair ?? _masked[id];
    if (affected == null) return;
    if (pair == null) {
      _masked.remove(id);
    } else {
      _masked[id] = pair;
    }
    for (final anchor in _anchors[id] ?? const <_AvatarAnchor>{}) {
      if (anchor.attached &&
          (anchor.destination ? affected.header : affected.source) ==
              anchor.scene)
        anchor.invalidate();
    }
  }

  ChatAvatarFlight? begin(
    String id, {
    required RenderBox frame,
    required RenderBox foreground,
    required Rect viewport,
    required ChatAvatarScene scene,
    required bool opening,
    required double devicePixelRatio,
  }) {
    if (_masked.containsKey(id) ||
        scene.previous == null ||
        !frame.hasSize ||
        !foreground.hasSize)
      return null;
    _AvatarAnchor? source, header;
    Rect? from, to;
    final entries = _anchors[id];
    if (entries == null) return null;
    for (final anchor in entries) {
      if (anchor.scene != (anchor.destination ? scene.id : scene.previous))
        continue;
      if (!anchor.attached || !anchor.hasSize || anchor.size.isEmpty) continue;
      final inside = _isDescendant(anchor, foreground);
      if (anchor.destination != inside) continue;
      // Transforming to the foreground's own space excludes the moving
      // page's current paint transform. The list can be a sibling scene.
      final rect = MatrixUtils.transformRect(
        anchor.getTransformTo(inside ? foreground : frame),
        Offset.zero & anchor.size,
      );
      if (!rect.isFinite || rect.isEmpty) continue;
      if (inside) {
        if (header != null) return null;
        header = anchor;
        to = rect.shift(viewport.topLeft);
      } else if ((Offset.zero & frame.size).contains(rect.center) &&
          _visibleInScrollView(anchor)) {
        if (source != null) return null;
        source = anchor;
        from = rect;
      }
    }
    if (from == null || to == null || source == null || header == null)
      return null;
    final visual = opening ? source : header;
    // Borrow the last painted layer, including a cached photo, initials or the
    // millennium frame. No file IO, codec lookup, or CPU pixel readback.
    final image = visual.capture(devicePixelRatio);
    if (image == null) return null;
    _mask(id, (source: scene.previous!, header: scene.id));
    return ChatAvatarFlight._(this, id, image, from, to, opening);
  }

  static bool _isDescendant(RenderObject child, RenderObject ancestor) {
    RenderObject? node = child;
    while (node != null && node != ancestor) {
      node = node.parent;
    }
    return node == ancestor;
  }

  static bool _visibleInScrollView(_AvatarAnchor anchor) {
    // A covered return scene is offstage until the next frame. Its *inner*
    // hidden tabs and clipped scroll rows are never valid landing targets.
    final scene = anchor.sceneRoot;
    RenderObject? node = anchor.parent;
    while (node != null && node != scene) {
      if ((node is RenderOffstage && node.offstage) ||
          (node is RenderOpacity && node.opacity == 0))
        return false;
      if (node is RenderAbstractViewport && node is RenderBox) {
        final center = MatrixUtils.transformPoint(
          anchor.getTransformTo(node),
          anchor.size.center(Offset.zero),
        );
        if (!node.paintBounds.contains(center)) return false;
      }
      node = node.parent;
    }
    return true;
  }
}

class _AvatarArc {
  const _AvatarArc(this.start, this.end, this.startProgress, this.opening);
  final Rect start, end;
  final double startProgress;
  final bool opening;

  Rect at(double progress) {
    final span = (opening ? 1.0 : 0.0) - startProgress;
    final t = span.abs() < .000001
        ? 1.0
        : ((progress - startProgress) / span).clamp(0.0, 1.0);
    // Horizontal alignment leads on entry. On return the avatar drops nearly
    // vertically first; the shape remains proportional to the actual span.
    final x = opening
        ? 1 - math.pow(1 - t, 2.3).toDouble()
        : math.pow(t, 3.2).toDouble();
    return Rect.fromCenter(
      center: Offset(
        ui.lerpDouble(start.center.dx, end.center.dx, x)!,
        ui.lerpDouble(start.center.dy, end.center.dy, t)!,
      ),
      width: ui.lerpDouble(start.width, end.width, t)!,
      height: ui.lerpDouble(start.height, end.height, t)!,
    );
  }
}

class _AvatarTravelSimulation extends Simulation {
  _AvatarTravelSimulation(this.start, this.velocity, this.opening);
  final double start, velocity;
  final bool opening;
  double get target => opening ? 1.0 : 0.0;
  // Continue along the incoming arc while its instantaneous velocity decays
  // to zero. The bounded braking distance cannot cross the endpoint.
  late final double brake = velocity.abs() < .001
      ? 0
      : math.min(
          .035,
          2 *
              (velocity > 0 ? 1 - start : start).clamp(0.0, 1.0) /
              velocity.abs(),
        );
  late final double turn = (start + velocity * brake / 2).clamp(0.0, 1.0);
  late final double travel = math.max(
    .001,
    .400 * math.sqrt((target - turn).abs()),
  );
  late final Curve curve = ChatAvatarTravel(opening: opening);
  @override
  double x(double time) {
    if (time < brake) return start + velocity * time * (1 - time / (2 * brake));
    final t = ((time - brake) / travel).clamp(0.0, 1.0);
    return ui.lerpDouble(turn, target, curve.transform(t))!;
  }

  @override
  double dx(double time) {
    if (time < brake) return velocity * (1 - time / brake);
    if (time <= brake || isDone(time)) return 0;
    const h = .00001;
    return (x(time + h) - x(time - h)) / (2 * h);
  }

  @override
  bool isDone(double time) => time >= brake + travel;
}

class ChatAvatarFlight {
  ChatAvatarFlight._(
    this._registry,
    this.id,
    this.image,
    this.from,
    this.to,
    bool opening,
  ) : _arc = opening
          ? _AvatarArc(from, to, 0, true)
          : _AvatarArc(to, from, 1, false);
  final ChatAvatarRegistry _registry;
  final String id;
  final ui.Image image;
  final Rect from, to;
  _AvatarArc _arc;
  _AvatarArc? _brakingArc;
  double _brake = 0;
  final _filter = Paint()..filterQuality = FilterQuality.medium;

  _AvatarArc _currentArc(AnimationController controller) {
    final elapsed = controller.lastElapsedDuration;
    return _brakingArc != null &&
            elapsed != null &&
            elapsed.inMicroseconds < _brake * Duration.microsecondsPerSecond
        ? _brakingArc!
        : _arc;
  }

  Rect at(AnimationController controller) =>
      _currentArc(controller).at(controller.value);

  Simulation travelTo(AnimationController controller, bool opening) {
    final incoming = _currentArc(controller);
    final simulation = _AvatarTravelSimulation(
      controller.value,
      controller.velocity,
      opening,
    );
    _brakingArc = incoming;
    _brake = simulation.brake;
    _arc = _AvatarArc(
      incoming.at(simulation.turn),
      opening ? to : from,
      simulation.turn,
      opening,
    );
    return simulation;
  }

  void dispose() {
    _registry._mask(id, null);
    image.dispose();
  }
}

class ChatAvatarPainter extends CustomPainter {
  ChatAvatarPainter(this.flight, this.progress) : super(repaint: progress);
  final ChatAvatarFlight flight;
  final AnimationController progress;
  @override
  void paint(Canvas canvas, Size size) => canvas.drawImageRect(
    flight.image,
    Rect.fromLTWH(
      0,
      0,
      flight.image.width.toDouble(),
      flight.image.height.toDouble(),
    ),
    flight.at(progress),
    flight._filter,
  );
  @override
  bool shouldRepaint(ChatAvatarPainter old) =>
      old.flight != flight || old.progress != progress;
}

// Monotone cubic interpolation of the first recorded gesture's vertical
// displacement. Samples determine timing only; the Flutter ticker continuously
// evaluates between them at the display's own refresh rate.
class ChatAvatarTravel extends Curve {
  const ChatAvatarTravel({required this.opening});
  final bool opening;
  static const _enter = [
    0.0,
    .066,
    .280,
    .552,
    .689,
    .796,
    .857,
    .916,
    .952,
    .976,
    .989,
    .998,
    1.0,
  ];
  static const _leave = [
    0.0,
    .182,
    .475,
    .666,
    .796,
    .874,
    .925,
    .958,
    .974,
    .987,
    .994,
    .997,
    1.0,
  ];
  static double _slope(List<double> values, int i) {
    if (i == 0 || i == values.length - 1) return 0;
    final before = values[i] - values[i - 1], after = values[i + 1] - values[i];
    return 2 * before * after / (before + after);
  }

  @override
  double transformInternal(double t) {
    final values = opening ? _enter : _leave;
    final index = t * (values.length - 1);
    final i = math.min(index.floor(), values.length - 2), u = index - i;
    final v = 1 - u;
    return (1 + 2 * u) * v * v * values[i] +
        u * v * v * _slope(values, i) +
        u * u * (3 - 2 * u) * values[i + 1] -
        u * u * v * _slope(values, i + 1);
  }
}
