// 维护说明（职责与约束）
// 玻璃对话框的原生显示与退出动画，将背景采样、内容切换和交互可用性分开。
// 动画中避免多个内容层同时可点击；退出完成后才能释放对应 Overlay 和动画控制器。

import 'dart:math' as math;

import 'package:flet/flet.dart';
import 'package:flet/src/widgets/control_inherited_notifier.dart';
import 'package:flutter/material.dart';
import 'package:flutter/physics.dart';
import 'package:flutter/rendering.dart';

import 'liquid_surface.dart';
import 'advanced_motion.dart';
import 'dialog_floating_actions.dart';

/// The route owns the one animation value. A dismissal during entry starts
/// from that value and velocity instead of replaying a reversed keyframe.
class _AdvancedLiquidDialogRoute extends RawDialogRoute<void> {
  _AdvancedLiquidDialogRoute({
    required super.pageBuilder,
    required super.barrierDismissible,
    required super.barrierLabel,
    required this.reduceMotion,
  }) : super(
         barrierColor: Colors.transparent,
         transitionDuration: AdvancedMotion.panel,
         traversalEdgeBehavior: TraversalEdgeBehavior.closedLoop,
         transitionBuilder: (context, animation, secondary, child) => child,
       );

  final bool reduceMotion;
  int _intent = 0;

  /// Keep the live route until the latest close reaches its endpoint. Opening
  /// again during that motion takes over the same shell and form state.
  Future<void> retarget(bool open, VoidCallback onClosed) async {
    // 意图递增使旧动画完成回调失效；关闭途中重新打开接管原路由/表单，保留输入与动画速度。
    final intent = ++_intent;
    final animation = controller;
    if (animation == null || !isActive) return;
    try {
      final simulation = createSimulation(forward: open);
      if (simulation == null) {
        await (open ? animation.forward() : animation.reverse()).orCancel;
      } else {
        await (open
                ? animation.animateWith(simulation)
                : animation.animateBackWith(simulation))
            .orCancel;
      }
      if (!open && intent == _intent && isActive) onClosed();
    } on TickerCanceled {
      // A newer intent or disposal owns the route now.
    }
  }

  @override
  void dispose() {
    _intent++;
    super.dispose();
  }

  @override
  Duration get transitionDuration =>
      reduceMotion ? const Duration(milliseconds: 90) : AdvancedMotion.panel;

  @override
  Simulation? createSimulation({required bool forward}) => reduceMotion
      ? null
      : SpringSimulation(
          AdvancedMotion.restrained,
          controller!.value,
          forward ? 1 : 0,
          controller!.velocity,
          tolerance: const Tolerance(distance: .001, velocity: .003),
        );
}

/// Flet's AlertDialog lifecycle with one native optical shell. The route never
/// fades the backdrop filter: only the independently painted scrim fades.
class LiquidDialogControl extends StatefulWidget {
  const LiquidDialogControl({super.key, required this.control});
  final Control control;

  @override
  State<LiquidDialogControl> createState() => _LiquidDialogControlState();
}

class _LiquidDialogControlState extends State<LiquidDialogControl> {
  ModalRoute<void>? _dialogRoute;
  Control get control => widget.control;

  Widget _dialog(BuildContext context, Animation<double> animation) {
    // 仅遮罩淡入；玻璃本体保持真实背景采样，不能连同滤镜放进透明离屏层造成光学内容冻结。
    return ControlInheritedNotifier(
      notifier: control,
      child: Builder(
        builder: (context) {
          ControlInheritedNotifier.of(context);
          final advanced = control.getBool('advanced_material', false)!;
          final reduceMotion =
              advanced && MediaQuery.disableAnimationsOf(context);
          final directKeyboard =
              control.getBool('floating_actions', false)! ||
              (control.getBool('glass_enabled', true)! &&
                  Theme.of(context).platform == TargetPlatform.android);
          return Stack(
            fit: StackFit.expand,
            children: [
              IgnorePointer(
                child: FadeTransition(
                  opacity: animation,
                  child: ColoredBox(
                    color:
                        control.getColor('barrier_color', context) ??
                        DialogTheme.of(context).barrierColor ??
                        Colors.black54,
                  ),
                ),
              ),
              _DialogSafeArea(
                directKeyboard: directKeyboard,
                child: BaseControl(
                  control: control,
                  child: LiquidMotionScope(
                    motion: animation,
                    child: ScaleTransition(
                      scale: animation.drive(
                        Tween(
                          begin: reduceMotion ? 1.0 : (advanced ? .98 : .96),
                          end: 1.0,
                        ).chain(
                          CurveTween(
                            curve: advanced
                                ? Curves.linear
                                : Curves.easeOutCubic,
                          ),
                        ),
                      ),
                      child: _shell(context, directKeyboard: directKeyboard),
                    ),
                  ),
                ),
              ),
            ],
          );
        },
      ),
    );
  }

