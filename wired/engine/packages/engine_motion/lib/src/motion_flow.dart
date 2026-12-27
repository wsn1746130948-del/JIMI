import 'dart:async';
import 'dart:collection';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'wired_style.dart';

/// A running flow has one target and one last committed destination. The weights
/// describe the actual on-screen pose, including routes being interrupted.
enum MotionPhase { idle, transitioning, dragging, detached }

enum MotionOutcome { settled, superseded, detached }

@immutable
class MotionSnapshot<T extends Object> {
  MotionSnapshot(this.target, this.settled, this.phase, Map<T, double> weights)
      : weights = Map.unmodifiable(weights);

  final T target;
  final T settled;
  final MotionPhase phase;
  final Map<T, double> weights;

  double weight(T destination) => weights[destination] ?? 0;
}

/// Register this type in the engine. Each mounted host gets an independent flow.
abstract interface class MotionTransitions {
  MotionFlow<T> createFlow<T extends Object>({
    required TickerProvider vsync,
    required T initial,
    required T? Function(T destination) parentOf,
    ValueChanged<T>? onSettled,
  });
}

/// The default provider. A zero duration applies exactly the same intents and
/// commits to every bound surface without animating or allocating a ticker.
class FlutterMotionTransitions implements MotionTransitions {
  const FlutterMotionTransitions({
    this.duration = const Duration(milliseconds: 440),
    this.curve = Curves.easeInOutCubic,
  });

  final Duration duration;
  final Curve curve;

  @override
  MotionFlow<T> createFlow<T extends Object>({
    required TickerProvider vsync,
    required T initial,
    required T? Function(T destination) parentOf,
    ValueChanged<T>? onSettled,
  }) =>
      MotionFlow<T>(
        vsync: vsync,
        initial: initial,
        parentOf: parentOf,
        duration: duration,
        curve: curve,
        onSettled: onSettled,
      );
}

/// A surface maps route destinations to local poses, e.g. [mini, full, lyrics].
/// All bindings on the same flow project the same clock and same intent.
/// Bindings provided by [MotionFlow] report changes to their own projection.
/// Listen to the flow itself to observe every frame of unrelated routes.
abstract interface class MotionBinding implements Listenable {
  double get position;
  int get targetLevel;
  int get settledLevel;
  int get levels;
  bool get dragging;
  bool get detached;
  Future<MotionOutcome> select(int level);
  void beginReturn();
  void dragBy(double fraction);
  void endReturn({required bool confirm});
  double get returnDistance;
}

class _Binding<T extends Object> extends ChangeNotifier
    implements MotionBinding {
  _Binding(this.flow, this.stops);
  final MotionFlow<T> flow;
  final List<T> stops;
  @override
  int get levels => stops.length;
  @override
  int get settledLevel =>
      stops.indexOf(flow.value.settled).clamp(0, stops.length - 1);
  @override
  int get targetLevel {
    final found = stops.indexOf(flow.value.target);
    return found < 0 ? 0 : found;
  }

  @override
  double get position {
    double sum = 0;
    for (var i = 1; i < stops.length; i++) {
      sum += i * flow.value.weight(stops[i]);
    }
    return sum;
  }

  @override
  bool get dragging => identical(flow._dragOwner, this);
  bool get _inUse => hasListeners || dragging;
  @override
  bool get detached => flow.value.phase == MotionPhase.detached;
  @override
  double get returnDistance => dragging ? flow._dragTravel : 0;
  @override
  Future<MotionOutcome> select(int level) => flow.to(stops[level]);
  @override
  void beginReturn() {
    if (targetLevel > 0) flow._beginDrag(this, stops[targetLevel - 1]);
  }

  @override
  void dragBy(double fraction) {
    if (dragging && fraction.isFinite) flow._dragBy(fraction);
  }

  @override
  void endReturn({required bool confirm}) {
    if (dragging) flow.to(confirm ? flow._dragDestination! : flow.value.target);
  }

  // A card at rest must not rebuild or recapture its glass just because
  // another route moves. Include gesture ownership and settled state even
  // when position stays fixed (reversal, reduced motion, detach).
  (double, int, int, bool, double, bool) get _pose =>
      (position, targetLevel, settledLevel, dragging, returnDistance, detached);
  late (double, int, int, bool, double, bool) _last;

  void _relay() {
    final current = _pose;
    if (current == _last) return;
    _last = current;
    notifyListeners();
    // ChangeNotifier defers removals made by the last callback.
    if (!hasListeners) flow.removeListener(_relay);
  }

  @override
  void addListener(VoidCallback listener) {
    if (detached) return;
    if (!hasListeners) {
      _last = _pose;
      flow.addListener(_relay);
    }
    super.addListener(listener);
  }

  @override
  void removeListener(VoidCallback listener) {
    super.removeListener(listener);
    if (!hasListeners) {
      flow.removeListener(_relay);
      flow._trimBindings();
    }
  }
}

