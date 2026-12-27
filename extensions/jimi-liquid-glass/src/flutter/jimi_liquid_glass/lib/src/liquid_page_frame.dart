// 维护说明（职责与约束）
// 二级页面原生外框，协调源内容框、页面背景、缩放位移和退出时的内容遮盖。
// 页面与背景分别保留，避免切换聊天壁纸时先显示上一页面底色；异步准备结果需匹配当前页面。

import 'dart:async';
import 'dart:math' as math;
import 'dart:ui' as ui;
import 'package:flet/flet.dart';
import 'package:flutter/physics.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/widgets.dart';
import 'liquid_motion_budget.dart';
import 'oxygen_speech_motion.dart';
import 'liquid_refresh_budget.dart';
import 'liquid_surface.dart';
import 'scene_snapshot.dart';
import 'advanced_motion.dart';
import 'chat_avatar_flight.dart';

List<Color> _backgroundColors(Control control) {
  final values = control.get<dynamic>('background_colors');
  if (values is! List || values.length != 4) return const [];
  final colors = values
      .map((value) => value is String ? HexColor.fromString(null, value) : null)
      .whereType<Color>()
      .toList(growable: false);
  return colors.length == 4 ? colors : const [];
}

class LiquidPageFrameControl extends StatelessWidget {
  const LiquidPageFrameControl({super.key, required this.control});
  final Control control;

  @override
  Widget build(BuildContext context) {
    final epoch = control.getInt('motion_epoch', 0)!;
    final imageSource = control.getString('background_image', '')!;
    final image = imageSource.isEmpty
        ? null
        : parseImageProvider(imageSource, context);
    return LayoutControl(
      control: control,
      child: NativeLiquidPageFrame(
        opened: control.getBool('opened', true)!,
        motionEpoch: epoch,
        animateEntry: control.getBool('animate_entry', true)!,
        advancedMaterial: control.getBool('advanced_material', false)!,
        platformContent: control.getBool('platform_content', false)!,
        flightId: control.getString('flight_id', '')!,
        target: EdgeInsets.fromLTRB(
          control.getDouble('target_left', 0)!,
          control.getDouble('target_top', 0)!,
          control.getDouble('target_right', 0)!,
          control.getDouble('target_bottom', 0)!,
        ),
        targetRadius: control.getDouble('target_radius', 0)!,
        source: EdgeInsets.fromLTRB(
          control.getDouble('source_left', 0)!,
          control.getDouble('source_top', 0)!,
          control.getDouble('source_right', 0)!,
          control.getDouble('source_bottom', 0)!,
        ),
        radius: control.getDouble('source_radius', 24)!,
        color:
            HexColor.fromString(null, control.getString('bgcolor')) ??
            const Color(0xfffafafa),
        backgroundColors: _backgroundColors(control),
        dark: control.getBool('dark', false)!,
        background: control.buildWidget('background'),
        backgroundImage: image == null
            ? null
            : ResizeImage.resizeIfNeeded(1440, null, image),
        onSettled: (opened) => control.triggerEvent('settled', {
          'opened': opened,
          'motion_epoch': epoch,
        }),
        child: control.buildWidget('content') ?? const SizedBox.shrink(),
      ),
    );
  }
}

/// Only paint geometry changes during motion. The full-size child is laid out
/// once per viewport/content change, not once per animation frame.
class NativeLiquidPageFrame extends StatefulWidget {
  const NativeLiquidPageFrame({
    super.key,
    required this.child,
    required this.source,
    required this.color,
    required this.onSettled,
    this.opened = true,
    this.motionEpoch = 0,
    this.animateEntry = true,
    this.radius = 24,
    this.dark = false,
    this.advancedMaterial = false,
    this.platformContent = false,
    this.flightId = '',
    this.target = EdgeInsets.zero,
    this.targetRadius = 0,
    this.backgroundColors = const [],
    this.background,
    this.backgroundImage,
  });
  final Widget child;
  final EdgeInsets source;
  final Color color;
  final ValueChanged<bool> onSettled;
  final bool opened, animateEntry, dark;
  final int motionEpoch;
  final double radius;
  final bool advancedMaterial;
  final bool platformContent;
  final String flightId;
  final EdgeInsets target;
  final double targetRadius;
  final List<Color> backgroundColors;
  final Widget? background;
  final ImageProvider? backgroundImage;

