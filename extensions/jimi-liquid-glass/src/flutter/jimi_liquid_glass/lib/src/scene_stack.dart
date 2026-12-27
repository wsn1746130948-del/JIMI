// 维护说明（职责与约束）
// 原生二级页面堆栈，处理入栈、退栈与页面过渡的生命周期。
// 快速返回或连续打开时以当前栈身份为准，防止旧动画收尾把已退出的内容重新挂回主界面。

import 'package:flet/flet.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/widgets.dart';

import 'scene_snapshot.dart';
import 'primary_navigation_gate.dart';
import 'chat_avatar_flight.dart';
import 'oxygen_speech_motion.dart';
import 'liquid_surface.dart' show LiquidScrollScope;

/// A tab change or a route push should not project every retained Flet page
/// again. Ordinary controls receive their own patches through Flet's
/// ControlInheritedNotifier. Still rebuild controls that delegate notification
/// to a parent, and propagate Flet properties resolved through the parent.
class RetainedSceneControl extends StatefulWidget {
  const RetainedSceneControl({super.key, required this.control});
  final Control control;

  @override
  State<RetainedSceneControl> createState() => _RetainedSceneControlState();
}

class _RetainedSceneControlState extends State<RetainedSceneControl> {
  ControlWidget? _view;
  (bool, bool?, Object?)? _inputs;

  @override
  Widget build(BuildContext context) {
    final control = widget.control;
    final inputs = (control.disabled, control.adaptive, control.get<Object>('key'));
    if (!identical(control, _view?.control) ||
        inputs != _inputs ||
        control.notifyParent ||
        control.internals?['skip_inherited_notifier'] == true) {
      _view = ControlWidget(control: control);
      _inputs = inputs;
    }
    return _view!;
  }
}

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
            children: [RetainedSceneControl(control: scene)],
          ),
      ],
    );
    return LayoutControl(
      control: control,
      // Keep this wrapper mounted when changing themes so retained lists and
      // native page snapshots are not recreated by a different widget ancestry.
      child: OxygenSpeechMotion(
        enabled: control.getBool('oxygen_speech_motion', false)!,
        child: LiquidScrollScope(
          enabled: control.getBool('liquid_scroll', false)!,
          child: PrimaryNavigationGate(
            enabled:
                scenes.length == 1 && control.getBool('liquid_scroll', false)!,
            child: scene,
          ),
        ),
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
  // 每个二级页面由 Python 下发的稳定 ID 区分。_coverage 记住各页上次报告的遮挡状态，
  // _covered 只描述当前栈顶。返回时旧页面需要恢复上次状态，不能假定它还在播放入场动画。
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
        // 同一页在打开详情、返回主界面时仍使用原来的 key。若改用下标或每次分配新 key，
        // 即便业务内容没变，也可能让列表、输入焦点及头像转场丢失原来的状态。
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
                    child: _RetainedRoute(
                      offstage:
                          i < widget.children.length - 2 ||
                          (_covered && i < widget.children.length - 1),
                      // 仅冻结紧邻栈顶的上一页。使用平台主视图时第 0 页走例外路径，
                      // 不能假定所有主页面的内容都能从同一张 Flutter 快照恢复。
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

// Offstage already handles focus traversal, hit testing and semantics. Preserve
// its geometry if only the height changes while a route is hidden, so rows in
// the return stack don't relayout at each step of another route's keyboard.
class _RetainedRoute extends Offstage {
  const _RetainedRoute({required super.offstage, required super.child});

  @override
  RenderOffstage createRenderObject(BuildContext context) =>
      _RenderRetainedRoute(offstage: offstage);
}

class _RenderRetainedRoute extends RenderOffstage {
  _RenderRetainedRoute({required super.offstage});
  BoxConstraints? _lastLayout;

  @override
  void performLayout() {
    // 这条优化只适用于离屏且宽度未变的页面。键盘升降通常只改变可用高度，
    // 旋转和分屏却可能改变换行与卡片宽度，重新显示时也必须按最新约束布局。
    if (offstage &&
        _lastLayout != null &&
        _lastLayout!.maxWidth == constraints.maxWidth) {
      child?.layout(_lastLayout!);
      return;
    }
    _lastLayout = constraints;
    super.performLayout();
  }
}
