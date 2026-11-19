import 'package:flet/flet.dart';
import 'package:flutter/material.dart';

import 'liquid_tabs.dart';

const _labels = ['生活', '搜索', '首页', '聊天', '我的'];
const _icons = [Icons.spa_outlined, Icons.search_rounded, Icons.home_outlined,
  Icons.chat_bubble_outline_rounded, Icons.person_outline_rounded];
const _home = 2;

class OxygenDockControl extends StatelessWidget {
  const OxygenDockControl({super.key, required this.control});
  final Control control;

  @override
  Widget build(BuildContext context) => LayoutControl(control: control,
    child: OxygenDockView(
      index: control.getInt('selected_index', _home)!,
      liquid: control.getBool('liquid', false)!,
      style: control.getString('style', 'legacy')!,
      dark: control.getBool('dark', false)!,
      accent: HexColor.fromString(null, control.getString('accent', '#3478DF'))
          ?? const Color(0xff3478df),
      onChange: (index) {
        control.updateProperties({'selected_index': index}, python: false);
        control.triggerEvent('change', {'index': index});
      },
    ));
}

class OxygenDockView extends StatefulWidget {
  const OxygenDockView({super.key, required this.index, required this.liquid,
    required this.dark, required this.accent, required this.onChange, this.style = 'legacy'});
  final int index;
  final String style;
  final bool liquid, dark;
  final Color accent;
  final ValueChanged<int> onChange;

  @override
  State<OxygenDockView> createState() => _OxygenDockViewState();
}

class _OxygenDockViewState extends State<OxygenDockView> with SingleTickerProviderStateMixin {
  late int selected = widget.index;
  late final motion = AnimationController(vsync: this,
    duration: const Duration(milliseconds: 220), value: selected == _home ? 0 : 1);

  void move(int index) {
    selected = index;
    motion.animateTo(index == _home ? 0 : 1, curve: Curves.easeOutCubic);
  }

  void choose(int index) {
    if (motion.isAnimating || selected == index) return;
    setState(() => move(index));
    widget.onChange(index);
  }

  @override
  void didUpdateWidget(OxygenDockView old) {
    super.didUpdateWidget(old);
    if (old.index != widget.index && selected != widget.index) move(widget.index);
  }

  @override
  void dispose() {
    motion.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final base = widget.dark ? const Color(0xff22232a) : const Color(0xfffafafe);
    final normal = widget.dark ? Colors.white70 : Colors.black87;
    final chrome = widget.style == 'millennium';
    final buttons = Row(children: List.generate(_labels.length, (index) {
      final active = index == selected;
      final color = active ? widget.accent : normal;
      return Expanded(child: Semantics(button: true, selected: active,
        child: InkWell(onTap: () => choose(index), borderRadius: BorderRadius.circular(22),
          child: Center(child: Column(mainAxisSize: MainAxisSize.min, children: [
            Icon(_icons[index], color: color, size: 21),
            Text(_labels[index], maxLines: 1, style: TextStyle(color: color, fontSize: 10)),
          ])))));
    }));
    final track = Stack(fit: StackFit.expand, children: [
      Padding(padding: const EdgeInsets.all(3), child: AnimatedAlign(
        duration: const Duration(milliseconds: 180), curve: Curves.easeOutCubic,
        alignment: AlignmentDirectional(-1 + 2 * selected / (_labels.length - 1), 0),
        child: FractionallySizedBox(widthFactor: 1 / _labels.length, heightFactor: 1,
          child: DecoratedBox(decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(chrome ? 7 : 22),
            color: widget.accent.withValues(alpha: chrome ? .22 : .10)))))),
      Material(type: MaterialType.transparency, child: buttons),
    ]);
    return AnimatedBuilder(animation: motion, child: track, builder: (context, child) {
      final t = motion.value;
      return Align(alignment: Alignment.bottomCenter, child: Padding(
        padding: EdgeInsets.fromLTRB(12 * t, 0, 12 * t, 8 * t),
        child: AbsorbPointer(absorbing: motion.isAnimating, child: DecoratedBox(
          decoration: BoxDecoration(borderRadius: BorderRadius.circular((chrome ? 10 : 26) * t),
            color: base.withValues(alpha: widget.liquid ? 1 - t : .96),
            border: chrome && t > 0 ? Border.all(color: widget.accent.withValues(alpha: .36 * t)) : null,
            gradient: chrome && t > 0 ? LinearGradient(begin: Alignment.topCenter, end: Alignment.bottomCenter,
              colors: [base, Color.lerp(base, widget.accent, .14 * t)!]) : null,
            boxShadow: t == 0 ? null : [BoxShadow(blurRadius: 10 * t,
              offset: Offset(0, 2 * t), color: Colors.black.withValues(alpha: .14 * t))]),
          child: SizedBox(height: 50, width: double.infinity,
            child: widget.liquid && t > 0 ? LayoutBuilder(builder: (context, box) =>
              FittedBox(fit: BoxFit.fill, child: SizedBox(width: box.maxWidth, height: 64,
                child: NativeLiquidTabs(labels: _labels, icons: _icons, dark: widget.dark,
                  accent: widget.accent, selectedIndex: selected, onChange: choose))))
              : child),
        )),
      ));
    });
  }
}
