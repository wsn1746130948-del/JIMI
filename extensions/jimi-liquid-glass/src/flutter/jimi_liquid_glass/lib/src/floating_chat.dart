import 'package:flet/flet.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/widgets.dart';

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
    final media = MediaQuery.of(context);
    final top = _headerHeight ?? media.padding.top + 70;
    final bottom = _composerHeight ?? media.padding.bottom + 70;
    final side = widget.control.getDouble('horizontal_padding', 12)!;
    final topGap = widget.control.getDouble('content_top_padding', 10)!;
    final bottomGap = widget.control.getDouble('content_bottom_padding', 12)!;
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
                child: widget.control.buildWidget('content')!,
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
    if (_previous == size) return;
    _previous = size;
    final measured = size;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (attached && size == measured) onSize(measured);
    });
  }
}
