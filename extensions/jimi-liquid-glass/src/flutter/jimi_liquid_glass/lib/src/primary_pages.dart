// 维护说明（职责与约束）
// Hydrogen 三页和 Oxygen 五页的切换宿主，复用页面状态并安排过渡期间的显示层。
// 页面模型变更与导航动作分开，避免点击底栏时重新创建所有输入、列表和背景。

import 'package:flet/flet.dart';
import 'package:flutter/physics.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/widgets.dart';

import 'advanced_motion.dart';
import 'primary_motion_scope.dart';
import 'primary_navigation_gate.dart';
import 'liquid_motion_budget.dart';
import 'oxygen_speech_motion.dart';
import 'liquid_surface.dart';
import 'music/music_host.dart';
import 'scene_stack.dart' show RetainedSceneControl;

class PrimaryPagesControl extends StatelessWidget {
  const PrimaryPagesControl({super.key, required this.control});
  final Control control;

  @override
  Widget build(BuildContext context) {
    final pages = control.children('controls');
    final shell = LayoutControl(
      control: control,
      child: NativePrimaryPages(
        selectedIndex: control.getInt('selected_index', 0)!,
        animate: control.getBool('animate', true)!,
        advancedMaterial: control.getBool('advanced_material', false)!,
        // 结束一次转场要通知两个接收方。应用内通知交给 PrimaryNavigationGate 解开点击拦截，
        // Flet 事件交给 Python 完成页面收尾，例如 Oxygen 回收离场媒体和启动当前视频。
        onSettled: (index) {
          PrimaryNavigationMotion(index, moving: false).dispatch(context);
          control.triggerEvent('settled', {'index': index});
        },
        children: [
          for (final page in pages)
            KeyedSubtree(
              key: ValueKey(page.id),
              // Hydrogen may supply its own scope. Oxygen's plain page slots
              // need the same stable backdrop input for opt-in sibling cards.
              child: page.type == 'JimiPrimaryMotionScope'
                  ? RetainedSceneControl(control: page)
                  : NativePrimaryMotionScope(
                      child: RetainedSceneControl(control: page),
                    ),
            ),
        ],
      ),
    );
    final scope = control.getString('music_scope', '')!;
    return scope.isEmpty ? shell : MusicHost(key: ValueKey(scope), scope: scope, child: shell);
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

class _PageGlassMotion extends ChangeNotifier {
  void moved() => notifyListeners();
}

class NativePrimaryPagesState extends State<NativePrimaryPages>
    with SingleTickerProviderStateMixin {
  late final AnimationController _position = AnimationController.unbounded(
    vsync: this,
    value: _target.toDouble(),
  );
  final _budget = LiquidMotionBudget();
  List<_PageGlassMotion>? _glassMotion;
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
      // 例如从生活直接点“我的”，逻辑页号相隔四格，动画只需给目标页分配一个相邻槽位。
      // 若手势中途改变目标，优先选择距当前画面更近的一侧，等距时才按页签顺序决定方向。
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
    _budget.reportMotionTo(OxygenSpeechMotion.reporterOf(context));
    final reduced = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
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
    if (widget.animate && !_reduceMotion) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && serial == _generation && _position.isAnimating) {
          PrimaryNavigationMotion(target, moving: true).dispatch(context);
        }
      });
    }
    final velocity = _position.velocity;
    _placeTarget(target);
    final targetSlot = _targetSlot;
    _budget.setActive(widget.animate && !_reduceMotion && (_position.value - targetSlot).abs() > .00001);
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
      // 此时最终槽位已经确定，但树还未画完。把通知放在帧末，让 Python 在最后一帧完成后
      // 再卸载离场控件。帧末还要校验代次，以免新切换已开始却被旧通知提前结束。
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && serial == _generation) widget.onSettled(target);
      });
      WidgetsBinding.instance.ensureVisualUpdate();
    } on TickerCanceled {
      // Latest target owns the retained controller, velocity and budget.
    }
  }

  // Oxygen uses five slots. Keep Hydrogen's existing motion source.
  @override
  Widget build(BuildContext context) {
    final signals = widget.children.length == 5
        ? (_glassMotion ??= List.generate(widget.children.length, (_) => _PageGlassMotion()))
        : null;
    return LiquidMotionScope(
      motion: _position,
      child: _PrimaryTrack(
        position: _position,
        pixelMotion: signals,
        selectedIndex: _target,
        slots: _slots,
        children: [
          for (var i = 0; i < widget.children.length; i++)
            TickerMode(
              enabled: _visible.contains(i),
              child: RepaintBoundary(
                child: signals == null
                    ? widget.children[i]
                    : LiquidMotionScope(
                        motion: signals[i],
                        child: widget.children[i],
                      ),
              ),
            ),
        ],
      ),
    );
  }

  @override
  void dispose() {
    ++_generation;
    _position.removeListener(_visibility);
    _position.dispose();
    _glassMotion?.forEach((signal) => signal.dispose());
    _budget.dispose();
    super.dispose();
  }
}