/// Sends coarse navigation intents. Only this object drives route time,
/// arbitrates gesture ownership and publishes committed destinations.
class MotionFlow<T extends Object> extends ChangeNotifier
    implements ValueListenable<MotionSnapshot<T>> {
  MotionFlow({
    required TickerProvider vsync,
    required T initial,
    required this.parentOf,
    required this.duration,
    required this.curve,
    this.onSettled,
  })  : _vsync = vsync,
        _value = MotionSnapshot(initial, initial, MotionPhase.idle, {
          initial: 1,
        }) {
    if (duration.isNegative) throw ArgumentError.value(duration, 'duration');
  }

  final TickerProvider _vsync;
  final T? Function(T destination) parentOf;
  final Duration duration;
  final Curve curve;
  final ValueChanged<T>? onSettled;
  AnimationController? _clock;
  MotionSnapshot<T> _value;
  final _bindings = <_Binding<T>>[];
  // Dynamic routes (for example conversation IDs) should not create an
  // ever-growing list on a long-lived home screen.
  static const _idleLimit = 32;

  void _trimBindings() {
    if (_bindings.length <= _idleLimit || _disposed) return;
    var available = _idleLimit;
    for (var i = _bindings.length - 1; i >= 0; i--) {
      if (!_bindings[i]._inUse && --available < 0) {
        // Drop only our cache reference. An application may still own it.
        _bindings.removeAt(i);
      }
    }
  }

  Map<T, double> _from = {};
  _Binding<T>? _dragOwner;
  T? _dragDestination;
  double _dragTravel = 0;
  bool _startingClock = false;
  int _notificationDepth = 0;
  bool _reduce = false;
  Completer<MotionOutcome>? _pending;
  VoidCallback? _onDispose;
  @override
  MotionSnapshot<T> get value => _value;
  bool get canGoBack => parentOf(value.target) != null;
  bool get _disposed => value.phase == MotionPhase.detached;

  MotionBinding bind(List<T> stops) {
    if (stops.length < 2 || stops.toSet().length != stops.length) {
      throw ArgumentError.value(
        stops,
        'stops',
        'Use at least two distinct destinations.',
      );
    }
    for (var i = _bindings.length - 1; i >= 0; i--) {
      final binding = _bindings[i];
      if (!listEquals(binding.stops, stops)) continue;
      if (i != _bindings.length - 1) {
        _bindings.removeAt(i);
        _bindings.add(binding);
      }
      return binding;
    }
    final binding = _Binding<T>(this, List.unmodifiable(stops));
    if (!_disposed) {
      _bindings.add(binding);
      _trimBindings();
    }
    return binding;
  }

  Future<MotionOutcome> back() => to(parentOf(value.target) ?? value.target);

  Future<MotionOutcome> to(T target) {
    if (_disposed) return Future.value(MotionOutcome.detached);
    if (value.target == target && _dragOwner == null) {
      if (_pending != null) return _pending!.future;
      if (value.phase == MotionPhase.idle) {
        return Future.value(MotionOutcome.settled);
      }
    }
    _interrupt();
    final completion = _pending = Completer<MotionOutcome>();
    _from = value.weights;
    final remaining = 1 - value.weight(target);
    _value = MotionSnapshot(
      target,
      value.settled,
      MotionPhase.transitioning,
      _from,
    );
    if (_reduce || duration == Duration.zero || remaining <= 0) {
      _commit();
    } else {
      final clock = _clock ??= AnimationController(
        vsync: _vsync,
        animationBehavior: AnimationBehavior.preserve,
      )..addListener(_tick);
      // AnimationController emits synchronously when reset to zero. Publish
      // after it starts, so a listener may immediately retarget or stop safely.
      _startingClock = true;
      try {
        clock.duration = duration * remaining;
        clock.forward(from: 0);
      } finally {
        _startingClock = false;
      }
      _publish();
    }
    return completion.future;
  }

  void setReducedMotion(bool value) {
    if (_disposed || _reduce == value) return;
    _reduce = value;
    if (_reduce && this.value.phase == MotionPhase.transitioning) {
      _clock?.stop();
      _commit();
    }
  }

  Map<T, double> _toward(T target, double t) {
    final result = <T, double>{
      for (final entry in _from.entries)
        if (entry.value * (1 - t) > 0) entry.key: entry.value * (1 - t),
    };
    if (t > 0) result[target] = (result[target] ?? 0) + t;
    return result;
  }

  void _tick() {
    if (_startingClock || value.phase != MotionPhase.transitioning) return;
    final t = _clock!.value;
    if (t == 1) {
      _commit();
    } else {
      _value = MotionSnapshot(
        value.target,
        value.settled,
        MotionPhase.transitioning,
        _toward(value.target, curve.transform(t).clamp(0.0, 1.0)),
      );
      _publish();
    }
  }

  void _commit() {
    final target = value.target;
    _from = {};
    final changed = value.settled != target;
    final committed = _value = MotionSnapshot(
      target,
      target,
      MotionPhase.idle,
      {target: 1},
    );
    _complete(MotionOutcome.settled);
    // A listener may synchronously select and commit another destination.
    // Deliver this commit first, and never republish an obsolete snapshot.
    try {
      if (changed) onSettled?.call(target);
    } finally {
      if (identical(value, committed)) _publish();
    }
  }

  void _complete(MotionOutcome outcome) {
    final pending = _pending;
    _pending = null;
    pending?.complete(outcome);
  }

  void _interrupt() {
    _clock?.stop();
    _complete(MotionOutcome.superseded);
    _dragOwner = null;
    _dragDestination = null;
    _dragTravel = 0;
  }

  void _beginDrag(_Binding<T> owner, T destination) {
    if (_disposed || identical(owner, _dragOwner)) return;
    _interrupt();
    _dragOwner = owner;
    _dragDestination = destination;
    _from = value.weights;
    _value = MotionSnapshot(
      value.target,
      value.settled,
      MotionPhase.dragging,
      _from,
    );
    _publish();
  }

  void _dragBy(double delta) {
    final destination = _dragDestination!;
    final remaining = 1.0 - (_from[destination] ?? 0.0);
    _dragTravel = (_dragTravel + delta).clamp(0.0, remaining);
    if (!_reduce && duration > Duration.zero) {
      final t = remaining > 0 ? _dragTravel / remaining : 1.0;
      _value = MotionSnapshot(
        value.target,
        value.settled,
        MotionPhase.dragging,
        _toward(destination, t),
      );
      _publish();
    }
  }

  // _publish calls super.dispose after the outermost notification. A listener
  // is allowed to stop its engine, which cannot tear down ChangeNotifier midway.
  @override
  // ignore: must_call_super
  void dispose() {
    if (_disposed) return;
    _complete(MotionOutcome.detached);
    _dragOwner = null;
    _dragDestination = null;
    _clock?.dispose();
    _value = MotionSnapshot(
      value.target,
      value.settled,
      MotionPhase.detached,
      value.weights,
    );
    _onDispose?.call();
    _onDispose = null;
    _publish();
  }

  void _publish() {
    _notificationDepth++;
    try {
      super.notifyListeners();
    } finally {
      _notificationDepth--;
      if (_disposed && _notificationDepth == 0) {
        // A binding's listener may have stopped the flow from inside _relay.
        for (final binding in _bindings) {
          binding.dispose();
        }
        _bindings.clear();
        super.dispose();
      }
    }
  }
}

