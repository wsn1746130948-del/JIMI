// 维护说明（职责与约束）
// Flutter 功能入口网格与长按整理交互；本地动画负责让位，上层负责下载和保存顺序。
// 使用稳定功能 ID 维护拖动状态；布局变动、删除或离开页面时清理未完成的手势。

import 'dart:convert';

import 'package:flet/flet.dart';
import 'package:flutter/foundation.dart' show listEquals;
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';

class _EditingScope extends InheritedNotifier<ValueNotifier<bool>> {
  const _EditingScope({
    required ValueNotifier<bool> editing,
    required super.child,
  }) : super(notifier: editing);
}

class FunctionsSceneControl extends StatefulWidget {
  const FunctionsSceneControl({super.key, required this.control});
  final Control control;

  @override
  State<FunctionsSceneControl> createState() => _FunctionsSceneState();
}

class _FunctionsSceneState extends State<FunctionsSceneControl> {
  final editing = ValueNotifier(false);

  @override
  void dispose() {
    editing.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => LayoutControl(
    control: widget.control,
    child: _EditingScope(
      editing: editing,
      child: ValueListenableBuilder<bool>(
        valueListenable: editing,
        child: widget.control.buildWidget('content') ?? const SizedBox.shrink(),
        builder: (context, active, child) => AnimatedScale(
          scale: active ? .97 : 1,
          alignment: Alignment.topCenter,
          duration: const Duration(milliseconds: 240),
          curve: Curves.easeOutCubic,
          child: AnimatedSlide(
            offset: active ? const Offset(0, .006) : Offset.zero,
            duration: const Duration(milliseconds: 240),
            curve: Curves.easeOutCubic,
            child: child,
          ),
        ),
      ),
    ),
  );
}

class FunctionsGridControl extends StatefulWidget {
  const FunctionsGridControl({super.key, required this.control});
  final Control control;

