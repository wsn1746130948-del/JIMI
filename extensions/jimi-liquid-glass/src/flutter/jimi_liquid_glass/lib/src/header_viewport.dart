// 维护说明（职责与约束）
// 把页面标题、安全区与渐进模糊组合成统一顶部视口，避免多层硬边遮罩。
// 尺寸变化时重新计算采样范围；背景需要连续，不能为状态栏另铺不匹配的颜色。

import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flet/flet.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/widgets.dart';
import 'scene_snapshot.dart';

class HeaderViewportControl extends StatelessWidget {
  const HeaderViewportControl({super.key, required this.control});
  final Control control;

  @override
  Widget build(BuildContext context) => LayoutControl(
    control: control,
    child: NativeHeaderViewport(
      header: control.buildWidget('header')!,
      toolbar: control.buildWidget('toolbar'),
      content: control.buildWidget('content')!,
      horizontalPadding: control.getDouble('horizontal_padding', 0)!,
      bottomPadding: control.getDouble('bottom_padding', 0)!,
      topGap: control.getDouble('top_gap', 0)!,
      fadeExtent: control.getDouble('fade_extent', 28)!,
      blurSigma: control.getDouble('blur_sigma', 12)!,
      blurBoundaryInset: control.getDouble('blur_boundary_inset', 0)!,
    ),
  );
}

/// The list owns the complete viewport. Fixed controls are painted after a
/// small, position-dependent backdrop blur and remain sharp and interactive.
class NativeHeaderViewport extends StatefulWidget {
  const NativeHeaderViewport({
    super.key,
    required this.header,
    this.toolbar,
    required this.content,
    this.horizontalPadding = 0,
    this.bottomPadding = 0,
    this.topGap = 0,
    this.fadeExtent = 28,
    this.blurSigma = 12,
    this.blurBoundaryInset = 0,
  });
  final Widget header;
  final Widget? toolbar;
  final Widget content;
  final double horizontalPadding,
      bottomPadding,
      topGap,
      fadeExtent,
      blurSigma,
      blurBoundaryInset;

  @override
  State<NativeHeaderViewport> createState() => _NativeHeaderViewportState();
}

class _NativeHeaderViewportState extends State<NativeHeaderViewport> {
  double _headerHeight = 64, _toolbarHeight = 0;
  void _measured(bool header, Size size) {
    // 忽略亚像素高度抖动，只有实际高度变化才回写布局，避免测量/重建相互驱动。
    if (!mounted ||
        ((header ? _headerHeight : _toolbarHeight) - size.height).abs() < .5)
      return;
    setState(() {
      if (header) {
        _headerHeight = size.height;
      } else {
        _toolbarHeight = size.height;
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final media = MediaQuery.of(context);
    return LayoutBuilder(
      builder: (context, constraints) {
        final safeTop = media.padding.top;
        final fixedHeight = safeTop + _headerHeight;
        final blurBoundary = (fixedHeight - widget.blurBoundaryInset).clamp(
          0.0,
          constraints.maxHeight,
        );
        final toolbarMax =
            math.max(0.0, constraints.maxHeight - fixedHeight) * .45;
        return Stack(
          fit: StackFit.expand,
          clipBehavior: Clip.hardEdge,
          children: [
            Positioned.fill(
              child: Padding(
                padding: EdgeInsets.only(
                  left: media.padding.left + widget.horizontalPadding,
                  right: media.padding.right + widget.horizontalPadding,
                ),
                child: MediaQuery(
                  data: media.copyWith(
                    padding: EdgeInsets.only(
                      top:
                          fixedHeight +
                          (widget.toolbar == null ? 0 : _toolbarHeight) +
                          widget.topGap,
                      bottom: media.padding.bottom + widget.bottomPadding,
                    ),
                  ),
                  child: widget.content,
                ),
              ),
            ),
            Positioned(
              left: 0,
              right: 0,
              top: 0,
              height: blurBoundary,
              child: IgnorePointer(
                child: ProgressiveHeaderBlur(
                  boundary: blurBoundary,
                  fadeExtent: widget.fadeExtent,
                  sigma: widget.blurSigma,
                ),
              ),
            ),
            Positioned(
              left: 0,
              right: 0,
              top: safeTop,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  _MeasuredSize(
                    onSize: (size) => _measured(true, size),
                    child: GestureDetector(
                      behavior: HitTestBehavior.opaque,
                      onTap: () {},
                      child: widget.header,
                    ),
                  ),
                  if (widget.toolbar != null)
                    _MeasuredSize(
                      onSize: (size) => _measured(false, size),
                      child: ConstrainedBox(
                        constraints: BoxConstraints(maxHeight: toolbarMax),
                        child: SingleChildScrollView(
                          primary: false,
                          child: widget.toolbar,
                        ),
                      ),
                    ),
                ],
              ),
            ),
          ],
        );
      },
    );
  }
}

class ProgressiveHeaderBlur extends StatefulWidget {
  const ProgressiveHeaderBlur({
    super.key,
    required this.boundary,
    this.fadeExtent = 28,
    this.sigma = 12,
  });
  final double boundary, fadeExtent, sigma;
  @override
  State<ProgressiveHeaderBlur> createState() => _ProgressiveHeaderBlurState();
}

class _ProgressiveHeaderBlurState extends State<ProgressiveHeaderBlur> {
  static Future<ui.FragmentProgram>? _program;
  static ui.FragmentProgram? _loadedProgram;
  ui.FragmentShader? _shader;
  @override
  void initState() {
    super.initState();
    // 程序共享、shader 实例私有；离开页面后的异步加载只缓存程序，不向已销毁控件分配实例。
    if (ui.ImageFilter.isShaderFilterSupported) {
      final loaded = _loadedProgram;
      if (loaded != null) {
        // Re-entering a page must use its ready optical pass immediately,
        // rather than painting a preview fallback for one extra frame.
        _shader = loaded.fragmentShader();
        return;
      }
      (_program ??= ui.FragmentProgram.fromAsset(
        'packages/jimi_liquid_glass/shaders/header_blur.frag',
      )).then(
        (program) {
          _loadedProgram = program;
          if (mounted) setState(() => _shader = program.fragmentShader());
        },
        onError: (Object error) {
          _program = null;
        },
      );
    }
  }