  @override
  State<NativeLiquidPageFrame> createState() => NativeLiquidPageFrameState();
}

class NativeLiquidPageFrameState extends State<NativeLiquidPageFrame>
    with SingleTickerProviderStateMixin {
  late final AnimationController _motion = AnimationController.unbounded(
    vsync: this,
    value: widget.animateEntry ? 0 : (widget.opened ? 1 : 0),
  );
  final _budget = LiquidMotionBudget();
  final _backgroundSnapshot = SceneSnapshotBackdrop();
  final _pageKey = GlobalKey();
  ChatAvatarRegistry? _avatarRegistry;
  ChatAvatarScene? _avatarScene;
  ChatAvatarFlight? _avatarFlight;
  late bool _awaitingAvatarLayout;
  int _generation = 0;
  bool _reduceMotion = false;
  bool _retired = false;
  late bool _snapshotting;
  bool _waitingForBackground = false;
  VoidCallback? _cancelPendingBackground;

  double get debugProgress => _motion.value;
  double get debugVelocity => _motion.velocity;
  bool get debugAnimating => _motion.isAnimating;
  bool get debugSnapshotting => _snapshotting;

  @override
  void initState() {
    super.initState();
    _awaitingAvatarLayout =
        widget.flightId.isNotEmpty && widget.animateEntry && widget.opened;
    _waitingForBackground =
        widget.animateEntry && widget.opened && widget.backgroundImage != null;
    _snapshotting =
        (widget.animateEntry || !widget.opened) && !_waitingForBackground;
    LiquidRefreshBudget.acquire();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _retarget();
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _budget.reportMotionTo(OxygenSpeechMotion.reporterOf(context));
    _avatarRegistry = ChatAvatarScope.of(context);
    _avatarScene = ChatAvatarScene.of(context);
    final reduced = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
    if (reduced && !_reduceMotion && _motion.isAnimating) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _retarget();
      });
    }
    _reduceMotion = reduced;
  }

  @override
  void didUpdateWidget(NativeLiquidPageFrame oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.opened != widget.opened ||
        oldWidget.motionEpoch != widget.motionEpoch ||
        (_waitingForBackground &&
            oldWidget.backgroundImage != widget.backgroundImage)) {
      _retarget();
    }
  }

  // 冷壁纸加载有超时和取消监听；只等待解码就绪，不让转场永久依赖文件成功。
  Future<void> _prepareBackground(ImageProvider image) {
    // Use the same provider/cache key as the mounted wallpaper. Capturing its
    // first empty paint would otherwise hide a later decode until route settle.
    final ready = Completer<void>();
    late final ImageStream stream;
    try {
      stream = image.resolve(createLocalImageConfiguration(context));
    } catch (_) {
      return Future.value();
    }
    late final ImageStreamListener listener;
    Timer? timeout;
    void finish() {
      if (ready.isCompleted) return;
      timeout?.cancel();
      stream.removeListener(listener);
      _cancelPendingBackground = null;
      ready.complete();
    }

    listener = ImageStreamListener((info, synchronousCall) {
      info.dispose();
      finish();
    }, onError: (Object error, StackTrace? stack) => finish());
    _cancelPendingBackground = finish;
    timeout = Timer(const Duration(milliseconds: 1200), finish);
    stream.addListener(listener);
    return ready.future;
  }

  // 一次目标变化分配一代令牌；等待壁纸/布局后的回调先验代次，旧开页不能覆盖新关页。
  Future<void> _retarget() async {
    final generation = ++_generation;
    _cancelPendingBackground?.call();
    final opened = widget.opened;
    final onSettled = widget.onSettled;
    final target = opened ? 1.0 : 0.0;
    final velocity = _motion.velocity;
    if (opened &&
        _motion.value < 1 &&
        widget.backgroundImage != null &&
        _avatarFlight == null) {
      _motion.stop();
      _budget.setActive(false);
      setState(() {
        _waitingForBackground = true;
        _snapshotting = false;
        _retired = false;
      });
      _notifyCoverage(false);
      await _prepareBackground(widget.backgroundImage!);
      if (!mounted || generation != _generation) return;
    }
    if (widget.flightId.isNotEmpty &&
        !_reduceMotion &&
        (_motion.value - target).abs() > .00001) {
      final render = _pageKey.currentContext?.findRenderObject();
      if (_avatarFlight == null &&
          _avatarScene != null &&
          render is RenderLiquidPageFrame &&
          render.hasSize &&
          render.pageChild != null) {
        _avatarFlight = _avatarRegistry?.begin(
          widget.flightId,
          frame: render,
          foreground: render.pageChild!,
          viewport: render.targetRect,
          scene: _avatarScene!,
          opening: opened,
          devicePixelRatio: MediaQuery.devicePixelRatioOf(context),
        );
      }
    }
    setState(() {
      _awaitingAvatarLayout = false;
      _waitingForBackground = false;
      _snapshotting = true;
      _retired = false;
    });
    _notifyCoverage(false);
    _budget.setActive(!_reduceMotion && (_motion.value - target).abs() >= .00001);
    try {
      if (_reduceMotion || (_motion.value - target).abs() < 0.00001) {
        _motion.value = target;
      } else if (_avatarFlight != null) {
        // Only a chat with a pair of visible anchors uses the measured rhythm.
        // A reversal starts at the current position and scales its duration
        // with the remaining travel instead of replaying the full route.
        await _motion
            .animateWith(_avatarFlight!.travelTo(_motion, opened))
            .orCancel;
      } else if (!opened && !widget.advancedMaterial) {
        // Match 0.5.5's bounded return: no long spring tail hanging in the card.
        // The client still paints the full-size cached page through the morph.
        await _motion
            .animateTo(
              target,
              duration: const Duration(milliseconds: 380),
              curve: Curves.easeInOutCubic,
            )
            .orCancel;
      } else {
        await _motion
            .animateWith(
              SpringSimulation(
                widget.advancedMaterial
                    ? AdvancedMotion.restrained
                    : SpringDescription.withDampingRatio(
                        mass: 1,
                        stiffness: 900,
                        ratio: 1,
                      ),
                _motion.value,
                target,
                velocity,
                tolerance: const Tolerance(distance: 0.0005, velocity: 0.01),
              ),
            )
            .orCancel;
      }
      if (!mounted || generation != _generation) return;
      _motion.value = target;
      _budget.setActive(false);
      _avatarFlight?.dispose();
      _avatarFlight = null;
      // The Python settled round-trip can be arbitrarily delayed. Never leave
      // the miniature painted at the source card while waiting for removal.
      setState(() {
        _snapshotting = false;
        _retired = !opened;
      });
      _notifyCoverage(opened);
      // Hand over only after the live page has painted at its final size.
      // Background results may now update without competing with the spring.
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && generation == _generation) onSettled(opened);
      });
      WidgetsBinding.instance.ensureVisualUpdate();
    } on TickerCanceled {
      // The new target owns the same clock and its performance lease.
    }
  }

  // 只有铺满目标窗口的页面才通知祖先覆盖状态；锚定菜单不能隐藏整张底页。
  void _notifyCoverage(bool covered) {
    // An anchored menu never covers its whole ancestor scene. In particular,
    // it must neither hide that background nor uncover an unrelated route.
    if (widget.target == EdgeInsets.zero) {
      SceneMotionNotification(covered: covered).dispatch(context);
    }
  }

  @override
  void dispose() {
    // 销毁先使异步准备失效，再撤销监听、头像飞行和动画预算，避免迟到回调操作旧页面。
    ++_generation;
    _cancelPendingBackground?.call();
    _avatarFlight?.dispose();
    _avatarFlight = null;
    _motion.dispose();
    _budget.dispose();
    LiquidRefreshBudget.release();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    // 兼容材质可冻结 Flutter 前景；高级材质和原生平台内容保持实时，以维护正确采样/平台层合成。
    final freezeForeground =
        _snapshotting && !widget.advancedMaterial && !widget.platformContent;
    // Keep the original scene visible while a cold local photo decodes. The
    // still-mounted frame retains its hit-test barrier and image subscriptions.
    final page = _PagePaint(
      key: widget.flightId.isEmpty ? null : _pageKey,
      motion: _motion,
      source: widget.source,
      target: widget.target,
      targetRadius: widget.targetRadius,
      advancedMaterial: widget.advancedMaterial,
      radius: widget.radius,
      color: widget.color,
      backgroundColors: widget.backgroundColors,
      dark: widget.dark,
      retired: _retired,
      closing: !widget.opened,
      background: widget.background == null
          ? null
          : SceneSnapshot(
              frozen: _snapshotting,
              backdrop: _backgroundSnapshot,
              child: widget.background!,
            ),
      child: SceneSnapshot(
        frozen: freezeForeground,
        child: Stack(
          fit: StackFit.expand,
          children: [
            SceneSnapshotBackdropView(
              backdrop: _backgroundSnapshot,
              enabled: freezeForeground && widget.background != null,
            ),
            LiquidMotionScope(
              motion: widget.advancedMaterial
                  ? _motion
                  : const AlwaysStoppedAnimation<double>(1),
              child: ColoredBox(
                color: widget.background == null
                    ? widget.color
                    : const Color(0x00000000),
                child: widget.child,
              ),
            ),
          ],
        ),
      ),
    );
    final flight = _avatarFlight;
    return Opacity(
      opacity: _waitingForBackground || _awaitingAvatarLayout ? 0 : 1,
      child: widget.flightId.isEmpty
          ? page
          : Stack(
              fit: StackFit.expand,
              children: [
                page,
                if (flight != null)
                  IgnorePointer(
                    child: CustomPaint(
                      painter: ChatAvatarPainter(flight, _motion),
                    ),
                  ),
              ],
            ),
    );
  }
}

