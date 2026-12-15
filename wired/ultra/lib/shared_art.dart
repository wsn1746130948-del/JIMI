part of 'wired_ultra.dart';

// Android scales the HOME task independently of its wallpaper. A second
// portrait on that task would briefly expose two faces. Keep gesture targets
// and animation state mounted, painting the Flutter artwork only for motion
// and for the narrow sample under the liquid glass lens.
class _ArtworkPlane extends SingleChildRenderObjectWidget {
  const _ArtworkPlane(
      {required this.motion, required this.sampleHeight, required super.child});
  final ValueListenable<bool> motion;
  final double? sampleHeight;

  @override
  _ArtworkRenderBox createRenderObject(BuildContext context) =>
      _ArtworkRenderBox(motion, sampleHeight);

  @override
  void updateRenderObject(BuildContext context, _ArtworkRenderBox box) {
    box.configure(motion, sampleHeight);
  }
}

class _ArtworkRenderBox extends RenderProxyBox {
  _ArtworkRenderBox(this._motion, this._sampleHeight);
  ValueListenable<bool> _motion;
  double? _sampleHeight;

  void configure(ValueListenable<bool> motion, double? height) {
    if (_sampleHeight == height && _motion == motion) return;
    if (attached) _motion.removeListener(markNeedsPaint);
    _sampleHeight = height;
    _motion = motion;
    if (attached) _motion.addListener(markNeedsPaint);
    markNeedsPaint();
  }

  @override
  void attach(PipelineOwner owner) {
    super.attach(owner);
    _motion.addListener(markNeedsPaint);
  }

  @override
  void detach() {
    _motion.removeListener(markNeedsPaint);
    super.detach();
  }

  @override
  void paint(PaintingContext context, Offset offset) {
    final height = _sampleHeight;
    if (height == null || _motion.value) {
      super.paint(context, offset);
      return;
    }
    // The bevel refracts pixels beyond the capsule, all the way to the
    // edge of GlassScene.captureRegion. Transparent samples turn black.
    final rect = Rect.fromLTRB(
        0, math.max(0.0, size.height - height), size.width, size.height);
    context.pushClipRect(needsCompositing, offset, rect, super.paint,
        clipBehavior: Clip.hardEdge);
  }
}