  @override
  void dispose() {
    _shader?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (_shader != null)
      return _ShaderBlur(
        shader: _shader!,
        boundary: widget.boundary,
        fadeExtent: widget.fadeExtent,
        sigma: widget.sigma,
        dpr: MediaQuery.devicePixelRatioOf(context),
        snapshotOrigin: SnapshotSpace.of(context),
      );
    // Non-shader previews retain a bounded gradient of blur without a white
    // paint layer. Android uses the continuous single-pass shader above.
    return LayoutBuilder(
      builder: (context, constraints) => Stack(
        children: [
          for (var i = 0; i < 8; i++)
            Positioned(
              left: 0,
              right: 0,
              top: constraints.maxHeight * i / 8,
              height: constraints.maxHeight / 8,
              child: ClipRect(
                child: BackdropFilter(
                  filter: ui.ImageFilter.blur(
                    sigmaX:
                        widget.sigma *
                        _blurStrength(constraints.maxHeight * (i + .5) / 8),
                    sigmaY:
                        widget.sigma *
                        _blurStrength(constraints.maxHeight * (i + .5) / 8),
                  ),
                  child: const SizedBox.expand(),
                ),
              ),
            ),
        ],
      ),
    );
  }

  double _blurStrength(double y) {
    final span = math.max(1.0, widget.boundary);
    final progress = (1 - y / span).clamp(0.0, 1.0);
    final smooth = progress * progress * (3 - 2 * progress);
    return math
        .pow(smooth, 1 + .25 * (widget.fadeExtent / span).clamp(0.0, 1.0))
        .toDouble();
  }
}

class _ShaderBlur extends LeafRenderObjectWidget {
  const _ShaderBlur({
    required this.shader,
    required this.boundary,
    required this.fadeExtent,
    required this.sigma,
    required this.dpr,
    required this.snapshotOrigin,
  });
  final ui.FragmentShader shader;
  final double boundary, fadeExtent, sigma, dpr;
  final GlobalKey? snapshotOrigin;
  @override
  RenderProgressiveHeaderBlur createRenderObject(BuildContext context) =>
      RenderProgressiveHeaderBlur(
        shader,
        boundary,
        fadeExtent,
        sigma,
        dpr,
        snapshotOrigin,
      );
  @override
  void updateRenderObject(
    BuildContext context,
    RenderProgressiveHeaderBlur box,
  ) => box.update(shader, boundary, fadeExtent, sigma, dpr, snapshotOrigin);
}

class RenderProgressiveHeaderBlur extends RenderBox {
  RenderProgressiveHeaderBlur(
    this.shader,
    this.boundary,
    this.fadeExtent,
    this.sigma,
    this.dpr,
    this.snapshotOrigin,
  );
  ui.FragmentShader shader;
  double boundary, fadeExtent, sigma, dpr;
  GlobalKey? snapshotOrigin;
  final _clip = LayerHandle<ClipRectLayer>();
  final _filter = LayerHandle<BackdropFilterLayer>();
  (ui.FragmentShader, double, double, double, double, double, double, double)?
      _filterInputs;
  ui.ImageFilter? _gaussian;
  double? _gaussianRadius;

