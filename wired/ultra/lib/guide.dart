part of 'wired_ultra.dart';

// A missing key is an older host, never evidence of a fresh installation.
int? _guideStep(String? value) =>
    value != null && value.length == 1 ? int.tryParse(value) : null;

extension _HomeGuide on _SurfaceState {
  Future<void> _showGuide({bool replay = false}) async {
    if (_guiding || _sheetContext != null || _floating || _ultra) return;
    final initial = replay ? 0 : _pendingGuide!;
    _guiding = true;
    _edit(true);
    final still =
        MediaQuery.disableAnimationsOf(context) || conservePower(_info);
    try {
      await Navigator.of(context).push(PageRouteBuilder<void>(
        transitionDuration: !replay || still
            ? Duration.zero
            : const Duration(milliseconds: 320),
        reverseTransitionDuration:
            still ? Duration.zero : const Duration(milliseconds: 440),
        pageBuilder: (sheet, _, __) {
          _sheetContext = sheet;
          return _Guide(home: this, initial: initial, replay: replay);
        },
        transitionsBuilder: (ctx, animation, _, child) {
          if (still) return child;
          final t = Curves.easeOutCubic.transform(animation.value);
          return Opacity(
              opacity: t,
              child: Transform.scale(scale: 1 + (1 - t) * .06, child: child));
        },
      ));
    } finally {
      _sheetContext = null;
      _guiding = false;
      _edit(false);
    }
  }
}

class _Guide extends StatefulWidget {
  const _Guide(
      {required this.home, required this.initial, required this.replay});
  final _SurfaceState home;
  final int initial;
  final bool replay;
  @override
  State<_Guide> createState() => _GuideState();
}

class _GuideState extends State<_Guide> {
  _SurfaceState get home => widget.home;
  late int _step = widget.initial;
  bool _busy = false, _leaving = false, _reverse = false;
  String? _error;
  bool get _still =>
      MediaQuery.disableAnimationsOf(context) || conservePower(home._info);
  bool get _practice => _step >= 6 && _step <= 8;

  Future<void> _move(int? next) async {
    if (_busy || _leaving || !mounted || !home.mounted) return;
    _busy = true;
    var saved = true;
    if (!widget.replay) {
      try {
        saved = await home.host
            .preference('guide', next?.toString() ?? 'off')
            .timeout(const Duration(seconds: 2));
      } on Object {
        saved = false;
      }
      if (home.mounted) home._pendingGuide = next;
    }
    if (!mounted || !home.mounted) return;
    _busy = false;
    if (next == null) {
      _leaving = true;
      Navigator.of(context).pop();
      if (!saved) home._tip('未能保存进度，下次可能再次显示');
      return;
    }
    setState(() {
      _reverse = next < _step;
      _step = next;
      _error = saved ? null : '未能保存进度';
    });
  }

  Future<void> _change(Future<bool> Function() action) async {
    if (_busy || _leaving || !home.mounted) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    var ok = false;
    try {
      ok = await action();
    } on Object {
      ok = false;
    } finally {
      if (mounted && home.mounted) {
        setState(() {
          _busy = false;
          _error = ok ? null : '暂时无法完成，可以稍后再试';
        });
      }
    }
  }

  Future<bool> _profile() async {
    // Use the same confirmation sheet as the native quick settings tile.
    await home._chooseProfile(fromGuide: true);
    if (mounted && home.mounted && home._ultra) {
      _leaving = true;
      Navigator.of(context).pop();
    }
    return true;
  }

  Widget _row(String action, IconData icon, String title, {String? value}) =>
      Builder(
          builder: (button) => ListTile(
                key: Key('guide-$action'),
                contentPadding:
                    const EdgeInsets.symmetric(horizontal: 18, vertical: 4),
                leading: Icon(icon, color: _mint, size: 23),
                title: Text(title),
                trailing: Row(mainAxisSize: MainAxisSize.min, children: [
                  if (value != null)
                    Text(value, style: const TextStyle(color: _muted)),
                  const Icon(Icons.chevron_right_rounded, color: _muted)
                ]),
                onTap: () => _change(() => switch (action) {
                      'jimi' => home.host.jimi(home._bounds(button)),
                      'profile' => _profile(),
                      _ => home.host.action(action),
                    }),
              ));