/// Binds every flow (including a replacement provider's flows) to module stop.
class ManagedMotionTransitions implements MotionTransitions {
  ManagedMotionTransitions(this.provider);
  final MotionTransitions provider;
  final _live = HashSet<VoidCallback>.identity();
  bool _stopped = false;

  @override
  MotionFlow<T> createFlow<T extends Object>({
    required TickerProvider vsync,
    required T initial,
    required T? Function(T destination) parentOf,
    ValueChanged<T>? onSettled,
  }) {
    if (_stopped) throw StateError('MotionTransitions has stopped.');
    final flow = provider.createFlow<T>(
      vsync: vsync,
      initial: initial,
      parentOf: parentOf,
      onSettled: onSettled,
    );
    final release = flow.dispose;
    _live.add(release);
    flow._onDispose = () => _live.remove(release);
    return flow;
  }

  void stop() {
    _stopped = true;
    for (final release in _live.toList()) {
      release();
    }
    _live.clear();
  }
}

/// Owns the ticker and responds to platform motion settings. A functional
/// section only supplies destinations, callbacks and content.
class MotionHost<T extends Object> extends StatefulWidget {
  const MotionHost({
    super.key,
    required this.transitions,
    required this.initial,
    required this.parentOf,
    required this.builder,
    this.onSettled,
    this.onTransitionEnd,
    this.rebuildOnTick = true,
  });

