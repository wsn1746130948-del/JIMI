import 'dart:async';
import 'dart:math' as math;
import 'dart:typed_data' show Uint8List;
import 'dart:ui' as ui;
import 'package:flutter/foundation.dart' show ValueListenable;
import 'package:flutter/material.dart';
import 'package:flutter/physics.dart';

import 'aurora.dart' show Aurora;

part 'figure.dart';
part 'wallpaper.dart';

/// In the joint build the launcher is a Flutter package. In its own tests
/// it is the root application. Both load the same immutable assets.
String? rigAssetPackage;

bool conservePower(Map<String, dynamic> data) =>
    data['profile'] == 'save' ||
    data['profile'] == 'ultra' ||
    data['powerSave'] == true ||
    (data['thermal'] as num? ?? 0) >= 2 ||
    (data['temp'] as num? ?? 0) >= 40 ||
    ((data['battery'] as num? ?? 100) <= 15 && data['charging'] != true);

// The standing pose always rests on the same frame as the system wallpaper.
// Leave a longer hold after unlock. Wind-only beats keep the face and body
// completely still, alternating with weight shifts and a relaxed breath.
enum _IdleBeat {
  shiftRight(2520, lean: .017, wind: .016, blink: 8),
  breeze(1390, wind: -.043),
  shiftLeft(1570, lean: -.019, wind: -.012, blink: 16),
  breath(1910, wind: .006, blink: 5),
  gust(1270, wind: .039),
  settle(1620, lean: -.009, wind: .015, blink: 12);

  const _IdleBeat(this.pauseMs,
      {this.lean = 0, required this.wind, this.blink});
  final int pauseMs;
  final double lean, wind;
  final int? blink;
  static const frames = 32;
}

/// Animate only the moving cels. Idle holds are single delayed wakeups,
/// so the compositor can present the last frame without a continuous ticker.
class AnimeCompanion extends StatefulWidget {
  const AnimeCompanion(
      {super.key,
      required this.mode,
      required this.info,
      this.fullBody = false,
      this.motion,
      this.sceneActive,
      this.bottomExtension = 0});
  final ValueNotifier<bool>? motion;
  final ValueListenable<bool>? sceneActive;
  final bool fullBody;

  /// Extra paint space below the normal portrait, with no change to its scale.
  final double bottomExtension;
  final String mode;
  final Map<String, dynamic> info;

  @override
  State<AnimeCompanion> createState() => _AnimeCompanionState();
}