  Widget _group(List<Widget> rows) => Material(
      color: const Color(0x991e3049),
      shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(26),
          side: const BorderSide(color: Color(0x26ffffff), width: .8)),
      clipBehavior: Clip.antiAlias,
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        for (var i = 0; i < rows.length; i++) ...[
          if (i != 0)
            const Divider(
                indent: 60, endIndent: 20, height: 1, color: Color(0x20ffffff)),
          rows[i]
        ]
      ]));

  Widget _character(String id, String name) {
    final selected = id == home._character.value;
    return Expanded(
        child: Semantics(
            selected: selected,
            child: Material(
                color: selected
                    ? const Color(0xc134547b)
                    : const Color(0xab192c45),
                shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(26),
                    side: BorderSide(
                        color: selected ? _mint : const Color(0x26ffffff),
                        width: selected ? 1.6 : .8)),
                clipBehavior: Clip.antiAlias,
                child: InkWell(
                    key: Key('guide-character-$id'),
                    onTap: () {
                      if (!selected) _change(() => home._setCharacter(id));
                    },
                    child: Column(mainAxisSize: MainAxisSize.min, children: [
                      const SizedBox(height: 12),
                      SizedBox(
                          height: 132,
                          width: double.infinity,
                          child: IgnorePointer(
                              child: id == 'anime'
                                  ? Image.asset('assets/frieren.png',
                                      package: rigAssetPackage,
                                      fit: BoxFit.contain,
                                      cacheHeight: 420)
                                  : _Fox('idle', home._info))),
                      Padding(
                          padding: const EdgeInsets.fromLTRB(6, 10, 6, 14),
                          child: Text(name,
                              textAlign: TextAlign.center,
                              style: TextStyle(
                                  fontSize: 16,
                                  color: selected ? Colors.white : _muted)))
                    ])))));
  }

  Widget _options(int step) => switch (step) {
        1 => _group([
            _row('language', Icons.translate_rounded, '语言与地区'),
            _row('wifi', Icons.wifi_rounded, '无线网络')
          ]),
        2 => _group([
            _row('security', Icons.lock_outline_rounded, '屏幕锁定'),
            _row('fingerprint', Icons.fingerprint_rounded, '录入指纹'),
            _row('privacy', Icons.shield_outlined, '隐私保护')
          ]),
        3 => _group([_row('jimi', Icons.person_outline_rounded, '打开 Jimi')]),
        4 => _group([
            _row('desktopChoice', Icons.dashboard_customize_outlined, '选择桌面')
          ]),
        5 => Column(mainAxisSize: MainAxisSize.min, children: [
            Row(children: [
              _character('fox', '小助手'),
              const SizedBox(width: 12),
              _character('anime', '芙莉莲')
            ]),
            const SizedBox(height: 16),
            _group([
              _row('dark', Icons.dark_mode_outlined, '深色主题'),
              _row('profile', Icons.bolt_rounded, '性能模式',
                  value: _profiles[home._info['profile']]?.$1 ?? '普通')
            ])
          ]),
        _ => const SizedBox.shrink()
      };

  static const _copy = [
    ('', ''),
    ('从这里开始', '按你的习惯设置语言，连接无线网络。'),
    ('保护你的手机', '锁屏密码和指纹由手机系统管理。'),
    ('登录 Jimi', '使用已有账号，也可以稍后再登录。'),
    ('选择你的桌面', '点伙伴就能对话，也可以用经典桌面。'),
    ('你的桌面伙伴', '点选角色，随时可以在桌面上更换。'),
    ('上滑，查看应用', '在图中的桌面向上滑动。'),
    ('下滑，打开控制中心', '在图中的桌面向下滑动。'),
    ('长按，唤醒助手', '按住图中亮起的电源键 0.7 秒。'),
    ('准备好了', '以后可以在 Jimi 设置中重看使用指南。')
  ];

  Widget _partner() => IgnorePointer(
      child: home._character.value == 'anime'
          ? AnimeCompanion(mode: 'idle', info: home._info)
          : _Fox('idle', home._info));

  Widget _page(int step, double height) {
    if (step == 0) return _Welcome(still: _still);
    final (title, subtitle) = _copy[step];
    final practice = step >= 6 && step <= 8;
    final heroHeight = switch (step) {
      5 => 0.0,
      9 => (height * .54).clamp(160.0, 350.0),
      4 => (height * .36).clamp(128.0, 255.0),
      _ => (height * .30).clamp(100.0, 210.0)
    };
    return SingleChildScrollView(
        child: ConstrainedBox(
            constraints: BoxConstraints(minHeight: height),
            child: Padding(
                padding: const EdgeInsets.symmetric(vertical: 12),
                child: Column(
                    mainAxisAlignment: MainAxisAlignment.center,
                    children: [
                      if (!practice && heroHeight > 0) ...[
                        SizedBox(
                            width: double.infinity,
                            height: heroHeight,
                            child: step == 4 || step == 9
                                ? _partner()
                                : CustomPaint(painter: _GuideEmblem(step))),
                        const SizedBox(height: 22)
                      ],
                      Semantics(
                          header: true,
                          liveRegion: true,
                          child: Text(title,
                              textAlign: TextAlign.center,
                              style: const TextStyle(
                                  fontSize: 30,
                                  fontWeight: FontWeight.w500,
                                  height: 1.22))),
                      const SizedBox(height: 12),
                      Text(subtitle,
                          textAlign: TextAlign.center,
                          style: const TextStyle(
                              color: _muted, fontSize: 16, height: 1.55)),
                      if (practice) ...[
                        const SizedBox(height: 22),
                        SizedBox(
                            height: (height - 162).clamp(240.0, 430.0),
                            child: MediaQuery(
                                data: MediaQuery.of(context)
                                    .copyWith(disableAnimations: _still),
                                child: GuidePractice(
                                    lesson: step - 6,
                                    onComplete: () {
                                      if (mounted && _step == step)
                                        _move(step + 1);
                                    })))
                      ] else if (step != 9) ...[
                        const SizedBox(height: 30),
                        _options(step)
                      ]
                    ]))));
  }

  Widget _bar() => SizedBox(
      height: 56,
      child: Row(children: [
        if (_step > 0) ...[
          IconButton(
              key: const Key('guide-back'),
              tooltip: '上一步',
              onPressed: () => _move(_step - 1),
              icon: const Icon(Icons.arrow_back_rounded)),
          Expanded(
              child: ClipRRect(
                  borderRadius: BorderRadius.circular(4),
                  child: TweenAnimationBuilder<double>(
                      tween: Tween(end: _step / 9),
                      duration: _still
                          ? Duration.zero
                          : const Duration(milliseconds: 330),
                      builder: (_, value, __) => LinearProgressIndicator(
                          semanticsLabel: '使用指南',
                          value: value,
                          minHeight: 3,
                          color: _mint,
                          backgroundColor: const Color(0x26ffffff))))),
        ] else
          const Spacer(),
        if (_step != 9)
          TextButton(
              key: const Key('guide-skip'),
              onPressed: () => _move(null),
              child: Text(widget.replay ? '退出' : '跳过',
                  style: const TextStyle(color: _muted)))
        else
          const SizedBox(width: 48)
      ]));

  Widget _footer() {
    if (_practice)
      return TextButton(
          key: const Key('guide-pass'),
          onPressed: () => _move(_step + 1),
          child: const Text('跳过这一步', style: TextStyle(color: _muted)));
    final label = switch (_step) { 0 => '开始体验', 9 => '开始使用', _ => '继续' };
    return SizedBox(
        width: double.infinity,
        height: 56,
        child: FilledButton(
            key: const Key('guide-next'),
            style: FilledButton.styleFrom(
                backgroundColor: const Color(0xffd3e6ff),
                foregroundColor: const Color(0xff0c2b4b)),
            onPressed: () => _move(_step == 9 ? null : _step + 1),
            child: Row(mainAxisSize: MainAxisSize.min, children: [
              Text(label,
                  style: const TextStyle(
                      fontSize: 17, fontWeight: FontWeight.w600)),
              const SizedBox(width: 8),
              const Icon(Icons.arrow_forward_rounded, size: 20)
            ])));
  }

  @override
  Widget build(BuildContext context) {
    final still = _still;
    final direction = _reverse ? -1.0 : 1.0;
    return PopScope(
        canPop: false,
        onPopInvokedWithResult: (popped, _) {
          if (!popped && !_leaving) _move(_step == 0 ? null : _step - 1);
        },
        child: JimiSystemBars(
            backgroundBrightness: Brightness.dark,
            transparentNavigation: true,
            child: Material(
                color: Colors.black,
                child: Stack(fit: StackFit.expand, children: [
                  AnimatedOpacity(
                      opacity: _step == 0 ? 0 : 1,
                      duration: still
                          ? Duration.zero
                          : const Duration(milliseconds: 450),
                      child: const DecoratedBox(
                          decoration: BoxDecoration(
                              gradient: RadialGradient(
                                  center: Alignment(.25, -.64),
                                  radius: 1.25,
                                  colors: [
                            Color(0xff1c3d65),
                            Color(0xff0b1b33),
                            Color(0xff060f1e)
                          ])))),
                  SafeArea(
                      minimum: const EdgeInsets.fromLTRB(16, 0, 16, 18),
                      child: Center(
                          child: ConstrainedBox(
                              constraints: const BoxConstraints(maxWidth: 420),
                              child: Column(children: [
                                _bar(),
                                Expanded(
                                    child: Padding(
                                        padding: const EdgeInsets.symmetric(
                                            horizontal: 10),
                                        child: LayoutBuilder(
                                            builder: (context, box) => AnimatedSwitcher(
                                                duration: still
                                                    ? Duration.zero
                                                    : const Duration(
                                                        milliseconds: 360),
                                                switchInCurve:
                                                    Curves.easeOutCubic,
                                                switchOutCurve:
                                                    Curves.easeInCubic,
                                                transitionBuilder: (child, t) => FadeTransition(
                                                    opacity: t,
                                                    child: SlideTransition(
                                                        position:
                                                            Tween<Offset>(begin: Offset((child.key == Key('guide-page-$_step') ? 1 : -1) * direction * .14, 0), end: Offset.zero)
                                                                .animate(t),
                                                        child: IgnorePointer(
                                                            ignoring: child.key !=
                                                                Key('guide-page-$_step'),
                                                            child: child))),
                                                child: SizedBox.expand(key: Key('guide-page-$_step'), child: _page(_step, box.maxHeight)))))),
                                if (_error != null)
                                  Text(_error!,
                                      textAlign: TextAlign.center,
                                      style: const TextStyle(
                                          color: Color(0xffffd1c8))),
                                Padding(
                                    padding: const EdgeInsets.fromLTRB(
                                        12, 10, 12, 8),
                                    child: _footer())
                              ]))))
                ]))));
  }
}