  Widget _shell(BuildContext context, {required bool directKeyboard}) {
    // 单一材质壳包裹原 Flet 内容，光学开关不改变表单业务；键盘布局只作用于壳的位置。
    final theme = Theme.of(context);
    final dialogTheme = DialogTheme.of(context);
    final shape =
        control.getShape('shape', theme) ??
        dialogTheme.shape ??
        const RoundedRectangleBorder(
          borderRadius: BorderRadius.all(Radius.circular(28)),
        );
    final radii = switch (shape) {
      RoundedRectangleBorder(:final borderRadius) => borderRadius,
      ContinuousRectangleBorder(:final borderRadius) => borderRadius,
      BeveledRectangleBorder(:final borderRadius) => borderRadius,
      _ => BorderRadius.zero,
    };
    final borderRadius = radii.resolve(Directionality.of(context));
    final backdrop = control.buildWidget('backdrop');
    final floating = control.getBool('floating_actions', false)!;
    final glass = control.getBool('glass_enabled', true)!;
    final body = _body(context);
    final Widget surface = !glass
        ? Material(
            key: const ValueKey('dialog-regular-shell'),
            color:
                control.getColor('bgcolor', context) ??
                dialogTheme.backgroundColor ??
                theme.colorScheme.surface,
            shape: shape,
            clipBehavior: Clip.antiAlias,
            child: body,
          )
        : LiquidSurface(
            key: const ValueKey('dialog-optical-shell'),
            advancedMaterial: control.getBool('advanced_material', false)!,
            reduceTransparency: control.getBool('reduce_transparency', false)!,
            borderRadius: borderRadius,
            settings: LiquidSettings(
              dark: control.getBool('dark', false)!,
              blurRadius: control.getDouble('blur_radius', 8)!,
              saturation: control.getDouble('saturation', 1.5)!,
              lensHeight: control.getDouble('lens_height', 28)!,
              lensAmount: control.getDouble('lens_amount', 28)!,
              dispersion: control.getBool('dispersion', false)!,
              surfaceColor: control.getColor('bgcolor', context),
            ),
            child: body,
          );
    final panel = ConstrainedBox(
      constraints: const BoxConstraints(minWidth: 560, maxWidth: 560),
      child: !glass || backdrop == null
          ? surface
          : Stack(
              children: [
                Positioned.fill(
                  child: IgnorePointer(
                    child: ClipRRect(
                      borderRadius: borderRadius,
                      child: _ScreenAlignedDialogBackdrop(child: backdrop),
                    ),
                  ),
                ),
                surface,
              ],
            ),
    );
    final insetPadding = control.getPadding(
      'inset_padding',
      const EdgeInsets.symmetric(horizontal: 40, vertical: 24),
    )!;
    final alignment = control.getAlignment('alignment');
    final Widget form = floating
        ? Align(
            alignment: alignment ?? Alignment.center,
            child: Material(
              type: MaterialType.transparency,
              child: Semantics(role: SemanticsRole.alertDialog, child: panel),
            ),
          )
        : Dialog(
            backgroundColor: Colors.transparent,
            surfaceTintColor: Colors.transparent,
            elevation: control.getDouble('elevation', 0),
            shadowColor:
                control.getColor('shadow_color', context) ??
                dialogTheme.shadowColor ??
                Colors.transparent,
            shape: shape,
            clipBehavior: control.getClipBehavior('clip_behavior', Clip.none)!,
            insetPadding: directKeyboard ? EdgeInsets.zero : insetPadding,
            alignment: alignment,
            semanticsRole: SemanticsRole.alertDialog,
            child: panel,
          );
    // Android animates the IME insets itself. Feeding those samples through
    // Dialog's AnimatedPadding as well makes the panel chase the keyboard.
    // One placement updates per sample; the form sees stable, inset-free media.
    return directKeyboard
        ? _DialogKeyboardPlacement(insetPadding: insetPadding, child: form)
        : form;
  }

