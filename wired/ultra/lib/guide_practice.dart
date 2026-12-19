import 'dart:async';
import 'dart:math' as math;
import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';

import 'aurora.dart';

/// A self-contained practice surface. No system gesture, key, or mic access.
class GuidePractice extends StatefulWidget {
  const GuidePractice(
      {super.key, required this.lesson, required this.onComplete})
      : assert(lesson >= 0 && lesson <= 2);
  final int lesson;
  final VoidCallback onComplete;

  @override
  State<GuidePractice> createState() => _GuidePracticeState();
}

const _hold = Duration(milliseconds: 700);
// Reserve the last part of the timeline for revealing the assistant sheet.
const _held = .7;
const _ice = Color(0xffb4d7ff);

class _GuidePracticeState extends State<GuidePractice>
    with TickerProviderStateMixin {
  late final _progress = AnimationController(
      vsync: this, animationBehavior: AnimationBehavior.preserve);
  late final _hint = AnimationController(
      vsync: this, duration: const Duration(milliseconds: 3600));
  bool _still = false, _done = false;
  Timer? _advance;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _still = MediaQuery.disableAnimationsOf(context);
    if (_still) {
      _hint.stop();
      _hint.value = 0;
    } else if (!_done && !_hint.isAnimating && !_hint.isCompleted) {
      _hint.forward();
    }
  }

  @override
  void didUpdateWidget(GuidePractice oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.lesson != oldWidget.lesson) {
      _advance?.cancel();
      _progress.reset();
      _done = false;
      if (!_still) _hint.forward(from: 0);
    }
  }

  @override
  void dispose() {
    _advance?.cancel();
    _progress.dispose();
    _hint.dispose();
    super.dispose();
  }

  void _reset() {
    if (_done) return;
    _progress.animateBack(0,
        duration: _still ? Duration.zero : const Duration(milliseconds: 210),
        curve: Curves.easeOutCubic);
  }

  void _finish() {
    if (_done) return;
    setState(() => _done = true);
    _hint.stop();
    _progress
        .animateTo(1,
            duration:
                _still ? Duration.zero : const Duration(milliseconds: 230),
            curve: Curves.easeOutCubic)
        .then((_) {
      if (!mounted || !_done) return;
      _advance = Timer(const Duration(milliseconds: 380), widget.onComplete);
    });
  }

  Widget _target(double scale) {
    final hold = widget.lesson == 2;
    final input = hold
        ? RawGestureDetector(
            key: const Key('guide-hold'),
            behavior: HitTestBehavior.opaque,
            gestures: {
              LongPressGestureRecognizer: GestureRecognizerFactoryWithHandlers<
                  LongPressGestureRecognizer>(
                () => LongPressGestureRecognizer(duration: _hold),
                (g) => g
                  ..onLongPressDown = (_) {
                    if (!_done) _progress.animateTo(_held, duration: _hold);
                  }
                  ..onLongPressCancel = _reset
                  ..onLongPress = _finish,
              ),
            },
          )
        : GestureDetector(
            key: const Key('guide-swipe'),
            behavior: HitTestBehavior.opaque,
            dragStartBehavior: DragStartBehavior.down,
            onVerticalDragUpdate: (d) {
              if (_done || scale <= 0) return;
              final delta = d.delta.dy * (widget.lesson == 0 ? -1 : 1);
              _progress.value += delta / (120 * scale);
            },
            onVerticalDragCancel: _reset,
            onVerticalDragEnd: (_) =>
                _progress.value >= .48 ? _finish() : _reset(),
          );
    return Semantics(
      label: const ['练习上滑打开应用', '练习下滑打开控制中心', '练习长按电源键唤起助手'][widget.lesson],
      button: true,
      onTap: _finish,
      excludeSemantics: true,
      child: FocusableActionDetector(
        actions: {
          ActivateIntent: CallbackAction<ActivateIntent>(onInvoke: (_) {
            _finish();
            return null;
          }),
        },
        child: input,
      ),
    );
  }

  @override
  Widget build(BuildContext context) => LayoutBuilder(builder: (context, box) {
        final scale = math.min(box.maxWidth / 248, box.maxHeight / 300);
        final hold = widget.lesson == 2;
        final hit = math.max(52.0, 68 * scale);
        return Stack(fit: StackFit.expand, children: [
          ExcludeSemantics(
            child: FittedBox(
              child: SizedBox(
                width: 248,
                height: 300,
                child: Stack(children: [
                  const _Phone(),
                  Positioned(
                    left: 56,
                    top: 12,
                    width: 136,
                    height: 276,
                    child: ClipRRect(
                      borderRadius: BorderRadius.circular(17),
                      child: AnimatedBuilder(
                        animation: _progress,
                        child: RepaintBoundary(child: _Panel(widget.lesson)),
                        builder: (_, panel) {
                          final p = _still
                              ? (_done ? 1.0 : 0.0)
                              : hold
                                  ? const Interval(_held, 1)
                                      .transform(_progress.value)
                                  : _progress.value;
                          if (p == 0) return const SizedBox.shrink();
                          return FractionalTranslation(
                            translation: Offset(
                                0, (1 - p) * (widget.lesson == 1 ? -1 : 1)),
                            child: panel,
                          );
                        },
                      ),
                    ),
                  ),
                  Positioned.fill(
                    child: RepaintBoundary(
                      child: CustomPaint(
                        painter: _Cue(widget.lesson, _hint, _progress),
                      ),
                    ),
                  ),
                ]),
              ),
            ),
          ),
          if (hold)
            Positioned(
              left: box.maxWidth / 2 + 86 * scale - hit / 2,
              top: box.maxHeight / 2 - 25 * scale - hit / 2,
              width: hit,
              height: hit,
              child: _target(scale),
            )
          else
            Positioned.fill(child: _target(scale)),
        ]);
      });
}

