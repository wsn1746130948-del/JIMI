import 'dart:math' as math;

import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';

const _label = Color(0xFFEDF8FF);
const _muted = Color(0xFFACC7D9);

/// Host content only. All press and fusion behavior comes from engine_motion.
class GlassWorkbench extends StatefulWidget {
  const GlassWorkbench({
    super.key,
    required this.onBack,
    required this.onInspect,
  });

  final VoidCallback onBack, onInspect;

  @override
  State<GlassWorkbench> createState() => _GlassWorkbenchState();
}

class _GlassWorkbenchState extends State<GlassWorkbench> {
  bool _docked = false, _refraction = true, _cool = true;
  int _presses = 0;

  @override
  Widget build(BuildContext context) => WorkbenchSurface(
    cool: _cool,
    refraction: _refraction,
    children: [
      _Bar(label: '返回玻璃融合', keyValue: 'workbench-back', onBack: widget.onBack),
      const _Heading('玻璃工作台', '按下、拖开、合并。观察图标和玻璃是不是一起动。'),
      _Panel(
        title: '01 · 按压',
        text: '按住按钮看文字、图标和边缘一起下沉。松手会回弹。',
        child: Wrap(
          spacing: 10,
          runSpacing: 8,
          children: [
            GlassButton(
              key: const ValueKey('workbench-press'),
              onPressed: () => setState(() => _presses++),
              label: '按压 $_presses 次',
              icon: Icons.touch_app_outlined,
            ),
            GlassChoice(
              key: const ValueKey('workbench-optics'),
              label: '折射',
              value: _refraction,
              onChanged: (active) => setState(() => _refraction = active),
            ),
          ],
        ),
      ),
      _Panel(
        title: '02 · 拖拽吸附',
        text: '把星形手柄拖向左侧。两片玻璃会连成一块。反向拖动可以拆开。',
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            GlassDock(
              docked: _docked,
              onChanged: (value) => setState(() => _docked = value),
            ),
            Text(
              _docked ? '已合并 · 向右拖可拆开' : '已分开 · 向左拖可合并',
              key: const ValueKey('workbench-dock-state'),
              style: const TextStyle(color: _label, fontSize: 14),
            ),
          ],
        ),
      ),
      _Panel(
        title: '03 · 界面层级',
        text: '进入材质细节，切换底纹，再原路返回。工作台会保留当前状态。',
        child: Wrap(
          spacing: 10,
          runSpacing: 8,
          children: [
            GlassButton(
              key: const ValueKey('workbench-inspect'),
              label: '材质细节',
              icon: Icons.layers_outlined,
              onPressed: widget.onInspect,
            ),
            GlassChoice(
              label: '冷色底纹',
              value: _cool,
              onChanged: (v) => setState(() => _cool = v),
            ),
          ],
        ),
      ),
    ],
  );
}

class WorkbenchDetail extends StatefulWidget {
  const WorkbenchDetail({super.key, required this.onBack});
  final VoidCallback onBack;

  @override
  State<WorkbenchDetail> createState() => _WorkbenchDetailState();
}

class _WorkbenchDetailState extends State<WorkbenchDetail> {
  bool _cool = false;
  bool _docked = true;

  @override
  Widget build(BuildContext context) => WorkbenchSurface(
    cool: _cool,
    children: [
      _Bar(
        label: '返回工作台',
        keyValue: 'workbench-detail-back',
        onBack: widget.onBack,
      ),
      const _Heading('材质细节', '同一套引擎控件，换个有清晰边线的背景再试。'),
      _Panel(
        title: '背景切换',
        text: '切换底纹时，玻璃里的线条也应该变化。',
        child: Align(
          alignment: Alignment.centerLeft,
          child: GlassChoice(
            key: const ValueKey('detail-pattern'),
            label: '冷色网格',
            value: _cool,
            onChanged: (v) => setState(() => _cool = v),
          ),
        ),
      ),
      _Panel(
        title: '从合并状态拆开',
        text: '拖动手柄，或点击手柄切换吸附状态。',
        child: GlassDock(
          docked: _docked,
          handleIcon: Icons.bolt_rounded,
          onChanged: (value) => setState(() => _docked = value),
        ),
      ),
    ],
  );
}

