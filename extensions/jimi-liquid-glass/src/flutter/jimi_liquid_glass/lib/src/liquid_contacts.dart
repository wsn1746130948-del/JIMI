// 维护说明（职责与约束）
// 好友／群聊两段选择器，维护长按、左右拖动、选中滑块与玻璃采样。
// 图标文字与镜片坐标来自同一布局；连续滑动时复用动画状态，避免 Python 每帧重建。
// 保留用户指定的横向形变与圆角，不能用关掉折射来替代性能修复。

import 'dart:math' as math;
import 'package:flet/flet.dart';
import 'package:flutter/foundation.dart' show ValueListenable;
import 'package:flutter/material.dart';
import 'package:flutter/physics.dart';
import 'package:flutter/scheduler.dart';
import 'liquid_surface.dart';
import 'liquid_motion_budget.dart';
import 'advanced_motion.dart';
import 'header_viewport.dart';

class LiquidContactsControl extends StatefulWidget {
  const LiquidContactsControl({super.key, required this.control});
  final Control control;
  @override
  State<LiquidContactsControl> createState() => _LiquidContactsControlState();
}

class _LiquidContactsControlState extends State<LiquidContactsControl> {
  final _pager = GlobalKey<NativeLiquidContactsState>();
  @override
  void initState() {
    super.initState();
    widget.control.addInvokeMethodListener(_invoke);
  }

  Future<dynamic> _invoke(String name, dynamic args) async {
    if (name != 'move_to')
      throw StateError('Unknown contact pager method: $name');
    final index = args['index'];
    if (index is! int)
      throw ArgumentError.value(index, 'index', 'Expected an integer');
    if (index < 0 || index > 1) throw RangeError.range(index, 0, 1);
    await _pager.currentState?.moveTo(
      index,
      duration: parseDuration(
        args['duration'],
        const Duration(milliseconds: 330),
      )!,
      curve: parseCurve(args['curve'], Curves.easeOutCubic)!,
    );
  }

  @override
  void didUpdateWidget(LiquidContactsControl oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!identical(widget.control, oldWidget.control)) {
      oldWidget.control.removeInvokeMethodListener(_invoke);
      widget.control.addInvokeMethodListener(_invoke);
    }
  }

  @override
  void dispose() {
    widget.control.removeInvokeMethodListener(_invoke);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => LayoutControl(
    control: widget.control,
    child: NativeLiquidContacts(
      key: _pager,
      header: widget.control.buildWidget('header'),
      scrollBottomPadding: widget.control.getDouble(
        'scroll_bottom_padding',
        0,
      )!,
      selectedIndex: widget.control.getInt('selected_index', 0)!,
      friend:
          widget.control.buildWidget('friend_content') ??
          const SizedBox.shrink(),
      group:
          widget.control.buildWidget('group_content') ??
          const SizedBox.shrink(),
      dark: widget.control.getBool('dark', false)!,
      accent:
          HexColor.fromString(
            null,
            widget.control.getString('accent', '#0088FF'),
          ) ??
          const Color(0xff0088ff),
      enabled: !widget.control.disabled,
      transitionCopy: widget.control.getBool('transition_copy', false)!,
      trackTransform: widget.control.getBool('track_transform', false)!,
      advancedMaterial: widget.control.getBool('advanced_material', false)!,
      edgeToEdgePages: widget.control.getBool('edge_to_edge_pages', false)!,
      duration: widget.control.getDuration(
        'animation_duration',
        const Duration(milliseconds: 330),
      )!,
      onChange: (index) {
        widget.control.updateProperties({
          'selected_index': index,
        }, python: false);
        widget.control.triggerEvent('change', index);
      },
    ),
  );
}

