part of 'wired_ultra.dart';

Widget _portrait(bool anime, String mode, Map<String, dynamic> info) {
  final body = anime
      ? AnimeCompanion(key: const ValueKey('frieren'), mode: mode, info: info)
      : _Fox(mode, info);
  return RepaintBoundary(child: body);
}

// Keep the live eyes and mouth in the same coordinates as the large portrait.
// The eyes sit a little over a quarter of the way down the illustration.
Widget _portraitBadge(Widget portrait, bool anime) => SizedBox.square(
    dimension: 42,
    key: const Key('assistant-portrait'),
    child: anime
        ? ClipOval(
            child: ColoredBox(
              color: const Color(0xff374352),
              child: OverflowBox(
                alignment: const Alignment(0, -.82),
                minWidth: 66,
                maxWidth: 66,
                minHeight: 99,
                maxHeight: 99,
                child: portrait,
              ),
            ),
          )
        : portrait);

class _CompanionButton extends StatelessWidget {
  const _CompanionButton(
      {required this.info,
      required this.onTap,
      required this.reading,
      required this.anime,
      this.sceneActive,
      this.bottomExtension = 0});
  final ValueListenable<bool>? sceneActive;
  final double bottomExtension;
  final bool reading;
  final bool anime;
  final Map<String, dynamic> info;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => Semantics(
        label: anime ? '和芙莉莲说话' : '和 Jimi 说话',
        button: true,
        child: GestureDetector(
          key: const Key('companion'),
          behavior: HitTestBehavior.opaque,
          onTap: onTap,
          child: anime
              ? AnimeCompanion(
                  key: const ValueKey('frieren'),
                  mode: reading ? 'speaking' : 'idle',
                  info: info,
                  sceneActive: sceneActive,
                  bottomExtension: bottomExtension,
                  fullBody: true)
              : ConstrainedBox(
                  constraints:
                      const BoxConstraints(maxHeight: 244, maxWidth: 260),
                  child: Column(mainAxisSize: MainAxisSize.min, children: [
                    Flexible(
                        child: AspectRatio(
                            aspectRatio: 1.25,
                            child: _portrait(
                                false, reading ? 'speaking' : 'idle', info))),
                  ]),
                ),
        ),
      );
}

/// The fox is drawn in layers so the ears, visor, pupils and tail move
/// independently. Only this paint boundary ticks, never the launcher tree.
class _Fox extends StatefulWidget {
  const _Fox(this.mode, this.info);
  final String mode;
  final Map<String, dynamic> info;
  @override
  State<_Fox> createState() => _FoxState();
}

class _FoxState extends State<_Fox> with WidgetsBindingObserver {
  final _time = ValueNotifier<double>(0);
  Timer? _update;
  bool _visible = true;
  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _visible = state == AppLifecycleState.resumed;
    _animate();
  }

  @override
  void didUpdateWidget(_Fox oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.mode != widget.mode ||
        conservePower(oldWidget.info) != conservePower(widget.info)) _animate();
  }

  Offset? _point;
  bool _still = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _still = MediaQuery.disableAnimationsOf(context) ||
        !TickerMode.valuesOf(context).enabled;
    _animate();
  }

  void _animate() {
    _update?.cancel();
    if (_still || !_visible) return;
    final idle = widget.mode == 'idle' || widget.mode == 'error';
    if (idle && conservePower(widget.info)) return;
    final delay = idle ? 100 : (conservePower(widget.info) ? 125 : 50);
    _update = Timer.periodic(Duration(milliseconds: delay), (_) {
      _time.value = (_time.value + delay / 8000) % 1.0;
    });
  }

  void _look(Offset? position) {
    if (_still || position == _point) return;
    setState(() => _point = position);
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _update?.cancel();
    _time.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => RepaintBoundary(
        child: Listener(
          behavior: HitTestBehavior.opaque,
          onPointerDown: (e) => _look(e.localPosition),
          onPointerMove: (e) => _look(e.localPosition),
          onPointerUp: (_) => _look(null),
          onPointerCancel: (_) => _look(null),
          child: CustomPaint(
            // AnimatedSwitcher lays out its children loosely. Without an
            // explicit size the childless painter collapses to zero.
            size: Size.infinite,
            painter:
                _FoxPainter(_time, widget.mode, widget.info, _point, _still),
          ),
        ),
      );
}