class WorkbenchSurface extends StatelessWidget {
  const WorkbenchSurface({
    super.key,
    required this.cool,
    required this.children,
    this.refraction = true,
  });
  final bool cool, refraction;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) => GlassScene(
    theme: GlassControlTheme(
      tint: const Color(0x3920304D),
      foreground: _label,
      enableRefraction: refraction,
    ),
    backdrop: SizedBox.expand(child: CustomPaint(painter: _Field(cool))),
    child: SafeArea(
      child: Align(
        alignment: Alignment.topCenter,
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 540),
          child: ListView(
            padding: const EdgeInsets.fromLTRB(16, 4, 16, 24),
            children: children,
          ),
        ),
      ),
    ),
  );
}

class _Bar extends StatelessWidget {
  const _Bar({
    required this.label,
    required this.onBack,
    required this.keyValue,
  });
  final String label, keyValue;
  final VoidCallback onBack;
  @override
  Widget build(BuildContext context) => Align(
    alignment: Alignment.centerLeft,
    child: GlassIconButton(
      key: ValueKey(keyValue),
      icon: Icons.arrow_back_ios_new_rounded,
      tooltip: label,
      onPressed: onBack,
    ),
  );
}

class _Heading extends StatelessWidget {
  const _Heading(this.title, this.subtitle);
  final String title, subtitle;
  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.fromLTRB(4, 16, 4, 20),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          title,
          style: const TextStyle(
            color: _label,
            fontSize: 33,
            fontWeight: FontWeight.w700,
          ),
        ),
        const SizedBox(height: 6),
        Text(
          subtitle,
          style: const TextStyle(color: _muted, fontSize: 14, height: 1.5),
        ),
      ],
    ),
  );
}

class _Panel extends StatelessWidget {
  const _Panel({required this.title, required this.text, required this.child});
  final String title, text;
  final Widget child;
  @override
  Widget build(BuildContext context) => Container(
    margin: const EdgeInsets.only(bottom: 10),
    padding: const EdgeInsets.all(14),
    decoration: BoxDecoration(
      color: const Color(0x1715243F),
      borderRadius: BorderRadius.circular(22),
      border: Border.all(color: const Color(0x4B91B9D2)),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          title,
          style: const TextStyle(
            color: _label,
            fontSize: 18,
            fontWeight: FontWeight.w600,
          ),
        ),
        const SizedBox(height: 5),
        Text(
          text,
          style: const TextStyle(color: _muted, fontSize: 14, height: 1.4),
        ),
        const SizedBox(height: 12),
        child,
      ],
    ),
  );
}

class _Field extends CustomPainter {
  const _Field(this.cool);
  final bool cool;
  @override
  void paint(Canvas canvas, Size size) {
    if (size.isEmpty) return;
    final rect = Offset.zero & size;
    canvas.drawRect(
      rect,
      Paint()
        ..shader = LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          colors:
              cool
                  ? const [
                    Color(0xFF081828),
                    Color(0xFF21475A),
                    Color(0xFF0A2435),
                  ]
                  : const [
                    Color(0xFF23112B),
                    Color(0xFF513146),
                    Color(0xFF1C182C),
                  ],
        ).createShader(rect),
    );
    final ink =
        Paint()
          ..color = cool ? const Color(0x346DE8FF) : const Color(0x46FFBC8F)
          ..strokeWidth = 1.15;
    for (double x = 0; x <= size.width; x += 20) {
      canvas.drawLine(Offset(x, 0), Offset(x, size.height), ink);
    }
    for (double y = 0; y <= size.height; y += 20) {
      canvas.drawLine(Offset(0, y), Offset(size.width, y), ink);
    }
    final curve = Path();
    for (double x = 0; x <= size.width; x += 2) {
      final y =
          size.height * .43 + 23 * math.sin(x * .040) + 9 * math.cos(x * .079);
      if (x == 0) {
        curve.moveTo(x, y);
      } else {
        curve.lineTo(x, y);
      }
    }
    canvas.drawPath(
      curve,
      ink
        ..strokeWidth = 2
        ..style = PaintingStyle.stroke
        ..color = cool ? const Color(0xB087F0FF) : const Color(0xC0FFC0A8),
    );
  }

  @override
  bool shouldRepaint(_Field oldDelegate) => oldDelegate.cool != cool;
}
