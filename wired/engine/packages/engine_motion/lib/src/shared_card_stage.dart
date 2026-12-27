part of '../engine_motion.dart';

/// An inline card and detail surface sharing one title subtree. Give the stage
/// a finite size. The host supplies the collapsed rectangle in stage-local
/// coordinates, e.g. through LayoutBuilder or a measured source slot.
class SharedCardStage extends StatefulWidget {
  const SharedCardStage({
    super.key,
    required CardMotionSession session,
    required this.title,
    required this.collapsedRect,
    this.collapsedContent,
    this.detailContent,
    this.sharedMedia,
    this.collapsedBackdrop,
    this.expandedBackdrop,
    this.openLabel = '展开卡片',
    this.edgeReturnWidth = 0,
    this.color,
    this.glass = false,
    this.glassTint,
    this.onSettled,
    this.collapsedTitlePadding = const EdgeInsets.fromLTRB(20, 18, 20, 0),
    this.expandedTitlePadding = const EdgeInsets.fromLTRB(24, 52, 24, 0),
    this.collapsedTitleStyle,
    this.expandedTitleStyle,
    this.duration = const Duration(milliseconds: 420),
    this.collapsedRadius = 22,
    this.expandedRadius = 0,
  })  : _standalone = session,
        binding = null,
        assert(collapsedRadius >= 0 && expandedRadius >= 0),
        assert(edgeReturnWidth >= 0);

  const SharedCardStage.controlled({
    super.key,
    required MotionBinding binding,
    required this.title,
    required this.collapsedRect,
    this.collapsedContent,
    this.detailContent,
    this.sharedMedia,
    this.collapsedBackdrop,
    this.expandedBackdrop,
    this.openLabel = '展开卡片',
    this.edgeReturnWidth = 0,
    this.color,
    this.glass = false,
    this.glassTint,
    this.onSettled,
    this.collapsedTitlePadding = const EdgeInsets.fromLTRB(20, 18, 20, 0),
    this.expandedTitlePadding = const EdgeInsets.fromLTRB(24, 52, 24, 0),
    this.collapsedTitleStyle,
    this.expandedTitleStyle,
    this.duration = const Duration(milliseconds: 420),
    this.collapsedRadius = 22,
    this.expandedRadius = 0,
  })  : _standalone = null,
        binding = binding,
        assert(collapsedRadius >= 0 && expandedRadius >= 0),
        assert(edgeReturnWidth >= 0);

  static const surfaceKey = ValueKey('engine_motion.surface');
  static const openKey = ValueKey('engine_motion.open_card');
  static const handleKey = ValueKey('engine_motion.handle');

  final CardMotionSession? _standalone;

  /// Legacy standalone session for the original constructor.
  CardMotionSession get session =>
      _standalone ??
      (throw StateError('A controlled surface uses its MotionBinding.'));
  final MotionBinding? binding;
  final Widget title;
  final Rect Function(Size size) collapsedRect;
  final Widget? collapsedContent;
  final Widget? detailContent;

  /// Single persistent subtree behind both endpoint overlays.
  final Widget? sharedMedia;

  /// Non-interactive endpoint artwork painted into the actual optical source.
  /// Put actions and text that must remain crisp in the content slots.
  final Widget? collapsedBackdrop;
  final Widget? expandedBackdrop;
  final String openLabel;

  /// Extra logical pixels inside the leading system gesture inset that start
  /// an interactive horizontal return. Zero keeps the vertical handle only.
  final double edgeReturnWidth;
  final Color? color;

  /// Use the engine's live glass optics. [color] is the opaque contrast fallback.
  final bool glass;
  final Color? glassTint;

  /// Called when the last confirmed endpoint changes, including local gestures.
  /// Cancellation returning to the same endpoint produces no duplicate event.
  final ValueChanged<CardMotionResult>? onSettled;
  final EdgeInsets collapsedTitlePadding;
  final EdgeInsets expandedTitlePadding;
  final TextStyle? collapsedTitleStyle;
  final TextStyle? expandedTitleStyle;
  final Duration duration;
  final double collapsedRadius;
  final double expandedRadius;

  @override
  State<SharedCardStage> createState() => _SharedCardStageState();
}