class _PagePaint extends MultiChildRenderObjectWidget {
  _PagePaint({
    super.key,
    required this.motion,
    required this.source,
    required this.radius,
    required this.color,
    required this.dark,
    required this.retired,
    required this.closing,
    required this.target,
    required this.targetRadius,
    required this.advancedMaterial,
    required this.backgroundColors,
    required Widget child,
    Widget? background,
  }) : hasBackground = background != null,
       super(children: [background ?? const SizedBox.shrink(), child]);
  final Animation<double> motion;
  final EdgeInsets source;
  final double radius;
  final Color color;
  final bool dark;
  final bool retired;
  final bool closing;
  final EdgeInsets target;
  final double targetRadius;
  final bool advancedMaterial;
  final List<Color> backgroundColors;
  final bool hasBackground;

  @override
  RenderLiquidPageFrame createRenderObject(BuildContext context) =>
      RenderLiquidPageFrame(
        motion,
        source,
        radius,
        color,
        dark,
        retired,
        closing,
        target,
        targetRadius,
        advancedMaterial,
        backgroundColors,
        hasBackground,
      );

  @override
  void updateRenderObject(BuildContext context, RenderLiquidPageFrame render) {
    render.update(
      source,
      radius,
      color,
      dark,
      retired,
      closing,
      target,
      targetRadius,
      advancedMaterial,
      backgroundColors,
      hasBackground,
    );
  }
}