class NativeLiquidContacts extends StatefulWidget {
  const NativeLiquidContacts({
    super.key,
    required this.friend,
    required this.group,
    required this.onChange,
    this.selectedIndex = 0,
    this.dark = false,
    this.accent = const Color(0xff0088ff),
    this.enabled = true,
    this.transitionCopy = false,
    this.trackTransform = false,
    this.advancedMaterial = false,
    this.edgeToEdgePages = false,
    this.duration = const Duration(milliseconds: 330),
    this.header,
    this.scrollBottomPadding = 0,
  });
  final Widget? header;
  final double scrollBottomPadding;
  final Widget friend, group;
  final ValueChanged<int> onChange;
  final int selectedIndex;
  final bool dark, enabled, transitionCopy, trackTransform;
  final bool advancedMaterial;
  final bool edgeToEdgePages;
  final Color accent;
  final Duration duration;
  @override
  State<NativeLiquidContacts> createState() => NativeLiquidContactsState();
}

class NativeLiquidContactsState extends State<NativeLiquidContacts> {
  late final PageController _pages;
  late final ValueNotifier<double> _progress;
  late Listenable _surfaceMotion;
  Listenable? _ancestorMotion;
  final _budget = LiquidMotionBudget();
  late int _selected;
  bool _segmentDragging = false;
  ScrollHoldController? _hold;
  int _generation = 0;
  int? _advancedTarget;
  double _pixelVelocity = 0, _previousPixels = 0;
  Duration? _previousFrame;
  bool get _reducedMotion =>
      widget.advancedMaterial &&
      MediaQuery.disableAnimationsOf(context);
  bool get _interactive => widget.enabled && !widget.transitionCopy;
  double get _page => _pages.hasClients && _pages.position.hasContentDimensions
      ? (_pages.page ?? _selected.toDouble()).clamp(0.0, 1.0)
      : _selected.toDouble();

