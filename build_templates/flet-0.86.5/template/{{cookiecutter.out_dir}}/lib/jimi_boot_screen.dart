import 'package:flet/flet.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

/// Local waiting content only. The host removes it on the first ready frame;
/// startup errors retain Flet's existing details and copy action.
class JimiBootScreen extends StatelessWidget {
  final ValueListenable<BootStatus> status;
  final WidgetBuilder errorBuilder;

  const JimiBootScreen({
    super.key,
    required this.status,
    required this.errorBuilder,
  });

  @override
  Widget build(BuildContext context) {
    final media = MediaQuery.of(context);
    final dark = media.platformBrightness == Brightness.dark;
    final still = media.disableAnimations || media.accessibleNavigation;
    final ink = dark ? const Color(0xffeeeeee) : const Color(0xff222222);
    final muted = dark ? const Color(0xff999999) : const Color(0xff777777);

    return ValueListenableBuilder<BootStatus>(
      valueListenable: status,
      builder: (context, current, _) {
        if (current.error != null) return errorBuilder(context);
        return ColoredBox(
          color: dark ? const Color(0xff141414) : const Color(0xfffafafa),
          child: SafeArea(
            child: LayoutBuilder(
              builder: (context, bounds) => SingleChildScrollView(
                child: ConstrainedBox(
                  constraints: BoxConstraints(minHeight: bounds.maxHeight),
                  child: Padding(
                    padding: const EdgeInsets.all(24),
                    child: Center(
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Text('JIMI', style: TextStyle(
                            color: ink, fontSize: 34, fontWeight: FontWeight.w600)),
                          const SizedBox(height: 32),
                          Semantics(
                            label: '正在准备',
                            child: ExcludeSemantics(
                              child: Row(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  SizedBox(
                                    width: 15,
                                    height: 15,
                                    child: still
                                        ? Icon(Icons.hourglass_empty_rounded,
                                            color: muted, size: 15)
                                        : CircularProgressIndicator(
                                            strokeWidth: 1.5, color: muted),
                                  ),
                                  const SizedBox(width: 10),
                                  Text('正在准备', style: TextStyle(
                                    color: muted, fontSize: 12)),
                                ],
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ),
        );
      },
    );
  }
}
