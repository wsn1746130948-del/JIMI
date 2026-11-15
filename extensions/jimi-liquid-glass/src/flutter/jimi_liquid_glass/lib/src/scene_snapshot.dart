// 维护说明（职责与约束）
// 过渡用截图资源的获取、复用和释放；截图只是短时呈现层，业务内容仍由真实页面持有。
// 异步获取完成后需检查目标仍有效；被替换、过期或离开页面的图像必须及时 dispose。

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
  const SceneSnapshot({
    super.key,
    required this.frozen,
    required this.child,
    this.backdrop,
  });
  final bool frozen;
  final Widget child;
  final SceneSnapshotBackdrop? backdrop;

  @override
  State<SceneSnapshot> createState() => SceneSnapshotState();
}

class SceneSnapshotState extends State<SceneSnapshot> {
  final _origin = GlobalKey();
  late final _controller = SnapshotController(allowSnapshotting: _freeze);
  late final _painter = _ScenePainter(widget.backdrop);
  bool get _freeze => widget.frozen && !kIsWeb;

  @visibleForTesting
  int get debugCaptures => _painter.captures;
  @visibleForTesting
  bool get debugFrozen => _controller.allowSnapshotting;

  /// A shared avatar changed which layer paints it. Capture the new endpoint
  /// visibility once even if the surrounding scene was already frozen.
  void invalidate() {
    if (_controller.allowSnapshotting) _controller.clear();
  }

  @override
  void didUpdateWidget(SceneSnapshot oldWidget) {
    super.didUpdateWidget(oldWidget);
    // 背景借用者不拥有图像：切换生产者/恢复实时绘制时先清引用，由 SnapshotController 释放资源。
    if (oldWidget.backdrop != widget.backdrop) {
      oldWidget.backdrop?._clear();
      _painter.backdrop = widget.backdrop;
    }
    if (!_freeze) widget.backdrop?._clear();
    _controller.allowSnapshotting = _freeze;
  }

  @override
  Widget build(BuildContext context) => TickerMode(
    // 冻结仅抑制真实子树动画，子树仍挂载；不经 Python/CPU 回读，不在每一动画帧重复截图。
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
    widget.backdrop?._clear();
    _controller.dispose();
    _painter.dispose();
    super.dispose();
  }
}

class _ScenePainter extends SnapshotPainter {
  _ScenePainter(this.backdrop);
  SceneSnapshotBackdrop? backdrop;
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
    backdrop?._clear();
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
    // 同一 GPU 图像可被多帧复用；只计新的捕获身份，不把绘制次数误报为截图次数。
    backdrop?._set(image, sourceSize);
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

/// Borrow an already captured background without mounting it a second time or
/// reading pixels back to the CPU. The producer must paint before the consumer;
/// SnapshotWidget remains the sole owner of the image and its lifetime.
class SceneSnapshotBackdrop {
  // 只借用 SnapshotWidget 所有的图像；消费端不得 dispose，否则会破坏生产端仍在使用的纹理。
  ui.Image? _image;
  Size _sourceSize = Size.zero;

  void _set(ui.Image image, Size sourceSize) {
    _image = image;
    _sourceSize = sourceSize;
  }

  void _clear() {
    _image = null;
    _sourceSize = Size.zero;
  }
}

/// Include the wallpaper inside a foreground capture so its backdrop filters
/// see the same pixels as the live page. This is painted only for that capture,
/// not on every frame of the route animation.
class SceneSnapshotBackdropView extends LeafRenderObjectWidget {
  const SceneSnapshotBackdropView({
    super.key,
    required this.backdrop,
    required this.enabled,
  });
  final SceneSnapshotBackdrop backdrop;
  final bool enabled;

  @override
  RenderObject createRenderObject(BuildContext context) =>
      _SnapshotBackdropRenderBox(backdrop, enabled);

  @override
  void updateRenderObject(
    BuildContext context,
    covariant _SnapshotBackdropRenderBox renderObject,
  ) {
    renderObject
      ..backdrop = backdrop
      ..enabled = enabled
      ..markNeedsPaint();
  }
}

class _SnapshotBackdropRenderBox extends RenderBox {
  _SnapshotBackdropRenderBox(this.backdrop, this.enabled);
  SceneSnapshotBackdrop backdrop;
  bool enabled;
  final _paint = Paint()..filterQuality = FilterQuality.medium;

  @override
  void performLayout() => size = constraints.biggest;

  @override
  void paint(PaintingContext context, Offset offset) {
    final image = backdrop._image;
    if (!enabled || image == null || size.isEmpty) return;
    context.canvas.drawImageRect(
      image,
      Offset.zero & backdrop._sourceSize,
      offset & size,
      _paint,
    );
  }
}

/// Local notification; no Python round-trip is required to reveal an underlay
/// at the start of a return or stop painting it when the next page covers it.
class SceneMotionNotification extends Notification {
  const SceneMotionNotification({required this.covered});
  final bool covered;
}
