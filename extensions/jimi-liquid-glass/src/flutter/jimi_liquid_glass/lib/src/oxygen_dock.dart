import 'package:flet/flet.dart';
import 'package:flutter/material.dart';

import 'liquid_tabs.dart';

const _labels = ['生活', '搜索', '首页', '聊天', '我的'];
const _icons = [
  Icons.spa_outlined,
  Icons.search_rounded,
  Icons.home_outlined,
  Icons.chat_bubble_outline_rounded,
  Icons.person_outline_rounded,
];
const _home = 2;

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

  void move(int index) {
    selected = index;
    motion.animateTo(index == _home ? 0 : 1, curve: Curves.easeOutCubic);
  }

  void choose(int index) {
    if (motion.isAnimating || selected == index) return;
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
    motion.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final base = widget.dark
        ? const Color(0xff22232a)
        : const Color(0xfffafafe);
    final normal = widget.dark ? Colors.white70 : Colors.black87;
    final chrome = widget.style == 'millennium';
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
              borderRadius: BorderRadius.circular(22),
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
    final track = Stack(
      fit: StackFit.expand,
      children: [
        Padding(
          padding: const EdgeInsets.all(3),
          child: AnimatedAlign(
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
                  borderRadius: BorderRadius.circular(chrome ? 7 : 22),
                  color: widget.accent.withValues(alpha: chrome ? .22 : .10),
                ),
              ),
            ),
          ),
        ),
        Material(type: MaterialType.transparency, child: buttons),
      ],
    );
    // Keep a single, correctly sized native track through the whole morph.
    // Only the shell path and vertical paint transform move on each frame;
    // neither glyph layout nor live glass layers get replaced at t == 0.
    final content = widget.liquid
        ? NativeLiquidTabs(
            labels: _labels,
            icons: _icons,
            dark: widget.dark,
            accent: widget.accent,
            selectedIndex: selected,
            onChange: choose,
            height: 50,
            iconSize: 21,
            expansion: motion,
          )
        : track;
    return Stack(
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
          height: 50,
          child: AnimatedBuilder(
            animation: motion,
            child: content,
            builder: (context, child) => AbsorbPointer(
              absorbing: motion.isAnimating,
              child: Transform.translate(
                offset: Offset(0, -8 * motion.value),
                child: child,
              ),
            ),
          ),
        ),
      ],
    );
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
      size.height - 50 - 8 * t,
      size.width - 24 * t,
      50,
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
