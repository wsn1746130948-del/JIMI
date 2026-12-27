import 'dart:math' as math;

import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/material.dart';

import 'glass_chrome.dart';
import 'lab_art.dart';

const _paper = Color(0xFFF6FAFF);
const _muted = Color(0xFFBBC9DD);
const _darkGlass = GlassControlTheme(
  foreground: _paper,
  tint: Color(0x33182F46),
);

class OpticsTile extends StatelessWidget {
  const OpticsTile({super.key, required this.onOpen});
  final VoidCallback onOpen;

  @override
  Widget build(BuildContext context) => ClipRRect(
    borderRadius: BorderRadius.circular(22),
    child: GlassScene(
      theme: _darkGlass,
      backdrop: const TideRibbons(index: 0),
      child: GlassControl(
        key: const ValueKey('open-optics'),
        semanticLabel: '玻璃融合、分裂与弹性滑块',
        onPressed: onOpen,
        radius: 22,
        tint: const Color(0x22102650),
        foregroundColor: _paper,
        child: LayoutBuilder(
          builder:
              (context, box) => Stack(
                fit: StackFit.expand,
                children: [
                  const Positioned(
                    top: 13,
                    left: 14,
                    right: 12,
                    child: FittedBox(
                      alignment: Alignment.centerLeft,
                      fit: BoxFit.scaleDown,
                      child: Text(
                        '玻璃融合',
                        style: TextStyle(
                          color: _paper,
                          fontSize: 23,
                          fontWeight: FontWeight.w600,
                          height: 1.15,
                        ),
                      ),
                    ),
                  ),
                  if (box.maxHeight >= 135)
                    const Center(
                      child: Icon(
                        Icons.join_full_rounded,
                        size: 54,
                        color: _paper,
                      ),
                    ),
                  if (box.maxHeight >= 78)
                    const Positioned(
                      left: 14,
                      right: 8,
                      bottom: 14,
                      child: Row(
                        children: [
                          Icon(Icons.swipe_rounded, size: 16, color: _paper),
                          SizedBox(width: 6),
                          Flexible(
                            child: FittedBox(
                              fit: BoxFit.scaleDown,
                              child: Text(
                                '拖动分合',
                                style: TextStyle(
                                  color: _paper,
                                  fontSize: 14,
                                  fontWeight: FontWeight.w600,
                                ),
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                ],
              ),
        ),
      ),
    ),
  );
}

class OpticsLab extends StatefulWidget {
  const OpticsLab({super.key, required this.onBack, required this.onWorkbench});
  final VoidCallback onBack, onWorkbench;
  @override
  State<OpticsLab> createState() => _OpticsLabState();
}

class _OpticsLabState extends State<OpticsLab> {
  int _index = 2;
  bool _optical = true;
  bool? _sampling;

  void _commit(double value) {
    final next = (value * 4).round();
    if (_index != next) setState(() => _index = next);
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    body: GlassScene(
      theme: _darkGlass,
      backdrop: const DecoratedBox(
        decoration: BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topLeft,
            end: Alignment.bottomRight,
            colors: [Color(0xFF1C3352), Color(0xFF111F36), Color(0xFF0D1929)],
          ),
        ),
      ),
      child: SafeArea(
        child: LayoutBuilder(
          builder:
              (context, limits) => ListView(
                padding: const EdgeInsets.fromLTRB(16, 5, 16, 18),
                children: [
                  Row(
                    children: [
                      GlassAction(
                        key: const ValueKey('optics-close'),
                        icon: Icons.arrow_back_ios_new_rounded,
                        hint: '返回试验台',
                        dark: true,
                        onPressed: widget.onBack,
                      ),
                      const SizedBox(width: 14),
                      const Expanded(
                        child: FittedBox(
                          fit: BoxFit.scaleDown,
                          alignment: Alignment.centerLeft,
                          child: Text(
                            '玻璃融合',
                            style: TextStyle(
                              color: _paper,
                              fontSize: 25,
                              fontWeight: FontWeight.w700,
                              letterSpacing: -.7,
                            ),
                          ),
                        ),
                      ),
                      const SizedBox(width: 8),
                      ConstrainedBox(
                        constraints: BoxConstraints(
                          maxWidth: limits.maxWidth * .41,
                        ),
                        child: GlassButton(
                          key: const ValueKey('open-workbench'),
                          label: '工作台',
                          icon: Icons.layers_outlined,
                          radius: 24,
                          onPressed: widget.onWorkbench,
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 14),
                  SizedBox(
                    height: (limits.maxHeight * .35).clamp(172.0, 315.0),
                    child: const _FusionPanel(),
                  ),
                  const SizedBox(height: 10),
                  const Text(
                    '点一下或横拖分开，点箭头换背景，向内拖回即可合并。',
                    style: TextStyle(color: _muted, fontSize: 14, height: 1.45),
                  ),
                  const SizedBox(height: 22),
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      const Flexible(
                        child: Text(
                          '弹性滑块',
                          style: TextStyle(
                            color: _paper,
                            fontSize: 19,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ),
                      Text(
                        '${_index + 1} / 5',
                        key: const ValueKey('optics-value'),
                        style: const TextStyle(
                          color: _muted,
                          fontFeatures: [FontFeature.tabularFigures()],
                          fontSize: 16,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 12),
                  ClipRRect(
                    borderRadius: BorderRadius.circular(23),
                    child: SizedBox(
                      height: (limits.maxHeight * .25).clamp(128.0, 235.0),
                      child: LiquidGlassSlider(
                        key: const ValueKey('optics-slider'),
                        initialValue: .5,
                        divisions: 4,
                        useSceneMaterial: true,
                        enableRefraction: _optical,
                        semanticLabel: '玻璃档位',
                        onChangeEnd: _commit,
                        onRefractionChanged: (active) {
                          if (mounted && active != _sampling) {
                            setState(() => _sampling = active);
                          }
                        },
                      ),
                    ),
                  ),
                  const SizedBox(height: 12),
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          switch (_sampling) {
                            true => '正在采样标定纹理',
                            false => '当前为轻量材质',
                            null => '正在准备材质…',
                          },
                          key: const ValueKey('optics-backend'),
                          style: const TextStyle(color: _muted, fontSize: 14),
                        ),
                      ),
                      GlassChoice(
                        key: const ValueKey('optics-choice'),
                        label: '纹理折射',
                        value: _optical,
                        tint: const Color(0x3F1C5252),
                        foregroundColor: _paper,
                        onChanged: (v) => setState(() => _optical = v),
                      ),
                    ],
                  ),
                ],
              ),
        ),
      ),
    ),
  );
}

class _FusionPanel extends StatefulWidget {
  const _FusionPanel();
  @override
  State<_FusionPanel> createState() => _FusionPanelState();
}

class _FusionPanelState extends State<_FusionPanel> {
  bool _split = false;
  int _art = 0;
  bool? _sampling;

  void _changeArt(int step) => setState(() => _art = (_art + step) % 3);

  @override
  Widget build(BuildContext context) => ClipRRect(
    key: const ValueKey('fusion-art'),
    borderRadius: BorderRadius.circular(26),
    child: GlassScene(
      theme: _darkGlass,
      backdrop: TideRibbons(index: _art),
      child: LayoutBuilder(
        builder: (context, limits) {
          final center = limits.biggest.center(Offset.zero);
          final diameter = (limits.maxWidth * .175).clamp(48.0, 66.0);
          final middleWidth = (limits.maxWidth * .29).clamp(70.0, 108.0);
          final middle = Rect.fromCenter(
            center: center,
            width: middleWidth,
            height: diameter,
          );
          final room = (limits.maxWidth - middleWidth) / 2 - diameter;
          final gap = math.min(44.0, math.max(3.0, room - 8.0));
          final parked = Rect.fromCenter(
            center: center,
            width: diameter,
            height: diameter,
          );
          Rect side(int direction, double distance) => Rect.fromCenter(
            center:
                center +
                Offset(
                  direction * ((middleWidth + diameter) / 2 + distance),
                  0,
                ),
            width: diameter,
            height: diameter,
          );
          return Stack(
            fit: StackFit.expand,
            children: [
              GlassFusionGroup(
                key: const ValueKey('optics-fusion'),
                compactActionId: 'toggle',
                expanded: _split,
                onExpansionChanged: (split) => setState(() => _split = split),
                draggable: true,
                spacing: math.min(22.0, gap * .72),
                tint: const Color(0x38162547),
                foregroundColor: _paper,
                onRefractionChanged: (active) {
                  if (mounted && _sampling != active)
                    setState(() => _sampling = active);
                },
                actions: [
                  GlassFusionAction(
                    key: const ValueKey('fusion-previous'),
                    id: 'previous',
                    label: '上一个背景',
                    compactRect: parked,
                    expandedRect: side(-1, gap),
                    onPressed: () => _changeArt(-1),
                    child: const Icon(
                      Icons.chevron_left_rounded,
                      size: 30,
                      color: _paper,
                    ),
                  ),
                  GlassFusionAction(
                    key: const ValueKey('fusion-toggle'),
                    id: 'toggle',
                    label: _split ? '合并按钮' : '分开按钮',
                    compactRect: middle,
                    expandedRect: middle,
                    onPressed: () => setState(() => _split = !_split),
                    child: Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 9),
                      child: FittedBox(
                        fit: BoxFit.scaleDown,
                        child: Text(
                          _split ? '合并' : '分开',
                          style: const TextStyle(
                            color: _paper,
                            fontSize: 18,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ),
                    ),
                  ),
                  GlassFusionAction(
                    key: const ValueKey('fusion-next'),
                    id: 'next',
                    label: '下一个背景',
                    compactRect: parked,
                    expandedRect: side(1, gap),
                    onPressed: () => _changeArt(1),
                    child: const Icon(
                      Icons.chevron_right_rounded,
                      size: 30,
                      color: _paper,
                    ),
                  ),
                ],
              ),
              if (_sampling == false)
                const Positioned(
                  left: 18,
                  bottom: 12,
                  child: Text(
                    '轻量材质',
                    style: TextStyle(color: _paper, fontSize: 13),
                  ),
                ),
            ],
          );
        },
      ),
    ),
  );
}