/// The cue plays twice and rests. The wallpaper and controls stay cached.
class _Cue extends CustomPainter {
  _Cue(this.lesson, this.hint, this.progress)
      : super(repaint: Listenable.merge([hint, progress]));
  final int lesson;
  final Animation<double> hint, progress;

  @override
  void paint(Canvas canvas, Size size) {
    final phase = (hint.value * 2) % 1;
    final t = Curves.easeInOutCubic.transform(phase);
    final paint = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 2
      ..strokeCap = StrokeCap.round;
    if (lesson == 2) {
      const key = Offset(210, 125);
      canvas.drawLine(
          const Offset(199, 111),
          const Offset(199, 139),
          paint
            ..color = Colors.white
            ..strokeWidth = 3);
      canvas.drawCircle(key, 18, Paint()..color = const Color(0xff295587));
      canvas.drawCircle(
          key,
          18 + 12 * t,
          paint
            ..strokeWidth = 1
            ..color = _ice.withValues(alpha: 1 - t));
      canvas.drawArc(
          Rect.fromCircle(center: key, radius: 19),
          -math.pi / 2,
          math.pi * 2 * (progress.value / _held).clamp(0, 1),
          false,
          paint
            ..strokeWidth = 2.6
            ..color = Colors.white);
      canvas.drawArc(Rect.fromCircle(center: key, radius: 8), -1, math.pi + 2,
          false, paint..strokeWidth = 2);
      canvas.drawLine(key.translate(0, -10), key, paint);
      return;
    }
    if (progress.value >= .24) return;
    final opacity = 1 - progress.value / .24;
    final up = lesson == 0;
    canvas.save();
    canvas.translate(124, 154);
    if (!up) canvas.rotate(math.pi);
    final white = Colors.white.withValues(alpha: opacity);
    final y = 44 -
        71 * const Interval(.1, .8, curve: Curves.easeInOut).transform(phase);
    canvas.drawLine(const Offset(0, 44), const Offset(0, -44),
        paint..color = _ice.withValues(alpha: .62 * opacity));
    canvas.drawPath(
        Path()
          ..moveTo(-7, -37)
          ..lineTo(0, -44)
          ..lineTo(7, -37),
        paint..color = white);
    void dot(double offset, double alpha) {
      final center = Offset(0, offset);
      final ink = Colors.white.withValues(alpha: alpha * opacity);
      canvas.drawCircle(center, 15,
          Paint()..color = _ice.withValues(alpha: .27 * alpha * opacity));
      canvas.drawCircle(
          center,
          14,
          paint
            ..strokeWidth = 1
            ..color = ink);
      canvas.drawCircle(center, 8, Paint()..color = ink);
    }

    final blend =
        const Interval(.78, 1, curve: Curves.easeOut).transform(phase);
    dot(y, 1 - blend);
    if (blend > 0) dot(44, blend);
    canvas.restore();
  }

