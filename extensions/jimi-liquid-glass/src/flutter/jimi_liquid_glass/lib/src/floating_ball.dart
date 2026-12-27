import 'dart:async';
import 'dart:convert';
import 'dart:math' as math;
import 'dart:ui';

import 'package:flet/flet.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'music/music_navigation.dart';

/// This zero-size Flet host owns exactly one root overlay. Keeping it outside
/// the scene stack avoids relaying frames or rebuilding the current page while
/// a finger tracks the radial menu.
class FloatingBallControl extends StatefulWidget {
  const FloatingBallControl({super.key, required this.control});
  final Control control;

  @override
  State<FloatingBallControl> createState() => _FloatingBallControlState();
}

class _FloatingBallControlState extends State<FloatingBallControl> {
  static const _native = MethodChannel('jimi/floating_ball');
  OverlayEntry? _entry;
  bool _scheduled = false;
  String? _nativeConfiguration;
  bool get _android => !kIsWeb && defaultTargetPlatform == TargetPlatform.android;

  @override
  void initState() {
    super.initState();
    if (_android) {
      _native.setMethodCallHandler((call) async {
        if (call.method != 'action' || !mounted || !widget.control.getBool('enabled', false)!) return;
        final action = call.arguments;
        if (action is String) {
          MusicNavigation.of(context).leaveForShortcut();
          widget.control.triggerEvent('action', {'action': action});
        }
      });
    }
  }

  void _syncNative(bool enabled) {
    if (!_android) return;
    final values = {
      'enabled': enabled,
      'targets': enabled ? widget.control.get('targets') : const [],
      'accent': widget.control.getString('accent', '#3478DF'),
      'dark': widget.control.getBool('dark', false),
      // Secondary Android windows do not have the Flutter navigation dock.
      'bottom_offset': 12,
    };
    final serialized = jsonEncode(values);
    if (_nativeConfiguration == serialized) return;
    _nativeConfiguration = serialized;
    _native.invokeMethod<void>('configure', values).catchError((Object _) {
      _nativeConfiguration = null; // A reattached Android bridge can try again.
    });
  }

  void _synchronize() {
    if (_scheduled) return;
    _scheduled = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _scheduled = false;
      if (!mounted) return;
      final enabled = widget.control.getBool('enabled', false)!;
      _syncNative(enabled);
      if (!enabled) {
        _remove();
        return;
      }
      if (_entry == null) {
        _entry = OverlayEntry(builder: _buildOverlay);
        Overlay.of(context, rootOverlay: true).insert(_entry!);
      } else {
        _entry!.markNeedsBuild();
      }
    });
  }

  Widget _buildOverlay(BuildContext context) {
    final items = widget.control.get('targets');
    final targets = items is List
        ? items.whereType<Map>().where((item) => item['id'] is String && item['label'] is String)
            .take(6).map((item) => Map<String, String>.fromEntries(item.entries
                .where((entry) => entry.key is String && entry.value is String)
                .map((entry) => MapEntry(entry.key as String, entry.value as String))))
            .toList(growable: false)
        : <Map<String, String>>[];
    return Positioned.fill(child: FloatingBallPanel(
      targets: targets,
      dark: widget.control.getBool('dark', false)!,
      accent: HexColor.fromString(null, widget.control.getString('accent', '#3478DF'))
          ?? const Color(0xff3478df),
      bottomOffset: (widget.control.getDouble('bottom_offset', 96)!).isFinite
          ? widget.control.getDouble('bottom_offset', 96)!.clamp(12, 200).toDouble() : 96,
      onAction: (action) => widget.control.triggerEvent('action', {'action': action}),
    ));
  }

  void _remove() {
    final entry = _entry;
    _entry = null;
    entry?.remove();
    entry?.dispose();
  }

  @override
  Widget build(BuildContext context) {
    _synchronize();
    return LayoutControl(control: widget.control, child: const SizedBox.shrink());
  }

  @override
  void dispose() {
    _syncNative(false);
    if (_android) _native.setMethodCallHandler(null);
    _remove();
    super.dispose();
  }
}

class FloatingBallPanel extends StatefulWidget {
  const FloatingBallPanel({super.key, required this.targets, required this.dark,
    required this.accent, required this.bottomOffset, required this.onAction});
  final List<Map<String, String>> targets;
  final bool dark;
  final Color accent;
  final double bottomOffset;
  final ValueChanged<String> onAction;