  @override
  void initState() {
    super.initState();
    _selected = widget.selectedIndex.clamp(0, 1);
    _progress = ValueNotifier(_selected.toDouble());
    _pages = PageController(
      initialPage: _selected,
      onAttach: (position) =>
          position.isScrollingNotifier.addListener(_scrollStateChanged),
      onDetach: (position) =>
          position.isScrollingNotifier.removeListener(_scrollStateChanged),
    )..addListener(_updatePage);
    _surfaceMotion = _pages;
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final ancestor = LiquidMotionScope.maybeOf(context);
    if (!identical(ancestor, _ancestorMotion)) {
      _ancestorMotion = ancestor;
      // A stationary contact pager may itself be sliding between main tabs.
      // Keep both motions visible to its retained friend/group glass cards.
      _surfaceMotion = ancestor == null
          ? _pages
          : Listenable.merge([_pages, ancestor]);
    }
    if (_reducedMotion && _pages.hasClients && !_segmentDragging) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted ||
            !_reducedMotion ||
            !_pages.hasClients ||
            _segmentDragging)
          return;
        _pages.jumpToPage(_advancedTarget ?? _selected);
        _finalSelection();
      });
    }
  }

  // 滚动通知更新高刷新率预算；停止时才核对最终选中，途中分数页进度只留在客户端。
  void _scrollStateChanged() {
    if (!_pages.hasClients) return;
    final scrolling = _pages.position.isScrollingNotifier.value;
    _budget.setActive(_interactive && (_segmentDragging || scrolling));
    if (!scrolling) _finalSelection();
  }

  // 跟踪真实 PageController 的连续位置及像素速度，给镜片和下一次中断 spring 共享同一运动来源。
  void _updatePage() {
    if (widget.advancedMaterial && _pages.hasClients) {
      final scheduler = SchedulerBinding.instance;
      final now = scheduler.schedulerPhase == SchedulerPhase.idle
          ? _previousFrame ?? Duration.zero
          : scheduler.currentFrameTimeStamp;
      final previous = _previousFrame;
      if (previous != null && now > previous) {
        final seconds = (now - previous).inMicroseconds / 1000000;
        _pixelVelocity = ((_pages.offset - _previousPixels) / seconds).clamp(
          -AdvancedMotion.velocityLimit * _pages.position.viewportDimension,
          AdvancedMotion.velocityLimit * _pages.position.viewportDimension,
        );
      }
      _previousPixels = _pages.offset;
      _previousFrame = now;
    }
    _progress.value = _page;
    _budget.setActive(
      _interactive &&
          _pages.hasClients &&
          (_segmentDragging || _pages.position.isScrollingNotifier.value),
    );
  }

  // 仅接受到达整页且不在分段拖动中的稳定结果，避免纵向子列表通知或中间帧提交错误选中。
  void _finalSelection() {
    if (!_interactive ||
        _segmentDragging ||
        (_pages.hasClients && _pages.position.isScrollingNotifier.value))
      return;
    final index = _page.round();
    // Pointer-down can stop a tap animation in a non-scrolling hold activity.
    // That fractional page is not a completed tab selection.
    if ((_page - index).abs() > .001) return;
    _budget.setActive(false);
    if (index != _selected) {
      _selected = index;
      widget.onChange(index);
    }
  }

  Future<void> moveTo(
    int index, {
    Duration? duration,
    Curve curve = Curves.easeOutCubic,
  }) async {
    if (!_interactive || !_pages.hasClients || index < 0 || index > 1) return;
    final token = ++_generation;
    if (widget.advancedMaterial) {
      _advancedTarget = index;
      if (_reducedMotion) {
        _pages.jumpToPage(index);
        _finalSelection();
      } else {
        _budget.setActive(true);
        (_pages.position as ScrollPositionWithSingleContext).goBallistic(
          _pixelVelocity,
        );
      }
      return;
    }
    _budget.setActive(true);
    await _pages.animateToPage(
      index,
      duration: duration ?? widget.duration,
      curve: curve,
    );
    if (mounted && token == _generation) _finalSelection();
  }

  // 用 ScrollHoldController 接管当前页活动，让手指停住时不会被旧自动吸附拉走。
  void _startSegmentDrag() {
    if (!_interactive || !_pages.hasClients) return;
    _generation++;
    _advancedTarget = null;
    _segmentDragging = true;
    _pages.jumpTo(
      _pages.offset,
    ); // Interrupt a tap's pending ballistic animation.
    _hold = _pages.position.hold(() {});
    _budget.setActive(true);
  }

  void _dragSegment(double progress) {
    if (!_interactive || !_segmentDragging || !_pages.hasClients) return;
    _pages.jumpTo(progress.clamp(0.0, 1.0) * _pages.position.viewportDimension);
    // jumpTo starts PageScrollPhysics' ballistic snap. Hold immediately so a
    // stationary finger keeps the list at its exact fractional page position.
    _hold = _pages.position.hold(() {});
  }

  void _endSegmentDrag() {
    if (!_segmentDragging) return;
    _segmentDragging = false;
    _hold?.cancel();
    _hold = null;
    moveTo(_page.round());
  }

  // 松手先解除 hold，再将逻辑速度交回分页物理模型，由一个可中断 spring 完成吸附。
  void _releaseAdvancedSegment(double velocity) {
    if (!_segmentDragging) return;
    _segmentDragging = false;
    _hold?.cancel();
    _hold = null;
    _pixelVelocity =
        AdvancedMotion.boundedVelocity(velocity) *
        _pages.position.viewportDimension;
    moveTo(AdvancedMotion.snap(_page, velocity, 2));
  }

  void _cancelAdvancedSegment() {
    if (!_segmentDragging) return;
    _segmentDragging = false;
    _hold?.cancel();
    _hold = null;
    _pixelVelocity = 0;
    moveTo(_selected);
  }

  @override
  // 宿主选中变化、禁用和切换材质分别处理；旧异步动画通过 generation 失效。
  void didUpdateWidget(NativeLiquidContacts oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!_interactive) {
      _generation++;
      _segmentDragging = false;
      _hold?.cancel();
      _hold = null;
      _budget.setActive(false);
      _selected = widget.selectedIndex.clamp(0, 1);
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && !_interactive && _pages.hasClients) {
          _pages.jumpToPage(_selected);
        }
      });
      return;
    }
    final selected = widget.selectedIndex.clamp(0, 1);
    if (selected != _selected &&
        !_segmentDragging &&
        (!_pages.hasClients || !_pages.position.isScrollingNotifier.value)) {
      _selected = selected;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted || !_pages.hasClients) return;
        if (widget.transitionCopy) {
          _pages.jumpToPage(_selected);
        } else {
          moveTo(_selected);
        }
      });
    }
  }

  @override
  void dispose() {
    _generation++;
    // Scrollable 自身负责销毁当前活动；这里不在控制器拆卸期间再次启动或取消滚动。
    _hold = null; // The disposed Scrollable owns disposal of its activity.
    _pages.removeListener(_updatePage);
    _pages.dispose();
    _progress.dispose();
    _budget.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final segment = Padding(
      padding: const EdgeInsets.fromLTRB(16, 0, 16, 10),
      child: NativeLiquidContactSegment(
        progress: _progress,
        dark: widget.dark,
        accent: widget.accent,
        enabled: _interactive,
        trackTransform: widget.trackTransform,
        transitionCopy: widget.transitionCopy,
        advancedMaterial: widget.advancedMaterial,
        highlightBlendMode: widget.edgeToEdgePages
            ? BlendMode.srcOver
            : BlendMode.plus,
        onSelect: moveTo,
        onDragStart: _startSegmentDrag,
        onDragProgress: _dragSegment,
        onDragEnd: _endSegmentDrag,
        onDragRelease: widget.advancedMaterial ? _releaseAdvancedSegment : null,
        onDragCancel: widget.advancedMaterial ? _cancelAdvancedSegment : null,
      ),
    );
    final pages = NotificationListener<ScrollNotification>(
      onNotification: (notice) {
        if (widget.advancedMaterial &&
            notice.depth == 0 &&
            notice is ScrollStartNotification &&
            notice.dragDetails != null) {
          _advancedTarget = null;
          _generation++;
        }
        // Vertical child list scrolls must never select a different contact page.
        if (notice.depth == 0 && notice is ScrollEndNotification)
          _finalSelection();
        return false;
      },
      child: PageView(
        controller: _pages,
        pageSnapping: !widget.advancedMaterial,
        physics: _interactive
            ? widget.advancedMaterial
                  ? _AdvancedContactPhysics(
                      target: () => _advancedTarget,
                      reducedMotion: () => _reducedMotion,
                    )
                  : const PageScrollPhysics()
            : const NeverScrollableScrollPhysics(),
        clipBehavior: Clip.hardEdge,
        children: [widget.friend, widget.group]
            .map(
              (page) => LiquidMotionScope(
                motion: _surfaceMotion,
                child: _ContactPage(
                  // The inset travels with each page. An inset around PageView
                  // leaves fixed blank strips while the two pages are moving.
                  child: widget.edgeToEdgePages && widget.header != null
                      ? Padding(
                          padding: const EdgeInsets.symmetric(horizontal: 16),
                          child: page,
                        )
                      : page,
                ),
              ),
            )
            .toList(),
      ),
    );
    if (widget.header != null)
      return NativeHeaderViewport(
        header: widget.header!,
        toolbar: segment,
        content: pages,
        horizontalPadding: widget.edgeToEdgePages ? 0 : 16,
        bottomPadding: widget.scrollBottomPadding,
        blurBoundaryInset: 18,
      );
    return Column(
      children: [
        segment,
        Expanded(child: pages),
      ],
    );
  }
}

