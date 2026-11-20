import 'dart:convert';
import 'dart:math' as math;
import 'dart:ui';

import 'package:flet/flet.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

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
        if (action is String) widget.control.triggerEvent('action', {'action': action});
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
      'bottom_offset': widget.control.getDouble('bottom_offset', 96),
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
  late final _motion = AnimationController(vsync: this,
    duration: const Duration(milliseconds: 210),
    reverseDuration: const Duration(milliseconds: 150));
  final _surface = GlobalKey();
  List<Offset> _centers = const [];
  bool _opened = false;
  int? _hovered;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didUpdateWidget(FloatingBallPanel old) {
    super.didUpdateWidget(old);
    if (old.targets.map((e) => e['id']).join('|') != widget.targets.map((e) => e['id']).join('|')) {
      _close();
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) _close();
  }

  void _open() {
    if (_opened) return;
    setState(() { _opened = true; _hovered = null; });
    HapticFeedback.selectionClick();
    if (MediaQuery.disableAnimationsOf(context)) {
      _motion.value = 1;
    } else {
      _motion.forward();
    }
  }

  void _close() {
    if (!_opened && _motion.isDismissed) return;
    setState(() { _opened = false; _hovered = null; });
    _motion.reverse();
  }

  void _track(Offset global) {
    final render = _surface.currentContext?.findRenderObject();
    if (render is! RenderBox || !_opened) return;
    final local = render.globalToLocal(global);
    int? hover;
    var distance = 35.0;
    for (var index = 0; index < _centers.length; index++) {
      final current = (local - _centers[index]).distance;
      if (current < distance) { distance = current; hover = index; }
    }
    if (_hovered == hover) return;
    setState(() => _hovered = hover);
    if (hover != null) HapticFeedback.selectionClick();
  }

  void _choose(int? index) {
    _close();
    if (index == null) return;
    final action = index == 0 ? 'manage' : widget.targets[index - 1]['id'];
    if (action != null) widget.onAction(action);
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

  Widget _circle({required String label, required IconData icon, required bool selected,
      required VoidCallback onTap, double size = 48}) {
    final foreground = selected ? widget.accent : (widget.dark ? Colors.white : const Color(0xff24272d));
    final fill = widget.dark ? const Color(0xff292d35) : Colors.white;
    return Semantics(button: true, label: label, child: Tooltip(message: label,
      child: AnimatedScale(scale: selected ? 1.13 : 1,
        duration: const Duration(milliseconds: 100), child: Container(
          width: size, height: size,
          decoration: BoxDecoration(shape: BoxShape.circle,
            boxShadow: [BoxShadow(color: Colors.black.withValues(alpha: .14), blurRadius: 13, offset: const Offset(0, 3))]),
          child: ClipOval(child: BackdropFilter(filter: ImageFilter.blur(sigmaX: 12, sigmaY: 12),
            child: Material(color: fill.withValues(alpha: selected ? .94 : .82),
              shape: CircleBorder(side: BorderSide(color: foreground.withValues(alpha: .14))),
              child: InkWell(customBorder: const CircleBorder(), onTap: onTap,
                child: Center(child: Icon(icon, size: 23, color: foreground))))))))));
  }

  @override
  Widget build(BuildContext context) => LayoutBuilder(builder: (context, box) {
    final media = MediaQuery.of(context);
    final bottom = math.max(media.padding.bottom + widget.bottomOffset.clamp(12, 200), media.viewInsets.bottom + 16);
    final anchor = Offset(box.maxWidth - media.padding.right - 38,
      math.max(media.padding.top + 62, box.maxHeight - bottom - 26));
    // Six shortcuts plus management remain inside the upper-left quarter.
    final count = widget.targets.length + 1;
    final radius = math.min(210.0, math.min(anchor.dx - 30, anchor.dy - media.padding.top - 30)).clamp(80.0, 210.0);
    _centers = List.generate(count, (index) {
      final angle = math.pi + math.pi / 2 * index / math.max(1, count - 1);
      return anchor + Offset(math.cos(angle), math.sin(angle)) * radius;
    });
    return Material(type: MaterialType.transparency, child: Stack(key: _surface,
      clipBehavior: Clip.none, children: [
        if (_opened) Positioned.fill(child: GestureDetector(behavior: HitTestBehavior.opaque, onTap: _close)),
        AnimatedBuilder(animation: _motion, builder: (context, _) {
          final progress = Curves.easeOutCubic.transform(_motion.value);
          return Stack(clipBehavior: Clip.none, children: [
            for (var index = 0; index < count; index++)
              if (!_motion.isDismissed)
                Positioned(left: Offset.lerp(anchor, _centers[index], progress)!.dx - 24,
                  top: Offset.lerp(anchor, _centers[index], progress)!.dy - 24,
                  child: IgnorePointer(ignoring: !_opened, child: Opacity(opacity: progress,
                    child: Transform.scale(scale: .72 + .28 * progress,
                      child: _circle(label: index == 0 ? '管理悬浮球' : widget.targets[index - 1]['label']!,
                        icon: index == 0 ? Icons.add_rounded : _icon(widget.targets[index - 1]['icon']),
                        selected: _hovered == index, onTap: () => _choose(index)))))),
          ]);
        }),
        Positioned(left: anchor.dx - 26, top: anchor.dy - 26,
          child: GestureDetector(behavior: HitTestBehavior.opaque,
            onLongPressStart: (_) => _open(),
            onLongPressMoveUpdate: (details) => _track(details.globalPosition),
            onLongPressEnd: (details) { _track(details.globalPosition); _choose(_hovered); },
            onLongPressCancel: _close,
            child: _circle(label: '悬浮球，长按并拖到快捷功能',
              icon: _opened ? Icons.close_rounded : Icons.circle_outlined,
              size: 52, selected: _opened, onTap: () => _opened ? _close() : _open()))),
      ]));
  });

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _motion.dispose();
    super.dispose();
  }
}