  /// Keep true when [builder] or a [MotionPageLayer] builder reads interpolated
  /// weights. Set false for a shell that only reads target, settled and phase.
  /// Bound cards, tabs and page translations still animate every frame.
  final bool rebuildOnTick;
  final MotionTransitions transitions;
  final T initial;
  final T? Function(T destination) parentOf;
  final ValueChanged<T>? onSettled;

  /// After the final frame, including a reversal or cancelled swipe back
  /// to the original page. Unlike onSettled, this is for releasing input
  /// and resource holds. Superseded and unmounted routes do not report.
  final ValueChanged<T>? onTransitionEnd;
  final Widget Function(BuildContext context, MotionFlow<T> flow) builder;
  static MotionFlow<T> of<T extends Object>(BuildContext context) =>
      context.getInheritedWidgetOfExactType<_MotionScope<T>>()!.flow;
  @override
  State<MotionHost<T>> createState() => _MotionHostState<T>();
}

class _MotionHostState<T extends Object> extends State<MotionHost<T>>
    with TickerProviderStateMixin {
  late MotionFlow<T> flow;
  (T, T, MotionPhase) get _route =>
      (flow.value.target, flow.value.settled, flow.value.phase);
  late (T, T, MotionPhase) _previous;
  MotionSnapshot<T>? _pendingEnd;

  void _refresh() {
    final next = _route;
    if (widget.onTransitionEnd != null && next.$3 == MotionPhase.idle) {
      final completed = flow.value;
      if (!identical(_pendingEnd, completed)) {
        _pendingEnd = completed;
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (!mounted || !identical(_pendingEnd, completed)) return;
          _pendingEnd = null;
          if (identical(flow.value, completed)) {
            widget.onTransitionEnd?.call(completed.settled);
          }
        });
        WidgetsBinding.instance.ensureVisualUpdate();
      }
    }
    if (widget.rebuildOnTick || next != _previous) {
      setState(() => _previous = next);
    }
  }

  void _bind() {
    flow = widget.transitions.createFlow<T>(
      vsync: this,
      initial: widget.initial,
      parentOf: (target) => widget.parentOf(target),
      onSettled: (target) => widget.onSettled?.call(target),
    );
    _previous = _route;
    flow.addListener(_refresh);
  }

  void _unbind() {
    _pendingEnd = null;
    flow.removeListener(_refresh);
    flow.dispose();
  }

  @override
  void initState() {
    super.initState();
    _bind();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    flow.setReducedMotion(MediaQuery.disableAnimationsOf(context));
  }

  @override
  void didUpdateWidget(MotionHost<T> oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!identical(oldWidget.transitions, widget.transitions)) {
      _unbind();
      _bind();
      flow.setReducedMotion(MediaQuery.disableAnimationsOf(context));
    }
  }

  @override
  void dispose() {
    _unbind();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => _MotionScope<T>(
        flow: flow,
        rebuildOnTick: widget.rebuildOnTick,
        child: Builder(builder: (context) => widget.builder(context, flow)),
      );
}

class _MotionScope<T extends Object> extends InheritedWidget {
  const _MotionScope(
      {required this.flow, required this.rebuildOnTick, required super.child});
  final MotionFlow<T> flow;
  final bool rebuildOnTick;
  @override
  bool updateShouldNotify(_MotionScope<T> oldWidget) =>
      oldWidget.flow != flow || !rebuildOnTick || !oldWidget.rebuildOnTick;
}

