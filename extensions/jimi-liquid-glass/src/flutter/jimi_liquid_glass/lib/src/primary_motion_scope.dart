import 'package:flet/flet.dart';
import 'package:flutter/widgets.dart';

import 'liquid_surface.dart';

class PrimaryMotionScopeControl extends StatelessWidget {
  const PrimaryMotionScopeControl({super.key, required this.control});
  final Control control;

  @override
  Widget build(BuildContext context) => LayoutControl(
    control: control,
    child: NativePrimaryMotionScope(
      moving: control.getBool('moving', false)!,
      child: control.buildWidget('content') ?? const SizedBox.shrink(),
    ),
  );
}

class _FrameSignal extends ChangeNotifier {
  void pulse() => notifyListeners();
}

/// One native page notification replaces a Python tree walk and a property
/// patch on every glass leaf. The notifier stays the same when motion starts
/// or stops, and also reaches surfaces inserted while a transition is running.
class NativePrimaryMotionScope extends StatefulWidget {
  const NativePrimaryMotionScope({
    super.key,
    required this.child,
    this.moving = false,
  });

  final Widget child;
  final bool moving;

  @override
  State<NativePrimaryMotionScope> createState() =>
      _NativePrimaryMotionScopeState();
}

class _NativePrimaryMotionScopeState extends State<NativePrimaryMotionScope> {
  final _signal = _FrameSignal();
  // Only explicitly grouped, non-overlapping leaf cards share this input.
  // Each retained primary pane owns its key so incoming/outgoing pages cannot
  // accidentally share a backdrop while their screen transforms differ.
  final _backdropKey = BackdropKey();
  Listenable? _ancestor;
  bool _tracking = false;
  bool _forceFrames = false;

  void _sync() {
    final ticker = TickerMode.valuesOf(context);
    final ancestor = ticker.enabled ? LiquidMotionScope.maybeOf(context) : null;
    if (!identical(ancestor, _ancestor)) {
      _ancestor?.removeListener(_signal.pulse);
      _ancestor = ancestor;
      _ancestor?.addListener(_signal.pulse);
    }
    // A native track already pulses on every transform change. Starting the
    // fallback clock as well doubles notifications across every glass leaf and
    // can keep scheduling frames while a delayed Python 'moving=false' arrives.
    // Keep the fallback only for the older Python/implicit-transform path.
    final tracking = widget.moving && ticker.enabled && ancestor == null;
    if (_tracking == tracking &&
        (!tracking || _forceFrames == ticker.forceFrames)) {
      return;
    }
    _tracking = tracking;
    _forceFrames = ticker.forceFrames;
    if (tracking) {
      LiquidTransformClock.addListener(
        _signal.pulse,
        forceFrames: _forceFrames,
      );
    } else {
      LiquidTransformClock.removeListener(_signal.pulse);
    }
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _sync();
  }

  @override
  void didUpdateWidget(NativePrimaryMotionScope oldWidget) {
    super.didUpdateWidget(oldWidget);
    _sync();
  }

  @override
  Widget build(BuildContext context) => LiquidMotionScope(
    motion: _signal,
    child: BackdropGroup(backdropKey: _backdropKey, child: widget.child),
  );

  @override
  void dispose() {
    LiquidTransformClock.removeListener(_signal.pulse);
    _ancestor?.removeListener(_signal.pulse);
    _signal.dispose();
    super.dispose();
  }
}
