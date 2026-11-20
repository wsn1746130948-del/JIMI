import 'dart:ui' show lerpDouble;

import 'package:flet/flet.dart';
import 'package:flutter/material.dart';

/// Page motion, title position, stacking and color all follow one scroll offset.
/// Only page changes cross the Flet bridge, irrespective of display refresh rate.
class OxygenSearchControl extends StatefulWidget {
  const OxygenSearchControl({super.key, required this.control});
  final Control control;
  @override
  State<OxygenSearchControl> createState() => _OxygenSearchControlState();
}

class _OxygenSearchControlState extends State<OxygenSearchControl> {
  late PageController pages;
  late int request;
  late bool history;
  int get first => history ? 0 : 1;

  @override
  void initState() {
    super.initState();
    history = widget.control.getBool('allow_history', true)!;
    request = widget.control.getInt('request', 0)!;
    pages = PageController(initialPage: widget.control.getInt('target', 2)!.clamp(first, 2) - first);
  }

  void go(int logical) {
    if (!pages.hasClients || logical < first || logical > 2) return;
    FocusManager.instance.primaryFocus?.unfocus();
    pages.animateToPage(logical - first, duration: const Duration(milliseconds: 250), curve: Curves.easeOutCubic);
  }

  @override
  void didUpdateWidget(covariant OxygenSearchControl oldWidget) {
    super.didUpdateWidget(oldWidget);
    final next = widget.control.getInt('request', 0)!;
    if (next == request) return;
    request = next;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) go(widget.control.getInt('target', 2)!);
    });
  }

  @override
  Widget build(BuildContext context) {
    final c = widget.control;
    final ink = c.getColor('ink', context) ?? Theme.of(context).colorScheme.onSurface;
    final muted = c.getColor('muted', context) ?? Colors.grey;
    return LayoutControl(control: c, child: Column(children: [
      SafeArea(bottom: false, child: SizedBox(height: 56, child: LayoutBuilder(builder: (context, bounds) =>
        AnimatedBuilder(animation: pages, builder: (context, _) {
          final page = pages.hasClients && pages.position.hasContentDimensions
              ? (pages.page ?? pages.initialPage.toDouble()) + first : pages.initialPage.toDouble() + first;
          final t = (2 - page).clamp(0.0, 1.0);
          final historyT = (1 - page).clamp(0.0, 1.0);
          final assistantOnTop = t >= .5;
          Widget label(String text, bool assistant) {
            final front = assistant == assistantOnTop;
            final alpha = (1 - historyT) * (front ? 1 : .60);
            final textStyle = TextStyle(color: Color.lerp(assistant ? muted : ink, assistant ? ink : muted, t),
                fontWeight: FontWeight.w700, fontSize: lerpDouble(assistant ? 21 : 28, assistant ? 23 : 18, t));
            final measure = TextPainter(text: TextSpan(text: text, style: textStyle), maxLines: 1,
                textDirection: Directionality.of(context), textScaler: MediaQuery.textScalerOf(context))..layout();
            final width = measure.width;
            measure.dispose();
            final end = (bounds.maxWidth - width) / 2;
            final x = lerpDouble(assistant ? 14 : 22, end, Curves.easeInOut.transform(t))!;
            final fraction = assistant ? lerpDouble(.13, 1, t)! : lerpDouble(1, .18, t)!;
            return Positioned(left: x, top: lerpDouble(assistant ? 22 : 12, assistant ? 12 : 25, t),
                child: Opacity(opacity: alpha, child: ClipRect(child: Align(alignment: Alignment.centerLeft,
                    widthFactor: fraction, child: Text(text, maxLines: 1, style: textStyle)))));
          }
          return Stack(children: [
            label(assistantOnTop ? '搜索' : '小基米', !assistantOnTop),
            label(assistantOnTop ? '小基米' : '搜索', assistantOnTop),
            if (historyT > 0) Positioned(left: 18, top: 13, child: Opacity(opacity: historyT,
                child: Text('最近', style: TextStyle(fontSize: 24, fontWeight: FontWeight.w700, color: ink)))),
            if (page > 1.5) Positioned(left: 0, top: 0, bottom: 0, width: 105,
                child: Semantics(label: '进入小基米', button: true,
                    child: GestureDetector(behavior: HitTestBehavior.opaque, onTap: () => go(1)))),
            if (history && page > .55 && page < 1.5) Align(alignment: Alignment.centerLeft,
                child: IconButton(tooltip: '最近对话', icon: Icon(Icons.drag_handle_rounded, color: ink), onPressed: () => go(0))),
            if (page < .5) Align(alignment: Alignment.centerRight,
                child: IconButton(tooltip: '返回小基米', icon: Icon(Icons.chevron_right_rounded, color: ink), onPressed: () => go(1))),
          ]);
        })))),
      Expanded(child: PageView(controller: pages, onPageChanged: (i) {
        FocusManager.instance.primaryFocus?.unfocus();
        c.triggerEvent('change', {'index': i + first});
      }, children: [
        if (history) c.buildWidget('recent') ?? const SizedBox.shrink(),
        c.buildWidget('assistant') ?? const SizedBox.shrink(),
        c.buildWidget('search') ?? const SizedBox.shrink(),
      ])),
    ]));
  }

  @override
  void dispose() { pages.dispose(); super.dispose(); }
}
