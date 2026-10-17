import 'package:flet/flet.dart';
import 'package:flutter/physics.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/widgets.dart';

import 'advanced_motion.dart';
import 'liquid_motion_budget.dart';
import 'liquid_surface.dart';

class PrimaryPagesControl extends StatelessWidget {
  const PrimaryPagesControl({super.key, required this.control});
  final Control control;

  @override
  Widget build(BuildContext context) {
    final pages = control.children('controls');
    return LayoutControl(
      control: control,
      child: NativePrimaryPages(
        selectedIndex: control.getInt('selected_index', 0)!,
        animate: control.getBool('animate', true)!,
        advancedMaterial: control.getBool('advanced_material', false)!,
        onSettled: (index) => control.triggerEvent('settled', {'index': index}),
        children: [
          for (final page in pages)
            KeyedSubtree(
              key: ValueKey(page.id),
              child: ControlWidget(control: page),
            ),
        ],
      ),
    );
  }
}

/// A single continuous track owns all primary-page positions. Adjacent pages
/// share one boundary, so rapid retargets cannot cross-fade glass or queue a
/// third canvas over the current two. Hidden pages keep their scroll state.
class NativePrimaryPages extends StatefulWidget {
  const NativePrimaryPages({
    super.key,
    required this.children,
    required this.onSettled,
    this.selectedIndex = 0,
    this.animate = true,
    this.advancedMaterial = false,
  });
  final List<Widget> children;
  final ValueChanged<int> onSettled;
  final int selectedIndex;
  final bool animate, advancedMaterial;

  @override
  State<NativePrimaryPages> createState() => NativePrimaryPagesState();
}

class NativePrimaryPagesState extends State<NativePrimaryPages>
    with SingleTickerProviderStateMixin {
  late final AnimationController _position = AnimationController.unbounded(
    vsync: this,
    value: _target.toDouble(),
  );
  final _budget = LiquidMotionBudget();
  bool _reduceMotion = false;
  int _generation = 0;
  late Set<int> _visible = {_target};
  int get _target => widget.children.isEmpty
      ? 0
      : widget.selectedIndex.clamp(0, widget.children.length - 1);
  double get debugPosition => _position.value;
  double get debugVelocity => _position.velocity;
  bool get debugAnimating => _position.isAnimating;

  @override
  void initState() {
    super.initState();
    _position.addListener(_visibility);
  }

  void _visibility() {
    final low = _position.value.floor();
    final high = _position.value.ceil();
    final next = {
      low,
      high,
    }.where((i) => i >= 0 && i < widget.children.length).toSet();
    if (next.length == _visible.length && next.containsAll(_visible)) return;
    setState(() => _visible = next);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final reduced = MediaQuery.maybeOf(context)?.disableAnimations ?? false;
    if (reduced && !_reduceMotion && _position.isAnimating) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _retarget();
      });
    }
    _reduceMotion = reduced;
  }

  @override
  void didUpdateWidget(NativePrimaryPages oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.selectedIndex != widget.selectedIndex ||
        oldWidget.children.length != widget.children.length ||
        oldWidget.animate != widget.animate ||
        oldWidget.advancedMaterial != widget.advancedMaterial)
      _retarget();
  }

  Future<void> _retarget() async {
    final serial = ++_generation;
    final target = _target;
    final velocity = _position.velocity;
    _budget.setActive(true);
    try {
      if (_reduceMotion || !widget.animate || !widget.advancedMaterial) {
        _position.value = target.toDouble();
      } else {
        await _position
            .animateWith(
              SpringSimulation(
                AdvancedMotion.restrained,
                _position.value,
                target.toDouble(),
                velocity,
                tolerance: const Tolerance(distance: .0005, velocity: .01),
              ),
            )
            .orCancel;
      }
      if (!mounted || serial != _generation) return;
      _position.value = target.toDouble();
      _budget.setActive(false);
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && serial == _generation) widget.onSettled(target);
      });
      WidgetsBinding.instance.ensureVisualUpdate();
    } on TickerCanceled {
      // Latest target owns the retained controller, velocity and budget.
    }
  }

  @override
  Widget build(BuildContext context) => LiquidMotionScope(
    motion: _position,
    child: _PrimaryTrack(
      position: _position,
      selectedIndex: _target,
      children: [
        for (var i = 0; i < widget.children.length; i++)
          TickerMode(enabled: _visible.contains(i), child: widget.children[i]),
      ],
    ),
  );

  @override
  void dispose() {
    ++_generation;
    _position.removeListener(_visibility);
    _position.dispose();
    _budget.dispose();
    super.dispose();
  }
}