class _FoxPainter extends CustomPainter {
  _FoxPainter(this.time, this.mode, this.info, this.pointer, this.still)
      : super(repaint: time);
  final ValueListenable<double> time;
  final String mode;
  final Map<String, dynamic> info;
  final Offset? pointer;
  final bool still;

  @override
  void paint(Canvas c, Size size) {
    if (size.isEmpty) return;
    final s = math.min(size.width / 250, size.height / 200);
    final center = size.center(Offset.zero);
    final t = still ? 0.0 : time.value * 2 * math.pi;
    final pressed = pointer != null;
    final listen = mode == 'listening', talk = mode == 'speaking';
    final charging = info['charging'] == true;
    final hot = (info['temp'] as num? ?? 0) >= 40;
    final tired = hot || (info['battery'] as num? ?? 100) <= 15 && !charging;
    final accent = switch (mode) {
      'listening' => const Color(0xff78edff),
      'thinking' => const Color(0xffc5acff),
      'speaking' => const Color(0xff85ffc5),
      'error' || 'offline' => const Color(0xffffbf92),
      _ => tired
          ? const Color(0xffffbd7d)
          : charging
              ? const Color(0xffaaffab)
              : _mint,
    };
    final gaze = pressed
        ? ((pointer! - center) / s)
        : Offset(33 * math.sin(2 * t), 13 * math.cos(3 * t));
    final x = (gaze.dx / 9).clamp(-8.0, 8.0),
        y = (gaze.dy / 10).clamp(-5.0, 5.0);
    final bob = 3.8 * math.sin(2 * t) + (pressed ? 4 : 0);
    final pulse = .5 + .5 * math.sin((listen || talk ? 11 : 4) * t);
    c.save();
    c.translate(center.dx, center.dy);
    c.scale(s);
    Paint fill(Color color) => Paint()..color = color;
    Paint stroke(Color color, double width) => fill(color)
      ..style = PaintingStyle.stroke
      ..strokeWidth = width
      ..strokeCap = StrokeCap.round;
    Paint shell(Rect rect) => Paint()
      ..shader = const LinearGradient(
        begin: Alignment.topLeft,
        end: Alignment.bottomRight,
        colors: [
          Colors.white,
          Color(0xffd2f6ff),
          Color(0xff99bcff),
          Color(0xff685db7)
        ],
        stops: [0, .36, .77, 1],
      ).createShader(rect);
    const halo = Rect.fromLTWH(-97, -97, 194, 194);
    c.drawOval(
        halo,
        Paint()
          ..shader = RadialGradient(
                  colors: [accent.withAlpha(126), accent.withAlpha(0)])
              .createShader(halo));
    for (int i = 0; i < 2; i++) {
      final ring = Rect.fromCenter(
          center: const Offset(0, 82),
          width: 94 + i * 38 + bob * 2,
          height: 10 + i * 9 + bob / 2);
      c.drawOval(ring, stroke(accent.withAlpha(100 - 45 * i), 1.2));
      c.drawArc(ring, (i == 0 ? 1 : -1) * t, math.pi * .72, false,
          stroke(accent, 1.9));
    }
    c.translate(0, bob);
    // The segmented tail counterbalances the floating head.
    c.save();
    c.translate(17, 59);
    c.rotate(-.09 + .13 * math.sin(3 * t));
    final tail = Path()
      ..moveTo(0, 0)
      ..cubicTo(58, -32, 52, -3, 83, -45)
      ..cubicTo(95, -11, 47, 28, 0, 0);
    c.drawPath(tail, shell(tail.getBounds()));
    c.drawPath(
        Path()
          ..moveTo(51, -17)
          ..quadraticBezierTo(68, -21, 83, -45)
          ..quadraticBezierTo(88, -27, 72, -11)
          ..close(),
        fill(accent));
    c.restore();
    const body = Rect.fromLTWH(-32, 8, 64, 63);
    c.drawRRect(
        RRect.fromRectAndRadius(body, const Radius.circular(28)), shell(body));
    for (final side in [-1.0, 1.0]) {
      c.save();
      c.scale(side, 1);
      c.translate(33, 33);
      c.rotate((listen || pressed ? -.9 : -.41) + .15 * math.sin(2 * t));
      const paw = Rect.fromLTWH(-10, 0, 18, 31);
      c.drawOval(paw, shell(paw));
      c.restore();
    }
    c.drawCircle(const Offset(0, 49), 11, fill(const Color(0xff14254a)));
    if (charging) {
      c.drawPath(
          Path()
            ..moveTo(1, 41)
            ..lineTo(-6, 51)
            ..lineTo(0, 50)
            ..lineTo(-1, 57)
            ..lineTo(6, 47)
            ..lineTo(1, 48)
            ..close(),
          fill(accent));
    } else {
      c.drawCircle(const Offset(0, 49), 4 + pulse * 2, fill(accent));
    }
    c.translate(0, -8);
    c.rotate((listen ? -.09 : 0) + .04 * math.sin(t) + x * .01);
    for (final side in [-1.0, 1.0]) {
      c.save();
      c.scale(side, 1);
      c.translate(39, -27);
      c.rotate((tired
              ? .51
              : listen
                  ? -.15
                  : .04) +
          .055 * math.sin(4 * t + side));
      final ear = Path()
        ..moveTo(-28, -4)
        ..quadraticBezierTo(-13, -31, 16, -47)
        ..quadraticBezierTo(31, -55, 26, 14)
        ..close();
      c.drawPath(ear, shell(ear.getBounds()));
      c.drawPath(
          Path()
            ..moveTo(-10, -10)
            ..lineTo(15, -36)
            ..quadraticBezierTo(20, -40, 18, -5)
            ..close(),
          fill(const Color(0xff6664af)));
      c.drawLine(
          const Offset(4, -16), const Offset(12, -26), stroke(accent, 4));
      c.restore();
    }
    const head = Rect.fromLTWH(-69, -48, 138, 89);
    final skull = RRect.fromRectAndRadius(head, const Radius.circular(42));
    c.drawRRect(skull, shell(head));
    c.drawRRect(skull, stroke(const Color(0xddedffff), 1.8));
    c.translate(x * .46, y * .55);
    const screen = Rect.fromLTWH(-58, -35, 116, 63);
    final visor = RRect.fromRectAndRadius(screen, const Radius.circular(30));
    c.drawRRect(
        visor,
        Paint()
          ..shader = const LinearGradient(
            begin: Alignment.topLeft,
            end: Alignment.bottomRight,
            colors: [Color(0xff384f84), Color(0xff091737), Color(0xff253471)],
          ).createShader(screen));
    c.drawRRect(visor, stroke(const Color(0xff7797df), 1.4));
    c.drawPath(
        Path()
          ..moveTo(-46, -21)
          ..quadraticBezierTo(-38, -32, -16, -30),
        stroke(const Color(0x66ffffff), 2.7));
    final blink =
        still ? 1.0 : ((time.value * 2 % 1 - .81).abs() * 35).clamp(.07, 1.0);
    c.translate(x, y);
    for (final side in [-1.0, 1.0]) {
      final eye = Offset(side * 24, -6);
      if (pressed) {
        c.drawPath(
            Path()
              ..moveTo(eye.dx - 7, -4)
              ..quadraticBezierTo(eye.dx, -18, eye.dx + 7, -4),
            stroke(accent, 4));
      } else {
        final h = (tired ? 11 : 21) * blink;
        c.drawRRect(
            RRect.fromRectAndRadius(
                Rect.fromCenter(center: eye, width: 11, height: h),
                const Radius.circular(6)),
            fill(accent));
        if (h > 14)
          c.drawCircle(eye + const Offset(-1, -5), 2.8, fill(Colors.white));
      }
      c.drawLine(Offset(30 * side, 9), Offset(36 * side, 8),
          stroke(const Color(0xffc999db), 2.8));
    }
    if (talk) {
      c.drawOval(
          Rect.fromCenter(
              center: const Offset(0, 9), width: 12, height: 4 + pulse * 8),
          fill(accent));
    } else {
      c.drawPath(
          Path()
            ..moveTo(-6, 6)
            ..quadraticBezierTo(0, tired ? 2 : 14, 6, 6),
          stroke(accent, 2.5));
    }
    if (listen || talk || mode == 'thinking') {
      for (final side in [-1.0, 1.0]) {
        for (int i = 0; i < 4; i++) {
          final h = 4 + 8 * (1 + math.sin(t * 10 + i * 1.6));
          c.drawLine(Offset((82 + i * 9) * side, -10 - h),
              Offset((82 + i * 9) * side, -10 + h), stroke(accent, 4));
        }
      }
    }
    c.restore();
  }