class _AnimeCompanionState extends State<AnimeCompanion>
    with WidgetsBindingObserver {
  final _frame = ValueNotifier<int>(0);
  Timer? _timer;
  bool _visible = true, _allowed = false;
  int _beat = 0;
  int _unattendedBeats = 0;
  bool _blinkOnly = false;
  _IdleBeat? _idle;

  @override
  void initState() {
    super.initState();
    final binding = WidgetsBinding.instance;
    _visible = binding.lifecycleState == null ||
        binding.lifecycleState == AppLifecycleState.resumed;
    binding.addObserver(this);
    widget.sceneActive?.addListener(_schedule);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final reduced = MediaQuery.disableAnimationsOf(context);
    final allowed = !reduced && TickerMode.valuesOf(context).enabled;
    if (allowed == _allowed && !reduced) return;
    _allowed = allowed;
    _schedule(hold: !reduced);
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _visible = state == AppLifecycleState.resumed;
    _schedule(hold: state == AppLifecycleState.inactive || _visible);
  }

  @override
  void didUpdateWidget(AnimeCompanion oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.sceneActive != widget.sceneActive) {
      oldWidget.sceneActive?.removeListener(_schedule);
      widget.sceneActive?.addListener(_schedule);
    }
    if (oldWidget.sceneActive != widget.sceneActive ||
        oldWidget.mode != widget.mode ||
        conservePower(oldWidget.info) != conservePower(widget.info)) {
      _schedule();
    }
  }

  bool get _active =>
      const {'listening', 'thinking', 'speaking'}.contains(widget.mode);

  // After the first set of gestures, a phone left on the desk can hold
  // the wallpaper for longer. Do not interrupt an ongoing gesture.
  void _interact(PointerDownEvent event) {
    final resting = _unattendedBeats >= _IdleBeat.values.length;
    _unattendedBeats = 0;
    if (resting && _idle != null && _frame.value == 0) _schedule();
  }

  void _schedule({bool hold = false}) {
    _timer?.cancel();
    // While Quickstep owns the scene only the glass strip is sampled. Do
    // not animate a hidden cel or resume in the middle of an idle movement.
    if (widget.sceneActive?.value == false) return;
    // A system swipe or a partially opened drawer may only interrupt us for a
    // frame. Freeze that exact pose, then continue rather than jumping to zero.
    if (hold &&
        _idle != null &&
        _frame.value != 0 &&
        !_active &&
        !conservePower(widget.info)) {
      if (_allowed && _visible) {
        _timer = Timer(const Duration(milliseconds: 50), _tick);
      }
      return;
    }
    _frame.value = 0;
    _idle = null;
    if (!_allowed || !_visible || _active || conservePower(widget.info)) {
      _unattendedBeats = 0;
    }
    if (!_allowed || !_visible) return;
    if (_active) {
      _tick();
    } else if (widget.fullBody && !conservePower(widget.info)) {
      _idle = _IdleBeat.values[_beat % _IdleBeat.values.length];
      final extra = _unattendedBeats >= _IdleBeat.values.length * 2
          ? 20000
          : _unattendedBeats >= _IdleBeat.values.length
              ? 7000
              : 0;
      _timer = Timer(Duration(milliseconds: _idle!.pauseMs + extra), _tick);
    } else if (!conservePower(widget.info)) {
      // A slightly irregular pause between blinks, including a quiet hold.
      _blinkOnly = _beat % 3 != 0;
      final pause = const [3740, 4920, 3100, 4270][_beat++ % 4];
      _timer = Timer(Duration(milliseconds: pause), _tick);
    }
  }

  void _tick() {
    if (_idle != null) {
      if (_frame.value == _IdleBeat.frames - 1) {
        _beat++;
        _unattendedBeats++;
        _schedule();
      } else {
        _frame.value++;
        _timer = Timer(const Duration(milliseconds: 50), _tick);
      }
      return;
    }
    final frame =
        !_active && _blinkOnly && _frame.value == 0 ? 6 : _frame.value + 1;
    if (!_active && frame > (_blinkOnly ? 11 : 19)) {
      _schedule();
      return;
    }
    _frame.value = frame;
    final ms = conservePower(widget.info)
        ? 125
        : (_active
            ? (widget.mode == 'speaking' ? 50 : 67)
            : (frame >= 6 && frame <= 11 ? 42 : 84));
    _timer = Timer(Duration(milliseconds: ms), _tick);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    widget.sceneActive?.removeListener(_schedule);
    _timer?.cancel();
    _frame.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (widget.fullBody) {
      return Listener(
        onPointerDown: _interact,
        child: ValueListenableBuilder<int>(
          valueListenable: _frame,
          builder: (context, frame, child) => _Figure(
              frame,
              widget.mode,
              conservePower(widget.info),
              _allowed && _visible,
              _idle,
              widget.bottomExtension,
              widget.motion),
        ),
      );
    }
    return IgnorePointer(
      child: Center(
        child: AspectRatio(
          aspectRatio: 2 / 3,
          child: ValueListenableBuilder<int>(
            valueListenable: _frame,
            child: RepaintBoundary(
              child: ShaderMask(
                blendMode: BlendMode.dstIn,
                shaderCallback: (bounds) => const LinearGradient(
                  begin: Alignment.topCenter,
                  end: Alignment.bottomCenter,
                  colors: [
                    Colors.white,
                    Color(0xfaffffff),
                    Color(0x88ffffff),
                    Color(0x00ffffff)
                  ],
                  stops: [.0, .855, .945, 1],
                ).createShader(bounds),
                child: Image.asset('assets/frieren.png',
                    package: rigAssetPackage,
                    fit: BoxFit.fill,
                    filterQuality: FilterQuality.low),
              ),
            ),
            builder: (context, frame, body) {
              final active = _active;
              final phase = active ? frame * .095 : frame * math.pi / 10;
              final lift =
                  !active && _blinkOnly ? 0.0 : (1 - math.cos(phase)) * .72;
              return Transform.translate(
                offset: Offset(0, -lift),
                child: Stack(fit: StackFit.expand, children: [
                  body!,
                  CustomPaint(painter: _Expression(widget.mode, frame, lift)),
                ]),
              );
            },
          ),
        ),
      ),
    );
  }
}

/// Drawing coordinates are registered against the supplied character's
/// 1024 x 1536 cel. Only eyelids, lip shapes and glints need drawing.
class _Expression extends CustomPainter {
  const _Expression(this.mode, this.frame, this.lift);
  final String mode;
  final int frame;
  final double lift;

