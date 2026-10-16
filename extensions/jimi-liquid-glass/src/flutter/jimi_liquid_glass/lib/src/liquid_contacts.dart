import 'dart:math' as math;
import 'package:flet/flet.dart';
import 'package:flutter/foundation.dart' show ValueListenable;
import 'package:flutter/material.dart';
import 'package:flutter/physics.dart';
import 'liquid_surface.dart';
import 'liquid_motion_budget.dart';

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
    this.duration = const Duration(milliseconds: 330),
  });
  final Widget friend, group;
  final ValueChanged<int> onChange;
  final int selectedIndex;
  final bool dark, enabled, transitionCopy, trackTransform;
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
  }

  void _scrollStateChanged() {
    if (!_pages.hasClients) return;
    final scrolling = _pages.position.isScrollingNotifier.value;
    _budget.setActive(_interactive && (_segmentDragging || scrolling));
    if (!scrolling) _finalSelection();
  }

  void _updatePage() {
    _progress.value = _page;
    _budget.setActive(
      _interactive &&
          _pages.hasClients &&
          (_segmentDragging || _pages.position.isScrollingNotifier.value),
    );
  }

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
    _budget.setActive(true);
    await _pages.animateToPage(
      index,
      duration: duration ?? widget.duration,
      curve: curve,
    );
    if (mounted && token == _generation) _finalSelection();
  }

  void _startSegmentDrag() {
    if (!_interactive || !_pages.hasClients) return;
    _generation++;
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

  @override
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
    _hold = null; // The disposed Scrollable owns disposal of its activity.
    _pages.removeListener(_updatePage);
    _pages.dispose();
    _progress.dispose();
    _budget.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Column(
    children: [
      Padding(
        padding: const EdgeInsets.fromLTRB(16, 0, 16, 10),
        child: NativeLiquidContactSegment(
          progress: _progress,
          dark: widget.dark,
          accent: widget.accent,
          enabled: _interactive,
          trackTransform: widget.trackTransform,
          transitionCopy: widget.transitionCopy,
          onSelect: moveTo,
          onDragStart: _startSegmentDrag,
          onDragProgress: _dragSegment,
          onDragEnd: _endSegmentDrag,
        ),
      ),
      Expanded(
        child: NotificationListener<ScrollNotification>(
          onNotification: (notice) {
            // Vertical child list scrolls must never select a different contact page.
            if (notice.depth == 0 && notice is ScrollEndNotification)
              _finalSelection();
            return false;
          },
          child: PageView(
            controller: _pages,
            physics: _interactive
                ? const PageScrollPhysics()
                : const NeverScrollableScrollPhysics(),
            clipBehavior: Clip.hardEdge,
            children: [widget.friend, widget.group]
                .map(
                  (page) => LiquidMotionScope(
                    motion: _surfaceMotion,
                    child: _ContactPage(child: page),
                  ),
                )
                .toList(),
          ),
        ),
      ),
    ],
  );
}