  @override
  State<FunctionsGridControl> createState() => _FunctionsGridState();
}

class _FunctionsGridState extends State<FunctionsGridControl>
    with SingleTickerProviderStateMixin {
  final _grid = GlobalKey();
  late final Ticker _scrollTicker = createTicker(_autoScroll);
  Map<String, Map> _items = {};
  List<String> _order = [], _sourceOrder = [], _beforeDrag = [];
  String? _dragging;
  bool _editing = false, _inside = false;
  Offset? _pointer;
  Duration? _lastScrollTick;
  double _slotWidth = 1;
  int _columns = 4;
  ValueNotifier<bool>? _sceneEditing;
  static const _tileHeight = 94.0;
  static const _duration = Duration(milliseconds: 220);

  @override
  void initState() {
    super.initState();
    _readItems();
  }

  // 先同步数据和顺序再进入 build；集合变化取消拖动，同集合的迟到顺序确认不打断当前手势。
  void _readItems() {
    final values = widget.control.get('items');
    final next = <String, Map>{};
    if (values is List) {
      for (final value in values) {
        if (value is Map &&
            value['id'] is String &&
            (value['id'] as String).isNotEmpty) {
          next.putIfAbsent(value['id'], () => value);
        }
      }
    }
    final nextOrder = next.keys.toList();
    if (!listEquals(nextOrder, _sourceOrder)) {
      final sameIds =
          nextOrder.length == _order.length &&
          nextOrder.toSet().containsAll(_order);
      // The previous completed drag may be acknowledged while another drag
      // is already held. Keep that active preview if its items still exist.
      if (_dragging == null || !sameIds) {
        _dragging = null;
        _stopScroll();
        _order = nextOrder.toList();
      }
      _sourceOrder = nextOrder;
    }
    _items = next;
  }

  @override
  void didUpdateWidget(FunctionsGridControl oldWidget) {
    super.didUpdateWidget(oldWidget);
    _readItems();
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _sceneEditing = context
        .dependOnInheritedWidgetOfExactType<_EditingScope>()
        ?.notifier;
  }

  // 只回传稳定 ID 和最终排列；安装、隐藏和持久化都由 Python 功能库负责。
  void _emit(String action, {String? id}) {
    widget.control.triggerEvent('action', {
      'payload': jsonEncode({
        'action': action,
        if (id != null) 'id': id,
        'order': _order,
      }),
    });
  }

  void _edit(bool value) {
    if (_editing == value) return;
    setState(() => _editing = value);
    _sceneEditing?.value = value;
  }

  // 保留拖动前顺序用于取消回滚；页面缩放提示与网格共用上层 editing 通知器。
  void _startDrag(String id) {
    _edit(true);
    setState(() {
      _dragging = id;
      _beforeDrag = _order.toList();
      _inside = true;
    });
  }

  // 把全局手指位置换到网格坐标，中心热区触发让位，边缘只更新连续滚动意图。
  void _moveDrag(Offset global) {
    _pointer = global;
    final render = _grid.currentContext?.findRenderObject();
    if (_dragging == null || render is! RenderBox || !render.hasSize) return;
    final point = render.globalToLocal(global);
    _inside = (Offset.zero & render.size).inflate(12).contains(point);
    if (_inside && _order.length > 1) {
      final column = (point.dx / _slotWidth).floor().clamp(0, _columns - 1);
      final row = (point.dy / _tileHeight).floor().clamp(
        0,
        (_order.length - 1) ~/ _columns,
      );
      final slot = (row * _columns + column).clamp(0, _order.length - 1);
      final center = Offset(
        (slot % _columns + .5) * _slotWidth,
        (slot ~/ _columns + .5) * _tileHeight,
      );
      final hot = Rect.fromCenter(
        center: center,
        width: _slotWidth * .76,
        height: _tileHeight * .76,
      );
      if (hot.contains(point) && _order[slot] != _dragging) {
        setState(() {
          _order.remove(_dragging);
          _order.insert(slot, _dragging!);
        });
      }
    }
    if (!_scrollTicker.isActive) _scrollTicker.start();
  }

  // 按实际帧间隔累计滚动距离，滚动后重算槽位；没有滚动空间即停止 ticker。
  void _autoScroll(Duration elapsed) {
    final previous = _lastScrollTick;
    _lastScrollTick = elapsed;
    if (previous == null || _pointer == null || _dragging == null) return;
    final scrollable = Scrollable.maybeOf(context);
    final render = scrollable?.context.findRenderObject();
    if (scrollable == null || render is! RenderBox || !render.hasSize) {
      _scrollTicker.stop();
      _lastScrollTick = null;
      return;
    }
    final local = render.globalToLocal(_pointer!);
    const edge = 48.0;
    final speed = local.dy < edge
        ? -((edge - local.dy) / edge).clamp(0.0, 1.0)
        : local.dy > render.size.height - edge
        ? ((local.dy - render.size.height + edge) / edge).clamp(0.0, 1.0)
        : 0.0;
    final position = scrollable.position;
    final next =
        (position.pixels +
                speed * 500 * (elapsed - previous).inMicroseconds / 1000000)
            .clamp(position.minScrollExtent, position.maxScrollExtent);
    if (next != position.pixels) {
      position.jumpTo(next);
      _moveDrag(_pointer!);
    } else {
      _scrollTicker.stop();
      _lastScrollTick = null;
    }
  }

  void _stopScroll() {
    if (_scrollTicker.isActive) _scrollTicker.stop();
    _lastScrollTick = null;
    _pointer = null;
  }

  // 移出网格或取消时恢复原序；只有有效落点且顺序改变才发送一次 reorder。
  void _finishDrag({bool cancel = false}) {
    if (_dragging == null) return;
    final commit = !cancel && _inside;
    setState(() {
      _dragging = null;
      if (!commit) _order = _beforeDrag.toList();
    });
    _stopScroll();
    if (commit && !listEquals(_order, _beforeDrag)) _emit('reorder');
  }

  @override
  void dispose() {
    _scrollTicker.dispose();
    // 子节点销毁不可同步标脏正在构建的父级；下一帧尝试退出整理态，父级已销毁则忽略。
    final editing = _sceneEditing;
    if (_editing && editing != null) {
      // Parent can be rebuilding/disposed, so do not dirty it from child dispose.
      WidgetsBinding.instance.addPostFrameCallback((_) {
        try {
          editing.value = false;
        } on FlutterError {
          /* Scene was removed too. */
        }
      });
    }
    super.dispose();
  }

  Widget _icon(Map item, Color accent) {
    final path = item['icon'];
    final fallback = Icon(Icons.extension_rounded, size: 28, color: accent);
    return Container(
      width: 50,
      height: 50,
      decoration: BoxDecoration(
        color: accent.withValues(alpha: .10),
        borderRadius: BorderRadius.circular(15),
      ),
      clipBehavior: Clip.antiAlias,
      child: path is String && path.isNotEmpty
          ? Image.file(
              File(path),
              fit: BoxFit.cover,
              cacheWidth: 144,
              cacheHeight: 144,
              errorBuilder: (_, _, _) => fallback,
            )
          : fallback,
    );
  }

  Widget _tile(String id, Color accent, bool dark, {bool feedback = false}) {
    final item = _items[id]!;
    return Material(
      color: Colors.transparent,
      child: Container(
        decoration: feedback
            ? BoxDecoration(
                color: dark ? const Color(0xff282b33) : const Color(0xfffafcff),
                borderRadius: BorderRadius.circular(18),
                boxShadow: const [
                  BoxShadow(
                    color: Color(0x30000000),
                    blurRadius: 18,
                    offset: Offset(0, 8),
                  ),
                ],
              )
            : null,
        padding: const EdgeInsets.only(top: 8),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            _icon(item, accent),
            const SizedBox(height: 7),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 3),
              child: Text(
                item['name'] is String ? item['name'] : id,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                textAlign: TextAlign.center,
                style: TextStyle(
                  fontSize: 12,
                  color: dark ? Colors.white : const Color(0xff26323d),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final dark = widget.control.getBool('dark', false)!;
    final accent =
        widget.control.getColor('accent', context) ?? const Color(0xff2563eb);
    return LayoutControl(
      control: widget.control,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          SizedBox(
            height: 36,
            child: _editing
                ? Align(
                    alignment: Alignment.centerRight,
                    child: TextButton(
                      onPressed: _dragging == null ? () => _edit(false) : null,
                      child: const Text('完成'),
                    ),
                  )
                : null,
          ),
          if (_items.isEmpty)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 12),
              child: Text('在“我的”页面的功能管理中添加功能', textAlign: TextAlign.center),
            ),
          if (_items.isNotEmpty)
            LayoutBuilder(
              builder: (context, constraints) {
                _columns = constraints.maxWidth < 270 ? 3 : 4;
                _slotWidth = constraints.maxWidth / _columns;
                return Listener(
                  onPointerCancel: (_) => _finishDrag(cancel: true),
                  child: SizedBox(
                    key: _grid,
                    height: (_order.length / _columns).ceil() * _tileHeight,
                    child: Stack(
                      clipBehavior: Clip.none,
                      children: [
                        for (var i = 0; i < _order.length; i++)
                          AnimatedPositioned(
                            key: ValueKey(_order[i]),
                            duration: _duration,
                            curve: Curves.easeOutCubic,
                            left: (i % _columns) * _slotWidth,
                            top: (i ~/ _columns) * _tileHeight,
                            width: _slotWidth,
                            height: _tileHeight,
                            child: _entry(_order[i], accent, dark),
                          ),
                      ],
                    ),
                  ),
                );
              },
            ),
        ],
      ),
    );
  }