/// Native ballistic activity owns one interruptible spring. Direct drags use
/// PageView's own gesture arena; no catch-up animation is queued per sample.
// 目标页来自显式点按或速度预测；像素速度先归一成页/秒，减少动态效果时直接到最终页。
class _AdvancedContactPhysics extends ScrollPhysics {
  const _AdvancedContactPhysics({
    required this.target,
    required this.reducedMotion,
    super.parent,
  });
  final ValueGetter<int?> target;
  final ValueGetter<bool> reducedMotion;
  @override
  _AdvancedContactPhysics applyTo(ScrollPhysics? ancestor) =>
      _AdvancedContactPhysics(
        target: target,
        reducedMotion: reducedMotion,
        parent: buildParent(ancestor),
      );
  @override
  Simulation? createBallisticSimulation(
    ScrollMetrics position,
    double velocity,
  ) {
    final width = position.viewportDimension;
    if (width <= 0) return null;
    final logicalVelocity = AdvancedMotion.boundedVelocity(velocity / width);
    final targetPage =
        target() ??
        AdvancedMotion.snap(position.pixels / width, logicalVelocity, 2);
    final end = (targetPage * width).clamp(
      position.minScrollExtent,
      position.maxScrollExtent,
    );
    if ((position.pixels - end).abs() < .01 && velocity.abs() < .01)
      return null;
    if (reducedMotion()) return _ImmediateContactSnap(end);
    return ScrollSpringSimulation(
      AdvancedMotion.restrained,
      position.pixels,
      end,
      logicalVelocity * width,
      tolerance: toleranceFor(position),
    );
  }
}