  @override
  bool shouldRepaint(_Cue old) =>
      lesson != old.lesson || hint != old.hint || progress != old.progress;
}

const _icons = [
  Icons.call_rounded,
  Icons.chat_bubble_rounded,
  Icons.photo_rounded,
  Icons.camera_alt_rounded,
  Icons.music_note_rounded,
  Icons.alarm_rounded,
  Icons.settings_rounded,
  Icons.mail_rounded,
  Icons.calendar_today_rounded,
  Icons.place_rounded,
  Icons.cloud_rounded,
  Icons.play_arrow_rounded,
  Icons.folder_rounded,
  Icons.people_rounded,
  Icons.note_rounded,
  Icons.videocam_rounded,
  Icons.language_rounded,
  Icons.expand_rounded,
  Icons.light_mode_rounded,
  Icons.auto_awesome_rounded,
];

class _Apps extends StatelessWidget {
  const _Apps(this.count);
  final int count;
  @override
  Widget build(BuildContext context) {
    const colors = [
      Color(0xff96e7db),
      Color(0xffabcaff),
      Color(0xffffd0bb),
      Color(0xffd3c7ff),
      Color(0xffffc9db),
      Color(0xffc8deff),
    ];
    return Wrap(
      alignment: WrapAlignment.center,
      spacing: 10,
      runSpacing: 19,
      children: [
        for (int i = 0; i < count; i++)
          CircleAvatar(
            radius: 10,
            backgroundColor: colors[i % colors.length],
            child: Icon(_icons[i], size: 12, color: const Color(0xff203b5f)),
          ),
      ],
    );
  }
}

class _Phone extends StatelessWidget {
  const _Phone();
  @override
  Widget build(BuildContext context) => Positioned(
        left: 51,
        top: 7,
        width: 146,
        height: 286,
        child: RepaintBoundary(
          child: DecoratedBox(
            decoration: BoxDecoration(
              color: const Color(0xff0c1523),
              borderRadius: BorderRadius.circular(22),
              border: Border.all(color: const Color(0xff7696bb)),
            ),
            child: Padding(
              padding: const EdgeInsets.all(5),
              child: ClipRRect(
                borderRadius: BorderRadius.circular(17),
                child: Stack(fit: StackFit.expand, children: [
                  const DecoratedBox(
                    decoration: BoxDecoration(
                      gradient: LinearGradient(
                        begin: Alignment.topCenter,
                        end: Alignment.bottomCenter,
                        colors: [
                          Color(0xff122843),
                          Color(0xff4267a2),
                          Color(0xffefb59c)
                        ],
                      ),
                    ),
                  ),
                  const CustomPaint(painter: _Hills()),
                  const Positioned(
                    left: 0,
                    right: 0,
                    top: 22,
                    child: Text('09:41',
                        textAlign: TextAlign.center,
                        textScaler: TextScaler.noScaling,
                        style: TextStyle(
                            inherit: false,
                            color: Colors.white,
                            fontWeight: FontWeight.w300,
                            fontSize: 24)),
                  ),
                  const Positioned(
                      bottom: 50, left: 0, right: 0, child: _Apps(4)),
                  Positioned(
                    bottom: 10,
                    left: 13,
                    right: 13,
                    child: Container(
                      height: 26,
                      decoration: BoxDecoration(
                        color: const Color(0x28ffffff),
                        border: Border.all(
                            color: const Color(0x4bffffff), width: .7),
                        borderRadius: BorderRadius.circular(13),
                      ),
                      child: const Row(
                          mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                          children: [
                            Icon(Icons.grid_view_rounded,
                                size: 12, color: _ice),
                            Icon(Icons.home_rounded,
                                size: 16, color: Colors.white),
                            Icon(Icons.chat_bubble_outline_rounded,
                                size: 12, color: _ice),
                          ]),
                    ),
                  ),
                ]),
              ),
            ),
          ),
        ),
      );
}

