import 'dart:math' as math;

import 'package:flutter/rendering.dart';
import 'package:flutter/widgets.dart';

import 'header_viewport.dart';

/// One compact scroll viewport, with measured buttons painted above its tail.
/// Only enough scroll clearance to expose the last row is inserted. Measuring
/// the actions happens during layout, without a setState/post-frame resize.
class DialogFloatingActions extends StatefulWidget {
  const DialogFloatingActions({
    super.key,
    required this.content,
    required this.actions,
  });
  final Widget content, actions;

  @override
  State<DialogFloatingActions> createState() => _DialogFloatingActionsState();
}

class _DialogFloatingActionsState extends State<DialogFloatingActions> {
  final _extent = _ActionExtent();

  @override
  Widget build(BuildContext context) => _FloatingLayout(
    extent: _extent,
    children: [
      ShaderMask(
        key: const ValueKey('dialog-content-fade'),
        blendMode: BlendMode.dstIn,
        shaderCallback: (rect) {
          final end = ((rect.height - 6) / math.max(1, rect.height)).clamp(
            0.0,
            1.0,
          );
          final start =
              ((rect.height - _extent.value) / math.max(1, rect.height)).clamp(
                0.0,
                end,
              );
          return LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: const [
              Color(0xffffffff),
              Color(0xffffffff),
              Color(0x00ffffff),
            ],
            stops: [0, start, end],
          ).createShader(rect);
        },
        child: RepaintBoundary(
          child: SingleChildScrollView(
            key: const ValueKey('dialog-form-scroll'),
            primary: false,
            child: _ActionClearance(extent: _extent, child: widget.content),
          ),
        ),
      ),
      IgnorePointer(
        key: const ValueKey('dialog-footer-blur'),
        child: ExcludeSemantics(
          child: LayoutBuilder(
            builder: (context, constraints) => RotatedBox(
              quarterTurns: 2,
              child: ProgressiveHeaderBlur(
                boundary: constraints.maxHeight,
                fadeExtent: constraints.maxHeight,
                sigma: 7,
              ),
            ),
          ),
        ),
      ),
      widget.actions,
    ],
  );
}

class _ActionExtent {
  double value = 0;
  final clearances = <_RenderActionClearance>{};

  void update(double next) {
    if (value == next) return;
    value = next;
    for (final box in clearances) {
      box.markNeedsLayout();
    }
  }
}

class _ActionClearance extends SingleChildRenderObjectWidget {
  const _ActionClearance({required this.extent, required super.child});
  final _ActionExtent extent;
  @override
  _RenderActionClearance createRenderObject(BuildContext context) =>
      _RenderActionClearance(extent);
}

class _RenderActionClearance extends RenderProxyBox {
  _RenderActionClearance(this.extent);
  final _ActionExtent extent;

  @override
  void attach(PipelineOwner owner) {
    super.attach(owner);
    extent.clearances.add(this);
  }

  @override
  void detach() {
    extent.clearances.remove(this);
    super.detach();
  }

  @override
  void performLayout() {
    child?.layout(
      constraints.deflate(EdgeInsets.only(bottom: extent.value)),
      parentUsesSize: true,
    );
    size = constraints.constrain(
      Size(child?.size.width ?? 0, (child?.size.height ?? 0) + extent.value),
    );
  }
}

class _FloatingParentData extends ContainerBoxParentData<RenderBox> {}

class _FloatingLayout extends MultiChildRenderObjectWidget {
  const _FloatingLayout({required this.extent, required super.children});
  final _ActionExtent extent;
  @override
  _RenderFloatingLayout createRenderObject(BuildContext context) =>
      _RenderFloatingLayout(extent);
}

class _RenderFloatingLayout extends RenderBox
    with
        ContainerRenderObjectMixin<RenderBox, _FloatingParentData>,
        RenderBoxContainerDefaultsMixin<RenderBox, _FloatingParentData> {
  _RenderFloatingLayout(this.extent);
  final _ActionExtent extent;
  static const fadeExtent = 24.0;

  @override
  void setupParentData(RenderBox child) {
    if (child.parentData is! _FloatingParentData) {
      child.parentData = _FloatingParentData();
    }
  }

  @override
  void performLayout() {
    final scroll = firstChild!;
    final blur = childAfter(scroll)!;
    final actions = childAfter(blur)!;
    final width = constraints.maxWidth;
    actions.layout(
      BoxConstraints(
        minWidth: width,
        maxWidth: width,
        maxHeight: constraints.maxHeight,
      ),
      parentUsesSize: true,
    );
    invokeLayoutCallback<BoxConstraints>(
      (_) => extent.update(actions.size.height + fadeExtent),
    );
    scroll.layout(
      BoxConstraints(
        minWidth: width,
        maxWidth: width,
        maxHeight: constraints.maxHeight,
      ),
      parentUsesSize: true,
    );
    size = constraints.constrain(
      Size(width, math.max(actions.size.height, scroll.size.height)),
    );
    final blurHeight = math.min(size.height, extent.value);
    blur.layout(BoxConstraints.tight(Size(width, blurHeight)));
    (scroll.parentData! as _FloatingParentData).offset = Offset.zero;
    (blur.parentData! as _FloatingParentData).offset = Offset(
      0,
      size.height - blurHeight,
    );
    (actions.parentData! as _FloatingParentData).offset = Offset(
      0,
      size.height - actions.size.height,
    );
  }

  @override
  void paint(PaintingContext context, Offset offset) =>
      defaultPaint(context, offset);

  @override
  bool hitTestChildren(BoxHitTestResult result, {required Offset position}) =>
      defaultHitTestChildren(result, position: position);
}
