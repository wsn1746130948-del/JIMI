// 维护说明（职责与约束）
// 居中圆角提示框的原生覆盖层，承接上层提示事件并处理显示时长与退出。
// 提示属于页面宿主；替换或销毁宿主后不得保留定时器或继续向旧 Overlay 插入控件。

import 'dart:async';

import 'package:flutter/material.dart';

/// A passive, transient overlay above whichever route (including a dialog)
/// currently has focus. It neither opens a route nor handles pointer events.
class RootCenterTip extends StatefulWidget {
  const RootCenterTip({super.key, required this.child});
  final Widget child;

  @override
  State<RootCenterTip> createState() => _RootCenterTipState();
}

class _RootCenterTipState extends State<RootCenterTip>
    with SingleTickerProviderStateMixin {
  late final _fade = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 140),
  );
  OverlayEntry? _entry;
  Timer? _timeout;

  @override
  void initState() {
    super.initState();
    // 帧后向根 Overlay 插入非交互提示，位于当前对话框之上；3200ms 后退场，销毁时取消定时器。
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      _entry = OverlayEntry(
        builder: (context) {
          final keyboard = MediaQuery.viewInsetsOf(context).bottom;
          return Positioned.fill(
            child: IgnorePointer(
              child: SafeArea(
                child: Padding(
                  padding: EdgeInsets.fromLTRB(16, 0, 16, keyboard),
                  child: Center(
                    child: FadeTransition(
                      opacity: _fade,
                      child: Material(
                        type: MaterialType.transparency,
                        child: Semantics(liveRegion: true, child: widget.child),
                      ),
                    ),
                  ),
                ),
              ),
            ),
          );
        },
      );
      Overlay.of(context, rootOverlay: true).insert(_entry!);
      _fade.forward();
      _timeout = Timer(const Duration(milliseconds: 3200), () {
        _fade.reverse().whenCompleteOrCancel(_remove);
      });
    });
  }

  void _remove() {
    // 先置空再移除/释放，允许动画取消完成回调和 dispose 重入而不重复释放同一 OverlayEntry。
    final entry = _entry;
    _entry = null;
    entry?.remove();
    entry?.dispose();
  }

  @override
  void dispose() {
    _timeout?.cancel();
    _remove();
    _fade.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => const SizedBox.shrink();
}