class _Hills extends CustomPainter {
  const _Hills();
  @override
  void paint(Canvas canvas, Size size) {
    final p = Paint()..color = const Color(0xfff6dcbe);
    canvas.drawCircle(const Offset(104, 152), 15, p);
    for (int i = 1; i <= 11; i++) {
      canvas.drawCircle(
          Offset(
              7 + (i * 83 % 127).toDouble(), 47 + (i * i * 17 % 71).toDouble()),
          i.isEven ? .5 : .8,
          p);
    }
    canvas.drawPath(
        Path()
          ..moveTo(0, 140)
          ..quadraticBezierTo(35, 132, 82, 173)
          ..lineTo(136, 181)
          ..lineTo(136, 276)
          ..lineTo(0, 276)
          ..close(),
        p..color = const Color(0xff526592));
    canvas.drawPath(
        Path()
          ..moveTo(0, 190)
          ..cubicTo(50, 194, 102, 139, 136, 155)
          ..lineTo(136, 276)
          ..lineTo(0, 276)
          ..close(),
        p..color = const Color(0xff273f68));
    canvas.drawPath(
        Path()
          ..moveTo(0, 174)
          ..cubicTo(50, 165, 82, 216, 136, 193)
          ..lineTo(136, 276)
          ..lineTo(0, 276)
          ..close(),
        p..color = const Color(0xff112441));
  }

  @override
  bool shouldRepaint(_Hills old) => false;
}

class _Panel extends StatelessWidget {
  const _Panel(this.lesson);
  final int lesson;
  @override
  Widget build(BuildContext context) {
    if (lesson == 2) {
      return Align(
        alignment: Alignment.bottomCenter,
        child: Container(
          height: 116,
          width: double.infinity,
          decoration: const BoxDecoration(
            color: Color(0xff172435),
            borderRadius: BorderRadius.vertical(top: Radius.circular(16)),
          ),
          child: const Center(
              child: CustomPaint(size: Size.square(58), painter: RigMark())),
        ),
      );
    }
    if (lesson == 0) {
      return const ColoredBox(
        color: Color(0xff152136),
        child: Column(children: [
          SizedBox(height: 19),
          _Pill(110, 21, Color(0xff324662), Icons.search_rounded),
          SizedBox(height: 28),
          _Apps(20),
        ]),
      );
    }
    const toggles = [
      Icons.wifi,
      Icons.bluetooth,
      Icons.flashlight_on,
      Icons.airplanemode_active,
      Icons.nightlight_rounded,
      Icons.screen_rotation,
      Icons.battery_saver,
      Icons.cast,
    ];
    return Align(
      alignment: Alignment.topCenter,
      child: Container(
        height: 208,
        width: double.infinity,
        decoration: const BoxDecoration(
          color: Color(0xffdeebfb),
          borderRadius: BorderRadius.vertical(bottom: Radius.circular(12)),
        ),
        child: Column(children: [
          const SizedBox(height: 16),
          const _Pill(116, 17, Color(0xff245881), Icons.brightness_6_rounded),
          const SizedBox(height: 12),
          Wrap(
              alignment: WrapAlignment.center,
              spacing: 4,
              runSpacing: 5,
              children: [
                for (int i = 0; i < toggles.length; i++)
                  _Pill(56, 26, i < 2 ? const Color(0xff205b8e) : Colors.white,
                      toggles[i]),
              ]),
          const Spacer(),
          const Icon(Icons.settings, color: Color(0xff253647), size: 13),
          const SizedBox(height: 12),
        ]),
      ),
    );
  }
}

class _Pill extends StatelessWidget {
  const _Pill(this.width, this.height, this.color, this.icon);
  final double width, height;
  final Color color;
  final IconData icon;
  @override
  Widget build(BuildContext context) => Container(
        width: width,
        height: height,
        alignment: Alignment.centerLeft,
        padding: const EdgeInsets.only(left: 6),
        decoration: BoxDecoration(
          color: color,
          borderRadius: BorderRadius.circular(8),
        ),
        child: Icon(icon,
            color:
                color == Colors.white ? const Color(0xff142e4a) : Colors.white,
            size: 11),
      );
}