  @visibleForTesting
  ui.ImageFilter? get debugFilter => _filter.layer?.filter;
  @override
  bool get alwaysNeedsCompositing => true;
  void update(
    ui.FragmentShader next,
    double b,
    double f,
    double s,
    double p,
    GlobalKey? origin,
  ) {
    if (identical(shader, next) &&
        b == boundary &&
        f == fadeExtent &&
        s == sigma &&
        p == dpr &&
        identical(origin, snapshotOrigin)) {
      return;
    }
    shader = next;
    boundary = b;
    fadeExtent = f;
    sigma = s;
    dpr = p;
    snapshotOrigin = origin;
    markNeedsPaint();
  }

  @override
  void performLayout() {
    size = constraints.biggest;
  }

  @override
  void paint(PaintingContext context, Offset offset) {
    // 渐进强度按当前视口变换逆向计算，冻结截图沿用 SnapshotSpace，旋转/缩放不改变渐隐方向。
    if (size.isEmpty) return;
    final matrix = getTransformTo(
      snapshotOrigin?.currentContext?.findRenderObject(),
    );
    final origin = MatrixUtils.transformPoint(matrix, Offset.zero);
    final a = matrix.entry(0, 0), b = matrix.entry(1, 0);
    final c = matrix.entry(0, 1), d = matrix.entry(1, 1);
    final determinant = a * d - b * c;
    if (determinant.abs() < .00001) return;
    final radius = sigma.clamp(0, 24) * dpr;
    final filter = _filter.layer ??= BackdropFilterLayer();
    // A horizontal page slide leaves a vertical gradient unchanged. Retain
    // its shader snapshot even while its clip follows the page every frame.
    final originX = b == 0 ? 0.0 : origin.dx * dpr;
    final originY = a == 0 ? 0.0 : origin.dy * dpr;
    final inverseYx = -b / determinant, inverseYy = a / determinant;
    final boundaryPixels = boundary * dpr;
    final fadePixels = math.max(1.0, fadeExtent * dpr);
    final inputs = (
      shader, originX, originY, inverseYx, inverseYy,
      boundaryPixels, fadePixels, radius,
    );
    if (_filterInputs != inputs) {
      shader.setFloat(2, originX);
      shader.setFloat(3, originY);
      shader.setFloat(4, inverseYx);
      shader.setFloat(5, inverseYy);
      shader.setFloat(6, boundaryPixels);
      shader.setFloat(7, fadePixels);
      if (_gaussianRadius != radius) {
        _gaussian = ui.ImageFilter.blur(
          sigmaX: radius,
          sigmaY: radius,
          tileMode: ui.TileMode.clamp,
        );
        _gaussianRadius = radius;
      }
      // Cache filter descriptions only. The compositor still samples the
      // current scrolling content, including during elastic overscroll.
      filter.filter = ui.ImageFilter.compose(
        outer: ui.ImageFilter.shader(shader),
        inner: _gaussian!,
      );
      _filterInputs = inputs;
    }
    filter.blendMode = ui.BlendMode.srcOver;
    _clip.layer = context.pushClipRect(
      true,
      offset,
      Offset.zero & size,
      (context, offset) => context.pushLayer(filter, (_, _) {}, offset),
      oldLayer: _clip.layer,
    );
  }

  @override
  void dispose() {
    _clip.layer = null;
    _filter.layer = null;
    super.dispose();
  }
}

class _MeasuredSize extends SingleChildRenderObjectWidget {
  const _MeasuredSize({required this.onSize, required super.child});
  final ValueChanged<Size> onSize;
  @override
  _MeasuredBox createRenderObject(BuildContext context) => _MeasuredBox(onSize);
  @override
  void updateRenderObject(BuildContext context, _MeasuredBox box) {
    box.onSize = onSize;
  }
}

class _MeasuredBox extends RenderProxyBox {
  _MeasuredBox(this.onSize);
  ValueChanged<Size> onSize;
  Size? previous;
  @override
  void performLayout() {
    super.performLayout();
    // 帧后上报测量值，且要求仍 attached/尺寸未变，避免布局过程中 setState 或过时高度回写。
    if (previous == size) return;
    previous = size;
    final measured = size;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (attached && size == measured) onSize(measured);
    });
  }
}