  @override
  bool shouldRepaint(_FoxPainter old) =>
      old.mode != mode ||
      old.info != info ||
      old.pointer != pointer ||
      old.still != still;
}

class _Conversation extends StatefulWidget {
  const _Conversation(this.host, this.info, this.character, this.onCharacter,
      this.reading, this.onRoute,
      {required this.system});
  final bool system;
  final Future<bool> Function(String) onRoute;
  final ValueListenable<bool> reading;
  final RigHost host;
  final Map<String, dynamic> info;
  final ValueNotifier<String> character;
  final Future<bool> Function(String) onCharacter;
  @override
  State<_Conversation> createState() => _ConversationState();
}

class _ConversationState extends State<_Conversation>
    with WidgetsBindingObserver {
  late final DeviceBrain _brain;
  StreamSubscription<String>? _assistEvents;
  final _text = TextEditingController();
  String _transcript = '';
  String _notice = '', _access = '';
  final _history = <({String question, String response})>[];
  final _scroll = ScrollController();
  bool _planMode = false;
  int _checkId = 0;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    widget.character.addListener(_characterChanged);
    _brain = DeviceBrain(widget.host,
        systemAssistant: widget.system,
        changeCharacter: widget.onCharacter,
        onRoute: widget.onRoute)
      ..addListener(_update);
    if (widget.system) {
      _assistEvents = widget.host.events.listen((event) {
        if (event == 'assist') _beginInvocation();
      });
    }
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      // Do not record through the sheet's dismiss animation.
      ModalRoute.of(context)?.popped.then((_) {
        if (mounted && (_brain.voiceActive || _planMode || _brain.planning))
          _brain.cancel();
      });
      if (widget.system) _beginInvocation();
    });
    _checkAccess();
  }

  void _characterChanged() => setState(() {});

  void _beginInvocation() {
    if (mounted &&
        ModalRoute.of(context)?.isCurrent == true &&
        !_planMode &&
        _text.text.isEmpty &&
        !widget.reading.value) {
      unawaited(_brain.listenOnAssist());
    }
  }

  Future<void> _checkAccess() async {
    final check = ++_checkId;
    final access = await _brain.availability();
    if (!mounted || check != _checkId) return;
    if (access == 'login' && _brain.hasCloudHistory) {
      _history.clear();
      _text.clear();
      _brain.clearConversation();
    }
    setState(() => _access = access);
  }

  void _update() {
    if (!mounted) return;
    if (_brain.state == 'screenRequest') {
      _planMode = true;
      _fill(_brain.transcript);
    }
    if (_brain.transcript != _transcript || _brain.state == 'thinking') {
      _transcript = _brain.transcript;
      if (!_planMode && _transcript.isNotEmpty) _fill(_transcript);
    }
    if (_brain.state == 'idle' || _brain.state == 'error') _planMode = false;
    if (_brain.state == 'idle' &&
        _transcript.isNotEmpty &&
        _brain.answer.isNotEmpty) {
      _history.add((question: _transcript, response: _brain.answer));
      if (_history.length > 5) _history.removeAt(0);
      _text.clear();
    }
    if (_brain.problem.isNotEmpty) _access = _brain.problem;
    if (_brain.problem == 'session' || _brain.problem == 'login')
      _history.clear();
    setState(() => _notice = '');
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted && _scroll.hasClients) _scroll.jumpTo(0);
    });
  }

  void _fill(String text) {
    _text.value = TextEditingValue(
        text: text, selection: TextSelection.collapsed(offset: text.length));
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) _checkAccess();
    if (state == AppLifecycleState.paused) _brain.forgetTarget();
    if (state != AppLifecycleState.resumed && _planMode) _exitPlan();
    if (state != AppLifecycleState.resumed && _brain.voiceActive) {
      _brain.cancel();
      setState(() => _notice = '');
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    widget.character.removeListener(_characterChanged);
    _assistEvents?.cancel();
    _brain.removeListener(_update);
    _brain.dispose();
    _scroll.dispose();
    _text.dispose();
    super.dispose();
  }

  void _ask([String? example]) {
    if (_brain.planning) return;
    final query = (example ?? _text.text).trim();
    if (query.isEmpty) {
      setState(() => _notice = '先输入一个问题，或点麦克风说话');
      return;
    }
    FocusScope.of(context).unfocus();
    if (_planMode) {
      _text.clear();
      unawaited(_brain.plan(query));
      return;
    }
    _fill(query);
    _brain.ask(query);
  }

  void _enterPlan() {
    // Invalidate a delayed power-key microphone grant before opting in.
    _brain.cancel();
    setState(() {
      _notice = '';
      _planMode = true;
    });
  }

  void _exitPlan() {
    _brain.cancelPlan();
    _text.clear();
    setState(() {
      _notice = '';
      _planMode = false;
    });
  }

  Widget _confirmation(DeviceProposal shown) => Container(
        key: const Key('rig-confirmation'),
        decoration: BoxDecoration(
            color: Colors.white.withAlpha(18),
            borderRadius: BorderRadius.circular(22),
            border: Border.all(color: Colors.white.withAlpha(28))),
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          if (_brain.transcript.isNotEmpty) ...[
            Text(_brain.transcript,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(color: _muted)),
            const SizedBox(height: 8)
          ],
          Semantics(
              liveRegion: true,
              child: Text(shown.description,
                  style: const TextStyle(
                      color: Colors.white, fontSize: 20, height: 1.4))),
          const SizedBox(height: 14),
          Align(
            alignment: Alignment.centerRight,
            child: Wrap(spacing: 8, children: [
              TextButton(
                  key: const Key('rig-plan-cancel'),
                  onPressed: _exitPlan,
                  child: const Text('取消')),
              FilledButton(
                  key: const Key('rig-plan-confirm'),
                  onPressed: () {
                    if (ModalRoute.of(context)?.isCurrent == true &&
                        WidgetsBinding.instance.lifecycleState ==
                            AppLifecycleState.resumed) {
                      unawaited(_brain.confirmProposal(shown));
                    }
                  },
                  child: const Text('确认执行')),
            ]),
          ),
        ]),
      );

  Widget _screenPanel(ScreenMenu? menu) {
    if (menu == null) {
      return Center(
          child: FilledButton.tonalIcon(
        key: const Key('screen-scan'),
        onPressed: () {
          FocusScope.of(context).unfocus();
          unawaited(_brain.scanScreen(request: _text.text));
        },
        icon: const Icon(Icons.center_focus_strong_rounded),
        label: const Text('识别屏幕'),
      ));
    }
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Text(menu.app,
          style: const TextStyle(
              color: Colors.white, fontWeight: FontWeight.w500, fontSize: 20)),
      const SizedBox(height: 10),
      Wrap(spacing: 8, runSpacing: 2, children: [
        for (final entry in menu.items.entries)
          ActionChip(
            key: ValueKey('screen-target-${entry.key}'),
            backgroundColor: const Color(0xff293749),
            shape: const StadiumBorder(),
            side: BorderSide.none,
            labelStyle: const TextStyle(color: Color(0xffebf3ff), fontSize: 15),
            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
            label: Text(entry.value),
            onPressed: () {
              FocusScope.of(context).unfocus();
              unawaited(_brain.selectButton(menu, entry.key));
            },
          )
      ]),
    ]);
  }

  Future<void> _copy() async {
    final text = _history.isEmpty ? '' : _history.last.response;
    if (text.isEmpty) return;
    try {
      final system = await widget.host.copyAnswer(text);
      if (mounted) setState(() => _notice = system ? '' : '已复制回答');
    } on Exception {
      if (mounted) setState(() => _notice = '复制失败，请长按回答选择文字');
    }
  }

  void _mic() {
    FocusScope.of(context).unfocus();
    switch (_brain.state) {
      case 'listening':
        _brain.stopListening();
        break;
      case 'speaking':
      case 'thinking':
        if (_planMode) {
          _exitPlan();
          return;
        }
        _brain.cancel();
        setState(() => _notice = '');
        break;
      default:
        if (_planMode) _text.clear();
        _brain.startListening(forPlan: _planMode);
    }
  }

  Widget _controls(bool busy) {
    const commands = [
      (Icons.flashlight_on_rounded, '切换手电筒'),
      (Icons.volume_down_rounded, '声音小一点'),
      (Icons.volume_up_rounded, '声音大一点'),
      (Icons.brightness_low_rounded, '屏幕暗一点'),
      (Icons.brightness_high_rounded, '屏幕亮一点'),
    ];
    return Row(mainAxisAlignment: MainAxisAlignment.spaceEvenly, children: [
      for (final (index, command) in commands.indexed)
        IconButton(
          key: ValueKey('rig-control-$index'),
          icon: Icon(command.$1,
              size: 23, color: busy ? Colors.white30 : Colors.white70),
          tooltip: command.$2,
          onPressed: busy ? null : () => _ask(command.$2),
        ),
    ]);
  }

  Widget _menu(bool busy) {
    final change = widget.character.value == 'anime' ? '换回小助手' : '换成芙莉莲';
    final actions = {
      change: change,
      '设备状态': '设备状态',
      '权限状态': '权限状态',
      '蓝牙设置': '打开蓝牙设置',
      '显示设置': '打开显示设置',
      '自动亮度': '开启自动亮度',
      '使用说明': '设备指令',
    };
    return PopupMenuButton<String>(
      key: const Key('assistant-menu'),
      tooltip: '更多操作',
      enabled: !busy,
      icon: const Icon(Icons.more_horiz_rounded),
      onSelected: _ask,
      itemBuilder: (_) => [
        for (final action in actions.entries)
          PopupMenuItem(value: action.value, child: Text(action.key)),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final mode = _brain.state;
    final proposal = _brain.proposal;
    final menu = _brain.menu;
    final anime = widget.character.value == 'anime';
    final portrait = AnimatedSwitcher(
        duration: MediaQuery.disableAnimationsOf(context)
            ? Duration.zero
            : const Duration(milliseconds: 360),
        child: ValueListenableBuilder<bool>(
            key: ValueKey(anime),
            valueListenable: widget.reading,
            builder: (_, reading, child) => _portrait(anime,
                mode == 'idle' && reading ? 'speaking' : mode, widget.info)));
    final busy = mode == 'listening' || mode == 'thinking';
    final status = switch (mode) {
      'listening' => '正在聆听',
      'thinking' => '正在处理',
      'speaking' => '正在朗读',
      'confirm' => '确认操作',
      _ => _planMode ? 'AI 操作' : '设备助手',
    };
    final accessHint = switch (_access) {
      'login' => '登录 JIMI OS',
      'model' => '选择模型',
      'policy' => '查看账号状态',
      _ => '',
    };
    final keyboard = MediaQuery.viewInsetsOf(context).bottom;
    final overPortrait = !widget.system && anime;
    final shortSheet = overPortrait &&
        !_planMode &&
        _history.isEmpty &&
        proposal == null &&
        _brain.answer.isEmpty &&
        mode != 'error';
    final hasNotice = _notice.isNotEmpty || (!busy && accessHint.isNotEmpty);
    final textHeight = MediaQuery.textScalerOf(context).scale(16);
    // Leave the upper half of the desktop clear through the entire transition.
    // The standing character's chin and earrings end just above mid-screen.
    final desktopRoom = MediaQuery.sizeOf(context).height * .48 -
        MediaQuery.viewPaddingOf(context).bottom;
    final useDesktop = overPortrait && keyboard == 0 && desktopRoom >= 242;
    final preparing = _planMode && menu == null && proposal == null && !busy;
    double sheetHeight() {
      if (menu != null && proposal != null) {
        return (textHeight > 19 ? 302.0 : 228.0) +
            (_brain.transcript.isEmpty ? 0.0 : 46.0);
      }
      if (preparing && widget.system) return 372;
      if (useDesktop) {
        if (shortSheet || (preparing && _brain.answer.isEmpty)) {
          final compact =
              (hasNotice ? 241.0 : 186.0) + math.max(0.0, textHeight - 16) * 3;
          return math.min(desktopRoom, compact);
        }
        return math.min(desktopRoom, 580.0);
      }
      if (overPortrait) return 580;
      return _history.isEmpty &&
              (mode == 'listening' ||
                  _brain.voiceActive ||
                  mode == 'idle' && _brain.answer.isEmpty)
          ? 474
          : 580;
    }

    return Padding(
      padding: EdgeInsets.only(bottom: menu == null ? keyboard : 0),
      child: TweenAnimationBuilder<double>(
        tween: Tween(end: sheetHeight()),
        duration: MediaQuery.disableAnimationsOf(context)
            ? Duration.zero
            : const Duration(milliseconds: 240),
        curve: Curves.easeOutCubic,
        builder: (context, height, child) => Container(
            key: const Key('assistant-surface'),
            constraints: BoxConstraints(
                maxHeight: height + MediaQuery.paddingOf(context).bottom,
                maxWidth: 590),
            decoration: BoxDecoration(
              borderRadius: menu == null
                  ? const BorderRadius.vertical(top: Radius.circular(32))
                  : BorderRadius.circular(30),
              color: const Color(0xff151e2b),
            ),
            child: child),
        child: SafeArea(
          top: false,
          minimum: const EdgeInsets.only(bottom: 12),
          child: LayoutBuilder(builder: (context, constraints) {
            final compact = constraints.maxHeight < 420;
            final showHeader = constraints.maxHeight >= 170 || proposal != null;
            // Never put the assistant in the scrolling transcript or button list.
            // On a tall desktop the keyboard still leaves room for a bust
            // above the draft. Reserve the badge for genuinely tight layouts.
            final roomAboveKeyboard =
                overPortrait && !compact && textHeight <= 19;
            final showPortrait = !useDesktop &&
                (keyboard == 0 || roomAboveKeyboard) &&
                menu == null &&
                proposal == null &&
                (_planMode
                    ? constraints.maxHeight >= 290 && textHeight <= 19
                    : !compact);
            final badge = !useDesktop && !showPortrait;
            final portraitHeight = _planMode
                ? (constraints.maxHeight - 214).clamp(76.0, 156.0)
                : _history.isEmpty && mode != 'error'
                    ? math.min(
                        anime ? 226.0 : 182.0, constraints.maxHeight - 236)
                    : 136.0;
            return Column(children: [
              if (showHeader)
                Padding(
                  padding: const EdgeInsets.fromLTRB(20, 7, 8, 0),
                  child: Row(children: [
                    if (badge)
                      _portraitBadge(portrait, anime)
                    else
                      const Icon(Icons.graphic_eq_rounded,
                          size: 22, color: Colors.white70),
                    const SizedBox(width: 9),
                    Expanded(
                        child: Text(status,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                                color: Colors.white, fontSize: 16))),
                    if (!_planMode &&
                        _history.isNotEmpty &&
                        (!compact || useDesktop) &&
                        constraints.maxWidth >= (badge ? 390 : 350)) ...[
                      IconButton(
                        tooltip: '复制回答',
                        icon: const Icon(Icons.copy_rounded, size: 18),
                        onPressed: _copy,
                      ),
                      TextButton(
                        onPressed: busy
                            ? null
                            : () {
                                _history.clear();
                                _text.clear();
                                _brain.clearConversation();
                              },
                        child: const Text('新对话'),
                      ),
                    ],
                    if (!_planMode) ...[
                      if (_history.isEmpty ||
                          (compact && !useDesktop) ||
                          constraints.maxWidth >= 440)
                        TextButton(
                            key: const Key('rig-plan'),
                            onPressed: busy ? null : _enterPlan,
                            child: const Text('AI 操作'))
                      else
                        IconButton(
                            key: const Key('rig-plan'),
                            tooltip: 'AI 操作',
                            onPressed: busy ? null : _enterPlan,
                            icon: const Icon(Icons.auto_awesome_rounded,
                                size: 19)),
                      _menu(busy),
                    ] else if (proposal == null)
                      TextButton(onPressed: _exitPlan, child: const Text('取消')),
                    IconButton(
                        tooltip: '关闭助手',
                        icon: const Icon(Icons.close),
                        onPressed: () => Navigator.of(context).pop()),
                  ]),
                ),
              if (showPortrait)
                SizedBox(
                    key: const Key('assistant-portrait'),
                    width: double.infinity,
                    height: portraitHeight,
                    child: portrait),
              Expanded(
                child: ListView(
                  controller: _scroll,
                  padding:
                      const EdgeInsets.symmetric(horizontal: 19, vertical: 6),
                  children: [
                    if (proposal != null) _confirmation(proposal),
                    if (_planMode && widget.system && proposal == null && !busy)
                      _screenPanel(menu),
                    if (_notice.isNotEmpty)
                      Text(_notice,
                          textAlign: TextAlign.center,
                          style: const TextStyle(color: _mint)),
                    if (_brain.answer.isNotEmpty &&
                        (mode == 'error' ||
                            mode == 'thinking' ||
                            _brain.transcript.isEmpty && !busy))
                      Semantics(
                          liveRegion: true,
                          child: Text(
                            _brain.answer,
                            textAlign: TextAlign.center,
                            style: const TextStyle(fontSize: 17, height: 1.5),
                          )),
                    if (!_planMode &&
                        !busy &&
                        accessHint.isNotEmpty &&
                        (mode == 'error' || _history.isEmpty))
                      Center(
                          child: TextButton.icon(
                              key: const Key('rig-account'),
                              onPressed: () async {
                                try {
                                  if (await widget.host
                                      .jimi(const Rect.fromLTWH(0, 0, 1, 1)))
                                    return;
                                } on PlatformException {
                                  // Stay in the conversation and keep the draft.
                                }
                                if (mounted)
                                  setState(() => _notice = '暂时无法打开 JIMI OS');
                              },
                              icon: const Icon(Icons.person_outline_rounded),
                              label: Text(accessHint))),
                    if (!_planMode)
                      for (final exchange in _history.reversed)
                        Padding(
                            padding: const EdgeInsets.only(top: 14, bottom: 10),
                            child: Column(
                                crossAxisAlignment: CrossAxisAlignment.stretch,
                                children: [
                                  Text(exchange.question,
                                      style: const TextStyle(
                                          fontSize: 14,
                                          color: _muted,
                                          height: 1.45)),
                                  const SizedBox(height: 7),
                                  Semantics(
                                      liveRegion: exchange == _history.last,
                                      child: SelectableText(exchange.response,
                                          style: const TextStyle(
                                              fontSize: 17, height: 1.55))),
                                ])),
                  ],
                ),
              ),
              if (!_planMode &&
                  (constraints.maxHeight >= 375 ||
                      (overPortrait && constraints.maxHeight >= 170)) &&
                  keyboard == 0)
                _controls(busy),
              if (_planMode && !busy && proposal == null)
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 16),
                  child: Row(children: [
                    Expanded(
                      child: Text(
                          menu != null
                              ? '本机匹配按钮，问 AI 会发送应用名、按钮名和指令'
                              : mode == 'screenRequest'
                                  ? '本机识别，确认后才点按'
                                  : '仅将本条发给 AI，确认后才执行',
                          textAlign: TextAlign.center,
                          style: const TextStyle(color: _muted, fontSize: 13)),
                    ),
                    if (!showHeader)
                      TextButton(onPressed: _exitPlan, child: const Text('取消')),
                  ]),
                ),
              if (proposal == null)
                Padding(
                  padding: const EdgeInsets.fromLTRB(14, 6, 14, 4),
                  child: Row(children: [
                    if (!showHeader) _portraitBadge(portrait, anime),
                    IconButton.filled(
                      tooltip: mode == 'listening'
                          ? '结束录音'
                          : busy || mode == 'speaking'
                              ? '停止'
                              : '开始说话',
                      key: const Key('rig-mic'),
                      style: IconButton.styleFrom(
                          backgroundColor: busy || mode == 'speaking'
                              ? const Color(0xffffc09d)
                              : const Color(0xffd4e5ff),
                          foregroundColor: _night),
                      onPressed: _mic,
                      icon: Icon(busy || mode == 'speaking'
                          ? Icons.stop_rounded
                          : Icons.mic_rounded),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                        child: TextField(
                      key: const Key('rig-text'),
                      controller: _text,
                      enableIMEPersonalizedLearning: false,
                      readOnly: busy,
                      textInputAction: TextInputAction.send,
                      onSubmitted: busy ? null : _ask,
                      decoration: InputDecoration(
                        isDense: true,
                        filled: true,
                        fillColor: Colors.white.withAlpha(22),
                        border: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(25),
                            borderSide: BorderSide.none),
                        hintText: _planMode ? '让 AI 帮我操作' : '问 Jimi',
                        hintStyle: const TextStyle(color: Colors.white54),
                        suffixIcon: IconButton(
                            key: const Key('rig-ask'),
                            tooltip: _planMode ? '获取操作建议' : '问设备助手',
                            onPressed: busy ? null : _ask,
                            icon: const Icon(Icons.arrow_upward_rounded,
                                color: Colors.white)),
                      ),
                    )),
                  ]),
                ),
            ]);
          }),
        ),
      ),
    );
  }
}
