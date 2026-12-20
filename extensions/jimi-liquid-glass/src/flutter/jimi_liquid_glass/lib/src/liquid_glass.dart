// 维护说明（职责与约束）
// 解析 Flet 的玻璃控件属性并构建材质层，负责尺寸、裁剪、前景和背景输入的映射。
// 背景采样和内容布局是两个职责；不要对正文重复叠加模糊，也不要改动传来的业务控件。

import 'package:flet/flet.dart';
// Delegating the pinned Flet Container renderer retains its complete styling,
// ink, padding, alignment, content and event behavior without changing Flet.
import 'package:flet/src/controls/container.dart' show ContainerControl;
import 'package:flutter/physics.dart';
import 'package:flutter/gestures.dart' show PointerMoveEvent, kTouchSlop;
import 'package:flutter/widgets.dart';

import 'liquid_surface.dart';
import 'liquid_motion_budget.dart';
import 'advanced_motion.dart';

class LiquidGlassControl extends StatefulWidget {
  const LiquidGlassControl({super.key, required this.control});
  final Control control;
  @override
  State<LiquidGlassControl> createState() => _LiquidGlassControlState();
}

class _LiquidGlassControlState extends State<LiquidGlassControl>
    with SingleTickerProviderStateMixin, WidgetsBindingObserver {
  late final AnimationController _press = AnimationController.unbounded(
    vsync: this,
  );
  final _pointer = ValueNotifier<Offset>(Offset.zero);
  int? _pressedPointer;
  Offset _pressedOrigin = Offset.zero;
  final _budget = LiquidMotionBudget();
  late final Listenable _motion = Listenable.merge([_press, _pointer]);
  final _advancedHitKey = GlobalKey();
  bool _reduceMotion = false;
  bool get _advanced => widget.control.getBool('advanced_material', false)!;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _press.addStatusListener((_) {
      _budget.setActive(_press.isAnimating);
      if (!_press.isAnimating && _pressedPointer == null) {
        // A spring stops within tolerance; remove even its residual wash after
        // release so retained surfaces have an exact, neutral resting state.
        if (_press.value != 0) _press.value = 0;
        if (_pointer.value != Offset.zero) _pointer.value = Offset.zero;
      }
    });
  }

  void _spring(double target) {
    if (_advanced && _reduceMotion) {
      _press.stop();
      _press.value = 0;
      _budget.setActive(false);
      return;
    }
    _press.animateWith(
      SpringSimulation(
        _advanced
            ? AdvancedMotion.standard
            : SpringDescription.withDampingRatio(
                mass: 1,
                stiffness: 1000,
                ratio: 1,
              ),
        _press.value,
        target,
        _press.velocity,
      ),
    );
  }

  // 按压资格取自控件是否可交互和实际事件；纯装饰玻璃不消耗手势或刷新预算。
  bool get _acceptsPress {
    final control = widget.control;
    return (control.getBool('glass_enabled', true)! || _advanced) &&
        !control.getBool('transition_copy', false)! &&
        !control.disabled &&
        !control.getBool('ignore_interactions', false)! &&
        (control.getBool('interactive', false)! ||
            control.hasEventHandler('click') ||
            control.hasEventHandler('long_press'));
  }

  void _resetPress() {
    _pressedPointer = null;
    _advancedPressTarget = 0;
    _press.stop();
    if (_press.value != 0) _press.value = 0;
    if (_pointer.value != Offset.zero) _pointer.value = Offset.zero;
    _budget.setActive(false);
  }

  // Listener 会先看到指针，在滚动容器内移动超出阈值后撤销按压，避免卡片黏在按下状态。
  bool _cancelScrolledPress(PointerMoveEvent event) {
    if (_pressedPointer != event.pointer ||
        Scrollable.maybeOf(context) == null ||
        (event.position - _pressedOrigin).distance <= kTouchSlop) {
      return false;
    }
    // A raw Listener also receives the pointer after its enclosing Scrollable
    // wins the gesture. Stop the card's press/light updates at that point;
    // scrolling must not keep a glass button held/deformed until finger-up.
    _pressedPointer = null;
    _advancedPressTarget = 0;
    _spring(0);
    return true;
  }

  @override
  void didUpdateWidget(LiquidGlassControl oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!_acceptsPress) _resetPress();
  }

  @override
  // 高级材质退到后台时重置按压并释放动画预算，恢复时不重放过期手势。
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (_advanced && state != AppLifecycleState.resumed) _resetPress();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _budget.dispose();
    _pointer.dispose();
    _press.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final control = widget.control;
    final copy = control.getBool('transition_copy', false)!;
    final enabled = control.getBool('glass_enabled', true)!;
    final acceptsPress = _acceptsPress;
    if (!acceptsPress) _resetPress();
    final advanced = _advanced;
    if (advanced) {
      _reduceMotion = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
      if (_reduceMotion && _press.isAnimating) _resetPress();
    }
    // Python 的 jimi_liquid_ui._configure_surface 决定哪些角色使用玻璃。此处即使关闭
    // 折射也保留可交互的前景，高级材质还能单独提供按压反馈，不能把整张卡直接隐藏。
    final projection = _containerProjection(control, nativeGlass: enabled);
    if (!enabled) {
      if (_advanced && acceptsPress) {
        return LayoutControl(
          control: control,
          child: _surfaceInteraction(
            AnimatedBuilder(
              animation: _press,
              child: RepaintBoundary(
                child: ContainerControl(control: projection),
              ),
              builder: (context, child) => Transform.scale(
                scale: _reduceMotion
                    ? 1
                    : 1 - .02 * _press.value.clamp(-.15, 1.0),
                child: child,
              ),
            ),
            true,
          ),
        );
      }
      return LayoutControl(
        control: control,
        child: ContainerControl(control: projection),
      );
    }
    final radius =
        control.getBorderRadius('border_radius') ?? BorderRadius.circular(28);
    final oxygenCard = control.getBool('oxygen_content_card', false)!;
    if (advanced || oxygenCard) {
      return LayoutControl(
        control: control,
        child: _retainedSurface(
          control,
          projection,
          radius,
          copy,
          acceptsPress,
          advanced: advanced,
          oxygenCard: oxygenCard,
        ),
      );
    }
    return LayoutControl(
      control: control,
      child: AnimatedBuilder(
        animation: _motion,
        child: RepaintBoundary(child: ContainerControl(control: projection)),
        builder: (context, child) {
          final progress = _press.value.clamp(0.0, 1.0);
          final surface = Transform.scale(
            scale: 1 + progress * 0.012,
            child: LiquidSurface(
              transitionCopy: copy,
              trackTransform: control.getBool('track_transform', false)!,
              backdropGrouped: control.getBool('backdrop_grouped', false)!,
              borderRadius: radius,
              settings: LiquidSettings(
                blurRadius: control.getDouble('blur_radius', 8)!,
                saturation: control.getDouble('saturation', 1.5)!,
                lensHeight: control.getDouble('lens_height', 24)!,
                lensAmount: control.getDouble('lens_amount', 24)!,
                dispersion: control.getBool('dispersion', false)!,
                dark: control.getBool('dark', false)!,
                press: progress,
                pointer: _pointer.value,
                surfaceColor: control.getColor('bgcolor', context),
              ),
              child: IgnorePointer(ignoring: copy, child: child!),
            ),
          );
          if (!acceptsPress) return surface;
          return Listener(
            behavior: HitTestBehavior.translucent,
            onPointerDown: (event) {
              if (_pressedPointer != null) return;
              _pressedPointer = event.pointer;
              _pressedOrigin = event.position;
              _pointer.value = event.localPosition;
              _spring(1);
            },
            onPointerMove: (event) {
              if (_cancelScrolledPress(event)) return;
              if (_pressedPointer == event.pointer) {
                _pointer.value = event.localPosition;
              }
            },
            onPointerUp: (event) {
              if (_pressedPointer != event.pointer) return;
              _pressedPointer = null;
              _spring(0);
            },
            onPointerCancel: (event) {
              if (_pressedPointer != event.pointer) return;
              _pressedPointer = null;
              _spring(0);
            },
            child: surface,
          );
        },
      ),
    );
  }

  // Flet 配置只在属性变更时解析；手指和页面移动直接刷新光学绘制。
  // 普通材质整卡放大，高级材质仅压缩镜片，前景和点击区域保持原状。
  Widget _retainedSurface(
    Control control,
    Control projection,
    BorderRadius radius,
    bool copy,
    bool acceptsPress, {
    required bool advanced,
    required bool oxygenCard,
  }) {
    final settings = LiquidSettings(
      blurRadius: control.getDouble('blur_radius', 8)!,
      saturation: control.getDouble('saturation', 1.5)!,
      lensHeight: control.getDouble('lens_height', 24)!,
      lensAmount: control.getDouble('lens_amount', 24)!,
      dispersion: !advanced && control.getBool('dispersion', false)!,
      dark: control.getBool('dark', false)!,
      surfaceColor: control.getColor('bgcolor', context),
    );
    // 业务控件始终由同一份前景承载，避免为了模拟透镜又复制一套可点击的按钮。
    // 高级材质只在后层摆放镜片，普通材质把前景放到镜片内部，因此两者的按压缩放范围不同。
    final foreground = IgnorePointer(
      ignoring: copy,
      child: RepaintBoundary(child: ContainerControl(control: projection)),
    );
    final trackPress = acceptsPress || !oxygenCard;
    final lens = LiquidSurface(
      advancedMaterial: advanced,
      reduceTransparency: control.getBool('reduce_transparency', false)!,
      transitionCopy: copy,
      trackTransform: control.getBool('track_transform', false)!,
      backdropGrouped: control.getBool('backdrop_grouped', false)!,
      borderRadius: radius,
      settings: settings,
      paintSettings: trackPress
          ? () => settings.withInteraction(
              advanced && _reduceMotion ? 0 : _press.value.clamp(0.0, 1.0),
              _pointer.value,
            )
          : null,
      child: advanced ? const SizedBox.expand() : foreground,
    );
    Widget shell = lens;
    if (trackPress) {
      // Oxygen 卡片可同时受页面平移与局部按压影响。合并两个监听源，让 LiquidSurface
      // 按同一帧的位置采样。若内层只订阅手指，页面横滑时镜片可能仍停在前一位置。
      final pageMotion = oxygenCard ? LiquidMotionScope.maybeOf(context) : null;
      shell = LiquidMotionScope(
        motion: pageMotion == null
            ? _motion
            : Listenable.merge([pageMotion, _motion]),
        child: AnimatedBuilder(
          animation: _press,
          child: lens,
          builder: (context, child) => Transform.scale(
            scale: advanced
                ? (_reduceMotion ? 1 : 1 - .02 * _press.value.clamp(-.15, 1.0))
                : 1 + .012 * _press.value.clamp(0.0, 1.0),
            child: child,
          ),
        ),
      );
    }
    final visual = advanced
        ? Stack(
            clipBehavior: Clip.none,
            children: [
              Positioned.fill(child: IgnorePointer(child: shell)),
              foreground,
            ],
          )
        : shell;
    return _surfaceInteraction(visual, acceptsPress, trackBounds: advanced);
  }

  // 原容器继续拥有业务点击；这里仅跟踪视觉反馈并处理取消，不另发重复动作。
  Widget _surfaceInteraction(
    Widget visual,
    bool acceptsPress, {
    bool trackBounds = true,
  }) {
    if (!acceptsPress) return visual;
    return Listener(
      key: trackBounds ? _advancedHitKey : null,
      behavior: HitTestBehavior.translucent,
      onPointerDown: (event) {
        if (_pressedPointer != null) return;
        _pressedPointer = event.pointer;
        _pressedOrigin = event.position;
        _advancedPressTarget = 1;
        _pointer.value = event.localPosition;
        _spring(1);
      },
      onPointerMove: (event) {
        if (_pressedPointer != event.pointer) return;
        // 先区分列表滚动和按钮内拖动。只有按压还有效时才跟踪高光位置，
        // 高级材质再根据手指是否跨过边界改变弹簧目标。
        if (_cancelScrolledPress(event)) return;
        _pointer.value = event.localPosition;
        if (!trackBounds) return;
        final size = _advancedHitKey.currentContext?.size;
        final inside =
            size != null && (Offset.zero & size).contains(event.localPosition);
        final target = inside ? 1.0 : 0.0;
        // Do not restart the spring on each move; its current target is enough.
        if (target != _advancedPressTarget) {
          _advancedPressTarget = target;
          _spring(target);
        }
      },
      onPointerUp: (event) {
        if (_pressedPointer != event.pointer) return;
        _pressedPointer = null;
        _advancedPressTarget = 0;
        _spring(0);
      },
      onPointerCancel: (event) {
        if (_pressedPointer != event.pointer) return;
        _pressedPointer = null;
        _advancedPressTarget = 0;
        _spring(0);
      },
      child: visual,
    );
  }

  double _advancedPressTarget = 0;
}

// 复制控件属性后仅剥离由外层接管的几何/材质字段；保留 ID、backend、父级和原业务事件。
Control _containerProjection(Control original, {bool nativeGlass = true}) {
  final properties = Map<String, dynamic>.from(original.properties);
  // The original LayoutControl remains outermost. Keep width/height/margin
  // because Container.init's skip_properties gives their ownership to the
  // inner Container/AnimatedContainer, exactly as in the standard Flet control.
  for (final key in <String>[
    'opacity',
    'animate_opacity',
    'tooltip',
    'rtl',
    'rotate',
    'animate_rotation',
    'scale',
    'animate_scale',
    'offset',
    'animate_offset',
    'flip',
    'transform',
    'aspect_ratio',
    'align',
    'expand',
    'expand_loose',
    'left',
    'top',
    'right',
    'bottom',
    'badge',
    'on_size_change',
  ]) {
    properties.remove(key);
  }
  if (nativeGlass) {
    properties.remove('blur');
    // Tint belongs below the press light, not in front of it. Preserve all
    // original content/events/layout while moving only the plain surface paint.
    properties.remove('bgcolor');
  }
  return Control(
    id: original.id,
    type: 'Container',
    properties: properties,
    backend: original.backend,
    parent: original.parent,
  );
}