// Keep the proportions and light pass of the boot wordmark. The entire
// introduction ends after one pass, with no ticker while waiting for input.
class _Welcome extends StatelessWidget {
  const _Welcome({required this.still});
  final bool still;
  @override
  Widget build(BuildContext context) => Center(
      child: TweenAnimationBuilder<double>(
          tween: Tween(begin: still ? 1.0 : 0.0, end: 1.0),
          duration: still ? Duration.zero : const Duration(milliseconds: 1380),
          builder: (_, t, __) => Semantics(
              label: '欢迎使用 Jimi',
              child: ExcludeSemantics(
                  child: Column(mainAxisSize: MainAxisSize.min, children: [
                Flexible(
                    child: SizedBox(
                        width: 250,
                        height: 126,
                        child: CustomPaint(painter: _GuideEmblem(0, t)))),
                Opacity(
                    opacity: Curves.easeOut
                        .transform(((t - .45) / .55).clamp(0.0, 1.0)),
                    child: const Text('欢迎使用',
                        style: TextStyle(
                            fontSize: 20,
                            fontWeight: FontWeight.w400,
                            color: _muted,
                            letterSpacing: 3)))
              ])))));
}

class _GuideEmblem extends CustomPainter {
  const _GuideEmblem(this.step, [this.progress = 1]);
  final int step;
  final double progress;