class _PrimaryData extends ContainerBoxParentData<RenderBox> {
  Size? viewport;
}

class _PrimaryTrack extends MultiChildRenderObjectWidget {
  const _PrimaryTrack({
    required this.position,
    required this.pixelMotion,
    required this.selectedIndex,
    required this.slots,
    required super.children,
  });
  final Animation<double> position;
  final List<_PageGlassMotion>? pixelMotion;
  final int selectedIndex;
  final Map<int, int> slots;

  @override
  RenderPrimaryTrack createRenderObject(BuildContext context) =>
      RenderPrimaryTrack(
        position,
        selectedIndex,
        slots,
        View.of(context).devicePixelRatio,
      ).._pixelMotion = pixelMotion;

  @override
  void updateRenderObject(BuildContext context, RenderPrimaryTrack render) {
    final pixelRatio = View.of(context).devicePixelRatio;
    if (render.selectedIndex == selectedIndex &&
        identical(render.slots, slots) &&
        identical(render._pixelMotion, pixelMotion) &&
        render.pixelRatio == pixelRatio)
      return;
    render.selectedIndex = selectedIndex;
    render.slots = slots;
    render.pixelRatio = pixelRatio;
    render._pixelMotion = pixelMotion;
    render._refreshOptics();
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
    if (hasSize) {
      var index = 0;
      for (var child = firstChild; child != null; child = childAfter(child)) {
        if (value.containsKey(index) &&
            (child.parentData! as _PrimaryData).viewport != size) {
          markNeedsLayout();
          break;
        }
        index++;
      }
    }
  }

  double pixelRatio;
  List<_PageGlassMotion>? _pixelMotion;
  double? _lastPaintedPosition;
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

  void _refreshOptics() {
    _lastPaintedPosition = null;
    _pixelMotion?.forEach((signal) => signal.moved());
  }

  void _tick() {
    // The spring runs at the full display rate. Only skip a notification
    // when every participating page would paint at the same physical pixel.
    // Check each slot separately because viewport widths can be fractional.
    // 这里的比较基准是上一次真正绘制的位置。若改为上一次弹簧采样值，多个不到一像素的
    // 位移就可能永远无法累加成一次有效重绘，表现为动画尾部忽然停住。
    final motion = _pixelMotion;
    if (motion != null) {
      final last = _lastPaintedPosition;
      final current = _boundedPosition;
      var moved = false;
      for (final entry in slots.entries) {
        if (last != null &&
            _pixelX(entry.value, last) == _pixelX(entry.value, current)) {
          continue;
        }
        motion[entry.key].moved();
        moved = true;
      }
      if (!moved) return;
    }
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
    final resized = hasSize && size != constraints.biggest;
    size = constraints.biggest;
    if (resized) _refreshOptics();
    RenderBox? child = firstChild;
    var index = 0;
    while (child != null) {
      // Android animates the keyboard through many different viewport heights.
      // A retained offscreen list can keep its last height until the next slide;
      // both participating pages must have current constraints before it paints.
      final data = child.parentData! as _PrimaryData;
      if (slots.containsKey(index) || data.viewport?.width != size.width) {
        data.viewport = size;
      }
      child.layout(BoxConstraints.tight(data.viewport!));
      child = childAfter(child);
      index++;
    }
  }

  double get _boundedPosition =>
      position.value.clamp(_firstSlot, _lastSlot).toDouble();

  double _pixelX(int slot, double at) =>
      ((slot - at) * size.width * pixelRatio).roundToDouble();

  // paint、hitTestChildren 和 applyPaintTransform 共用此偏移量。调整曲线或像素对齐时
  // 要保持三处一致，否则视觉位置、手指命中位置与玻璃采样坐标会各自偏移。
  Offset _offset(int index) {
    final slot = slots[index];
    if (slot == null) return Offset(_pixelX(2, 0) / pixelRatio, 0);
    // Both panes share a physical pixel boundary. Fractional texture edges
    // otherwise each contribute partial alpha and reveal a one-pixel seam.
    return Offset(_pixelX(slot, _boundedPosition) / pixelRatio, 0);
  }

  @override
  bool get alwaysNeedsCompositing => true;

  // The slide moves entire retained page layers. Keep its invalidations
  // inside the track so sibling wallpaper and shell paint stay independent.
  @override
  bool get isRepaintBoundary => true;

  @override
  void paint(PaintingContext context, Offset offset) {
    _lastPaintedPosition = _boundedPosition;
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