class _ImmediateContactSnap extends Simulation {
  _ImmediateContactSnap(this.target);
  final double target;
  @override
  double x(double time) => target;
  @override
  double dx(double time) => 0;
  @override
  bool isDone(double time) => true;
}

class _ContactPage extends StatefulWidget {
  const _ContactPage({required this.child});
  final Widget child;
  @override
  State<_ContactPage> createState() => _ContactPageState();
}

// 好友、群聊各保留独立采样层和滚动子树，横滑时两页同时绘制也不能相互采样卡片。
class _ContactPageState extends State<_ContactPage>
    with AutomaticKeepAliveClientMixin {
  // Each retained page owns its input. During a horizontal swipe both pages
  // can be painted, but they must never sample each other's contact cards.
  final _backdropKey = BackdropKey();

  @override
  bool get wantKeepAlive => true;
  @override
  Widget build(BuildContext context) {
    super.build(context);
    return BackdropGroup(backdropKey: _backdropKey, child: widget.child);
  }
}

class NativeLiquidContactSegment extends StatefulWidget {
  const NativeLiquidContactSegment({
    super.key,
    required this.progress,
    required this.onSelect,
    required this.onDragStart,
    required this.onDragProgress,
    required this.onDragEnd,
    this.dark = false,
    this.accent = const Color(0xff0088ff),
    this.enabled = true,
    this.transitionCopy = false,
    this.trackTransform = false,
    this.advancedMaterial = false,
    this.highlightBlendMode = BlendMode.plus,
    this.onDragRelease,
    this.onDragCancel,
  });
  final ValueListenable<double> progress;
  final ValueChanged<int> onSelect;
  final VoidCallback onDragStart, onDragEnd;
  final ValueChanged<double> onDragProgress;
  final ValueChanged<double>? onDragRelease;
  final VoidCallback? onDragCancel;
  final bool dark, enabled, transitionCopy, trackTransform;
  final bool advancedMaterial;
  final BlendMode highlightBlendMode;
  final Color accent;
  @override
  State<NativeLiquidContactSegment> createState() =>
      _NativeLiquidContactSegmentState();
}