  void _mark(Canvas canvas, double width) {
    canvas.save();
    canvas.scale(width / 328);
    canvas.translate(-164, -51);
    final path = Path()
      ..moveTo(71, 9)
      ..lineTo(71, 62)
      ..arcTo(const Rect.fromLTWH(9, 31, 62, 62), 0, math.pi, false)
      ..moveTo(117, 9)
      ..lineTo(117, 92)
      ..moveTo(163, 92)
      ..lineTo(163, 9)
      ..lineTo(169, 9)
      ..lineTo(218, 83)
      ..lineTo(267, 9)
      ..lineTo(273, 9)
      ..lineTo(273, 92)
      ..moveTo(319, 9)
      ..lineTo(319, 92);
    final paint = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 18
      ..strokeJoin = StrokeJoin.round
      ..strokeCap = StrokeCap.square;
    final light = (progress * 420) - 46;
    final alpha = (progress * 3).clamp(0.0, 1.0);
    canvas.drawPath(
        path,
        paint
          ..color = const Color(0xff599eea).withValues(alpha: .42 * alpha)
          ..maskFilter = const MaskFilter.blur(BlurStyle.normal, 14));
    canvas.drawPath(
        path,
        paint
          ..maskFilter = null
          ..color = Colors.white
          ..shader = LinearGradient(colors: [
            const Color(0xffdeeeff).withValues(alpha: alpha),
            Colors.white.withValues(alpha: alpha),
            const Color(0xffbad9ff).withValues(alpha: alpha)
          ]).createShader(Rect.fromLTWH(light - 75, 0, 150, 102)));
    canvas.restore();
  }

