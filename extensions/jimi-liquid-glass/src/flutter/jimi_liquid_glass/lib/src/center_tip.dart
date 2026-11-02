import 'dart:async';

import 'package:flutter/material.dart';

/// A passive, transient overlay above whichever route (including a dialog)
/// currently has focus. It neither opens a route nor handles pointer events.
class RootCenterTip extends StatefulWidget {
  const RootCenterTip({super.key, required this.child});
  final Widget child;

  @override
  State<RootCenterTip> createState() => _RootCenterTipState();
}

class _RootCenterTipState extends State<RootCenterTip>
    with SingleTickerProviderStateMixin {
  late final _fade = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 140),
  );
  OverlayEntry? _entry;
  Timer? _timeout;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      _entry = OverlayEntry(
        builder: (context) {
          final keyboard = MediaQuery.viewInsetsOf(context).bottom;
          return Positioned.fill(
            child: IgnorePointer(
              child: SafeArea(
                child: Padding(
                  padding: EdgeInsets.fromLTRB(16, 0, 16, keyboard),
                  child: Center(
                    child: FadeTransition(
                      opacity: _fade,
                      child: Material(
                        type: MaterialType.transparency,
                        child: Semantics(liveRegion: true, child: widget.child),
                      ),
                    ),
                  ),
                ),
              ),
            ),
          );
        },
      );
      Overlay.of(context, rootOverlay: true).insert(_entry!);
      _fade.forward();
      _timeout = Timer(const Duration(milliseconds: 3200), () {
        _fade.reverse().whenCompleteOrCancel(_remove);
      });
    });
  }

  void _remove() {
    final entry = _entry;
    _entry = null;
    entry?.remove();
    entry?.dispose();
  }

  @override
  void dispose() {
    _timeout?.cancel();
    _remove();
    _fade.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => const SizedBox.shrink();
}
