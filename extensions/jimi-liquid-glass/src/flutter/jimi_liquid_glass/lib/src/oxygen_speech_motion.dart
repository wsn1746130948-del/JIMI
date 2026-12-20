import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';

/// Reports only the first moving surface and the last one settling. Speech is
/// scheduled by Android; dragging a list never sends per-frame platform calls.
class OxygenSpeechMotion extends StatefulWidget {
  const OxygenSpeechMotion({
    super.key,
    required this.enabled,
    required this.child,
  });

  final bool enabled;
  final Widget child;

  static void Function(Object, bool)? reporterOf(BuildContext context) {
    final scope = context.dependOnInheritedWidgetOfExactType<_MotionScope>();
    return scope?.report != null && TickerMode.valuesOf(context).enabled
        ? scope!.report
        : null;
  }

  @override
  State<OxygenSpeechMotion> createState() => _OxygenSpeechMotionState();
}

class _MotionScope extends InheritedWidget {
  const _MotionScope(this.report, {required super.child});

  final void Function(Object, bool)? report;

  @override
  bool updateShouldNotify(_MotionScope oldWidget) => oldWidget.report != report;
}

class _OxygenSpeechMotionState extends State<OxygenSpeechMotion>
    with WidgetsBindingObserver {
  static const _channel = MethodChannel('jimi/update_native');
  // During shell replacement, teardown of the old tree can follow creation of
  // its replacement. Each host releases only its own contribution.
  static final _activeHosts = <_OxygenSpeechMotionState>{};
  final _animations = <Object>{};
  final _scrolls = <BuildContext>{};
  Timer? _detachmentCheck;
  bool _foreground = true;

  static Future<void> _notifyNative(bool active) async {
    try {
      await _channel.invokeMethod<void>('setOxygenMotionActive', {
        'active': active,
      });
    } on MissingPluginException {
      // Desktop previews and older Android shells lack this optional hint.
    } on PlatformException {
      // Losing a scheduling hint must never interrupt a gesture.
    }
  }

  @override
  void initState() {
    super.initState();
    final binding = WidgetsBinding.instance;
    binding.addObserver(this);
    final state = binding.lifecycleState;
    _foreground = state == null || state == AppLifecycleState.resumed;
  }

  void _publish() {
    final wasActive = _activeHosts.isNotEmpty;
    if (widget.enabled &&
        _foreground &&
        (_animations.isNotEmpty || _scrolls.isNotEmpty)) {
      _activeHosts.add(this);
    } else {
      _activeHosts.remove(this);
    }
    if (wasActive != _activeHosts.isNotEmpty)
      unawaited(_notifyNative(!wasActive));
  }

  void _animation(Object owner, bool active) {
    if (active ? _animations.add(owner) : _animations.remove(owner)) _publish();
  }

  void _clearScrollsIfDetached() {
    // A route/list removed mid-fling need not dispatch a final ScrollEnd.
    _scrolls.removeWhere(
      (source) =>
          !source.mounted ||
          !TickerMode.getValuesNotifier(source).value.enabled ||
          Scrollable.maybeOf(source)?.position.isScrollingNotifier.value !=
              true,
    );
    if (_scrolls.isEmpty) {
      _detachmentCheck?.cancel();
      _detachmentCheck = null;
      _publish();
    }
  }

  bool _scroll(ScrollNotification event) {
    final source = event.context;
    if (!widget.enabled || !_foreground || source == null) return false;
    if (event is ScrollEndNotification && _scrolls.remove(source)) {
      if (_scrolls.isEmpty) {
        _detachmentCheck?.cancel();
        _detachmentCheck = null;
      }
      _publish();
    } else if (!_scrolls.contains(source) &&
        ((event is ScrollUpdateNotification && (event.scrollDelta ?? 0) != 0) ||
            (event is OverscrollNotification && event.overscroll != 0)) &&
        Scrollable.maybeOf(source)?.position.isScrollingNotifier.value ==
            true) {
      _scrolls.add(source);
      _detachmentCheck ??= Timer.periodic(
        const Duration(milliseconds: 350),
        (_) => _clearScrollsIfDetached(),
      );
      _publish();
    }
    return false;
  }

  void _reset() {
    _detachmentCheck?.cancel();
    _detachmentCheck = null;
    _scrolls.clear();
    _animations.clear();
    _publish();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _foreground = state == AppLifecycleState.resumed;
    if (!_foreground) {
      _scrolls.clear();
      _detachmentCheck?.cancel();
      _detachmentCheck = null;
    }
    _publish();
  }

  @override
  void didUpdateWidget(OxygenSpeechMotion oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!widget.enabled && oldWidget.enabled) _reset();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _reset();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => _MotionScope(
    widget.enabled ? _animation : null,
    child: NotificationListener<ScrollNotification>(
      onNotification: _scroll,
      child: widget.child,
    ),
  );
}