  @override
  void paint(Canvas canvas, Size size) {
    if (size.isEmpty) return;
    canvas.translate(size.width / 2, size.height / 2);
    if (step == 0) {
      _mark(canvas, math.min(size.width * .72, size.height * 2.4));
      return;
    }
    final r = size.shortestSide * .44;
    final orbit = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1;
    for (final i in [0, 1, 2]) {
      canvas.drawCircle(Offset.zero, r * (1 - i * .15),
          orbit..color = _mint.withAlpha(32 + i * 10));
    }
    canvas.drawCircle(Offset(r * .8, -r * .6), 3.5, Paint()..color = _mint);
    if (step == 3) {
      _mark(canvas, r * 1.45);
    } else {
      final icon = step == 1 ? Icons.wifi_rounded : Icons.fingerprint_rounded;
      final text = TextPainter(
          textDirection: TextDirection.ltr,
          text: TextSpan(
              text: String.fromCharCode(icon.codePoint),
              style: TextStyle(
                  fontFamily: icon.fontFamily,
                  fontSize: r * .95,
                  color: const Color(0xffcee6ff))));
      text.layout();
      text.paint(canvas, Offset(-text.width / 2, -text.height / 2));
      text.dispose();
    }
  }

  @override
  bool shouldRepaint(_GuideEmblem oldDelegate) =>
      oldDelegate.step != step || oldDelegate.progress != progress;
}