class _SharedCardStageState extends State<SharedCardStage>
    with TickerProviderStateMixin {
  AnimationController? _standaloneClock;
  AnimationController get _clock => _standaloneClock!;
  Listenable get _poseChanges => widget.binding ?? _clock;
  bool get _detached => widget.binding?.detached ?? widget.session._disposed;
  int _lastLevel = 0;

  void _attach() {
    final binding = widget.binding;
    if (binding != null) {
      if (binding.levels != 2)
        throw ArgumentError('A card requires two stops.');
      _lastLevel = binding.settledLevel;
      binding.addListener(_bindingChanged);
      return;
    }
    _standaloneClock = AnimationController(
        vsync: this,
        duration: widget.duration,
        animationBehavior: AnimationBehavior.preserve)
      ..addStatusListener(_onStatus);
    widget.session._attach(this);
  }

  void _bindingChanged() {
    final binding = widget.binding;
    if (binding == null ||
        binding.detached ||
        _lastLevel == binding.settledLevel) return;
    _lastLevel = binding.settledLevel;
    final result = _lastLevel == 1
        ? CardMotionResult.expanded
        : CardMotionResult.collapsed;
    final callback = widget.onSettled;
    if (callback != null)
      scheduleMicrotask(() {
        if (mounted && identical(binding, widget.binding)) callback(result);
      });
  }

  void _detach(SharedCardStage previous) {
    previous.binding?.removeListener(_bindingChanged);
    previous._standalone?._detach(this);
    _complete(CardMotionResult.detached);
    _standaloneClock?.dispose();
    _standaloneClock = null;
    _expand = false;
    _settledExpanded = false;
    _dragProgress = null;
  }

  bool _expand = false;
  bool _settledExpanded = false;
  bool _reduceMotion = false;
  double? _dragProgress;
  Completer<CardMotionResult>? _pending;

  @override
  void initState() {
    super.initState();
    _attach();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _reduceMotion = MediaQuery.disableAnimationsOf(context);
    if (widget.binding == null &&
        _reduceMotion &&
        (_clock.isAnimating || _dragProgress != null)) {
      _dragProgress = null;
      _clock.value = _expand ? 1 : 0;
      _settleIfAtTarget();
    }
  }

  @override
  void didUpdateWidget(SharedCardStage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.binding != widget.binding ||
        oldWidget._standalone != widget._standalone) {
      _detach(oldWidget);
      _attach();
    }
    if (widget.binding != null) return;
    _clock.duration = widget.duration;
    if (widget.duration == Duration.zero && _clock.isAnimating) {
      _clock.value = _expand ? 1 : 0;
      _settleIfAtTarget();
    }
  }

  void _complete(CardMotionResult result) {
    _pending?.complete(result);
    _pending = null;
  }

  void _onStatus(AnimationStatus status) {
    if (status == AnimationStatus.completed ||
        status == AnimationStatus.dismissed) {
      _settleIfAtTarget();
    }
  }

  void _settleIfAtTarget() {
    if (_dragProgress != null || _clock.value != (_expand ? 1 : 0)) return;
    final result =
        _expand ? CardMotionResult.expanded : CardMotionResult.collapsed;
    _complete(result);
    final session = widget.session;
    if (!identical(session._stage, this)) return;
    if (_settledExpanded != _expand) {
      _settledExpanded = _expand;
      final notify = widget.onSettled;
      if (notify != null) {
        // A zero-duration command can settle inside a framework build.
        scheduleMicrotask(() {
          if (mounted && identical(session._stage, this)) notify(result);
        });
      }
    }
    session._setActive(_expand);
  }

  Future<CardMotionResult> _drive(bool expand) {
    final previous = _pending;
    if (previous != null && _expand == expand && _dragProgress == null) {
      return previous.future;
    }
    _complete(CardMotionResult.interrupted);
    _dragProgress = null;
    _expand = expand;
    final completion = Completer<CardMotionResult>();
    _pending = completion;
    final target = expand ? 1.0 : 0.0;
    // A drag may have already reached the endpoint. Notify the builder once
    // after clearing _dragProgress to restore the thumbnail's tap target.
    if (_reduceMotion ||
        widget.duration == Duration.zero ||
        (widget.edgeReturnWidth > 0 && _clock.value == target)) {
      _clock.value = target;
    } else if (widget.edgeReturnWidth > 0) {
      // Store actual geometry progress on edge-draggable surfaces, so dragging
      // the same distance moves the image equally at both ends of the route.
      _clock.animateTo(
        target,
        duration: widget.duration * (target - _clock.value).abs(),
        curve: Curves.easeOutCubic,
      );
    } else if (expand) {
      _clock.forward();
    } else {
      _clock.reverse();
    }
    _settleIfAtTarget();
    if (expand && _expand && identical(widget.session._stage, this)) {
      widget.session._setActive(true);
    }
    return completion.future;
  }

  void _resetSurface() {
    _complete(CardMotionResult.detached);
    _expand = false;
    _settledExpanded = false;
    _dragProgress = null;
    _clock.value = 0;
  }

  void _startDrag(DragStartDetails details) {
    final binding = widget.binding;
    if (binding != null) {
      binding.beginReturn();
      return;
    }
    if (_clock.value != 1 || widget.session._disposed) return;
    _dragProgress = 1;
    _clock.stop();
  }

  void _updateDrag(DragUpdateDetails details, double height) {
    if (widget.binding != null) {
      if (height > 0) widget.binding!.dragBy(details.delta.dy / height);
      return;
    }
    final progress = _dragProgress;
    if (progress == null || height <= 0) return;
    _dragProgress = (progress - details.delta.dy / height).clamp(0.0, 1.0);
    if (!_reduceMotion) _clock.value = _dragProgress!;
  }

  void _endDrag(DragEndDetails details) {
    final binding = widget.binding;
    if (binding != null) {
      binding.endReturn(
          confirm: binding.returnDistance >= 1 / 3 ||
              (details.primaryVelocity ?? 0) > 800);
      return;
    }
    final progress = _dragProgress;
    if (progress == null) return;
    final close = progress <= 2 / 3 || (details.primaryVelocity ?? 0) > 800;
    _drive(!close);
  }

  void _cancelDrag() {
    if (widget.binding != null) {
      widget.binding!.endReturn(confirm: false);
      return;
    }
    if (_dragProgress != null) _drive(true);
  }

  void _startEdgeDrag() {
    if (widget.binding != null) {
      widget.binding!.beginReturn();
      return;
    }
    if (_clock.value == 0 || widget.session._disposed) return;
    _clock.stop();
    _complete(CardMotionResult.interrupted);
    _dragProgress = _clock.value;
    _expand = true;
  }

  void _updateEdgeDrag(double delta, double width) {
    if (widget.binding != null) {
      if (width > 0) widget.binding!.dragBy(delta / width);
      return;
    }
    final progress = _dragProgress;
    if (progress == null || width <= 0) return;
    _dragProgress = (progress - delta / width).clamp(0.0, 1.0);
    if (!_reduceMotion) _clock.value = _dragProgress!;
  }

  void _releaseEdgeDrag(double velocity) {
    final binding = widget.binding;
    if (binding != null) {
      binding.endReturn(
          confirm: velocity.abs() >= 800
              ? velocity > 0
              : binding.returnDistance >= .4);
      return;
    }
    final progress = _dragProgress;
    if (progress == null) return;
    final close = velocity.abs() >= 800 ? velocity > 0 : progress <= 0.6;
    _drive(!close);
  }

  @override
  void dispose() {
    _detach(widget);
    super.dispose();
  }

  /// Lay each end's content out at its own natural size while the enclosing
  /// surface clips it. A detail column never has to fit into the small card.
  Widget _content(Widget? child, Size size, double opacity, bool interactive) {
    if (child == null || opacity <= 0) return const SizedBox.shrink();
    return Positioned.fill(
      child: IgnorePointer(
        ignoring: !interactive,
        child: ExcludeSemantics(
          excluding: !interactive,
          child: Opacity(
            opacity: opacity,
            child: OverflowBox(
              alignment: Alignment.topLeft,
              minWidth: size.width,
              maxWidth: size.width,
              minHeight: size.height,
              maxHeight: size.height,
              child: child,
            ),
          ),
        ),
      ),
    );
  }

  Widget _returnHandle(double stageHeight, Color color) {
    return SafeArea(
      bottom: false,
      child: Align(
        alignment: Alignment.topCenter,
        child: Listener(
          // Once a drag is accepted, GestureDetector can send onVerticalDragEnd
          // for both a pointer-up and a pointer-cancel. Preserve cancellation.
          onPointerCancel: (_) => _cancelDrag(),
          child: GestureDetector(
            key: SharedCardStage.handleKey,
            behavior: HitTestBehavior.opaque,
            excludeFromSemantics: true,
            onVerticalDragStart: _startDrag,
            onVerticalDragUpdate: (details) =>
                _updateDrag(details, stageHeight),
            onVerticalDragEnd: _endDrag,
            onVerticalDragCancel: _cancelDrag,
            child: GlassControl(
              passThrough: true,
              constraints: const BoxConstraints.tightFor(width: 72, height: 44),
              surfaceSize: const Size(46, 14),
              surfaceAlignment: Alignment.center,
              tint: color.withValues(alpha: .14),
              radius: 7,
              child: SizedBox(
                  width: 72,
                  height: 44,
                  child: Center(
                      child: Container(
                          width: 28,
                          height: 3,
                          decoration: BoxDecoration(
                              color: color,
                              borderRadius: BorderRadius.circular(4))))),
            ),
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final contrast = MediaQuery.highContrastOf(context);
    final glassTheme = GlassScene.themeOf(context);
    // On photographs only the small controls receive optics. Preserve a
    // consumer's stricter contrast, performance or reduced-refraction theme.
    final photoTheme = widget.edgeReturnWidth == 0
        ? null
        : glassTheme.copyWith(
            refraction: math.min(glassTheme.refraction, .24),
            specularStrength: math.min(glassTheme.specularStrength, .22),
          );
    final surface = widget.color ?? theme.colorScheme.surfaceContainerHigh;
    final grip =
        ThemeData.estimateBrightnessForColor(surface) == Brightness.dark
            ? Colors.white60
            : Colors.black45;
    final inherited = DefaultTextStyle.of(context).style;
    final smallTitle = inherited.merge(
      widget.collapsedTitleStyle ?? theme.textTheme.titleLarge,
    );
    final largeTitle = inherited.merge(
      widget.expandedTitleStyle ?? theme.textTheme.headlineMedium,
    );
    return LayoutBuilder(
      builder: (context, constraints) {
        final size = constraints.biggest;
        if (!size.isFinite) {
          throw FlutterError(
              'SharedCardStage requires finite width and height.');
        }
        if (size.isEmpty) return const SizedBox.shrink();
        final start = widget.collapsedRect(size);
        if (!start.isFinite || start.isEmpty) {
          throw FlutterError(
              'collapsedRect must return a finite, nonempty rectangle.');
        }
        return AnimatedBuilder(
          animation: _poseChanges,
          child: widget.title,
          builder: (context, title) {
            final binding = widget.binding;
            final value = binding?.position ?? _clock.value;
            final expanding =
                binding == null ? _expand : binding.targetLevel == 1;
            final dragging = binding?.dragging ?? (_dragProgress != null);
            final edgeEnabled = widget.edgeReturnWidth > 0;
            // A glass card with no artwork borrows the host's live pixels.
            // Preserve its transparent panel through every pose of the route.
            final hostPanel = widget.glass &&
                widget.sharedMedia == null &&
                widget.collapsedBackdrop == null &&
                widget.expandedBackdrop == null;
            final smallAction = edgeEnabled || contrast || hostPanel;
            final t = (binding != null || edgeEnabled)
                ? value
                : Curves.easeInOutCubic.transform(value);
            final rect = Rect.lerp(start, Offset.zero & size, t)!;
            final radius =
                lerpDouble(widget.collapsedRadius, widget.expandedRadius, t)!;
            final titleInsets = EdgeInsets.lerp(
              widget.collapsedTitlePadding,
              widget.expandedTitlePadding,
              t,
            )!;
            final collapsedOpacity = (1 - t / 0.45).clamp(0.0, 1.0);
            final detailOpacity = ((t - 0.35) / 0.65).clamp(0.0, 1.0);
            final handleVisible = value == 1 || dragging;
            final showEdge =
                edgeEnabled && (value > 0 || dragging) && !_detached;
            // Keep the edge detector in viewport coordinates throughout its
            // gesture. At rest, the capture contains only the small card.
            final sceneBounds = showEdge ? Offset.zero & size : rect;
            final local = rect.shift(-sceneBounds.topLeft);
            final rounded = BorderRadius.circular(radius);
            final source = Stack(fit: StackFit.expand, children: [
              Positioned.fromRect(
                  rect: local,
                  child: ClipRRect(
                    borderRadius: rounded,
                    child: ColoredBox(
                        color: surface,
                        child: Stack(
                          fit: StackFit.expand,
                          children: [
                            if (widget.sharedMedia != null)
                              Positioned.fill(child: widget.sharedMedia!),
                            _content(widget.collapsedBackdrop, start.size,
                                collapsedOpacity, false),
                            _content(widget.expandedBackdrop, size,
                                detailOpacity, false),
                          ],
                        )),
                  )),
            ]);
            final contents = Stack(fit: StackFit.expand, children: [
              if ((value == 0 ||
                      ((edgeEnabled || binding != null) && !expanding)) &&
                  !_detached &&
                  !dragging)
                Positioned.fill(
                    child: GlassControl(
                  key: SharedCardStage.openKey,
                  onPressed: () => binding != null
                      ? binding.select(1)
                      : widget.session.open(),
                  semanticLabel: widget.openLabel,
                  radius: smallAction ? 18 : radius,
                  foregroundColor: smallAction ? Colors.white : null,
                  tint: edgeEnabled
                      ? const Color(0x143F4056)
                      : widget.glass && widget.glassTint != null
                          ? widget.glassTint!.withValues(
                              alpha: math.min(.26, widget.glassTint!.a))
                          : null,
                  constraints: const BoxConstraints(),
                  surfaceSize: smallAction ? const Size.square(34) : null,
                  surfaceAlignment: smallAction
                      ? const AlignmentDirectional(.86, -.73)
                      : Alignment.center,
                  child: smallAction
                      ? const Align(
                          alignment: AlignmentDirectional(.86, -.73),
                          child: SizedBox.square(
                              dimension: 34,
                              child: Icon(Icons.north_east_rounded,
                                  color: Colors.white, size: 17)),
                        )
                      : const SizedBox.expand(),
                )),
              // Labels are displayed above the optical surface so they
              // stay readable. The closed content delegates all taps
              // across the thumbnail to the same activation target.
              IgnorePointer(
                  child: Stack(fit: StackFit.expand, children: [
                _content(widget.collapsedContent, start.size, collapsedOpacity,
                    value == 0),
              ])),
              _content(widget.detailContent, size, detailOpacity,
                  (value == 1 || (binding != null && expanding)) && !dragging),
              Positioned(
                key: const ValueKey('engine_motion.title_slot'),
                left: titleInsets.left,
                right: titleInsets.right,
                top: titleInsets.top,
                child: IgnorePointer(
                    child: DefaultTextStyle(
                        style: TextStyle.lerp(smallTitle, largeTitle, t)!,
                        child: title!)),
              ),
              if (handleVisible && !_detached) _returnHandle(size.height, grip),
            ]);
            final foreground = Stack(fit: StackFit.expand, children: [
              Positioned.fromRect(
                rect: local,
                child: ClipRRect(
                  key: SharedCardStage.surfaceKey,
                  borderRadius: rounded,
                  child: hostPanel
                      ? GlassSurface(
                          radius: radius,
                          tint: widget.glassTint ?? surface,
                          opaqueFallback: surface,
                          interactive: false,
                          blurSigma: lerpDouble(15, 8, t)!,
                          child: Material(
                              type: MaterialType.transparency, child: contents),
                        )
                      : contents,
                ),
              ),
              if (showEdge)
                _ReturnEdge(
                    width: widget.edgeReturnWidth,
                    onStart: _startEdgeDrag,
                    onDelta: (delta) => _updateEdgeDrag(delta, size.width),
                    onRelease: _releaseEdgeDrag,
                    onCancel: _cancelDrag),
            ]);
            return Stack(fit: StackFit.expand, children: [
              Positioned.fromRect(
                rect: sceneBounds,
                child: hostPanel
                    ? foreground
                    : GlassScene(
                        theme: photoTheme,
                        backdrop: IgnorePointer(child: source),
                        backdropChanges: _poseChanges,
                        child: foreground,
                      ),
              ),
            ]);
          },
        );
      },
    );
  }
}
