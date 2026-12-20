import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';

import 'liquid_tabs.dart';
import 'oxygen_speech_motion.dart';
import 'primary_navigation_gate.dart';

// 事件只有 index，Python 的 jimi_oxygen.TABS 用这个下标查目标名称。
// 调整顺序要同时维护标签、图标、首页位置，以及 choose 对再次点击搜索的特殊处理。
const _labels = ['生活', '搜索', '首页', '聊天', '我的'];
const _icons = [
  Icons.spa_outlined,
  Icons.search_rounded,
  Icons.home_outlined,
  Icons.chat_bubble_outline_rounded,
  Icons.person_outline_rounded,
];
const _home = 2;
const _trackHeight = 50.0;
const _lift = 8.0;

class OxygenDockControl extends StatelessWidget {
  const OxygenDockControl({super.key, required this.control});
  final Control control;

  @override
  Widget build(BuildContext context) => LayoutControl(
    control: control,
    child: OxygenDockView(
      index: control.getInt('selected_index', _home)!,
      liquid: control.getBool('liquid', false)!,
      style: control.getString('style', 'legacy')!,
      dark: control.getBool('dark', false)!,
      accent:
          HexColor.fromString(null, control.getString('accent', '#3478DF')) ??
          const Color(0xff3478df),
      onChange: (index) {
        control.updateProperties({'selected_index': index}, python: false);
        control.triggerEvent('change', {'index': index});
      },
    ),
  );
}

class OxygenDockView extends StatefulWidget {
  const OxygenDockView({
    super.key,
    required this.index,
    required this.liquid,
    required this.dark,
    required this.accent,
    required this.onChange,
    this.style = 'legacy',
  });
  final int index;
  final String style;
  final bool liquid, dark;
  final Color accent;
  final ValueChanged<int> onChange;

  @override
  State<OxygenDockView> createState() => _OxygenDockViewState();
}

class _OxygenDockViewState extends State<OxygenDockView>
    with SingleTickerProviderStateMixin {
  late int selected = widget.index;
  late final motion = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 220),
    value: selected == _home ? 0 : 1,
  );
  int _selectionGeneration = 0;
  void Function(Object, bool)? _reportMotion;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final reporter = OxygenSpeechMotion.reporterOf(context);
    if (_reportMotion != reporter) {
      _reportMotion?.call(this, false);
      _reportMotion = reporter;
      if (motion.isAnimating) _reportMotion?.call(this, true);
    }
  }

  // selected 记录点击的页签，motion 只在贴底和悬浮两种形态之间插值。
  // 例如从聊天到我的，选中项会移动，底栏本身不需要再做一次升降。
  void move(int index) {
    selected = index;
    final movement = motion.animateTo(index == _home ? 0 : 1, curve: Curves.easeOutCubic);
    if (motion.isAnimating) _reportMotion?.call(this, true);
    movement.whenCompleteOrCancel(() {
      if (mounted && !motion.isAnimating) _reportMotion?.call(this, false);
    });
  }

  void choose(int index) {
    if (motion.isAnimating) return;
    // 重复点搜索要把请求送回 Python，让 restore_search_home 恢复公告和小功能。
    // 其他页签重复点击没有这一步，不能把所有相同下标的动作一起过滤掉。
    if (selected == index) {
      if (index == 1) widget.onChange(index);
      return;
    }
    if (widget.liquid) {
      PrimaryNavigationMotion(index, moving: true).dispatch(context);
    }
    setState(() => move(index));
    // Paint the local response before Python builds the destination. A cancelled
    // widget must never send an old selection into a newly mounted shell.
    final generation = ++_selectionGeneration;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && generation == _selectionGeneration && selected == index) {
        widget.onChange(index);
      }
    });
  }

  @override
  void didUpdateWidget(OxygenDockView old) {
    super.didUpdateWidget(old);
    if (old.index != widget.index && selected != widget.index) {
      _selectionGeneration++;
      move(widget.index);
    }
  }

  @override
  void dispose() {
    _selectionGeneration++;
    _reportMotion?.call(this, false);
    _reportMotion = null;
    motion.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final base = widget.dark
        ? const Color(0xff22232a)
        : const Color(0xfffafafe);
    final chrome = widget.style == 'millennium';
    final content = widget.liquid
        ? NativeLiquidTabs(
            labels: _labels,
            icons: _icons,
            dark: widget.dark,
            accent: widget.accent,
            selectedIndex: selected,
            onChange: choose,
            onReselect: choose,
            height: _trackHeight,
            iconSize: 21,
            expansion: motion,
          )
        : _standardTrack(chrome);

    // 外框由 _DockShell 绘制，按钮固定按 _trackHeight 排版，整条内容交给 _DockLift 平移。
    // 抬升时如果直接缩放整个 Stack，文字和图标也会被压扁。修改外框高度时需检查 Python 的宿主高度。
    return RepaintBoundary(
      child: Stack(
        clipBehavior: Clip.none,
        fit: StackFit.expand,
        children: [
          Positioned.fill(
            child: IgnorePointer(
              child: CustomPaint(
                painter: _DockShell(
                  motion: motion,
                  base: base,
                  accent: widget.accent,
                  liquid: widget.liquid,
                  chrome: chrome,
                ),
              ),
            ),
          ),
          Positioned(
            left: 12,
            right: 12,
            bottom: 0,
            height: _trackHeight,
            child: _DockLift(motion: motion, child: content),
          ),
        ],
      ),
    );
  }

  Widget _standardTrack(bool chrome) {
    final normal = widget.dark ? Colors.white70 : Colors.black87;
    final classic = widget.style == 'legacy';
    final buttonRadius = BorderRadius.circular(22);
    const indicatorInset = EdgeInsets.all(3);
    final buttons = Row(
      children: List.generate(_labels.length, (index) {
        final active = index == selected;
        final color = active ? widget.accent : normal;
        return Expanded(
          child: Semantics(
            button: true,
            selected: active,
            child: InkWell(
              onTap: () => choose(index),
              borderRadius: buttonRadius,
              child: Center(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(_icons[index], color: color, size: 21),
                    Text(
                      _labels[index],
                      maxLines: 1,
                      style: TextStyle(color: color, fontSize: 10),
                    ),
                  ],
                ),
              ),
            ),
          ),
        );
      }),
    );
    final indicator = AnimatedAlign(
      duration: const Duration(milliseconds: 180),
      curve: Curves.easeOutCubic,
      alignment: AlignmentDirectional(
        -1 + 2 * selected / (_labels.length - 1),
        0,
      ),
      child: FractionallySizedBox(
        widthFactor: 1 / _labels.length,
        heightFactor: 1,
        child: DecoratedBox(
          decoration: BoxDecoration(
            borderRadius: chrome ? BorderRadius.circular(7) : buttonRadius,
            color: widget.accent.withValues(alpha: chrome ? .22 : .10),
          ),
        ),
      ),
    );
    final track = Stack(
      fit: StackFit.expand,
      children: [
        if (classic)
          indicator
        else
          Padding(padding: indicatorInset, child: indicator),
        Material(type: MaterialType.transparency, child: buttons),
      ],
    );
    return classic ? Padding(padding: indicatorInset, child: track) : track;
  }
}

