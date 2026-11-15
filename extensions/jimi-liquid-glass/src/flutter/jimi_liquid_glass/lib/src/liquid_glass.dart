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
    if (_advanced) {
      _reduceMotion = MediaQuery.maybeDisableAnimationsOf(context) ?? false;
      if (_reduceMotion && _press.isAnimating) _resetPress();
    }
    final projection = _containerProjection(control, nativeGlass: enabled);
    if (!enabled) {
      if (_advanced && acceptsPress) {
        return LayoutControl(
          control: control,
          child: _advancedInteraction(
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
    if (_advanced) {
      return LayoutControl(
        control: control,
        child: _advancedSurface(
          control,
          projection,
          radius,
          copy,
          acceptsPress,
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

  /// Only the lens compresses; text, icons and their hit areas stay undistorted.
  /// One retained foreground subtree and paint-time optics avoid rebuilding a
  /// Flet form on each native pointer frame. Springs take over current velocity.
  // 高级材质把背景光学层与前景内容分开；可见文字不随玻璃外壳的弹性变形缩放。
  Widget _advancedSurface(
    Control control,
    Control projection,
    BorderRadius radius,
    bool copy,
    bool acceptsPress,
  ) {
    final settings = LiquidSettings(
      blurRadius: control.getDouble('blur_radius', 8)!,
      saturation: control.getDouble('saturation', 1.5)!,
      lensHeight: control.getDouble('lens_height', 24)!,
      lensAmount: control.getDouble('lens_amount', 24)!,
      dark: control.getBool('dark', false)!,
      surfaceColor: control.getColor('bgcolor', context),
    );
    final shell = LiquidMotionScope(
      motion: _motion,
      child: AnimatedBuilder(
        animation: _press,
        child: LiquidSurface(
          advancedMaterial: true,
          reduceTransparency: control.getBool('reduce_transparency', false)!,
          transitionCopy: copy,
          trackTransform: control.getBool('track_transform', false)!,
          backdropGrouped: control.getBool('backdrop_grouped', false)!,
          borderRadius: radius,
          settings: settings,
          paintSettings: () => settings.withInteraction(
            _reduceMotion ? 0 : _press.value.clamp(0.0, 1.0),
            _pointer.value,
          ),
          child: const SizedBox.expand(),
        ),
        builder: (context, child) => Transform.scale(
          scale: _reduceMotion ? 1 : 1 - .02 * _press.value.clamp(-.15, 1.0),
          child: child,
        ),
      ),
    );
    final visual = Stack(
      clipBehavior: Clip.none,
      children: [
        Positioned.fill(child: IgnorePointer(child: shell)),
        IgnorePointer(
          ignoring: copy,
          child: RepaintBoundary(child: ContainerControl(control: projection)),
        ),
      ],
    );
    return _advancedInteraction(visual, acceptsPress);
  }

  // 原容器继续拥有业务点击；这里仅跟踪视觉反馈并处理取消，不另发重复动作。
  Widget _advancedInteraction(Widget visual, bool acceptsPress) {
    if (!acceptsPress) return visual;
    return Listener(
      key: _advancedHitKey,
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
        if (_cancelScrolledPress(event)) return;
        _pointer.value = event.localPosition;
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