  Widget _body(BuildContext context) {
    final theme = Theme.of(context);
    final dialogTheme = DialogTheme.of(context);
    final icon = control.buildIconOrWidget('icon');
    final title = control.buildTextOrWidget('title');
    final content = control.buildWidget('content');
    final actions = control.buildWidgets('actions');
    final label =
        control.getString('semantics_label') ??
        (theme.platform == TargetPlatform.iOS ||
                theme.platform == TargetPlatform.macOS
            ? null
            : MaterialLocalizations.of(context).alertDialogLabel);
    final textScale = MediaQuery.textScalerOf(context).scale(14) / 14;
    final paddingScale = 1 - (textScale.clamp(1.0, 2.0) - 1) * 2 / 3;
    EdgeInsets scaled(EdgeInsets padding, {bool scaleTop = true}) =>
        EdgeInsets.fromLTRB(
          padding.left * paddingScale,
          scaleTop ? padding.top * paddingScale : padding.top,
          padding.right * paddingScale,
          padding.bottom,
        );
    final header = <Widget>[
      if (icon != null)
        Padding(
          padding: scaled(
            control.getPadding('icon_padding') ??
                EdgeInsets.fromLTRB(
                  24,
                  24,
                  24,
                  title != null
                      ? 16
                      : content != null
                      ? 0
                      : 24,
                ),
          ),
          child: IconTheme(
            data: IconThemeData(
              color:
                  control.getColor('icon_color', context) ??
                  dialogTheme.iconColor ??
                  theme.colorScheme.secondary,
            ),
            child: icon,
          ),
        ),
      if (title != null)
        Padding(
          padding: scaled(
            control.getPadding('title_padding') ??
                EdgeInsets.fromLTRB(
                  24,
                  icon == null ? 24 : 0,
                  24,
                  content == null ? 20 : 0,
                ),
            scaleTop: icon == null,
          ),
          child: DefaultTextStyle(
            style:
                control.getTextStyle('title_text_style', theme) ??
                dialogTheme.titleTextStyle ??
                (theme.useMaterial3
                    ? theme.textTheme.headlineSmall!
                    : theme.textTheme.titleLarge!),
            textAlign: icon == null ? TextAlign.start : TextAlign.center,
            child: Semantics(
              namesRoute: label == null && theme.platform != TargetPlatform.iOS,
              container: true,
              child: title,
            ),
          ),
        ),
    ];
    final contentWidget = content == null
        ? null
        : Padding(
            padding: scaled(
              control.getPadding(
                'content_padding',
                EdgeInsets.fromLTRB(
                  24,
                  20,
                  24,
                  control.getBool('floating_actions', false)! ? 8 : 24,
                ),
              )!,
              scaleTop: title == null && icon == null,
            ),
            child: DefaultTextStyle(
              style:
                  control.getTextStyle('content_text_style', theme) ??
                  dialogTheme.contentTextStyle ??
                  (theme.useMaterial3
                      ? theme.textTheme.bodyMedium!
                      : theme.textTheme.titleMedium!),
              child: Semantics(
                container: true,
                explicitChildNodes: true,
                child: content,
              ),
            ),
          );
    final spacing =
        (control.getPadding('action_button_padding')?.horizontal ?? 16) / 2;
    if (control.getBool('floating_actions', false)! && actions.isNotEmpty) {
      return Semantics(
        scopesRoute: true,
        explicitChildNodes: true,
        namesRoute: label != null,
        label: label,
        child: DialogFloatingActions(
          key: const ValueKey('dialog-floating-body'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [...header, if (contentWidget != null) contentWidget],
          ),
          actions: Padding(
            padding:
                control.getPadding('actions_padding') ??
                const EdgeInsets.fromLTRB(16, 4, 16, 10),
            child: OverflowBar(
              alignment:
                  control.getMainAxisAlignment('actions_alignment') ??
                  MainAxisAlignment.end,
              spacing: spacing,
              overflowSpacing: control.getDouble(
                'actions_overflow_button_spacing',
                0,
              )!,
              children: actions,
            ),
          ),
        ),
      );
    }
    final body = <Widget>[
      if (control.getBool('scrollable', false)! &&
          (header.isNotEmpty || contentWidget != null))
        Flexible(
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [...header, if (contentWidget != null) contentWidget],
            ),
          ),
        )
      else if (!control.getBool('scrollable', false)!) ...[
        ...header,
        if (contentWidget != null) Flexible(child: contentWidget),
      ],
      if (actions.isNotEmpty)
        Padding(
          padding:
              control.getPadding('actions_padding') ??
              dialogTheme.actionsPadding ??
              (theme.useMaterial3
                  ? const EdgeInsets.fromLTRB(24, 0, 24, 24)
                  : EdgeInsets.all(spacing)),
          child: OverflowBar(
            alignment:
                control.getMainAxisAlignment('actions_alignment') ??
                MainAxisAlignment.end,
            spacing: spacing,
            overflowSpacing: control.getDouble(
              'actions_overflow_button_spacing',
              0,
            )!,
            children: actions,
          ),
        ),
    ];
    return Semantics(
      scopesRoute: true,
      explicitChildNodes: true,
      namesRoute: label != null,
      label: label,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: body,
      ),
    );
  }

  void _open() {
    // 开关事件先排到当前帧之后；重复打开复用活跃高级路由，关闭通知只认仍由本控件持有的路由。
    if (!mounted || !control.getBool('open', false)!) return;
    final existing = _dialogRoute;
    if (existing is _AdvancedLiquidDialogRoute && existing.isActive) {
      existing.retarget(true, () {});
      return;
    }
    final navigator = Navigator.of(context);
    final themes = InheritedTheme.capture(from: context, to: navigator.context);
    final route = control.getBool('advanced_material', false)!
        ? _AdvancedLiquidDialogRoute(
            pageBuilder: (context, animation, secondaryAnimation) =>
                themes.wrap(_dialog(context, animation)),
            barrierDismissible: !control.getBool('modal', false)!,
            barrierLabel: MaterialLocalizations.of(
              context,
            ).modalBarrierDismissLabel,
            reduceMotion: MediaQuery.disableAnimationsOf(context),
          )
        : RawDialogRoute<void>(
            pageBuilder: (context, animation, secondaryAnimation) =>
                themes.wrap(_dialog(context, animation)),
            barrierDismissible: !control.getBool('modal', false)!,
            barrierColor: Colors.transparent,
            barrierLabel: MaterialLocalizations.of(
              context,
            ).modalBarrierDismissLabel,
            transitionDuration: const Duration(milliseconds: 180),
            traversalEdgeBehavior: TraversalEdgeBehavior.closedLoop,
            transitionBuilder:
                (context, animation, secondaryAnimation, child) => child,
          );
    _dialogRoute = route;
    navigator.push(route).then((_) async {
      await route.completed;
      if (!mounted || !identical(_dialogRoute, route)) return;
      _dialogRoute = null;
      control.updateProperties({'_open': false}, python: false);
      control.updateProperties({'open': false});
      control.triggerEvent('dismiss');
    });
  }

  @override
  Widget build(BuildContext context) {
    // _open 是本地同步标记，open 是 Python 意图；不在 build 内直接 push/pop 导航栈。
    final open = control.getBool('open', false)!;
    final lastOpen = control.getBool('_open', false)!;
    if (open && !lastOpen) {
      if (control.get('title') == null &&
          control.get('content') == null &&
          control.children('actions').isEmpty) {
        return const ErrorControl(
          'LiquidDialog has nothing to display. Provide title, content or actions.',
        );
      }
      control.updateProperties({'_open': true}, python: false);
      WidgetsBinding.instance.addPostFrameCallback((_) => _open());
    } else if (!open && lastOpen) {
      control.updateProperties({'_open': false}, python: false);
      final route = _dialogRoute;
      if (route != null) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (route is _AdvancedLiquidDialogRoute) {
            if (!mounted || control.getBool('open', false)!) return;
            route.retarget(false, () {
              if (mounted &&
                  identical(_dialogRoute, route) &&
                  !control.getBool('open', false)!)
                closeModalRoute(route);
            });
          } else {
            closeModalRoute(route);
          }
        });
      }
    }
    return const SizedBox.shrink();
  }

  @override
  void dispose() {
    final route = _dialogRoute;
    // 先解除路由所有权，再延迟移除，旧 completed 回调不会把新对话框状态写回为关闭。
    _dialogRoute = null;
    control.updateProperties({'_open': false}, python: false);
    if (route != null) {
      WidgetsBinding.instance.addPostFrameCallback(
        (_) => closeModalRoute(route),
      );
    }
    super.dispose();
  }
}