/// The track keeps its real height while moving. Flutter applies the same
/// translation to painting, hit tests and the glass surfaces' global geometry.
class _DockLift extends SingleChildRenderObjectWidget {
  const _DockLift({required this.motion, required super.child});
  final AnimationController motion;

  @override
  _RenderDockLift createRenderObject(BuildContext context) =>
      _RenderDockLift(motion);

  @override
  void updateRenderObject(BuildContext context, _RenderDockLift renderObject) =>
      renderObject.motion = motion;
}

class _RenderDockLift extends RenderFractionalTranslation {
  _RenderDockLift(this._motion)
      : super(translation: Offset(0, -_lift / _trackHeight * _motion.value));

  AnimationController _motion;
  set motion(AnimationController value) {
    if (identical(value, _motion)) return;
    if (attached) _stopListening();
    _motion = value;
    if (attached) _startListening();
    _tick();
  }

  // RenderFractionalTranslation 需要的是相对自身高度的比例，_lift 是逻辑像素。
  // 用真实轨道高度换算，避免把包含悬浮留白的外层高度误当成基准。
  void _tick() {
    translation = Offset(0, -_lift / _trackHeight * _motion.value);
  }

  void _startListening() {
    _motion.addListener(_tick);
    _motion.addStatusListener(_status);
  }

  void _stopListening() {
    _motion.removeListener(_tick);
    _motion.removeStatusListener(_status);
  }

  void _status(AnimationStatus _) => markNeedsSemanticsUpdate();

  @override
  void attach(PipelineOwner owner) {
    super.attach(owner);
    _startListening();
    _tick();
  }

  @override
  void detach() {
    _stopListening();
    super.detach();
  }

  @override
  bool hitTest(BoxHitTestResult result, {required Offset position}) =>
      _motion.isAnimating
          ? size.contains(position)
          : super.hitTest(result, position: position);

  @override
  void describeSemanticsConfiguration(SemanticsConfiguration config) {
    super.describeSemanticsConfiguration(config);
    config.isBlockingUserActions = _motion.isAnimating;
  }
}

/// The Home strip expands independently from its five fixed-size labels. This
/// painter listens directly to the controller, avoiding width/layout changes.
class _DockShell extends CustomPainter {
  _DockShell({
    required this.motion,
    required this.base,
    required this.accent,
    required this.liquid,
    required this.chrome,
  }) : super(repaint: motion);
  final Animation<double> motion;
  final Color base, accent;
  final bool liquid, chrome;

  @override
  void paint(Canvas canvas, Size size) {
    final t = motion.value;
    final rect = Rect.fromLTWH(
      12 * t,
      size.height - _trackHeight - _lift * t,
      size.width - 24 * t,
      _trackHeight,
    );
    final shape = RRect.fromRectAndRadius(
      rect,
      Radius.circular((chrome ? 10 : 26) * t),
    );
    if (t > 0) {
      canvas.drawRRect(
        shape.shift(Offset(0, 2 * t)),
        Paint()
          ..color = Colors.black.withValues(alpha: .14 * t)
          ..maskFilter = MaskFilter.blur(BlurStyle.normal, 5 * t),
      );
    }
    final paint = Paint()..color = base.withValues(alpha: liquid ? 1 - t : .96);
    if (chrome && t > 0) {
      paint.shader = LinearGradient(
        begin: Alignment.topCenter,
        end: Alignment.bottomCenter,
        colors: [base, Color.lerp(base, accent, .14 * t)!],
      ).createShader(rect);
    }
    canvas.drawRRect(shape, paint);
    if (chrome && t > 0) {
      canvas.drawRRect(
        shape,
        Paint()
          ..style = PaintingStyle.stroke
          ..color = accent.withValues(alpha: .36 * t),
      );
    }
  }

  @override
  bool shouldRepaint(_DockShell old) =>
      old.motion != motion ||
      old.base != base ||
      old.accent != accent ||
      old.liquid != liquid ||
      old.chrome != chrome;
}
