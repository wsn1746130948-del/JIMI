import 'package:flutter/widgets.dart';

import 'wired_style.dart';

/// A reversible local effect with one engine-owned clock.
///
/// Changing [active] drives progress from the current pose to 1 or 0. The first
/// frame starts at the requested endpoint. Reversing uses only the remaining
/// fraction of [duration]. A zero duration or the system's reduced-motion
/// setting selects the endpoint immediately and still invokes [builder].
///
/// Local settings take priority over [WiredStyle]. By default the child scales
/// from 0.96 to 1 over 280 ms with [Curves.easeInOutCubic]. Both endpoints stay
/// visible. Pass a builder to define a different visual path for this subtree.
class WiredMotion extends StatefulWidget {
  const WiredMotion({
    super.key,
    required this.active,
    required this.child,
    this.builder,
    this.duration,
    this.curve,
    this.onEnd,
  });

  final bool active;
  final Widget child;

  /// Receives bounded, eased progress and the same child on every tick.
  final WiredMotionBuilder? builder;

  /// Time for the full journey between the two endpoints.
  final Duration? duration;
  final Curve? curve;

  /// Called after a completed change, including immediate changes. Initial
  /// mounting, superseded targets and disposal do not trigger this callback.
  final VoidCallback? onEnd;

  @override
  State<WiredMotion> createState() => _WiredMotionState();
}

class _WiredMotionState extends State<WiredMotion>
    with SingleTickerProviderStateMixin {
  late final AnimationController _clock;
  late bool _target;
  Duration? _duration;
  Curve? _curve;
  int _generation = 0;

  @override
  void initState() {
    super.initState();
    _target = widget.active;
    _clock = AnimationController(vsync: this, value: _target ? 1 : 0);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _configure();
  }

  @override
  void didUpdateWidget(WiredMotion oldWidget) {
    super.didUpdateWidget(oldWidget);
    _configure();
  }

  void _configure() {
    final style = WiredStyle.of(context);
    final duration = MediaQuery.disableAnimationsOf(context)
        ? Duration.zero
        : widget.duration ??
            style.duration ??
            const Duration(milliseconds: 280);
    if (duration.isNegative) throw ArgumentError.value(duration, 'duration');
    final curve = widget.curve ?? style.curve ?? Curves.easeInOutCubic;
    final timingChanged = duration != _duration || curve != _curve;
    _duration = duration;
    _curve = curve;
    if (_target == widget.active && !(timingChanged && _clock.isAnimating)) {
      return;
    }
    _target = widget.active;
    final endpoint = _target ? 1.0 : 0.0;
    final remaining = duration * (endpoint - _clock.value).abs();
    final generation = ++_generation;
    void complete() {
      if (mounted && generation == _generation) widget.onEnd?.call();
    }

    if (remaining == Duration.zero) {
      _clock.value = endpoint;
      // A host may update the parent in onEnd. Wait for this build to finish.
      WidgetsBinding.instance.addPostFrameCallback((_) => complete());
      return;
    }
    // A canceled TickerFuture never completes, so an interrupted transition
    // cannot publish its previous target.
    _clock
        .animateTo(endpoint, duration: remaining, curve: curve)
        .then<void>((_) => complete());
  }

  @override
  Widget build(BuildContext context) {
    final builder = widget.builder ?? WiredStyle.of(context).motionBuilder;
    return AnimatedBuilder(
      animation: _clock,
      child: widget.child,
      builder: (context, child) {
        final progress = _clock.value;
        if (builder != null) return builder(context, progress, child!);
        return Transform.scale(scale: .96 + .04 * progress, child: child);
      },
    );
  }

  @override
  void dispose() {
    _clock.dispose();
    super.dispose();
  }
}