class _DialogSafeArea extends StatelessWidget {
  const _DialogSafeArea({required this.directKeyboard, required this.child});
  final bool directKeyboard;
  final Widget child;

  @override
  Widget build(BuildContext context) =>
      directKeyboard ? child : SafeArea(child: child);
}

/// Local keyboard geometry never propagates through the live form/backdrop.
class _DialogKeyboardPlacement extends StatelessWidget {
  const _DialogKeyboardPlacement({
    required this.insetPadding,
    required this.child,
  });
  final EdgeInsets insetPadding;
  final Widget child;

  @override
  Widget build(BuildContext context) {
    final media = MediaQuery.of(context);
    return Padding(
      key: const ValueKey('dialog-keyboard-placement'),
      padding: EdgeInsets.fromLTRB(
        math.max(media.viewInsets.left, media.viewPadding.left) +
            insetPadding.left,
        math.max(media.viewInsets.top, media.viewPadding.top) +
            insetPadding.top,
        math.max(media.viewInsets.right, media.viewPadding.right) +
            insetPadding.right,
        math.max(media.viewInsets.bottom, media.viewPadding.bottom) +
            insetPadding.bottom,
      ),
      child: MediaQuery(
        data: media.copyWith(
          viewInsets: EdgeInsets.zero,
          padding: EdgeInsets.zero,
          viewPadding: EdgeInsets.zero,
        ),
        child: child,
      ),
    );
  }
}