class _PageParentData extends ContainerBoxParentData<RenderBox> {}

// 内容按目标页面尺寸排一次版，动画只变换现有图层；绘制、命中和语义必须使用同一页变换。
class RenderLiquidPageFrame extends RenderBox
    with
        ContainerRenderObjectMixin<
          RenderBox,
          ContainerBoxParentData<RenderBox>
        > {
  RenderLiquidPageFrame(
    this.motion,
    this.source,
    this.radius,
    this.color,
    this.dark,
    this.retired,
    this.closing,
    this.target,
    this.targetRadius,
    this.advancedMaterial,
    this.backgroundColors,
    this.hasBackground,
  );
  final Animation<double> motion;
  EdgeInsets source;
  double radius;
  Color color;
  bool dark;
  bool retired;
  bool closing;
  EdgeInsets target;
  double targetRadius;
  bool advancedMaterial;
  List<Color> backgroundColors;
  bool hasBackground;
  RenderBox? get pageChild => lastChild;
  RenderBox? get backgroundChild => hasBackground ? firstChild : null;
  int debugLayoutCount = 0;
  final _clip = LayerHandle<ClipRRectLayer>();
  final _transform = LayerHandle<TransformLayer>();
  final _returnOpacity = LayerHandle<OpacityLayer>();
  final _returnBlur = LayerHandle<ImageFilterLayer>();
  final _contentVeil = LayerHandle<OpacityLayer>();
  ui.Shader? _backgroundShader;
  Rect? _backgroundShaderBounds;

  void update(
    EdgeInsets next,
    double nextRadius,
    Color nextColor,
    bool nextDark,
    bool nextRetired,
    bool nextClosing,
    EdgeInsets nextTarget,
    double nextTargetRadius,
    bool nextAdvanced,
    List<Color> nextBackgroundColors,
    bool nextHasBackground,
  ) {
    if (source == next &&
        radius == nextRadius &&
        color == nextColor &&
        dark == nextDark &&
        retired == nextRetired &&
        closing == nextClosing &&
        target == nextTarget &&
        targetRadius == nextTargetRadius &&
        advancedMaterial == nextAdvanced &&
        _sameBackgroundColors(backgroundColors, nextBackgroundColors) &&
        hasBackground == nextHasBackground)
      return;
    source = next;
    radius = nextRadius;
    color = nextColor;
    dark = nextDark;
    retired = nextRetired;
    closing = nextClosing;
    final layoutChanged = target != nextTarget;
    target = nextTarget;
    targetRadius = nextTargetRadius;
    advancedMaterial = nextAdvanced;
    hasBackground = nextHasBackground;
    if (!_sameBackgroundColors(backgroundColors, nextBackgroundColors)) {
      _backgroundShader = null;
      backgroundColors = nextBackgroundColors;
    }
    if (layoutChanged) markNeedsLayout();
    markNeedsPaint();
    markNeedsSemanticsUpdate();
  }

  @override
  void attach(PipelineOwner owner) {
    super.attach(owner);
    motion.addListener(_tick);
  }

  // 每帧只请求绘制与语义位置更新，避免转场带动完整业务控件树重排。
  void _tick() {
    markNeedsPaint();
    markNeedsSemanticsUpdate();
  }

  @override
  void detach() {
    motion.removeListener(_tick);
    super.detach();
  }

  @override
  void dispose() {
    _clip.layer = null;
    _transform.layer = null;
    _returnOpacity.layer = null;
    _returnBlur.layer = null;
    _contentVeil.layer = null;
    super.dispose();
  }

  @override
  void performLayout() {
    debugLayoutCount++;
    size = constraints.biggest;
    var child = firstChild;
    while (child != null) {
      child.layout(BoxConstraints.tight(targetRect.size));
      child = childAfter(child);
    }
  }

  @override
  void setupParentData(RenderBox child) {
    if (child.parentData is! ContainerBoxParentData<RenderBox>) {
      child.parentData = _PageParentData();
    }
  }

  double get progress => motion.value.clamp(0.0, 1.0);

  static double _smooth(double value) {
    final t = value.clamp(0.0, 1.0);
    return t * t * (3 - 2 * t);
  }

  // Only the return's final approach changes the contents. Geometry, blur,
  // veil and handover use the same client clock; no delayed Python patches.
  double get returnVeil =>
      (closing || advancedMaterial) ? _smooth((.42 - progress) / .26) : 0;
  // Advanced pages retain live controls and backdrop sampling. Blurring that
  // whole subtree adds an offscreen filter and softens foreground text; the
  // existing theme veil already provides the continuous source-card handover.
  double get returnBlur => advancedMaterial ? 0 : returnVeil * 7;
  double get returnHandover =>
      (closing || advancedMaterial) ? _smooth((.20 - progress) / .20) : 0;

  // 归一化边距换成当前窗口矩形并约束到有效范围，防止极小窗口产生负宽高。
  Rect _normalizedRect(EdgeInsets insets) {
    final left = (size.width * insets.left).clamp(
      0.0,
      math.max(0.0, size.width - 1),
    );
    final top = (size.height * insets.top).clamp(
      0.0,
      math.max(0.0, size.height - 1),
    );
    return Rect.fromLTRB(
      left.toDouble(),
      top.toDouble(),
      math
          .max(left + 1, size.width * (1 - insets.right))
          .clamp(left, size.width)
          .toDouble(),
      math
          .max(top + 1, size.height * (1 - insets.bottom))
          .clamp(top, size.height)
          .toDouble(),
    );
  }

  Rect get sourceRect => _normalizedRect(source);
  Rect get targetRect => _normalizedRect(target);
  Rect get frame => Rect.lerp(sourceRect, targetRect, progress)!;

  static bool _sameBackgroundColors(List<Color> a, List<Color> b) {
    if (identical(a, b)) return true;
    if (a.length != b.length) return false;
    for (var index = 0; index < a.length; index++) {
      if (a[index] != b[index]) return false;
    }
    return true;
  }

  // 渐变按颜色和矩形缓存；关闭尾段遮罩与壁纸共享同一几何时间，避免边缘接缝。
  Paint _backgroundPaint(Rect rect, {double opacity = 1, bool veil = false}) {
    if (backgroundColors.length == 4) {
      if (_backgroundShader == null || _backgroundShaderBounds != rect) {
        _backgroundShaderBounds = rect;
        _backgroundShader = ui.Gradient.linear(
          rect.topLeft,
          rect.bottomRight,
          backgroundColors,
          const [0, .34, .70, 1],
        );
      }
      return Paint()
        ..shader = _backgroundShader
        ..color = Color.fromRGBO(255, 255, 255, opacity);
    }
    final fill = veil && color.a == 0
        ? (dark ? const Color(0xff121212) : const Color(0xfffafafa))
        : color;
    return Paint()..color = veil ? fill.withValues(alpha: opacity) : fill;
  }

  Matrix4 get pageTransform {
    final start = math.min(
      sourceRect.width / math.max(1, targetRect.width),
      sourceRect.height / math.max(1, targetRect.height),
    );
    final scale = start + (1 - start) * progress;
    return Matrix4.identity()
      ..translateByDouble(
        frame.center.dx - targetRect.width * scale / 2,
        frame.center.dy - targetRect.height * scale / 2,
        0,
        1,
      )
      ..scaleByDouble(scale, scale, 1, 1);
  }

  @override
  bool get alwaysNeedsCompositing => true;

  @override
  void paint(PaintingContext context, Offset offset) {
    // 退出完成后即停止绘制，即使 Python 路由节点稍后才移除也不会残留缩略页。
    if (size.isEmpty || retired) return;
    context.canvas.drawRect(
      offset & size,
      Paint()
        ..color = const Color(
          0xff152033,
        ).withValues(alpha: progress * (dark ? 0.12 : 0.055)),
    );
    final bounds = RRect.fromRectAndRadius(
      frame,
      Radius.circular(radius * (1 - progress) + targetRadius * progress),
    );
    _clip.layer = context.pushClipRRect(true, offset, frame, bounds, (
      ctx,
      origin,
    ) {
      final alpha = ((1 - returnHandover) * 255).round();
      if (alpha == 0) return;
      void paintFrame(PaintingContext frameContext, Offset frameOffset) {
        final paintedFrame = frame.shift(frameOffset);
        final backdropBounds = frameOffset & size;
        // A uniformly scaled full page does not fill a wide source card yet.
        // Fill that letterbox with the same theme material, not a white slab.
        if (backgroundChild != null) {
          // A real wallpaper stays at the destination viewport coordinates.
          // It owns the letterbox instead of exposing the old flat theme fill.
          frameContext.paintChild(
            backgroundChild!,
            frameOffset + targetRect.topLeft,
          );
        } else {
          frameContext.canvas.drawRect(
            paintedFrame,
            _backgroundPaint(backdropBounds),
          );
        }
        void paintContents(
          PaintingContext contentsContext,
          Offset contentsOffset,
        ) {
          if (pageChild == null) return;
          _transform.layer = contentsContext.pushTransform(
            true,
            contentsOffset,
            pageTransform,
            (inner, childOffset) => inner.paintChild(pageChild!, childOffset),
            oldLayer: _transform.layer,
          );
        }

        void paintVisibleContents(
          PaintingContext visibleContext,
          Offset visibleOffset,
        ) {
          final alpha = hasBackground ? ((1 - returnVeil) * 255).round() : 255;
          if (alpha < 255) {
            _contentVeil.layer = visibleContext.pushOpacity(
              visibleOffset,
              alpha,
              paintContents,
              oldLayer: _contentVeil.layer,
            );
          } else {
            _contentVeil.layer = null;
            paintContents(visibleContext, visibleOffset);
          }
        }

        final blur = returnBlur;
        if (returnVeil >= 1) {
          // Fully covered contents cannot contribute pixels. Avoid paying for
          // the strongest blur during the final source-card handover.
          _returnBlur.layer = null;
        } else if (blur > .01) {
          final layer = _returnBlur.layer ??= ImageFilterLayer();
          layer.imageFilter = ui.ImageFilter.blur(
            sigmaX: blur,
            sigmaY: blur,
            tileMode: ui.TileMode.decal,
          );
          frameContext.pushLayer(
            layer,
            paintVisibleContents,
            frameOffset,
            childPaintBounds: frame.shift(frameOffset),
          );
        } else {
          _returnBlur.layer = null;
          paintVisibleContents(frameContext, frameOffset);
        }
        // A gradually denser theme-colored veil covers outgoing text before
        // the actual retained source card becomes visible through the frame.
        if (returnVeil > 0 && !hasBackground) {
          frameContext.canvas.drawRect(
            paintedFrame,
            _backgroundPaint(backdropBounds, opacity: returnVeil, veil: true),
          );
        }
      }

      if (alpha < 255) {
        _returnOpacity.layer = ctx.pushOpacity(
          origin,
          alpha,
          paintFrame,
          oldLayer: _returnOpacity.layer,
        );
      } else {
        _returnOpacity.layer = null;
        paintFrame(ctx, origin);
      }
    }, oldLayer: _clip.layer);
  }

  @override
  bool hitTest(BoxHitTestResult result, {required Offset position}) {
    // Block taps into the underlying page even while the new frame is tiny.
    if (retired || !size.contains(position)) return false;
    // Anchored menus share the overlay with an outside-dismiss barrier. Only
    // their real moving footprint owns hits; full-screen pages keep blocking.
    if (target != EdgeInsets.zero && !frame.contains(position)) return false;
    if (progress > 0.999 && pageChild != null) {
      result.addWithPaintTransform(
        transform: pageTransform,
        position: position,
        hitTest: (r, p) => pageChild!.hitTest(r, position: p),
      );
    }
    result.add(BoxHitTestEntry(this, position));
    return true;
  }

  @override
  void visitChildrenForSemantics(RenderObjectVisitor visitor) {
    if (!retired && pageChild != null) visitor(pageChild!);
  }

  @override
  void applyPaintTransform(RenderBox child, Matrix4 transform) {
    if (child == pageChild) {
      transform.multiply(pageTransform);
    } else {
      transform.translateByDouble(targetRect.left, targetRect.top, 0, 1);
    }
  }
}