class _ContactPage extends StatefulWidget {
  const _ContactPage({required this.child});
  final Widget child;
  @override
  State<_ContactPage> createState() => _ContactPageState();
}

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
  });
  final ValueListenable<double> progress;
  final ValueChanged<int> onSelect;
  final VoidCallback onDragStart, onDragEnd;
  final ValueChanged<double> onDragProgress;
  final bool dark, enabled, transitionCopy, trackTransform;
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
  late final AnimationController _sy = AnimationController.unbounded(
    vsync: this,
    value: 1,
  );
  final _budget = LiquidMotionBudget();
  double _dragStart = 0, _dragValue = 0, _slot = 1;
  bool _dragging = false;
  List<AnimationController> get _controllers => [_press, _sx, _sy];
  void _sync([AnimationStatus? _]) => _budget.setActive(
    widget.enabled && _controllers.any((controller) => controller.isAnimating),
  );
  @override
  void initState() {
    super.initState();
    for (final controller in _controllers) {
      controller.addStatusListener(_sync);
    }
  }

  void _spring(
    AnimationController controller,
    double target, {
    double stiffness = 1000,
    double damping = 1,
  }) => controller.animateWith(
    SpringSimulation(
      SpringDescription.withDampingRatio(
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
  void _down() {
    if (!widget.enabled) return;
    _spring(_press, 1);
    _spring(_sx, 1.04, stiffness: 250, damping: 0.6);
    _spring(_sy, 1.075, stiffness: 250, damping: 0.7);
  }

  void _up() {
    _spring(_press, 0);
    _spring(_sx, 1, stiffness: 250, damping: 0.6);
    _spring(_sy, 1, stiffness: 250, damping: 0.7);
  }

  void _start(double x) {
    if (!widget.enabled) return;
    _dragging = true;
    _dragStart = x;
    _dragValue = widget.progress.value;
    _down();
    widget.onDragStart();
  }

  void _move(double x, bool ltr) {
    if (!_dragging || !widget.enabled) return;
    widget.onDragProgress(
      (_dragValue + (x - _dragStart) / _slot * (ltr ? 1 : -1)).clamp(0.0, 1.0),
    );
  }

  void _end() {
    if (!_dragging) return;
    _dragging = false;
    widget.onDragEnd();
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
      _sx.value = 1;
      _sy.value = 1;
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
                Text(
                  i == 0 ? '好友' : '群聊',
                  style: TextStyle(
                    fontSize: 13.5,
                    color: color,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    ),
  );
  @override
  Widget build(BuildContext context) {
    final ltr = Directionality.of(context) == TextDirection.ltr;
    final neutral = _labels(
      widget.dark ? const Color(0xffb5bfce) : const Color(0xff596779),
    );
    final active = _labels(widget.accent);
    final motion = Listenable.merge([widget.progress, ..._controllers]);
    return SizedBox(
      height: 46,
      child: LayoutBuilder(
        builder: (context, constraints) {
          final width = constraints.maxWidth;
          _slot = math.max((width - 6) / 2, 1);
          return IgnorePointer(
            ignoring: !widget.enabled,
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
              onHorizontalDragEnd: (_) => _end(),
              onHorizontalDragCancel: _end,
              onLongPressStart: (e) => _start(e.localPosition.dx),
              onLongPressMoveUpdate: (e) => _move(e.localPosition.dx, ltr),
              onLongPressEnd: (_) => _end(),
              onLongPressCancel: _end,
              child: AnimatedBuilder(
                animation: motion,
                builder: (context, _) {
                  final progress = _press.value.clamp(0.0, 1.0);
                  final value = widget.progress.value.clamp(0.0, 1.0);
                  final sx = _sx.value.clamp(0.96, 1.09);
                  final sy = _sy.value.clamp(0.96, 1.12);
                  final visualWidth = math.min(_slot * sx, width - 6);
                  final centerX =
                      (3 + _slot / 2 + (ltr ? value : 1 - value) * _slot).clamp(
                        3 + visualWidth / 2,
                        width - 3 - visualWidth / 2,
                      );
                  final rect = Rect.fromCenter(
                    center: Offset(centerX, 23),
                    width: visualWidth,
                    height: 40 * sy,
                  );
                  return ClipRRect(
                    borderRadius: BorderRadius.circular(16),
                    child: Stack(
                      children: [
                        // Frosted base: vibrancy and Gaussian blur only, never a liquid lens.
                        Positioned.fill(
                          child: LiquidSurface(
                            key: const ValueKey('contacts-frosted-base'),
                            trackTransform: widget.trackTransform,
                            transitionCopy: widget.transitionCopy,
                            borderRadius: BorderRadius.circular(16),
                            settings: LiquidSettings(
                              blurRadius: 16,
                              saturation: 1.15,
                              lensHeight: 0,
                              lensAmount: 0,
                              highlight: 0.18,
                              surfaceColor:
                                  (widget.dark
                                          ? const Color(0xff212730)
                                          : const Color(0xfff4f8fd))
                                      .withValues(alpha: 0.4),
                            ),
                            child: ExcludeSemantics(child: neutral),
                          ),
                        ),
                        Positioned.fill(
                          child: ExcludeSemantics(
                            child: ClipPath(
                              clipper: _SegmentClipper(rect),
                              child: active,
                            ),
                          ),
                        ),
                        Positioned(
                          left: centerX - _slot / 2,
                          top: 3,
                          width: _slot,
                          height: 40,
                          child: Transform(
                            transform: Matrix4.diagonal3Values(sx, sy, 1),
                            alignment: Alignment.center,
                            child: LiquidSurface(
                              key: const ValueKey('contacts-liquid-selector'),
                              trackTransform: widget.trackTransform,
                              transitionCopy: widget.transitionCopy,
                              borderRadius: BorderRadius.circular(13),
                              settings: LiquidSettings(
                                blurRadius: 0,
                                saturation: 1,
                                lensHeight: 8 + 2 * progress,
                                lensAmount: 12 + 2 * progress,
                                dispersion: true,
                                highlight: 0.45,
                                press: progress,
                                pointer: Offset(_slot / 2, 20),
                                innerShadow: true,
                                surfaceColor: Colors.white.withValues(
                                  alpha: widget.dark ? 0.06 : 0.12,
                                ),
                              ),
                              child: const SizedBox.expand(),
                            ),
                          ),
                        ),
                        Positioned.fill(
                          child: Row(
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
                  );
                },
              ),
            ),
          );
        },
      ),
    );
  }
}

class _SegmentClipper extends CustomClipper<Path> {
  const _SegmentClipper(this.rect);
  final Rect rect;
  @override
  Path getClip(Size size) =>
      Path()
        ..addRRect(RRect.fromRectAndRadius(rect, const Radius.circular(13)));
  @override
  bool shouldReclip(_SegmentClipper oldClipper) => rect != oldClipper.rect;
}
