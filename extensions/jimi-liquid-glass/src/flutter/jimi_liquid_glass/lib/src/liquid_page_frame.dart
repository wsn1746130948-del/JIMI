import 'dart:math' as math;
import 'dart:ui' as ui;
import 'package:flet/flet.dart';
import 'package:flutter/physics.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/widgets.dart';
import 'liquid_motion_budget.dart';
import 'liquid_refresh_budget.dart';
import 'liquid_surface.dart';
import 'scene_snapshot.dart';

class LiquidPageFrameControl extends StatelessWidget {
  const LiquidPageFrameControl({super.key, required this.control});
  final Control control;

  @override
  Widget build(BuildContext context) => LayoutControl(
    control: control,
    child: NativeLiquidPageFrame(
      opened: control.getBool('opened', true)!,
      animateEntry: control.getBool('animate_entry', true)!,
      source: EdgeInsets.fromLTRB(
        control.getDouble('source_left', 0)!,
        control.getDouble('source_top', 0)!,
        control.getDouble('source_right', 0)!,
        control.getDouble('source_bottom', 0)!,
      ),
      radius: control.getDouble('source_radius', 24)!,
      color:
          HexColor.fromString(null, control.getString('bgcolor')) ??
          const Color(0xfffafafa),
      dark: control.getBool('dark', false)!,
      onSettled: (opened) =>
          control.triggerEvent('settled', {'opened': opened}),
      child: control.buildWidget('content') ?? const SizedBox.shrink(),
    ),
  );
}

/// Only paint geometry changes during motion. The full-size child is laid out
/// once per viewport/content change, not once per animation frame.
class NativeLiquidPageFrame extends StatefulWidget {
  const NativeLiquidPageFrame({
    super.key,
    required this.child,
    required this.source,
    required this.color,
    required this.onSettled,
    this.opened = true,
    this.animateEntry = true,
    this.radius = 24,
    this.dark = false,
  });
  final Widget child;
  final EdgeInsets source;
  final Color color;
  final ValueChanged<bool> onSettled;
  final bool opened, animateEntry, dark;
  final double radius;

  @override
  State<NativeLiquidPageFrame> createState() => NativeLiquidPageFrameState();
}

class NativeLiquidPageFrameState extends State<NativeLiquidPageFrame>
    with SingleTickerProviderStateMixin {
  late final AnimationController _motion = AnimationController.unbounded(
    vsync: this,
    value: widget.animateEntry ? 0 : (widget.opened ? 1 : 0),
  );
  final _budget = LiquidMotionBudget();
  int _generation = 0;
  bool _reduceMotion = false;
  bool _retired = false;
  late bool _snapshotting = widget.animateEntry || !widget.opened;

  double get debugProgress => _motion.value;
  bool get debugAnimating => _motion.isAnimating;
  bool get debugSnapshotting => _snapshotting;

  @override
  void initState() {
    super.initState();
    LiquidRefreshBudget.acquire();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _retarget();
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _reduceMotion = MediaQuery.maybeOf(context)?.disableAnimations ?? false;
  }

  @override
  void didUpdateWidget(NativeLiquidPageFrame oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.opened != widget.opened) _retarget();
  }

  Future<void> _retarget() async {
    final generation = ++_generation;
    final opened = widget.opened;
    final target = opened ? 1.0 : 0.0;
    final velocity = _motion.velocity;
    setState(() {
      _snapshotting = true;
      _retired = false;
    });
    const SceneMotionNotification(covered: false).dispatch(context);
    _budget.setActive(true);
    try {
      if (_reduceMotion || (_motion.value - target).abs() < 0.00001) {
        _motion.value = target;
      } else if (!opened) {
        // Match 0.5.5's bounded return: no long spring tail hanging in the card.
        // The client still paints the full-size cached page through the morph.
        await _motion
            .animateTo(
              target,
              duration: const Duration(milliseconds: 380),
              curve: Curves.easeInOutCubic,
            )
            .orCancel;
      } else {
        await _motion
            .animateWith(
              SpringSimulation(
                SpringDescription.withDampingRatio(
                  mass: 1,
                  stiffness: 900,
                  ratio: 1,
                ),
                _motion.value,
                target,
                velocity,
                tolerance: const Tolerance(distance: 0.0005, velocity: 0.01),
              ),
            )
            .orCancel;
      }
      if (!mounted || generation != _generation) return;
      _motion.value = target;
      _budget.setActive(false);
      // The Python settled round-trip can be arbitrarily delayed. Never leave
      // the miniature painted at the source card while waiting for removal.
      setState(() {
        _snapshotting = false;
        _retired = !opened;
      });
      SceneMotionNotification(covered: opened).dispatch(context);
      // Hand over only after the live page has painted at its final size.
      // Background results may now update without competing with the spring.
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && generation == _generation) widget.onSettled(opened);
      });
      WidgetsBinding.instance.ensureVisualUpdate();
    } on TickerCanceled {
      // The new target owns the same clock and its performance lease.
    }
  }

  @override
  void dispose() {
    ++_generation;
    _motion.dispose();
    _budget.dispose();
    LiquidRefreshBudget.release();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => _PagePaint(
    motion: _motion,
    source: widget.source,
    radius: widget.radius,
    color: widget.color,
    dark: widget.dark,
    retired: _retired,
    closing: !widget.opened,
    child: SceneSnapshot(
      frozen: _snapshotting,
      child: LiquidMotionScope(
        motion: const AlwaysStoppedAnimation<double>(1),
        child: ColoredBox(color: widget.color, child: widget.child),
      ),
    ),
  );
}