/// Flutter filters cannot read an Android hybrid-composition view's pixels.
/// Only dialogs above that view receive this explicit, live theme/wallpaper
/// source. It is painted inside the panel, at the same screen-space scale as
/// the background, before the existing optical shader samples it. It is not
/// a screenshot of native content; text/cards behind the dialog aren't copied.
class _ScreenAlignedDialogBackdrop extends StatefulWidget {
  const _ScreenAlignedDialogBackdrop({required this.child});
  final Widget child;

  @override
  State<_ScreenAlignedDialogBackdrop> createState() =>
      _ScreenAlignedDialogBackdropState();
}

class _ScreenAlignedDialogBackdropState
    extends State<_ScreenAlignedDialogBackdrop> {
  final _flowKey = GlobalKey();

  @override
  Widget build(BuildContext context) => Flow(
    key: _flowKey,
    delegate: _DialogBackdropPosition(
      viewport: MediaQuery.sizeOf(context),
      host: () => _flowKey.currentContext?.findRenderObject(),
      motion: LiquidMotionScope.maybeOf(context),
    ),
    children: [widget.child],
  );
}

class _DialogBackdropPosition extends FlowDelegate {
  _DialogBackdropPosition({
    required this.viewport,
    required this.host,
    Listenable? motion,
  }) : super(repaint: motion);
  final Size viewport;
  final RenderObject? Function() host;

  @override
  BoxConstraints getConstraintsForChild(int i, BoxConstraints constraints) =>
      BoxConstraints.tight(viewport);

  @override
  void paintChildren(FlowPaintingContext context) {
    // 显式壁纸使用当前壳变换的逆矩阵对齐屏幕；这是已知壁纸，不是对原生 WebView 内容截图。
    final render = host();
    if (render == null || !render.attached || context.childCount == 0) return;
    final inverse = Matrix4.tryInvert(render.getTransformTo(null));
    if (inverse != null) context.paintChild(0, transform: inverse);
  }

  @override
  bool shouldRelayout(_DialogBackdropPosition oldDelegate) =>
      viewport != oldDelegate.viewport;

  @override
  bool shouldRepaint(_DialogBackdropPosition oldDelegate) => true;
}