class _PrimaryData extends ContainerBoxParentData<RenderBox> {}

class _PrimaryTrack extends MultiChildRenderObjectWidget {
  const _PrimaryTrack({
    required this.position,
    required this.selectedIndex,
    required super.children,
  });
  final Animation<double> position;
  final int selectedIndex;

  @override
  RenderPrimaryTrack createRenderObject(BuildContext context) =>
      RenderPrimaryTrack(position, selectedIndex);

  @override
  void updateRenderObject(BuildContext context, RenderPrimaryTrack render) {
    render.selectedIndex = selectedIndex;
    render.markNeedsSemanticsUpdate();
  }
}

class RenderPrimaryTrack extends RenderBox
    with
        ContainerRenderObjectMixin<RenderBox, _PrimaryData>,
        RenderBoxContainerDefaultsMixin<RenderBox, _PrimaryData> {
  RenderPrimaryTrack(this.position, this.selectedIndex);
  final Animation<double> position;
  int selectedIndex;
  int debugLayoutCount = 0;
  final _clip = LayerHandle<ClipRectLayer>();

  @override
  void setupParentData(RenderBox child) {
    if (child.parentData is! _PrimaryData) child.parentData = _PrimaryData();
  }

  @override
  void attach(PipelineOwner owner) {
    super.attach(owner);
    position.addListener(markNeedsPaint);
  }

  @override
  void detach() {
    position.removeListener(markNeedsPaint);
    super.detach();
  }

  @override
  void performLayout() {
    debugLayoutCount++;
    size = constraints.biggest;
    RenderBox? child = firstChild;
    while (child != null) {
      child.layout(BoxConstraints.tight(size));
      child = childAfter(child);
    }
  }

  double get _boundedPosition =>
      childCount == 0 ? 0 : position.value.clamp(0, childCount - 1).toDouble();
  Offset _offset(int index) =>
      Offset((index - _boundedPosition) * size.width, 0);

  @override
  bool get alwaysNeedsCompositing => true;

  @override
  void paint(PaintingContext context, Offset offset) {
    _clip.layer = context.pushClipRect(true, offset, Offset.zero & size, (
      ctx,
      origin,
    ) {
      RenderBox? child = firstChild;
      var index = 0;
      while (child != null) {
        final delta = _offset(index);
        if (delta.dx < size.width && delta.dx + size.width > 0) {
          ctx.paintChild(child, origin + delta);
        }
        child = childAfter(child);
        index++;
      }
    }, oldLayer: _clip.layer);
  }

  @override
  bool hitTestChildren(BoxHitTestResult result, {required Offset position}) {
    RenderBox? child = firstChild;
    var index = 0;
    while (child != null) {
      if (index == selectedIndex) {
        final candidate = child;
        return result.addWithPaintOffset(
          offset: _offset(index),
          position: position,
          hitTest: (r, p) => candidate.hitTest(r, position: p),
        );
      }
      child = childAfter(child);
      index++;
    }
    return false;
  }

  @override
  void visitChildrenForSemantics(RenderObjectVisitor visitor) {
    RenderBox? child = firstChild;
    var index = 0;
    while (child != null) {
      if (index == selectedIndex) visitor(child);
      child = childAfter(child);
      index++;
    }
  }

  @override
  void applyPaintTransform(RenderBox child, Matrix4 transform) {
    RenderBox? candidate = firstChild;
    var index = 0;
    while (candidate != null && candidate != child) {
      candidate = childAfter(candidate);
      index++;
    }
    transform.translateByDouble(_offset(index).dx, 0, 0, 1);
  }

  @override
  void dispose() {
    _clip.layer = null;
    super.dispose();
  }
}