class _PagePaint extends SingleChildRenderObjectWidget {
  const _PagePaint({
    required this.motion,
    required this.source,
    required this.radius,
    required this.color,
    required this.dark,
    required this.retired,
    required this.closing,
    required super.child,
  });
  final Animation<double> motion;
  final EdgeInsets source;
  final double radius;
  final Color color;
  final bool dark;
  final bool retired;
  final bool closing;

  @override
  RenderLiquidPageFrame createRenderObject(BuildContext context) =>
      RenderLiquidPageFrame(
        motion,
        source,
        radius,
        color,
        dark,
        retired,
        closing,
      );

  @override
  void updateRenderObject(BuildContext context, RenderLiquidPageFrame render) {
    render.update(source, radius, color, dark, retired, closing);
  }
}

class RenderLiquidPageFrame extends RenderProxyBox {
  RenderLiquidPageFrame(
    this.motion,
    this.source,
    this.radius,
    this.color,
    this.dark,
    this.retired,
    this.closing,
  );
  final Animation<double> motion;
  EdgeInsets source;
  double radius;
  Color color;
  bool dark;
  bool retired;
  bool closing;
  int debugLayoutCount = 0;
  final _clip = LayerHandle<ClipRRectLayer>();
  final _transform = LayerHandle<TransformLayer>();
  final _returnOpacity = LayerHandle<OpacityLayer>();
  final _returnBlur = LayerHandle<ImageFilterLayer>();

  void update(
    EdgeInsets next,
    double nextRadius,
    Color nextColor,
    bool nextDark,
    bool nextRetired,
    bool nextClosing,
  ) {
    if (source == next &&
        radius == nextRadius &&
        color == nextColor &&
        dark == nextDark &&
        retired == nextRetired &&
        closing == nextClosing)
      return;
    source = next;
    radius = nextRadius;
    color = nextColor;
    dark = nextDark;
    retired = nextRetired;
    closing = nextClosing;
    markNeedsPaint();
    markNeedsSemanticsUpdate();
  }

  @override
  void attach(PipelineOwner owner) {
    super.attach(owner);
    motion.addListener(_tick);
  }

  void _tick() {
    markNeedsPaint();
    markNeedsSemanticsUpdate();
  }

  @override
  void detach() {
    motion.removeListener(_tick);
    super.detach();
  }

  @override
  void dispose() {
    _clip.layer = null;
    _transform.layer = null;
    _returnOpacity.layer = null;
    _returnBlur.layer = null;
    super.dispose();
  }

  @override
  void performLayout() {
    debugLayoutCount++;
    size = constraints.biggest;
    child?.layout(BoxConstraints.tight(size));
  }

  double get progress => motion.value.clamp(0.0, 1.0);

  static double _smooth(double value) {
    final t = value.clamp(0.0, 1.0);
    return t * t * (3 - 2 * t);
  }

  // Only the return's final approach changes the contents. Geometry, blur,
  // veil and handover use the same client clock; no delayed Python patches.
  double get returnVeil => closing ? _smooth((.42 - progress) / .26) : 0;
  double get returnBlur => returnVeil * 7;
  double get returnHandover => closing ? _smooth((.20 - progress) / .20) : 0;