/// Keeps shared sources mounted and takes interaction out of departing groups.
class MotionGroup<T extends Object> extends StatelessWidget {
  const MotionGroup({
    super.key,
    required this.flow,
    required this.visibleAt,
    required this.child,
  });
  final MotionFlow<T> flow;
  final Set<T> visibleAt;
  final Widget child;
  @override
  Widget build(BuildContext context) => AnimatedBuilder(
        animation: flow,
        child: child,
        builder: (_, content) {
          final interactive = visibleAt.contains(flow.value.target);
          final opacity = visibleAt
              .fold(0.0, (sum, route) => sum + flow.value.weight(route))
              .clamp(0.0, 1.0);
          return ExcludeSemantics(
            excluding: !interactive,
            child: IgnorePointer(
              ignoring: !interactive,
              child: Opacity(
                opacity: opacity,
                child: TickerMode(enabled: opacity > 0, child: content!),
              ),
            ),
          );
        },
      );
}

/// A full-screen page whose slide follows the same interruptible flow as shared
/// elements. The page stays mounted until its remaining weight reaches zero.
class MotionPageLayer<T extends Object> extends StatelessWidget {
  const MotionPageLayer({
    super.key,
    required this.flow,
    required this.destination,
    required this.builder,
    this.retainedFor = const {},
    this.transitionBuilder,
  });
  final MotionFlow<T> flow;
  final T destination;
  final WidgetBuilder builder;
  final Set<T> retainedFor;

  /// Render the page with the current interruptible flow weight, from 0 to 1.
  /// Overrides the nearest WiredStyle.pageBuilder for this page only.
  final WiredMotionBuilder? transitionBuilder;
  @override
  Widget build(BuildContext context) {
    final transition = transitionBuilder ?? WiredStyle.of(context).pageBuilder;
    final shell = context.dependOnInheritedWidgetOfExactType<_MotionScope<T>>();
    final reuse = shell != null && shell.flow == flow && !shell.rebuildOnTick;
    return AnimatedBuilder(
      animation: flow,
      child: reuse ? Builder(builder: builder) : null,
      builder: (context, child) {
        final weight = retainedFor
            .fold(
              flow.value.weight(destination),
              (sum, child) => sum + flow.value.weight(child),
            )
            .clamp(0.0, 1.0);
        final selected = flow.value.target == destination;
        if (weight == 0 &&
            !selected &&
            !retainedFor.contains(flow.value.target)) {
          return const SizedBox.shrink();
        }
        final content = child ?? Builder(builder: builder);
        final page = ExcludeSemantics(
          excluding: !selected,
          child: IgnorePointer(
            ignoring: !selected,
            child: ExcludeFocus(
              excluding: !selected,
              child: TickerMode(
                enabled: selected || flow.value.weight(destination) > 0,
                child: transition?.call(context, weight, content) ?? content,
              ),
            ),
          ),
        );
        if (transition != null) return page;
        final sign = Directionality.of(context) == TextDirection.ltr ? 1 : -1;
        return FractionalTranslation(
          translation: Offset(sign * (1 - weight), 0),
          child: page,
        );
      },
    );
  }
}

/// One tab and the destinations that occupy its page, including details.
@immutable
class MotionTabPage<T extends Object> {
  const MotionTabPage({required this.destinations, required this.child});
  final Set<T> destinations;
  final Widget child;
}

/// Interruptible horizontal tab switch backed by the host's existing flow.
/// Assign each destination to exactly one page. Unvisited tabs stay unmounted.
/// Once visited, each tab retains its scroll position and local controls while
/// offstage. A programmatic retarget reuses the current projected geometry.
class MotionTabStage<T extends Object> extends StatefulWidget {
  const MotionTabStage(
      {super.key,
      required this.flow,
      required this.pages,
      this.limitBackgroundTickers = true});
  final MotionFlow<T> flow;
  final List<MotionTabPage<T>> pages;

  /// Only the target and most prominent outgoing tab need ongoing internal
  /// animations. All visible layers keep their original geometry and paint.
  /// Disable for content that relies on simultaneous live tab tickers.
  final bool limitBackgroundTickers;
  @override
  State<MotionTabStage<T>> createState() => _MotionTabStageState<T>();
}

// A visited page has one cached wrapper tree. A route can animate *inside* a
// tab (e.g. player to lyrics) while every tab's projection remains unchanged.
typedef _TabFrame = ({
  bool active,
  bool visible,
  bool ticking,
  double offset,
  Widget child,
  Widget layer,
});

