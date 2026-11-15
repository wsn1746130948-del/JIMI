// 维护说明（职责与约束）
// 三个主页面的保留与切换宿主，复用页面状态并安排过渡期间的显示层。
// 页面模型变更与导航动作分开，避免点击底栏时重新创建所有输入、列表和背景。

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

/// The currently visible pages share one moving boundary. Page indices are
/// identities, not track positions: a direct first-to-third selection puts
/// those two pages next to each other without painting the intervening page.
/// A third target preserves the visible pair and enters at its nearest edge.
/// Only the newest target can settle; hidden pages retain their live state.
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
  late Map<int, int> _slots = {_target: _target};
  late int _targetSlot = _target;
  late Set<int> _visible = {_target};
  int get _target => widget.children.isEmpty
      ? 0
      : widget.selectedIndex.clamp(0, widget.children.length - 1);
  double get debugPosition => _position.value;
  double get debugVelocity => _position.velocity;
  bool get debugAnimating => _position.isAnimating;
  int get debugTargetSlot => _targetSlot;
  Set<int> get debugVisiblePages => Set.unmodifiable(_visible);

  double get _boundedPosition {
    if (_slots.isEmpty) return _position.value;
    final slots = _slots.values.toList()..sort();
    return _position.value.clamp(slots.first, slots.last).toDouble();
  }

  Set<int> get _paintedPages {
    final at = _boundedPosition;
    return {
      for (final entry in _slots.entries)
        if ((entry.value - at).abs() < 1 &&
            entry.key >= 0 &&
            entry.key < widget.children.length)
          entry.key,
    };
  }

  @override
  void initState() {
    super.initState();
    _position.addListener(_visibility);
  }

  void _visibility() {
    final next = _paintedPages;
    if (next.length == _visible.length && next.containsAll(_visible)) return;
    setState(() => _visible = next);
  }

  void _placeTarget(int target) {
    // 页面身份与轨道槽位分离；保留当前已画出的两页，第三次点击只从最近边缘加入新目标。
    final at = _boundedPosition;
    final painted = _paintedPages;
    // Never exchange pixels in an already visible slot. Unseen old targets
    // can be dropped immediately, so repeated taps do not grow a route queue.
    final retained = {for (final index in painted) index: _slots[index]!};
    if (retained.isEmpty) {
      _slots = {target: at.round()};
    } else if (retained.containsKey(target)) {
      _slots = retained;
    } else {
      final slots = retained.values.toList()..sort();
      final left = slots.first;
      final right = slots.last;
      final leftDistance = at - left + 1;
      final rightDistance = right - at + 1;
      final nearest = retained.keys.reduce(
        (a, b) => (_slots[a]! - at).abs() <= (_slots[b]! - at).abs() ? a : b,
      );
      final moveRight = (rightDistance - leftDistance).abs() < .000001
          ? target > nearest
          : rightDistance < leftDistance;
      _slots = {...retained, target: moveRight ? right + 1 : left - 1};
    }
    _targetSlot = _slots[target]!;
    _visible = _paintedPages;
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
    // 新目标接管当前位移与速度，代次使被打断动画不能发 settled；稳定后只保留目标槽映射。
    final serial = ++_generation;
    final target = _target;
    final velocity = _position.velocity;
    _placeTarget(target);
    final targetSlot = _targetSlot;
    _budget.setActive(true);
    try {
      if (_reduceMotion || !widget.animate) {
        _position.value = targetSlot.toDouble();
      } else {
        await _position
            .animateWith(
              SpringSimulation(
                AdvancedMotion.restrained,
                _position.value,
                targetSlot.toDouble(),
                velocity,
                tolerance: const Tolerance(distance: .0005, velocity: .01),
              ),
            )
            .orCancel;
      }
      if (!mounted || serial != _generation) return;
      _position.value = targetSlot.toDouble();
      setState(() {
        _slots = {target: targetSlot};
        _visible = {target};
      });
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
    // 页面子树继续保留输入/滚动状态，只有可见页启用 ticker；每帧位置由 RenderPrimaryTrack 绘制。
    motion: _position,
    child: _PrimaryTrack(
      position: _position,
      selectedIndex: _target,
      slots: _slots,
      children: [
        for (var i = 0; i < widget.children.length; i++)
          TickerMode(
            enabled: _visible.contains(i),
            child: RepaintBoundary(child: widget.children[i]),
          ),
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
    required this.slots,
    required super.children,
  });
  final Animation<double> position;
  final int selectedIndex;
  final Map<int, int> slots;

  @override
  RenderPrimaryTrack createRenderObject(BuildContext context) =>
      RenderPrimaryTrack(
        position,
        selectedIndex,
        slots,
        View.of(context).devicePixelRatio,
      );

  @override
  void updateRenderObject(BuildContext context, RenderPrimaryTrack render) {
    render.selectedIndex = selectedIndex;
    render.slots = slots;
    render.pixelRatio = View.of(context).devicePixelRatio;
    render.markNeedsPaint();
    render.markNeedsSemanticsUpdate();
  }
}

class RenderPrimaryTrack extends RenderBox
    with
        ContainerRenderObjectMixin<RenderBox, _PrimaryData>,
        RenderBoxContainerDefaultsMixin<RenderBox, _PrimaryData> {
  RenderPrimaryTrack(
    this.position,
    this.selectedIndex,
    Map<int, int> slots,
    this.pixelRatio,
  ) {
    this.slots = slots;
  }
  final Animation<double> position;
  int selectedIndex;
  Map<int, int> _slots = const {};
  int _firstSlot = 0;
  int _lastSlot = 0;
  Map<int, int> get slots => _slots;
  set slots(Map<int, int> value) {
    if (identical(value, _slots)) return;
    _slots = value;
    _firstSlot = _lastSlot = value.values.firstOrNull ?? 0;
    for (final slot in value.values) {
      if (slot < _firstSlot) _firstSlot = slot;
      if (slot > _lastSlot) _lastSlot = slot;
    }
  }

  double pixelRatio;
  int debugLayoutCount = 0;
  final List<int> debugPaintedPages = [];
  final _clip = LayerHandle<ClipRectLayer>();

  @override
  void setupParentData(RenderBox child) {
    if (child.parentData is! _PrimaryData) child.parentData = _PrimaryData();
  }

  @override
  void attach(PipelineOwner owner) {
    super.attach(owner);
    position.addListener(_tick);
  }

  void _tick() {
    // 位移变化只标记绘制与语义失效，不触发布局；布局尺寸变化仍走正常 performLayout。
    markNeedsPaint();
    markNeedsSemanticsUpdate();
  }

  @override
  void detach() {
    position.removeListener(_tick);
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
      position.value.clamp(_firstSlot, _lastSlot).toDouble();

  Offset _offset(int index) {
    // 相邻页共用物理像素边界，避免分数像素上的两个透明覆盖边缘露出一像素缝隙。
    final dx =
        ((slots[index] ?? _boundedPosition + 2) - _boundedPosition) *
        size.width;
    // Both panes share a physical pixel boundary. Fractional texture edges
    // otherwise each contribute partial alpha and reveal a one-pixel seam.
    return Offset((dx * pixelRatio).roundToDouble() / pixelRatio, 0);
  }

  @override
  bool get alwaysNeedsCompositing => true;

  @override
  void paint(PaintingContext context, Offset offset) {
    debugPaintedPages.clear();
    _clip.layer = context.pushClipRect(true, offset, Offset.zero & size, (
      ctx,
      origin,
    ) {
      RenderBox? child = firstChild;
      var index = 0;
      while (child != null) {
        final delta = _offset(index);
        if (delta.dx < size.width && delta.dx + size.width > 0) {
          debugPaintedPages.add(index);
          ctx.paintChild(child, origin + delta);
        }
        child = childAfter(child);
        index++;
      }
    }, oldLayer: _clip.layer);
  }

  @override
  bool hitTestChildren(BoxHitTestResult result, {required Offset position}) {
    // 动画中两页可以同时可见，但点击和无障碍语义只归选中页，防止后台页面接收用户操作。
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
