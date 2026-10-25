import 'dart:math' as math;

import 'package:flet/flet.dart';
import 'package:flutter/widgets.dart';

class KeyboardFixedViewportControl extends StatelessWidget {
  const KeyboardFixedViewportControl({super.key, required this.control});
  final Control control;

  @override
  Widget build(BuildContext context) => LayoutControl(
    control: control,
    child: KeyboardFixedViewport(
      child: control.buildWidget('content') ?? const SizedBox.shrink(),
    ),
  );
}

/// Anchor only the wallpaper/native primary scene to its unobscured viewport.
/// The surrounding Scaffold and foreground chat composer still avoid the IME.
/// Fixed child constraints retain the image crop and Android platform-view size;
/// the keyboard simply covers the lower portion, including the primary dock.
class KeyboardFixedViewport extends StatefulWidget {
  const KeyboardFixedViewport({super.key, required this.child});
  final Widget child;

  @override
  State<KeyboardFixedViewport> createState() => _KeyboardFixedViewportState();
}

class _KeyboardFixedViewportState extends State<KeyboardFixedViewport> {
  Size? _unobscured;
  Size? _window;

  @override
  Widget build(BuildContext context) {
    final media = MediaQuery.maybeOf(context);
    // Scaffold removes viewInsets from its body MediaQuery after resizing it.
    // Read the actual FlutterView too, otherwise that body looks keyboard-free.
    final view = View.of(context);
    return LayoutBuilder(
      builder: (context, constraints) {
        // Constraints can change without this State rebuilding because the
        // Scaffold body's inherited keyboard inset has already been removed.
        final viewMedia = MediaQueryData.fromView(view);
        final keyboard = math.max(
          media?.viewInsets.bottom ?? 0,
          viewMedia.viewInsets.bottom,
        );
        final window = viewMedia.size;
        final size = constraints.biggest;
        if (!size.isFinite) return widget.child;
        if (_unobscured == null ||
            keyboard <= 0 ||
            _unobscured!.width != size.width ||
            _window != window) {
          // Also handle first mounting/rotating while the keyboard is visible.
          // A full-height ancestor is already fixed and must not add IME twice.
          final available = math.max(0.0, window.height - size.height);
          _unobscured = Size(
            size.width,
            size.height + math.min(keyboard, available),
          );
          _window = window;
        }
        final retained = _unobscured!;
        return ClipRect(
          child: OverflowBox(
            alignment: Alignment.topLeft,
            minWidth: retained.width,
            maxWidth: retained.width,
            minHeight: retained.height,
            maxHeight: retained.height,
            child: RepaintBoundary(child: widget.child),
          ),
        );
      },
    );
  }
}