  Rect get sourceRect {
    final left = (size.width * source.left).clamp(
      0.0,
      math.max(0.0, size.width - 1),
    );
    final top = (size.height * source.top).clamp(
      0.0,
      math.max(0.0, size.height - 1),
    );
    return Rect.fromLTRB(
      left.toDouble(),
      top.toDouble(),
      math
          .max(left + 1, size.width * (1 - source.right))
          .clamp(left, size.width)
          .toDouble(),
      math
          .max(top + 1, size.height * (1 - source.bottom))
          .clamp(top, size.height)
          .toDouble(),
    );
  }

  Rect get frame => Rect.lerp(sourceRect, Offset.zero & size, progress)!;
  Matrix4 get pageTransform {
    final start = math.min(
      sourceRect.width / math.max(1, size.width),
      sourceRect.height / math.max(1, size.height),
    );
    final scale = start + (1 - start) * progress;
    return Matrix4.identity()
      ..translateByDouble(
        frame.center.dx - size.width * scale / 2,
        frame.center.dy - size.height * scale / 2,
        0,
        1,
      )
      ..scaleByDouble(scale, scale, 1, 1);
  }

  @override
  bool get alwaysNeedsCompositing => true;

  @override
  void paint(PaintingContext context, Offset offset) {
    if (size.isEmpty || retired) return;
    context.canvas.drawRect(
      offset & size,
      Paint()
        ..color = const Color(
          0xff152033,
        ).withValues(alpha: progress * (dark ? 0.12 : 0.055)),
    );
    final bounds = RRect.fromRectAndRadius(
      frame,
      Radius.circular(radius * (1 - progress)),
    );
    _clip.layer = context.pushClipRRect(true, offset, frame, bounds, (
      ctx,
      origin,
    ) {
      final alpha = ((1 - returnHandover) * 255).round();
      if (alpha == 0) return;
      void paintFrame(PaintingContext frameContext, Offset frameOffset) {
        frameContext.canvas.drawRect(
          frame.shift(frameOffset),
          Paint()..color = color,
        );
        void paintContents(
          PaintingContext contentsContext,
          Offset contentsOffset,
        ) {
          if (child == null) return;
          _transform.layer = contentsContext.pushTransform(
            true,
            contentsOffset,
            pageTransform,
            (inner, childOffset) => inner.paintChild(child!, childOffset),
            oldLayer: _transform.layer,
          );
        }

        final blur = returnBlur;
        if (returnVeil >= 1) {
          // Fully covered contents cannot contribute pixels. Avoid paying for
          // the strongest blur during the final source-card handover.
          _returnBlur.layer = null;
        } else if (blur > .01) {
          final layer = _returnBlur.layer ??= ImageFilterLayer();
          layer.imageFilter = ui.ImageFilter.blur(
            sigmaX: blur,
            sigmaY: blur,
            tileMode: ui.TileMode.decal,
          );
          frameContext.pushLayer(
            layer,
            paintContents,
            frameOffset,
            childPaintBounds: frame.shift(frameOffset),
          );
        } else {
          _returnBlur.layer = null;
          paintContents(frameContext, frameOffset);
        }
        // A gradually denser theme-colored veil covers outgoing text before
        // the actual retained source card becomes visible through the frame.
        if (returnVeil > 0) {
          frameContext.canvas.drawRect(
            frame.shift(frameOffset),
            Paint()..color = color.withValues(alpha: returnVeil),
          );
        }
      }

      if (alpha < 255) {
        _returnOpacity.layer = ctx.pushOpacity(
          origin,
          alpha,
          paintFrame,
          oldLayer: _returnOpacity.layer,
        );
      } else {
        _returnOpacity.layer = null;
        paintFrame(ctx, origin);
      }
    }, oldLayer: _clip.layer);
  }

  @override
  bool hitTest(BoxHitTestResult result, {required Offset position}) {
    // Block taps into the underlying page even while the new frame is tiny.
    if (retired || !size.contains(position)) return false;
    if (progress > 0.999 && child != null) {
      result.addWithPaintTransform(
        transform: pageTransform,
        position: position,
        hitTest: (r, p) => child!.hitTest(r, position: p),
      );
    }
    result.add(BoxHitTestEntry(this, position));
    return true;
  }

  @override
  void visitChildrenForSemantics(RenderObjectVisitor visitor) {
    if (!retired) super.visitChildrenForSemantics(visitor);
  }

  @override
  void applyPaintTransform(RenderBox child, Matrix4 transform) =>
      transform.multiply(pageTransform);
}
