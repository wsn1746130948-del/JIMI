// 维护说明（职责与约束）
// 聊天列表保持全屏视口，标题与输入栏独立悬浮在列表之上。
// 通过测得的标题／输入栏高度设置列表滚动内边距；输入框变高时复用原来的滚动控制器。
// SafeArea 只保护可点击控件，背景仍延伸到摄像头和系统栏区域。

import 'dart:math' as math;

import 'package:flet/flet.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/widgets.dart';

const _headerInkFade = LinearGradient(
  begin: Alignment.topCenter,
  end: Alignment.bottomCenter,
  colors: [
    Color(0x00000000),
    Color(0x0b000000),
    Color(0x28000000),
    Color(0x51000000),
    Color(0x80000000),
    Color(0xae000000),
    Color(0xd7000000),
    Color(0xf4000000),
    Color(0xff000000),
  ],
);

/// The same ListView/controller stays full-height behind the floating controls.
/// Size changes only update native scroll padding, never Python or message rows.
class FloatingChatControl extends StatefulWidget {
  const FloatingChatControl({super.key, required this.control});
  final Control control;

  @override
  State<FloatingChatControl> createState() => _FloatingChatControlState();
}

class _FloatingChatControlState extends State<FloatingChatControl> {
  double? _headerHeight, _composerHeight;

  void _measured(bool header, Size size) {
    if (!mounted) return;
    final previous = header ? _headerHeight : _composerHeight;
    if (previous != null && (previous - size.height).abs() < .5) return;
    setState(() {
      if (header) {
        _headerHeight = size.height;
      } else {
        _composerHeight = size.height;
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    // 内容列表始终占完整视口，用滚动内边距为悬浮头/输入栏留空间，保留原控制器和消息行身份。
    final media = MediaQuery.of(context);
    final fadeExtent = widget.control.getDouble('header_fade_extent', 0)!;
    final fadeInset = widget.control.getDouble('header_fade_inset', 0)!;
    // The Oxygen pager already supplies its full title inset. Its empty header
    // only measures that SafeArea; use it from frame one to avoid a 70px jump.
    final top = _headerHeight ?? media.padding.top + (fadeExtent > 0 ? 0 : 70);
    final bottom = _composerHeight ?? media.padding.bottom + 70;
    final side = widget.control.getDouble('horizontal_padding', 12)!;
    final topGap = widget.control.getDouble('content_top_padding', 10)!;
    final bottomGap = widget.control.getDouble('content_bottom_padding', 12)!;
    final content = widget.control.buildWidget('content')!;
    // Only the scrollable ink fades. The background, title and input controls
    // retain their original colors and hit regions, without a new blur pass.
    final messages = fadeExtent > 0
        ? ShaderMask(
            key: const ValueKey('floating-chat-header-fade'),
            blendMode: BlendMode.dstIn,
            shaderCallback: (bounds) {
              final end = (top - fadeInset).clamp(0.0, bounds.height);
              final start = math.max(0.0, end - fadeExtent);
              return _headerInkFade.createShader(
                Rect.fromLTRB(
                  0,
                  start,
                  bounds.width,
                  math.max(start + .001, end),
                ),
              );
            },
            child: content,
          )
        : content;
    return LayoutControl(
      control: widget.control,
      child: Stack(
        fit: StackFit.expand,
        clipBehavior: Clip.hardEdge,
        children: [
          Positioned.fill(
            child: Padding(
              padding: EdgeInsets.only(
                left: media.padding.left + side,
                right: media.padding.right + side,
              ),
              child: MediaQuery(
                data: media.copyWith(
                  // ListView's automatic SliverPadding preserves a full viewport.
                  // Its padding property is deliberately null on the Python side.
                  padding: EdgeInsets.only(
                    top: top + topGap,
                    bottom: bottom + bottomGap,
                  ),
                ),
                child: messages,
              ),
            ),
          ),
          Positioned(
            left: 0,
            right: 0,
            top: 0,
            child: _MeasuredSize(
              onSize: (size) => _measured(true, size),
              child: widget.control.buildWidget('header')!,
            ),
          ),
          Positioned(
            left: 0,
            right: 0,
            bottom: 0,
            child: _MeasuredSize(
              onSize: (size) => _measured(false, size),
              child: widget.control.buildWidget('composer')!,
            ),
          ),
        ],
      ),
    );
  }
}

class _MeasuredSize extends SingleChildRenderObjectWidget {
  const _MeasuredSize({required this.onSize, required super.child});
  final ValueChanged<Size> onSize;
  @override
  _MeasureRenderBox createRenderObject(BuildContext context) =>
      _MeasureRenderBox(onSize);
  @override
  void updateRenderObject(
    BuildContext context,
    _MeasureRenderBox renderObject,
  ) {
    renderObject.onSize = onSize;
  }
}

class _MeasureRenderBox extends RenderProxyBox {
  _MeasureRenderBox(this.onSize);
  ValueChanged<Size> onSize;
  Size? _previous;
  @override
  void performLayout() {
    super.performLayout();
    // 尺寸只在实际变化后帧尾上报，回调要求 render 仍附着，避免已退出聊天的旧测量改变布局。
    if (_previous == size) return;
    _previous = size;
    final measured = size;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (attached && size == measured) onSize(measured);
    });
  }
}
