import 'package:flutter/material.dart';

/// Bottom-aligned, non-modal prompts. Outgoing cards stop receiving input
/// immediately. Use a distinct child key for each new prompt.
class MotionPrompt extends StatelessWidget {
  const MotionPrompt({super.key, this.child});
  final Widget? child;

  @override
  Widget build(BuildContext context) {
    final reduced = MediaQuery.disableAnimationsOf(context);
    return AnimatedSwitcher(
      duration: reduced ? Duration.zero : const Duration(milliseconds: 280),
      reverseDuration:
          reduced ? Duration.zero : const Duration(milliseconds: 160),
      switchInCurve: Curves.easeOutCubic,
      switchOutCurve: Curves.easeInQuad,
      layoutBuilder: (current, outgoing) => Stack(
        alignment: Alignment.bottomCenter,
        children: [
          for (final card in outgoing)
            ExcludeFocus(
                child: ExcludeSemantics(child: IgnorePointer(child: card))),
          if (current != null) current,
        ],
      ),
      transitionBuilder: _transition,
      child: child,
    );
  }

  static Widget _transition(Widget child, Animation<double> progress) =>
      FadeTransition(
        opacity: progress,
        child: SlideTransition(
          position: Tween(begin: const Offset(0, .26), end: Offset.zero)
              .animate(progress),
          child: child,
        ),
      );
}