  Widget _entry(String id, Color accent, bool dark) {
    final placeholder = Center(
      child: Container(
        width: 50,
        height: 50,
        margin: const EdgeInsets.only(bottom: 20),
        decoration: BoxDecoration(
          color: accent.withValues(alpha: .06),
          borderRadius: BorderRadius.circular(15),
          border: Border.all(color: accent.withValues(alpha: .20)),
        ),
      ),
    );
    return Stack(
      clipBehavior: Clip.none,
      children: [
        Positioned.fill(
          child: LongPressDraggable<String>(
            data: id,
            delay: const Duration(milliseconds: 350),
            // 拖拽反馈放到根覆盖层，避免被网格/滚动区域裁剪；原槽位只保留占位提示。
            rootOverlay: true,
            maxSimultaneousDrags: !widget.control.disabled && _dragging == null
                ? 1
                : 0,
            dragAnchorStrategy: childDragAnchorStrategy,
            feedback: Transform.scale(
              scale: 1.12,
              child: SizedBox(
                width: _slotWidth,
                height: _tileHeight,
                child: _tile(id, accent, dark, feedback: true),
              ),
            ),
            childWhenDragging: placeholder,
            onDragStarted: () => _startDrag(id),
            onDragUpdate: (details) => _moveDrag(details.globalPosition),
            onDragEnd: (_) => _finishDrag(),
            child: Semantics(
              button: true,
              enabled: !widget.control.disabled,
              label: _items[id]!['name'] is String ? _items[id]!['name'] : id,
              onLongPress: widget.control.disabled ? null : () => _edit(true),
              child: GestureDetector(
                onTap: widget.control.disabled || _editing
                    ? null
                    : () => _emit('open', id: id),
                child: ExcludeSemantics(child: _tile(id, accent, dark)),
              ),
            ),
          ),
        ),
        if (_editing && _dragging != id)
          Positioned(
            right: 2,
            top: 0,
            child: Semantics(
              label: '移除${_items[id]!['name'] ?? id}',
              button: true,
              child: GestureDetector(
                onTap: !widget.control.disabled && _dragging == null
                    ? () => _emit('remove', id: id)
                    : null,
                child: Container(
                  width: 26,
                  height: 26,
                  decoration: BoxDecoration(
                    color: dark
                        ? const Color(0xff555963)
                        : const Color(0xffe3e6ed),
                    shape: BoxShape.circle,
                  ),
                  child: Icon(
                    Icons.remove,
                    size: 17,
                    color: dark ? Colors.white : Colors.black87,
                  ),
                ),
              ),
            ),
          ),
      ],
    );
  }
}