class _MotionTabStageState<T extends Object> extends State<MotionTabStage<T>> {
  final _frames = <_TabFrame?>[];
  List<double> _weights = const [];
  Widget? _stack;

  @override
  void didUpdateWidget(MotionTabStage<T> oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.flow != widget.flow) {
      _frames.clear();
      _stack = null;
    }
  }

  @override
  Widget build(BuildContext context) => AnimatedBuilder(
        animation: widget.flow,
        builder: (context, _) {
          final pose = widget.flow.value;
          final pages = widget.pages;
          final index =
              pages.indexWhere((p) => p.destinations.contains(pose.target));
          if (index < 0) {
            throw StateError(
                'No tab declares the current target ${pose.target}.');
          }
          final sign =
              Directionality.of(context) == TextDirection.ltr ? 1.0 : -1.0;
          var dirty = _stack == null || _frames.length != pages.length;
          if (_frames.length != pages.length) _frames.length = pages.length;
          if (_weights.length != pages.length) {
            _weights = List.filled(pages.length, 0.0);
          }
          var outgoing = -1;
          for (var i = 0; i < pages.length; i++) {
            var weight = 0.0;
            for (final id in pages[i].destinations) {
              weight += pose.weight(id);
            }
            _weights[i] = weight;
            if (i != index &&
                weight > 0 &&
                (outgoing == -1 || weight > _weights[outgoing])) outgoing = i;
          }
          double before = 0;
          for (var i = 0; i < pages.length; i++) {
            final active = i == index;
            final weight = _weights[i];
            final visible = weight > 0 || active;
            final ticking = visible &&
                (active || i == outgoing || !widget.limitBackgroundTickers);
            // Before and after are continuous as a gesture reverses or a third
            // destination takes over. For a two-page switch, both edges coincide.
            final after = (1 - before - weight).clamp(0.0, 1.0);
            final offset = sign * (before - after);
            before += weight;
            final last = _frames[i];
            if (!visible && last == null) continue;
            final child = pages[i].child;
            if (last != null &&
                last.active == active &&
                last.visible == visible &&
                last.ticking == ticking &&
                last.offset == offset &&
                identical(last.child, child)) {
              continue;
            }
            dirty = true;
            _frames[i] = (
              active: active,
              visible: visible,
              ticking: ticking,
              offset: offset,
              child: child,
              layer: Offstage(
                key: ValueKey(i),
                offstage: !visible,
                child: TickerMode(
                  enabled: ticking,
                  child: ExcludeFocus(
                    excluding: !active,
                    child: ExcludeSemantics(
                      excluding: !active,
                      child: IgnorePointer(
                        ignoring: !active,
                        child: FractionalTranslation(
                          translation: Offset(offset, 0),
                          child: RepaintBoundary(child: child),
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            );
          }
          assert((before - 1).abs() < 1e-6,
              'Map every active destination to exactly one MotionTabPage.');
          if (dirty) {
            _stack = ClipRect(
              child: Stack(fit: StackFit.expand, children: [
                for (final frame in _frames)
                  if (frame != null) frame.layer,
              ]),
            );
          }
          return _stack!;
        },
      );
}

/// Moves bottom chrome off the viewport as immersive destinations take over.
/// Once hidden it is unmounted, releasing the shared backdrop texture.
class MotionTabBarLayer<T extends Object> extends StatelessWidget {
  const MotionTabBarLayer(
      {super.key,
      required this.flow,
      required this.visibleAt,
      required this.child});
  final MotionFlow<T> flow;
  final Set<T> visibleAt;
  final Widget child;
  @override
  Widget build(BuildContext context) => AnimatedBuilder(
        animation: flow,
        child: child,
        builder: (context, content) {
          final show = visibleAt.contains(flow.value.target);
          final amount = visibleAt
              .fold(0.0, (sum, id) => sum + flow.value.weight(id))
              .clamp(0.0, 1.0);
          if (amount <= 0 && !show) return const SizedBox.shrink();
          final clearance = MediaQuery.paddingOf(context).bottom + 114;
          return IgnorePointer(
              ignoring: !show,
              child: ExcludeFocus(
                  excluding: !show,
                  child: ExcludeSemantics(
                      excluding: !show,
                      child: Transform.translate(
                          offset: Offset(0, (1 - amount) * clearance),
                          child: content))));
        },
      );
}
