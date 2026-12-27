import 'package:engine_motion/engine_motion.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';

import 'lab_art.dart';
import 'runtime_scope.dart';

const chromeInk = Color(0xFF15223F);
const chromeMuted = Color(0xFF425376);
const lightGlass = GlassControlTheme(
  foreground: chromeInk,
  tint: Color(0x30E1F0FA),
);

/// The header lets a finger shift the displayed artwork under its stationary
/// controls. The scene and its lenses sample that same painted widget.
class TideScene extends StatefulWidget {
  const TideScene({
    super.key,
    required this.child,
    this.gentle = false,
    this.panHeader = false,
  });
  final Widget child;
  final bool gentle;
  final bool panHeader;
  @override
  State<TideScene> createState() => _TideSceneState();
}

class _TideSceneState extends State<TideScene> {
  final _drift = ValueNotifier<double>(0);
  int? _pointer;
  double _startX = 0;
  double _initial = 0;

  @override
  void dispose() {
    _drift.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final scene = GlassScene(
      theme: lightGlass.copyWith(sampleScale: RuntimeScope.scaleOf(context)),
      backdrop: TideArt(drift: _drift, gentle: widget.gentle),
      backdropChanges: _drift,
      child: widget.child,
    );
    if (!widget.panHeader ||
        MediaQuery.disableAnimationsOf(context) ||
        MediaQuery.highContrastOf(context))
      return scene;
    final top = MediaQuery.paddingOf(context).top;
    // A pan beginning on the heading moves the artwork. A pan on the paired
    // actions belongs to the material, so the background stays still.
    final headingEnd = MediaQuery.sizeOf(context).width * .40;
    return Listener(
      onPointerDown: (e) {
        if (_pointer != null ||
            e.localPosition.dx > headingEnd ||
            e.localPosition.dy < top ||
            e.localPosition.dy > top + 56)
          return;
        _pointer = e.pointer;
        _startX = e.localPosition.dx;
        _initial = _drift.value;
      },
      onPointerMove: (e) {
        if (e.pointer != _pointer) return;
        final distance = e.localPosition.dx - _startX;
        if (distance.abs() > kTouchSlop) {
          _drift.value = (_initial + distance * .64).clamp(-122.0, 122.0);
        }
      },
      onPointerUp: (e) {
        if (e.pointer == _pointer) _pointer = null;
      },
      onPointerCancel: (e) {
        if (e.pointer == _pointer) _pointer = null;
      },
      child: scene,
    );
  }
}

class GlassAction extends StatelessWidget {
  const GlassAction({
    super.key,
    required this.icon,
    required this.onPressed,
    this.label,
    this.hint,
    this.prominent = false,
    this.dark = false,
  });
  final IconData icon;
  final String? label;
  final String? hint;
  final VoidCallback? onPressed;
  final bool prominent;
  final bool dark;

  @override
  Widget build(BuildContext context) {
    final foreground = dark ? Colors.white : chromeInk;
    final tint =
        dark
            ? const Color(0x3F233747)
            : prominent
            ? const Color(0x4CBBD5F2)
            : const Color(0x2CF1F6FD);
    if (label == null) {
      return GlassIconButton(
        icon: icon,
        tooltip: hint!,
        onPressed: onPressed,
        tint: tint,
        foregroundColor: foreground,
        iconSize: 21,
      );
    }
    return GlassButton(
      label: label!,
      icon: icon,
      onPressed: onPressed,
      tint: tint,
      foregroundColor: foreground,
      radius: 24,
    );
  }
}

/// A quiet reading surface underneath floating glass navigation and actions.
class PaperGroup extends StatelessWidget {
  const PaperGroup({
    super.key,
    required this.child,
    this.padding = const EdgeInsets.all(18),
  });
  final Widget child;
  final EdgeInsets padding;
  @override
  Widget build(BuildContext context) => DecoratedBox(
    decoration: BoxDecoration(
      color:
          MediaQuery.highContrastOf(context)
              ? Colors.white
              : const Color(0xEFFFFFFF),
      border: Border.all(color: const Color(0xCCFFFFFF)),
      borderRadius: BorderRadius.circular(26),
    ),
    child: Material(
      type: MaterialType.transparency,
      child: Padding(padding: padding, child: child),
    ),
  );
}