  @override
  State<FloatingBallPanel> createState() => _FloatingBallPanelState();
}

class _FloatingBallPanelState extends State<FloatingBallPanel>
    with SingleTickerProviderStateMixin, WidgetsBindingObserver {
  static const _holdDelay = Duration(milliseconds: 250);
  static const _idleDelay = Duration(seconds: 4);
  static const _fadeDuration = Duration(milliseconds: 180);
  static const _repositionDuration = Duration(milliseconds: 220);
  late final _motion = AnimationController(vsync: this,
    duration: const Duration(milliseconds: 210),
    reverseDuration: const Duration(milliseconds: 150));
  final _surface = GlobalKey();
  List<Offset> _centers = const [];
  Timer? _idleTimer;
  bool _dimmed = false;
  bool _appActive = true;
  bool _keyboardVisible = false;
  bool _opened = false;
  int? _hovered;
  int? _pointer;
  MusicNavigation? _music;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _scheduleIdleFade();
  }

  @override
  void didUpdateWidget(FloatingBallPanel old) {
    super.didUpdateWidget(old);
    if (old.bottomOffset != widget.bottomOffset ||
        !listEquals(old.targets.map((e) => e['id']).toList(),
            widget.targets.map((e) => e['id']).toList())) {
      _close();
    }
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final music = MusicNavigation.of(context);
    if (music != _music) {
      _music?.ball(this, false);
      _music = music;
      music.ball(this, true);
    }
    final keyboardVisible = MediaQuery.viewInsetsOf(context).bottom > 0;
    if (keyboardVisible == _keyboardVisible) return;
    _keyboardVisible = keyboardVisible;
    if (_keyboardVisible) {
      _idleTimer?.cancel();
      _pointer = null;
      _opened = false;
      _hovered = null;
      _motion.reset();
    } else {
      _dimmed = false;
      _scheduleIdleFade();
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _appActive = state == AppLifecycleState.resumed;
    if (_appActive) {
      _wake();
      _scheduleIdleFade();
    } else {
      _idleTimer?.cancel();
      _pointer = null;
      _close();
    }
  }

  void _scheduleIdleFade() {
    _idleTimer?.cancel();
    if (!_appActive || _keyboardVisible || _opened || _pointer != null || _dimmed) return;
    _idleTimer = Timer(_idleDelay, () => setState(() => _dimmed = true));
  }

  void _wake() {
    _idleTimer?.cancel();
    if (_dimmed) setState(() => _dimmed = false);
  }

  void _onPointerDown(PointerDownEvent event) {
    if (_pointer != null) return;
    _pointer = event.pointer;
    _wake();
  }

  void _open() {
    if (_opened || _pointer == null || _centers.isEmpty) return;
    setState(() { _opened = true; _hovered = null; });
    HapticFeedback.selectionClick();
    if (MediaQuery.disableAnimationsOf(context)) {
      _motion.value = 1;
    } else {
      _motion.forward();
    }
  }

  void _close() {
    if (!_opened) return;
    setState(() { _opened = false; _hovered = null; });
    _motion.reverse();
    _scheduleIdleFade();
  }

  int? _targetAt(Offset global) {
    final render = _surface.currentContext?.findRenderObject();
    if (render is! RenderBox || !_opened) return null;
    final local = render.globalToLocal(global);
    int? hover;
    var distance = 35.0;
    for (var index = 0; index < _centers.length; index++) {
      final current = (local - _centers[index]).distance;
      if (current < distance) { distance = current; hover = index; }
    }
    return hover;
  }

  void _track(Offset global) {
    final hover = _targetAt(global);
    if (_hovered == hover) return;
    setState(() => _hovered = hover);
    if (hover != null) HapticFeedback.selectionClick();
  }

  void _choose(int? index) {
    _close();
    if (index == null) return;
    final action = index == 0 ? 'manage' : widget.targets[index - 1]['id'];
    if (action != null) _dispatch(action);
  }

  void _dispatch(String action) {
    _music?.leaveForShortcut();
    widget.onAction(action);
  }

  void _returnHome() {
    if (_opened) return;
    _wake();
    _scheduleIdleFade();
    _dispatch('return_home');
  }

  void _clearPointer(PointerEvent event) {
    if (_pointer != event.pointer) return;
    _pointer = null;
    // Flutter's long-press cancel callback is only guaranteed before acceptance.
    if (event is PointerCancelEvent) _close();
    _scheduleIdleFade();
  }

  IconData _icon(String? name) => switch (name) {
    'chat' => Icons.chat_bubble_outline_rounded,
    'search' => Icons.search_rounded,
    'home' => Icons.home_outlined,
    'person' || 'mine' || 'account' => Icons.person_outline_rounded,
    'life' => Icons.spa_outlined,
    'history' => Icons.history_rounded,
    'star' || 'favorites' => Icons.star_border_rounded,
    'functions' || 'apps' => Icons.widgets_outlined,
    'ai' => Icons.auto_awesome_outlined,
    'settings' || 'appearance' => Icons.tune_rounded,
    'palette' => Icons.palette_outlined,
    'delete' => Icons.delete_outline_rounded,
    'feedback' => Icons.feedback_outlined,
    _ => Icons.apps_rounded,
  };

  Color get _foreground => widget.dark ? Colors.white : const Color(0xff24272d);
  Color get _fill => widget.dark ? const Color(0xff292d35) : Colors.white;

  Widget _circle({
    required IconData icon,
    required bool selected,
    double size = 48,
  }) {
    final foreground = selected ? widget.accent : _foreground;
    return AnimatedScale(
      scale: selected ? 1.13 : 1,
      duration: const Duration(milliseconds: 100),
      child: Container(
        width: size,
        height: size,
        decoration: BoxDecoration(
          shape: BoxShape.circle,
          boxShadow: [
            BoxShadow(
              color: Colors.black.withValues(alpha: .14),
              blurRadius: 13,
              offset: const Offset(0, 3),
            ),
          ],
        ),
        child: ClipOval(
          child: BackdropFilter(
            filter: ImageFilter.blur(sigmaX: 12, sigmaY: 12),
            child: Material(
              color: _fill.withValues(alpha: selected ? .94 : .82),
              shape: CircleBorder(
                side: BorderSide(color: foreground.withValues(alpha: .14)),
              ),
              child: Center(child: Icon(icon, size: 23, color: foreground)),
            ),
          ),
        ),
      ),
    );
  }

  String _label(int index) =>
      index == 0 ? '管理悬浮球' : widget.targets[index - 1]['label'] ?? '';

  Widget _highlightLabel(Offset center, int index, double width, EdgeInsets safe) {
    const labelWidth = 116.0;
    final right = math.max(safe.left, width - safe.right - labelWidth);
    final left = (center.dx - labelWidth / 2).clamp(safe.left, right).toDouble();
    return Positioned(
      top: math.max(safe.top + 2, center.dy - 56),
      left: left,
      width: labelWidth,
      child: IgnorePointer(
        child: Center(
          child: DecoratedBox(
            decoration: BoxDecoration(
              color: _fill,
              borderRadius: BorderRadius.circular(14),
            ),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
              child: Text(
                _label(index),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(fontSize: 12, color: _foreground),
              ),
            ),
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    if (MediaQuery.viewInsetsOf(context).bottom > 0) {
      return const SizedBox.shrink();
    }
    final reduceMotion = MediaQuery.disableAnimationsOf(context);
    final safe = MediaQuery.paddingOf(context);
    final music = _music!;
    return ListenableBuilder(listenable: music, child: _buildMainBall(), builder: (_, child) {
      if (music.hasSheet) return const SizedBox.shrink();
      return LayoutBuilder(
        builder: (context, box) => TweenAnimationBuilder<double>(
          tween: Tween<double>(
            end: music.clearance(box.biggest, safe, widget.bottomOffset.clamp(12, 200).toDouble()),
          ),
          duration: reduceMotion ? Duration.zero : _repositionDuration,
          curve: Curves.easeOutCubic,
          child: child,
          builder: (context, bottomOffset, mainBall) =>
              _buildPanel(context, box, bottomOffset, mainBall!),
        ),
      );
    });
  }

  Widget _buildPanel(
    BuildContext context,
    BoxConstraints box,
    double bottomOffset,
    Widget mainBall,
  ) {
    final safe = MediaQuery.paddingOf(context);
    final bottom = safe.bottom + bottomOffset;
    final anchor = Offset(
      box.maxWidth - safe.right - 30,
      math.max(safe.top + 28, box.maxHeight - bottom - 24),
    );
    // Six shortcuts plus management remain inside the upper-left quarter.
    final count = widget.targets.length + 1;
    final radius = math.min(
      210.0,
      math.min(anchor.dx - safe.left - 30, anchor.dy - safe.top - 30),
    );
    _centers = radius < 48
        ? const []
        : List.generate(count, (index) {
            final angle =
                math.pi + math.pi / 2 * index / math.max(1, count - 1);
            return anchor + Offset(math.cos(angle), math.sin(angle)) * radius;
          });
    return Material(
      type: MaterialType.transparency,
      child: Stack(
        key: _surface,
        clipBehavior: Clip.none,
        children: [
          if (_opened)
            const Positioned.fill(
              child: AbsorbPointer(child: SizedBox.expand()),
            ),
          AnimatedBuilder(
            animation: _motion,
            builder: (context, _) {
              if (_motion.isDismissed) return const SizedBox.shrink();
              final progress = Curves.easeOutCubic.transform(_motion.value);
              final balls = <Widget>[];
              for (var index = 0; index < _centers.length; index++) {
                final center = Offset.lerp(anchor, _centers[index], progress)!;
                balls.add(
                  Positioned(
                    left: center.dx - 24,
                    top: center.dy - 24,
                    child: IgnorePointer(
                      child: Opacity(
                        opacity: progress,
                        child: Transform.scale(
                          scale: .72 + .28 * progress,
                          child: Semantics(
                            label: _label(index),
                            child: _circle(
                              icon: index == 0
                                  ? Icons.add_rounded
                                  : _icon(widget.targets[index - 1]['icon']),
                              selected: _hovered == index,
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
                );
              }
              final hover = _hovered;
              if (hover != null && hover < _centers.length) {
                final center = Offset.lerp(anchor, _centers[hover], progress)!;
                balls.add(_highlightLabel(center, hover, box.maxWidth, safe));
              }
              return Stack(clipBehavior: Clip.none, children: balls);
            },
          ),
          Positioned(
            left: anchor.dx - 24,
            top: 0,
            // Move the retained button and its hit region together.
            child: Transform.translate(
              offset: Offset(0, anchor.dy - 24),
              child: mainBall,
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildMainBall() => Semantics(
    button: true,
    label: '返回首页',
    hint: '长按后拖到快捷入口，松手打开',
    onTap: _returnHome,
    child: Listener(
      onPointerDown: _onPointerDown,
      onPointerUp: _clearPointer,
      onPointerCancel: _clearPointer,
      child: RawGestureDetector(
        behavior: HitTestBehavior.opaque,
        excludeFromSemantics: true,
        gestures: {
          TapGestureRecognizer:
              GestureRecognizerFactoryWithHandlers<TapGestureRecognizer>(
                TapGestureRecognizer.new,
                (tap) => tap.onTap = _returnHome,
              ),
          LongPressGestureRecognizer:
              GestureRecognizerFactoryWithHandlers<LongPressGestureRecognizer>(
                () => LongPressGestureRecognizer(duration: _holdDelay),
                (hold) {
                  hold.onLongPressStart = (_) => _open();
                  hold.onLongPressMoveUpdate = (details) =>
                      _track(details.globalPosition);
                  hold.onLongPressEnd = (details) =>
                      _choose(_targetAt(details.globalPosition));
                  hold.onLongPressCancel = _close;
                },
              ),
        },
        child: SizedBox(
          width: 48,
          height: 48,
          child: Center(
            child: AnimatedOpacity(
              opacity: _dimmed ? .5 : 1,
              duration: _dimmed && !MediaQuery.disableAnimationsOf(context)
                  ? _fadeDuration
                  : Duration.zero,
              child: _circle(
                icon: _opened ? Icons.close_rounded : Icons.home_outlined,
                size: 44,
                selected: _opened,
              ),
            ),
          ),
        ),
      ),
    ),
  );

  @override
  void dispose() {
    _music?.ball(this, false);
    WidgetsBinding.instance.removeObserver(this);
    _idleTimer?.cancel();
    _motion.dispose();
    super.dispose();
  }
}
