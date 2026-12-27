part of '../engine_motion.dart';

/// A thumbnail and a full-bleed detail sharing the same mounted media and title.
///
/// Supply a viewport-sized stage, a thumbnail rectangle in that viewport, and
/// a media widget that fills its bounds. Keep safe-area padding inside the
/// controls in [detailContent]. The media itself reaches every viewport edge.
/// The leading-edge drag follows the same geometry as [CardMotionSession.open].
class EdgeReturnStage extends SharedCardStage {
  const EdgeReturnStage({
    super.key,
    required super.session,
    required super.collapsedRect,
    required super.title,
    super.openLabel = '展开照片',
    required Widget media,
    super.collapsedContent,
    super.detailContent,
    super.color,
    super.collapsedTitlePadding,
    super.expandedTitlePadding,
    super.collapsedTitleStyle,
    super.expandedTitleStyle,
    super.collapsedRadius,
    super.duration,
    super.onSettled,
    double edgeWidth = 52,
  })  : assert(edgeWidth > 0),
        super(sharedMedia: media, edgeReturnWidth: edgeWidth);

  const EdgeReturnStage.controlled({
    super.key,
    required super.binding,
    required super.collapsedRect,
    required super.title,
    super.openLabel = '展开照片',
    required Widget media,
    super.collapsedContent,
    super.detailContent,
    super.color,
    super.collapsedTitlePadding,
    super.expandedTitlePadding,
    super.collapsedTitleStyle,
    super.expandedTitleStyle,
    super.collapsedRadius,
    super.duration,
    super.onSettled,
    double edgeWidth = 52,
  })  : assert(edgeWidth > 0),
        super.controlled(sharedMedia: media, edgeReturnWidth: edgeWidth);

  static const edgeKey = ValueKey('engine_motion.leading_return_edge');
}

/// The detector is positioned in viewport coordinates so it retains the
/// pointer while the detail shrinks away underneath it. With translucent hit
/// testing an ordinary tap can still reach controls behind the leading strip.
class _ReturnEdge extends StatelessWidget {
  const _ReturnEdge({
    required this.width,
    required this.onStart,
    required this.onDelta,
    required this.onRelease,
    required this.onCancel,
  });

  final double width;
  final VoidCallback onStart;
  final ValueChanged<double> onDelta;
  final ValueChanged<double> onRelease;
  final VoidCallback onCancel;

  @override
  Widget build(BuildContext context) {
    final ltr = Directionality.of(context) == TextDirection.ltr;
    final sign = ltr ? 1.0 : -1.0;
    final reserved = MediaQuery.systemGestureInsetsOf(context);
    return PositionedDirectional(
      start: 0,
      top: 0,
      bottom: 0,
      width: width + (ltr ? reserved.left : reserved.right),
      child: Listener(
        behavior: HitTestBehavior.translucent,
        onPointerCancel: (_) => onCancel(),
        child: GestureDetector(
          key: EdgeReturnStage.edgeKey,
          excludeFromSemantics: true,
          behavior: HitTestBehavior.translucent,
          onHorizontalDragStart: (_) => onStart(),
          onHorizontalDragUpdate: (details) => onDelta(details.delta.dx * sign),
          onHorizontalDragEnd: (details) =>
              onRelease((details.primaryVelocity ?? 0) * sign),
          onHorizontalDragCancel: onCancel,
          child: const GlassControl(
            passThrough: true,
            constraints: BoxConstraints(),
            surfaceSize: Size(7, 52),
            surfaceAlignment: AlignmentDirectional.centerStart,
            radius: 4,
            tint: Color(0x18BCC7D7),
            child: SizedBox.shrink(),
          ),
        ),
      ),
    );
  }
}