  @override
  void paint(Canvas c, Size size) {
    if (size.isEmpty || frame == 0) return;
    c.scale(size.width / 1024, size.height / 1536);
    final cycle = frame % (mode == 'thinking' ? 54 : 78);
    if (cycle >= 6 && cycle <= 11) {
      final shut = const [.32, .84, 1.0, 1.0, .65, .16][cycle - 6];
      _lid(c, shut);
      c.save();
      c.translate(1031, 0);
      c.scale(-1, 1);
      _lid(c, shut);
      c.restore();
    }
    if (mode == 'speaking') {
      // A short, non-uniform sequence of open vowels and closures.
      final open = math.max(
          0.0, math.sin(frame * .94) * .48 + math.sin(frame * .31) * .27 + .39);
      if (open > .14) _mouth(c, open);
    }
    final glint = Paint()..color = Colors.white.withValues(alpha: lift * .5);
    for (final x in [279.0, 742.0]) {
      c.drawOval(
          Rect.fromCenter(
              center: Offset(x - 3, 587 - lift * 11), width: 5, height: 10),
          glint);
    }
    if (mode == 'listening' || mode == 'thinking') {
      final phase = .5 + .5 * math.sin(frame * .23);
      final bounds = Rect.fromCenter(
          center: const Offset(517, 739), width: 150, height: 169);
      c.drawOval(
          bounds,
          Paint()
            ..shader = RadialGradient(colors: [
              const Color(0xffffe4c3).withValues(alpha: .14 + phase * .46),
              const Color(0x00ff895d),
            ]).createShader(bounds));
    }
  }

  void _lid(Canvas c, double t) {
    final y = 386 + t * 38;
    final arch = 371 + t * 77;
    final skin = Paint()
      ..shader = const LinearGradient(
        colors: [Color(0xfff1d3cb), Color(0xfff8dfd7), Color(0xfff8dfd6)],
      ).createShader(const Rect.fromLTWH(343, 390, 125, 45));
    final cap = Path()
      ..moveTo(348, 379)
      ..quadraticBezierTo(416, 358, 468, 391)
      ..lineTo(470, 418)
      ..quadraticBezierTo(415, arch + 4, 360, y)
      ..lineTo(346, 395)
      ..close();
    c.drawPath(cap, skin);
    if (t > .76) {
      c.drawPath(
          Path()
            ..moveTo(355, 390)
            ..lineTo(464, 402)
            ..lineTo(470, 430)
            ..quadraticBezierTo(423, 447, 365, 433)
            ..close(),
          skin);
    }
    final ink = Path()
      ..moveTo(343, y - 2)
      ..lineTo(371, y + 2)
      ..quadraticBezierTo(411, arch, 466, 414 + 5 * t)
      ..quadraticBezierTo(418, arch + 10, 371, y + 10)
      ..lineTo(351, y + 4)
      ..close();
    c.drawPath(ink, Paint()..color = const Color(0xff30282b));
    c.drawPath(
        Path()
          ..moveTo(371, y + 8)
          ..lineTo(357, y + 13)
          ..lineTo(365, y + 5)
          ..close(),
        Paint()..color = const Color(0xff30282b));
  }

  void _mouth(Canvas c, double open) {
    c.drawOval(const Rect.fromLTWH(477, 537, 79, 26),
        Paint()..color = const Color(0xfff9e1d8));
    final w = 19 + 12 * open;
    final h = 34 * open;
    final lips = Path()
      ..moveTo(516 - w, 547)
      ..quadraticBezierTo(516, 546 - open * 9, 516 + w, 547)
      ..cubicTo(516 + w * .63, 547 + h, 516 - w * .7, 547 + h, 516 - w, 547)
      ..close();
    c.drawPath(lips, Paint()..color = const Color(0xff9b4e4b));
    c.save();
    c.clipPath(lips, doAntiAlias: true);
    c.drawOval(
        Rect.fromCenter(
            center: Offset(516, 551 + h * .72),
            width: w * 1.86,
            height: h * .98),
        Paint()..color = const Color(0xffe88c83));
    c.restore();
    c.drawPath(
        lips,
        Paint()
          ..color = const Color(0xff79483c)
          ..style = PaintingStyle.stroke
          ..strokeWidth = 1.6);
  }

  @override
  bool shouldRepaint(_Expression old) => old.mode != mode || old.frame != frame;
}