/// A pair of independent application actions on one continuous glass surface.
class DeckHeader extends StatefulWidget {
  const DeckHeader({
    super.key,
    required this.nearby,
    this.onVault,
    required this.onManual,
    required this.onUsage,
  });

  final Widget nearby;
  final VoidCallback? onVault;
  final VoidCallback onManual;
  final VoidCallback onUsage;

  @override
  State<DeckHeader> createState() => _DeckHeaderState();
}

class _DeckHeaderState extends State<DeckHeader> {
  bool _expanded = false;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (context, constraints) {
        final wide = constraints.maxWidth >= 420;
        final narrow =
            constraints.maxWidth < (widget.onVault == null ? 320 : 344);
        final docsWidth =
            narrow
                ? 48.0
                : wide
                ? 74.0
                : 62.0;
        final usageWidth =
            narrow
                ? 48.0
                : wide
                ? 96.0
                : 62.0;
        const gap = 28.0;
        const pad = 4.0;
        final groupWidth = docsWidth + usageWidth + gap + pad * 2;
        final manual = Rect.fromLTWH(pad, pad, docsWidth, 48);
        final usage = Rect.fromLTWH(manual.right + gap, pad, usageWidth, 48);
        return Row(
          children: [
            const Expanded(
              child: Align(
                alignment: Alignment.centerLeft,
                child: FittedBox(
                  fit: BoxFit.scaleDown,
                  child: Text(
                    'wired',
                    style: TextStyle(
                      fontSize: 28,
                      height: 1.15,
                      color: chromeInk,
                      fontWeight: FontWeight.w700,
                      letterSpacing: -1.1,
                    ),
                  ),
                ),
              ),
            ),
            const SizedBox(width: 4),
            if (widget.onVault != null)
              GlassIconButton(
                key: const ValueKey('open-vault'),
                icon: Icons.lock_outline_rounded,
                tooltip: '本地加密区',
                foregroundColor: chromeInk,
                onPressed: widget.onVault,
              ),
            SizedBox(width: narrow ? 58 : 74, height: 48, child: widget.nearby),
            SizedBox(
              width: groupWidth,
              height: 56,
              child: GlassFusionGroup(
                key: const ValueKey('home-fusion'),
                expanded: _expanded,
                onExpansionChanged:
                    (split) => setState(() => _expanded = split),
                draggable: true,
                spacing: 18,
                foregroundColor: chromeInk,
                tint: const Color(0x51F6FBFF),
                actions: [
                  GlassFusionAction(
                    key: const ValueKey('open-docs'),
                    id: 'manual',
                    label: '引擎文档',
                    compactRect: manual.shift(const Offset(gap - 2, 0)),
                    expandedRect: manual,
                    onPressed: widget.onManual,
                    child: _headerContent(
                      Icons.menu_book_rounded,
                      narrow ? null : '文档',
                    ),
                  ),
                  GlassFusionAction(
                    key: const ValueKey('open-usage'),
                    id: 'usage',
                    label: '本机用量',
                    compactRect: usage,
                    expandedRect: usage,
                    onPressed: widget.onUsage,
                    child: _headerContent(
                      Icons.bar_chart_rounded,
                      narrow
                          ? null
                          : wide
                          ? '本机用量'
                          : '用量',
                    ),
                  ),
                ],
              ),
            ),
          ],
        );
      },
    );
  }

  Widget _headerContent(IconData icon, String? label) => Padding(
    padding: const EdgeInsets.symmetric(horizontal: 7),
    child: FittedBox(
      fit: BoxFit.scaleDown,
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(icon, size: 18, color: chromeInk),
          if (label != null) ...[
            const SizedBox(width: 4),
            Text(
              label,
              style: const TextStyle(
                fontSize: 14,
                color: chromeInk,
                fontWeight: FontWeight.w600,
              ),
            ),
          ],
        ],
      ),
    ),
  );
}