class _NativeLiquidContactSegmentState extends State<NativeLiquidContactSegment>
    with TickerProviderStateMixin {
  late final AnimationController _press = AnimationController.unbounded(
    vsync: this,
  );
  late final AnimationController _sx = AnimationController.unbounded(
    vsync: this,
    value: 1,
  );
  late final AnimationController _edge = AnimationController.unbounded(
    vsync: this,
  );
  final _budget = LiquidMotionBudget();
  double _dragStart = 0, _dragValue = 0, _slot = 1;
  double _pressSpringTarget = 0;
  bool _dragging = false;
  bool get _reducedMotion =>
      widget.advancedMaterial &&
      MediaQuery.disableAnimationsOf(context);
  List<AnimationController> get _controllers => [_press, _sx, _edge];
  void _sync([AnimationStatus? _]) => _budget.setActive(
    widget.enabled && _controllers.any((controller) => controller.isAnimating),
  );
  @override
  void initState() {
    super.initState();
    _press.addStatusListener((status) {
      if (status == AnimationStatus.completed &&
          !_press.isAnimating &&
          !_dragging &&
          _pressSpringTarget == 0 &&
          _press.value != 0) {
        // The completed spring can leave a tiny positive tolerance residual.
        // End at identity only after settling; retain all in-flight optics.
        _press.value = 0;
      }
    });
    for (final controller in _controllers) {
      controller.addStatusListener(_sync);
    }
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_reducedMotion) {
      for (final controller in _controllers) controller.stop();
      _press.value = _edge.value = 0;
      _sx.value = 1;
      _budget.setActive(false);
    }
  }

  void _spring(
    AnimationController controller,
    double target, {
    double stiffness = 1000,
    double damping = 1,
  }) {
    if (identical(controller, _press)) _pressSpringTarget = target;
    if (_reducedMotion) {
      controller.value = target;
      return;
    }
    controller.animateWith(
      SpringSimulation(
        widget.advancedMaterial
            ? AdvancedMotion.restrained
            : SpringDescription.withDampingRatio(
                mass: 1,
                stiffness: stiffness,
                ratio: damping,
              ),
        controller.value,
        target,
        controller.velocity,
        tolerance: const Tolerance(distance: 0.001, velocity: 0.001),
      ),
    );
  }

  void _down({bool held = false}) {
    if (!widget.enabled) return;
    if (_reducedMotion) return;
    _spring(_press, 1);
    // A tap stays quiet; holding or dragging visibly expands only the shell.
    // Keep this direction the same in normal and advanced material modes.
    _spring(_sx, held ? 1.045 : 1.012, stiffness: 350, damping: 0.85);
  }

  void _up() {
    _spring(_press, 0);
    _spring(_sx, 1, stiffness: 250, damping: 0.6);
    if (widget.advancedMaterial) _spring(_edge, 0);
  }

  void _start(double x) {
    if (!widget.enabled) return;
    _dragging = true;
    _dragStart = x;
    _dragValue = widget.progress.value;
    _down(held: true);
    widget.onDragStart();
  }

  void _move(double x, bool ltr) {
    if (!_dragging || !widget.enabled) return;
    final raw = _dragValue + (x - _dragStart) / _slot * (ltr ? 1 : -1);
    if (widget.advancedMaterial) {
      final bounded = AdvancedMotion.rubberBand(raw, 0, 1);
      _edge.value = _reducedMotion ? 0 : bounded - bounded.clamp(0.0, 1.0);
      widget.onDragProgress(bounded.clamp(0.0, 1.0));
    } else {
      widget.onDragProgress(raw.clamp(0.0, 1.0));
    }
  }

  // 统一横拖和长按的结束路径，取消不提交新目标，松手速度按阅读方向换成逻辑方向。
  void _end({double velocity = 0, bool canceled = false}) {
    if (!_dragging) return;
    _dragging = false;
    if (widget.advancedMaterial && canceled && widget.onDragCancel != null) {
      widget.onDragCancel!();
    } else if (widget.advancedMaterial && widget.onDragRelease != null) {
      widget.onDragRelease!(velocity);
    } else {
      widget.onDragEnd();
    }
    _up();
  }

  @override
  void didUpdateWidget(NativeLiquidContactSegment oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!widget.enabled) {
      _dragging = false;
      for (final controller in _controllers) {
        controller.stop();
      }
      _press.value = 0;
      _edge.value = 0;
      _sx.value = 1;
      _budget.setActive(false);
    }
  }

  @override
  void dispose() {
    _budget.dispose();
    for (final controller in _controllers) {
      controller.dispose();
    }
    super.dispose();
  }

  Widget _labels(Color color) => Padding(
    padding: const EdgeInsets.symmetric(horizontal: 3),
    child: Row(
      children: List.generate(
        2,
        (i) => Expanded(
          child: RepaintBoundary(
            child: Row(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                Icon(
                  i == 0 ? Icons.person_outline_rounded : Icons.groups_outlined,
                  size: 18,
                  color: color,
                ),
                const SizedBox(width: 6),
                if (!widget.advancedMaterial)
                  Text(
                    i == 0 ? '好友' : '群聊',
                    style: TextStyle(
                      fontSize: 13.5,
                      color: color,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                if (widget.advancedMaterial)
                  Flexible(
                    child: FittedBox(
                      fit: BoxFit.scaleDown,
                      child: Text(
                        i == 0 ? '好友' : '群聊',
                        style: TextStyle(
                          fontSize: 13.5,
                          color: color,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ),
                  ),
              ],
            ),
          ),
        ),
      ),
    ),
  );

  LiquidSettings _lensSettings(double progress) => LiquidSettings(
    blurRadius: 8,
    saturation: 1.15,
    lensHeight: 12 * progress,
    lensAmount: 16 * progress,
    dispersion: true,
    dark: widget.dark,
    highlight: 0.72 * progress,
    highlightBlendMode: widget.highlightBlendMode,
    softHighlight: true,
    press: progress,
    pointer: Offset(_slot / 2, 20),
    innerShadow: true,
    surfaceColor: (widget.dark ? Colors.white : Colors.black).withValues(
      alpha: .1 * (1 - progress),
    ),
    surfaceOverlayColor: Colors.black.withValues(alpha: .03 * progress),
  );

  @override
  Widget build(BuildContext context) {
    final ltr = Directionality.of(context) == TextDirection.ltr;
    // 中性与选中文字预先构建；镜片仅改变选中色裁剪区，文字不随镜片缩放或折射。
    final neutral = _labels(
      widget.dark ? const Color(0xffb5bfce) : const Color(0xff596779),
    );
    final active = _labels(widget.accent);
    // Main-page movement and this selector's own movement both invalidate the
    // live backdrop coordinates, including when the selector itself is still.
    final ancestor = LiquidMotionScope.maybeOf(context);
    final motion = Listenable.merge([
      if (ancestor != null) ancestor,
      widget.progress,
      ..._controllers,
    ]);
    return SizedBox(
      height: 46,
      child: LayoutBuilder(
        builder: (context, constraints) {
          final width = constraints.maxWidth;
          _slot = math.max((width - 6) / 2, 1);
          _ContactSegmentGeometry geometry() {
            final value = widget.progress.value.clamp(0.0, 1.0);
            final press = math.max(
              _press.value.clamp(0.0, 1.0),
              widget.enabled && !widget.transitionCopy && value > 0 && value < 1
                  ? math.sin(math.pi * value)
                  : 0.0,
            );
            final scale = widget.advancedMaterial
                ? (_sx.value + _edge.value.abs() * .1).clamp(.97, 1.07)
                : _sx.value.clamp(.96, 1.09);
            return _ContactSegmentGeometry(
              width,
              _slot,
              ltr ? value : 1 - value,
              scale,
              press,
            );
          }

          return IgnorePointer(
            ignoring: !widget.enabled,
            child: Listener(
              onPointerCancel: (_) {
                if (widget.advancedMaterial) {
                  _end(canceled: true);
                  _up();
                }
              },
              child: GestureDetector(
                behavior: HitTestBehavior.opaque,
                onTapDown: (_) => _down(),
                onTapUp: (e) {
                  widget.onSelect(
                    (e.localPosition.dx < width / 2 ? 0 : 1) ^ (ltr ? 0 : 1),
                  );
                  _up();
                },
                onTapCancel: () {
                  if (!_dragging) _up();
                },
                onHorizontalDragStart: (e) => _start(e.localPosition.dx),
                onHorizontalDragUpdate: (e) => _move(e.localPosition.dx, ltr),
                onHorizontalDragEnd: (e) => _end(
                  velocity: (e.primaryVelocity ?? 0) / _slot * (ltr ? 1 : -1),
                ),
                onHorizontalDragCancel: () => _end(canceled: true),
                onLongPressStart: (e) => _start(e.localPosition.dx),
                onLongPressMoveUpdate: (e) => _move(e.localPosition.dx, ltr),
                onLongPressEnd: (e) => _end(
                  velocity:
                      e.velocity.pixelsPerSecond.dx / _slot * (ltr ? 1 : -1),
                ),
                onLongPressCancel: () => _end(canceled: true),
                child: RepaintBoundary(
                  child: LiquidMotionScope(
                    motion: motion,
                    child: ClipRRect(
                      borderRadius: BorderRadius.circular(16),
                      child: Flow(
                        delegate: _ContactSegmentFlow(geometry, motion),
                        children: [
                          // Frosted base: vibrancy and Gaussian blur only, never a liquid lens.
                          LiquidSurface(
                            key: const ValueKey('contacts-frosted-base'),
                            trackTransform: widget.trackTransform,
                            transitionCopy: widget.transitionCopy,
                            advancedMaterial: widget.advancedMaterial,
                            borderRadius: BorderRadius.circular(16),
                            settings: LiquidSettings(
                              blurRadius: 8,
                              saturation: 1.15,
                              lensHeight: 0,
                              lensAmount: 0,
                              dark: widget.dark,
                              highlight: 0.36,
                              highlightBlendMode: widget.highlightBlendMode,
                              softHighlight: true,
                              surfaceColor:
                                  (widget.dark
                                          ? const Color(0xff212730)
                                          : const Color(0xfff4f8fd))
                                      .withValues(
                                        alpha: widget.dark ? .30 : .28,
                                      ),
                            ),
                            child: const SizedBox.expand(),
                          ),
                          LiquidSurface(
                            key: const ValueKey('contacts-liquid-selector'),
                            trackTransform: widget.trackTransform,
                            transitionCopy: widget.transitionCopy,
                            advancedMaterial: widget.advancedMaterial,
                            borderRadius: BorderRadius.circular(13),
                            settings: _lensSettings(geometry().press),
                            paintSettings: () =>
                                _lensSettings(geometry().press),
                            child: const SizedBox.expand(),
                          ),
                          // Foreground is painted after both optical layers.
                          // The expanding lens must never scale or refract text.
                          ExcludeSemantics(child: neutral),
                          ExcludeSemantics(
                            child: ClipPath(
                              clipper: _SegmentClipper(geometry, motion),
                              child: active,
                            ),
                          ),
                          ValueListenableBuilder<double>(
                            valueListenable: widget.progress,
                            builder: (context, value, _) => Row(
                              children: List.generate(
                                2,
                                (i) => Expanded(
                                  child: Semantics(
                                    label: i == 0 ? '好友' : '群聊',
                                    button: true,
                                    selected: i == value.round(),
                                    onTap: widget.enabled
                                        ? () => widget.onSelect(i)
                                        : null,
                                    child: const SizedBox.expand(),
                                  ),
                                ),
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
            ),
          );
        },
      ),
    );
  }
}

class _ContactSegmentGeometry {
  const _ContactSegmentGeometry(
    this.width,
    this.slot,
    this.value,
    this.scale,
    this.press,
  );
  final double width, slot, value, scale, press;
  Rect get rect {
    final visualWidth = math.min(slot * scale, width - 6);
    final center = (3 + slot / 2 + value * slot).clamp(
      3 + visualWidth / 2,
      width - 3 - visualWidth / 2,
    );
    return Rect.fromCenter(
      center: Offset(center, 23),
      width: visualWidth,
      height: 40,
    );
  }
}

// The optical layers stay mounted and keep painting live input. Moving the
// lens changes only its paint transform, without laying out the selector again.
class _ContactSegmentFlow extends FlowDelegate {
  _ContactSegmentFlow(this.geometry, Listenable motion)
    : super(repaint: motion);
  final ValueGetter<_ContactSegmentGeometry> geometry;
  @override
  BoxConstraints getConstraintsForChild(int i, BoxConstraints constraints) =>
      i == 1
      ? BoxConstraints.tight(Size(geometry().slot, 40))
      : BoxConstraints.tight(constraints.biggest);
  @override
  void paintChildren(FlowPaintingContext context) {
    final current = geometry();
    for (var index = 0; index < context.childCount; index++) {
      final transform = index == 1
          ? (Matrix4.translationValues(current.rect.center.dx, 23, 0)
              ..scaleByDouble(current.scale, 1, 1, 1)
              ..translateByDouble(-current.slot / 2, -20, 0, 1))
          : Matrix4.identity();
      context.paintChild(index, transform: transform);
    }
  }

  @override
  bool shouldRepaint(_ContactSegmentFlow old) => geometry != old.geometry;
}

class _SegmentClipper extends CustomClipper<Path> {
  _SegmentClipper(this.geometry, Listenable motion) : super(reclip: motion);
  final ValueGetter<_ContactSegmentGeometry> geometry;
  @override
  Path getClip(Size size) => Path()
    ..addRRect(
      RRect.fromRectAndRadius(geometry().rect, const Radius.circular(13)),
    );
  @override
  bool shouldReclip(_SegmentClipper oldClipper) =>
      geometry != oldClipper.geometry;
}
