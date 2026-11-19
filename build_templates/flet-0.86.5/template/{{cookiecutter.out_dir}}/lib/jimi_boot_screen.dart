import 'package:flet/flet.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

/// Visible before Python starts. This surface owns no account or loading work;
/// the host removes it immediately when Flet reports its first ready frame.
class JimiBootScreen extends StatefulWidget {
  final ValueListenable<BootStatus> status;
  final WidgetBuilder errorBuilder;

  const JimiBootScreen({
    super.key,
    required this.status,
    required this.errorBuilder,
  });

  @override
  State<JimiBootScreen> createState() => _JimiBootScreenState();
}

class _JimiBootScreenState extends State<JimiBootScreen>
    with SingleTickerProviderStateMixin {
  late final AnimationController _drift = AnimationController(
    vsync: this,
    duration: const Duration(seconds: 6),
  );
  bool _still = true;

  @override
  void initState() {
    super.initState();
    widget.status.addListener(_updateMotion);
  }

  @override
  void didUpdateWidget(JimiBootScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.status != widget.status) {
      oldWidget.status.removeListener(_updateMotion);
      widget.status.addListener(_updateMotion);
      _updateMotion();
    }
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final media = MediaQuery.of(context);
    _still = media.disableAnimations || media.accessibleNavigation;
    _updateMotion();
  }

  void _updateMotion() {
    if (_still || widget.status.value.error != null || widget.status.value.done) {
      _drift.stop();
      if (_still) _drift.value = 0;
    } else if (!_drift.isAnimating) {
      _drift.repeat(reverse: true);
    }
  }

  @override
  void dispose() {
    widget.status.removeListener(_updateMotion);
    _drift.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final media = MediaQuery.of(context);
    final dark = media.platformBrightness == Brightness.dark;
    final still = media.disableAnimations || media.accessibleNavigation;
    final ink = dark ? const Color(0xffedf1ff) : const Color(0xff20263b);
    final muted = dark ? const Color(0xffaeb9d1) : const Color(0xff67748e);
    final accent = dark ? const Color(0xff9baef4) : const Color(0xff637fc9);

    return ValueListenableBuilder<BootStatus>(
      valueListenable: widget.status,
      builder: (context, status, _) {
        // Preserve Flet's existing error details and copy action. Never leave
        // an animated "preparing" label hiding an actual startup failure.
        if (status.error != null) return widget.errorBuilder(context);
        return ColoredBox(
          color: dark ? const Color(0xff111522) : const Color(0xfff6f8ff),
          child: Stack(
            fit: StackFit.expand,
            children: [
              RepaintBoundary(
                child: AnimatedBuilder(
                  animation: _drift,
                  builder: (context, _) => DecoratedBox(
                    decoration: BoxDecoration(
                      gradient: LinearGradient(
                        begin: Alignment(-1 + _drift.value * .28, -1),
                        end: Alignment(1, 1 - _drift.value * .28),
                        colors: dark
                            ? const [
                                Color(0xff111522),
                                Color(0xff192337),
                                Color(0xff211b35),
                              ]
                            : const [
                                Color(0xfff6f8ff),
                                Color(0xffeaf4ff),
                                Color(0xfff1edff),
                              ],
                      ),
                    ),
                  ),
                ),
              ),
              SafeArea(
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
                              Container(
                                width: 80,
                                height: 80,
                                decoration: BoxDecoration(
                                  borderRadius: BorderRadius.circular(25),
                                  gradient: const LinearGradient(
                                    begin: Alignment.topLeft,
                                    end: Alignment.bottomRight,
                                    colors: [
                                      Color(0xff608bef),
                                      Color(0xff8667d8),
                                    ],
                                  ),
                                ),
                                child: const Icon(
                                  Icons.chat_bubble_outline_rounded,
                                  color: Colors.white,
                                  size: 42,
                                ),
                              ),
                              const SizedBox(height: 22),
                              Text(
                                'JIMI',
                                style: TextStyle(
                                  color: ink,
                                  fontSize: 36,
                                  fontWeight: FontWeight.w700,
                                ),
                              ),
                              const SizedBox(height: 12),
                              Text(
                                '聊天、搜索，让想法随时发生',
                                textAlign: TextAlign.center,
                                style: TextStyle(
                                  color: muted,
                                  fontSize: 14,
                                ),
                              ),
                              const SizedBox(height: 28),
                              Wrap(
                                alignment: WrapAlignment.center,
                                spacing: 8,
                                runSpacing: 8,
                                children: [
                                  for (final title in [
                                    '好友与群聊',
                                    'AI 搜索',
                                    '扩展功能',
                                  ])
                                    Container(
                                      padding: const EdgeInsets.symmetric(
                                          horizontal: 10, vertical: 6),
                                      decoration: BoxDecoration(
                                        color: dark
                                            ? const Color(0x10ffffff)
                                            : const Color(0x88ffffff),
                                        borderRadius: BorderRadius.circular(14),
                                      ),
                                      child: Text(title,
                                          style: TextStyle(
                                              color: muted, fontSize: 11)),
                                    ),
                                ],
                              ),
                              const SizedBox(height: 40),
                              Semantics(
                                label: '正在准备',
                                child: ExcludeSemantics(
                                  child: Row(
                                    mainAxisSize: MainAxisSize.min,
                                    children: [
                                      SizedBox(
                                        width: 16,
                                        height: 16,
                                        child: still
                                            ? Icon(
                                                Icons.hourglass_empty_rounded,
                                                color: accent,
                                                size: 16,
                                              )
                                            : CircularProgressIndicator(
                                                strokeWidth: 2,
                                                color: accent,
                                              ),
                                      ),
                                      const SizedBox(width: 10),
                                      Text(
                                        '正在准备',
                                        style: TextStyle(
                                          color: muted,
                                          fontSize: 12,
                                        ),
                                      ),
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
            ],
          ),
        );
      },
    );
  }
}
