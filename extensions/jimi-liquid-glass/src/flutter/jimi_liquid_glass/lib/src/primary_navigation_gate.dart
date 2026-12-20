import 'dart:async';

import 'package:flutter/widgets.dart';

/// Both the dock and the moving pages report to their common scene ancestor.
class PrimaryNavigationMotion extends Notification {
  const PrimaryNavigationMotion(this.index, {required this.moving});
  final int index;
  final bool moving;
}

class PrimaryNavigationGate extends StatefulWidget {
  const PrimaryNavigationGate({super.key, required this.enabled, required this.child});
  final bool enabled;
  final Widget child;

  @override
  State<PrimaryNavigationGate> createState() => _PrimaryNavigationGateState();
}

class _PrimaryNavigationGateState extends State<PrimaryNavigationGate> {
  int? target;
  Timer? watchdog;

  // 底栏可先于 Python 构建目标页发出开始通知，页面弹簧落稳后才发出结束通知。
  // 只认可当前目标的结束事件，避免旧页面的动画提前解开新一次切换的交互锁。
  bool motion(PrimaryNavigationMotion event) {
    if (!widget.enabled) return false;
    if (event.moving) {
      if (target != event.index) setState(() => target = event.index);
      watchdog?.cancel();
      // An old host or a replaced route may never acknowledge a selection.
      watchdog = Timer(const Duration(milliseconds: 1200), unlock);
    } else if (event.index == target) {
      unlock();
    }
    return true;
  }

  // 正常结束和超时恢复共用出口。计时器只防止丢失通知后页面一直点不动，
  // 实际转场时长由页面动画决定，不能用延长这里的超时来改变动画速度。
  void unlock() {
    watchdog?.cancel();
    watchdog = null;
    if (mounted && target != null) setState(() => target = null);
  }

  @override
  void didUpdateWidget(PrimaryNavigationGate oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!widget.enabled) {
      watchdog?.cancel();
      target = null;
    }
  }

  @override
  void dispose() {
    watchdog?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => NotificationListener<PrimaryNavigationMotion>(
    onNotification: motion,
    // 保留原控件子树，仅拦截新的指针命中。这样转场中业务数据仍能更新，
    // 不需要卸载整页按钮，也不会丢失原有滚动位置。
    child: AbsorbPointer(absorbing: widget.enabled && target != null, child: widget.child),
  );
}
