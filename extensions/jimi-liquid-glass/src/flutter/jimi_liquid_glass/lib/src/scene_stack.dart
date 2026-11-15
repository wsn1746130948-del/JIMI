// 维护说明（职责与约束）
// 原生二级页面堆栈，处理入栈、退栈与页面过渡的生命周期。
// 快速返回或连续打开时以当前栈身份为准，防止旧动画收尾把已退出的内容重新挂回主界面。

import 'package:flet/flet.dart';
import 'package:flutter/widgets.dart';

import 'scene_snapshot.dart';
import 'chat_avatar_flight.dart';
import 'liquid_surface.dart' show LiquidScrollScope;

class SceneStackControl extends StatelessWidget {
  const SceneStackControl({super.key, required this.control});
  final Control control;

  @override
  Widget build(BuildContext context) {
    final scenes = control.children('controls');
    final scene = NativeSceneStack(
      advancedMaterial: control.getBool('advanced_material', false)!,
      platformPrimary: control.getBool('platform_primary', false)!,
      ids: scenes.map((scene) => scene.id).toList(),
      children: [
        for (final scene in scenes)
          Stack(
            fit: StackFit.expand,
            children: [ControlWidget(control: scene)],
          ),
      ],
    );
    return LayoutControl(
      control: control,
      // Keep this wrapper mounted when changing themes so retained lists and
      // native page snapshots are not recreated by a different widget ancestry.
      child: LiquidScrollScope(
        enabled: control.getBool('liquid_scroll', false)!,
        child: scene,
      ),
    );
  }
}

/// Like Navigator's retained routes: only the foreground and its immediate
/// return destination paint during motion. Hidden pages retain scroll/drafts.
class NativeSceneStack extends StatefulWidget {
  const NativeSceneStack({
    super.key,
    required this.ids,
    required this.children,
    this.advancedMaterial = false,
    this.platformPrimary = false,
  });
  final List<int> ids;
  final List<Widget> children;
  final bool advancedMaterial;
  final bool platformPrimary;

  @override
  State<NativeSceneStack> createState() => _NativeSceneStackState();
}

class _NativeSceneStackState extends State<NativeSceneStack> {
  final _avatars = ChatAvatarRegistry();
  bool _covered = false;
  int _notification = 0;
  final Map<int, bool> _coverage = {};
  final Map<int, FocusScopeNode> _focusScopes = {};

  @override
  void didUpdateWidget(NativeSceneStack oldWidget) {
    super.didUpdateWidget(oldWidget);
    // 退栈清理失去身份的焦点节点；切前景先释放旧输入连接，Offstage 本身不会关闭键盘连接。
    _coverage.removeWhere((id, _) => !widget.ids.contains(id));
    if (oldWidget.ids.lastOrNull != widget.ids.lastOrNull) {
      final previous = _focusScopes[oldWidget.ids.lastOrNull];
      if (previous?.hasFocus ?? false) {
        // IgnorePointer and Offstage retain an EditableText's input connection.
        // Release only the old route, before the new route can request focus.
        FocusManager.instance.primaryFocus?.unfocus();
      }
      ++_notification;
      _covered = _coverage[widget.ids.lastOrNull] ?? false;
    }
    final removed = _focusScopes.keys
        .where((id) => !widget.ids.contains(id))
        .toList();
    for (final id in removed) {
      _focusScopes.remove(id)?.dispose();
    }
  }

  @override
  void dispose() {
    for (final scope in _focusScopes.values) {
      scope.dispose();
    }
    super.dispose();
  }

  bool _motion(int id, SceneMotionNotification event) {
    // 覆盖通知推迟到帧后，序号和栈顶 ID 双重检查，防止上一次动画迟到回调改变新栈的可见性。
    _coverage[id] = event.covered;
    if (widget.ids.lastOrNull != id) return true;
    final serial = ++_notification;
    // A target change can arrive in didUpdateWidget. Commit after this build,
    // before the next movement frame, never setState on an ancestor mid-build.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted ||
          serial != _notification ||
          widget.ids.lastOrNull != id ||
          _covered == event.covered)
        return;
      setState(() => _covered = event.covered);
    });
    WidgetsBinding.instance.ensureVisualUpdate();
    return true;
  }

  @override
  Widget build(BuildContext context) => ChatAvatarScope(
    // 最多画前景和相邻返回页；更深页面仍保留状态，但失去焦点、命中、ticker 和绘制资格。
    registry: _avatars,
    child: Stack(
      fit: StackFit.expand,
      clipBehavior: Clip.hardEdge,
      children: [
        for (var i = 0; i < widget.children.length; i++)
          Positioned.fill(
            key: ValueKey(widget.ids[i]),
            child: NotificationListener<SceneMotionNotification>(
              onNotification: (event) => _motion(widget.ids[i], event),
              child: FocusScope(
                node: _focusScopes.putIfAbsent(
                  widget.ids[i],
                  () =>
                      FocusScopeNode(debugLabel: 'JIMI scene ${widget.ids[i]}'),
                ),
                canRequestFocus: i == widget.children.length - 1,
                descendantsAreFocusable: i == widget.children.length - 1,
                descendantsAreTraversable: i == widget.children.length - 1,
                child: TickerMode(
                  enabled: i == widget.children.length - 1,
                  child: IgnorePointer(
                    ignoring: i != widget.children.length - 1,
                    child: Offstage(
                      offstage:
                          i < widget.children.length - 2 ||
                          (_covered && i < widget.children.length - 1),
                      child: SceneSnapshot(
                        // At most one return-page texture, plus the moving page.
                        frozen:
                            !(widget.platformPrimary && i == 0) &&
                            i == widget.children.length - 2,
                        child: ChatAvatarScene(
                          id: widget.ids[i],
                          previous: i > 0 ? widget.ids[i - 1] : null,
                          child: widget.children[i],
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ),
      ],
    ),
  );
}
