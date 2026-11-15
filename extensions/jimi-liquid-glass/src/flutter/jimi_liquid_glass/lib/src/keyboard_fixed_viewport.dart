// 维护说明（职责与约束）
// 把键盘引起的可用高度变化与壁纸布局分开，避免输入时背景整体上移或重新裁切。
// 只固定应保持的背景／页面空间；输入框自身仍需遵守输入法避让与焦点规则。

import 'dart:math' as math;

import 'package:flet/flet.dart';
import 'package:flutter/widgets.dart';

class KeyboardFixedViewportControl extends StatelessWidget {
  const KeyboardFixedViewportControl({super.key, required this.control});
  final Control control;

  @override
  Widget build(BuildContext context) => LayoutControl(
    control: control,
    child: KeyboardFixedViewport(
      child: control.buildWidget('content') ?? const SizedBox.shrink(),
    ),
  );
}

/// Anchor only the wallpaper/native primary scene to its unobscured viewport.
/// The surrounding Scaffold and foreground chat composer still avoid the IME.
/// Fixed child constraints retain the image crop and Android platform-view size;
/// the keyboard simply covers the lower portion, including the primary dock.
class KeyboardFixedViewport extends StatefulWidget {
  const KeyboardFixedViewport({super.key, required this.child});
  final Widget child;

  @override
  State<KeyboardFixedViewport> createState() => _KeyboardFixedViewportState();
}

class _KeyboardFixedViewportState extends State<KeyboardFixedViewport> {
  Size? _unobscured;
  Size? _window;

  @override
  Widget build(BuildContext context) {
    // 同时读取真实 View 和继承 MediaQuery，避免 Scaffold 已消费键盘 inset 后误认为键盘关闭。
    final media = MediaQuery.maybeOf(context);
    // Scaffold removes viewInsets from its body MediaQuery after resizing it.
    // Read the actual FlutterView too, otherwise that body looks keyboard-free.
    final view = View.of(context);
    return LayoutBuilder(
      builder: (context, constraints) {
        // Constraints can change without this State rebuilding because the
        // Scaffold body's inherited keyboard inset has already been removed.
        final viewMedia = MediaQueryData.fromView(view);
        final keyboard = math.max(
          media?.viewInsets.bottom ?? 0,
          viewMedia.viewInsets.bottom,
        );
        final window = viewMedia.size;
        final size = constraints.biggest;
        if (!size.isFinite) return widget.child;
        if (_unobscured == null ||
            // 旋转/宽度变化必须重新估算；同一键盘过渡复用未遮挡尺寸，背景不随输入法反复裁切。
            keyboard <= 0 ||
            _unobscured!.width != size.width ||
            _window != window) {
          // Also handle first mounting/rotating while the keyboard is visible.
          // A full-height ancestor is already fixed and must not add IME twice.
          final available = math.max(0.0, window.height - size.height);
          _unobscured = Size(
            size.width,
            size.height + math.min(keyboard, available),
          );
          _window = window;
        }
        final retained = _unobscured!;
        return ClipRect(
          child: OverflowBox(
            alignment: Alignment.topLeft,
            minWidth: retained.width,
            maxWidth: retained.width,
            minHeight: retained.height,
            maxHeight: retained.height,
            child: RepaintBoundary(child: widget.child),
          ),
        );
      },
    );
  }
}
