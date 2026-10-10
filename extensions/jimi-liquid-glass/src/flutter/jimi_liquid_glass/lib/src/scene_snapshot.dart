import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/widgets.dart';

/// A backdrop shader uses screen coordinates during normal painting, but a
/// snapshot is rendered into its own texture starting at (0, 0).
class SnapshotSpace extends InheritedWidget {
  const SnapshotSpace({super.key, required this.origin, required super.child});
  final GlobalKey? origin;

  static GlobalKey? of(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<SnapshotSpace>()?.origin;

  @override
  bool updateShouldNotify(SnapshotSpace oldWidget) =>
      origin != oldWidget.origin;
}

/// Keep the real subtree mounted while a short route animation uses its GPU
/// texture. No readback to CPU/Python, no per-frame captures, no reduced DPR.
/// The controller releases its texture as soon as the scene becomes live again.
class SceneSnapshot extends StatefulWidget {
  const SceneSnapshot({super.key, required this.frozen, required this.child});
  final bool frozen;
  final Widget child;

  @override
  State<SceneSnapshot> createState() => SceneSnapshotState();
}

class SceneSnapshotState extends State<SceneSnapshot> {
  final _origin = GlobalKey();
  late final _controller = SnapshotController(allowSnapshotting: _freeze);
  final _painter = _ScenePainter();
  bool get _freeze => widget.frozen && !kIsWeb;

  @visibleForTesting
  int get debugCaptures => _painter.captures;
  @visibleForTesting
  bool get debugFrozen => _controller.allowSnapshotting;

  @override
  void didUpdateWidget(SceneSnapshot oldWidget) {
    super.didUpdateWidget(oldWidget);
    _controller.allowSnapshotting = _freeze;
  }

  @override
  Widget build(BuildContext context) => TickerMode(
    enabled: !widget.frozen,
    child: SnapshotSpace(
      origin: _freeze ? _origin : SnapshotSpace.of(context),
      child: RepaintBoundary(
        key: _origin,
        child: SnapshotWidget(
          controller: _controller,
          mode: SnapshotMode.permissive,
          autoresize: true,
          painter: _painter,
          child: widget.child,
        ),
      ),
    ),
  );

  @override
  void dispose() {
    _controller.dispose();
    _painter.dispose();
    super.dispose();
  }
}

class _ScenePainter extends SnapshotPainter {
  int captures = 0;
  int? _image;
  final _paint = Paint()..filterQuality = FilterQuality.medium;

  @override
  void paint(
    PaintingContext context,
    Offset offset,
    Size size,
    PaintingContextCallback painter,
  ) {
    _image = null;
    painter(context, offset);
  }

  @override
  void paintSnapshot(
    PaintingContext context,
    Offset offset,
    Size size,
    ui.Image image,
    Size sourceSize,
    double pixelRatio,
  ) {
    final identity = identityHashCode(image);
    if (_image != identity) {
      captures++;
      _image = identity;
    }
    context.canvas.drawImageRect(
      image,
      Offset.zero & sourceSize,
      offset & size,
      _paint,
    );
  }

  @override
  bool shouldRepaint(covariant _ScenePainter oldPainter) => false;
}

/// Local notification; no Python round-trip is required to reveal an underlay
/// at the start of a return or stop painting it when the next page covers it.
class SceneMotionNotification extends Notification {
  const SceneMotionNotification({required this.covered});
  final bool covered;
}
