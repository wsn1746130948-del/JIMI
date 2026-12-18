part of 'wired_ultra.dart';

class _ControlCenter extends StatefulWidget {
  const _ControlCenter(
      {super.key,
      required this.host,
      this.page,
      required this.openSettings,
      required this.settingsKey,
      required this.info,
      required this.active,
      required this.profile,
      required this.action,
      required this.error});
  final RigHost host;
  final Animation<double>? page;
  final void Function(BuildContext, String) openSettings;
  final GlobalKey settingsKey;
  final Map<String, dynamic> info;
  final bool active;
  final VoidCallback profile;
  final ValueChanged<String> action;
  final ValueChanged<String> error;

  @override
  State<_ControlCenter> createState() => _ControlCenterState();
}

class _ControlCenterState extends State<_ControlCenter>
    with WidgetsBindingObserver {
  final _readings = <String, RigControlResult>{};
  final _busy = <String>{};
  int _generation = 0;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    if (widget.active) _refresh();
  }

  @override
  void didUpdateWidget(_ControlCenter old) {
    super.didUpdateWidget(old);
    if (!old.active && widget.active) {
      _refresh();
    } else if (widget.active &&
        widget.info['camera'] == true &&
        old.info['camera'] != true &&
        !_busy.contains('torch')) {
      unawaited(_read('torch', _generation));
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed && widget.active) _refresh();
  }

  // Opening the shade must never turn on a sensor or request a permission.
  void _refresh() {
    final generation = ++_generation;
    for (final name in [
      'brightness',
      'volume',
      'rotation',
      if (widget.info['camera'] == true) 'torch'
    ]) {
      if (!_busy.contains(name)) unawaited(_read(name, generation));
    }
  }

  Future<void> _read(String name, int generation) async {
    try {
      final reading = await widget.host.control(name, 'query');
      if (mounted && generation == _generation && !_busy.contains(name)) {
        setState(() => _readings[name] = reading);
      }
    } on Exception {
      // Leave the settings shortcut available even without a level.
    }
  }

  Future<void> _set(String name, String operation, [int? value]) async {
    if (!widget.active || !_busy.add(name)) return;
    try {
      final result = await widget.host.control(name, operation, value: value);
      if (!mounted) return;
      if (result.ok) {
        _readings[name] = result;
      } else {
        widget.error(result.message);
      }
    } on Exception {
      if (mounted) widget.error('暂时无法调整');
    } finally {
      _busy.remove(name);
      if (mounted) setState(() {});
    }
  }

  Widget _more() {
    final d = widget.info;
    final items = [
      ('默认助手', 'assistantSettings', d['assistant'] == true ? 'JIMI OS' : ''),
      ('默认桌面', 'homeSettings', d['home'] == true ? 'JIMI OS' : ''),
      ('应用权限', 'permissions', ''),
      ('修改系统设置', 'writeSettings', d['writeSettings'] == true ? '已允许' : ''),
      ('自动校时', 'dateSettings', d['autoTime'] == true ? '已开启' : ''),
      ('全局侧栏', 'accessibility', d['global'] == true ? '已开启' : ''),
    ];
    return PopupMenuButton<String>(
      key: const Key('shade-more'),
      tooltip: '更多设置',
      icon: const Icon(Icons.more_horiz_rounded),
      color: const Color(0xff243145),
      position: PopupMenuPosition.under,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(22)),
      onSelected: widget.action,
      itemBuilder: (_) => [
        for (final item in items)
          PopupMenuItem(
              value: item.$2,
              child: Row(children: [
                Expanded(child: Text(item.$1)),
                if (item.$3.isNotEmpty)
                  Text(item.$3,
                      style:
                          const TextStyle(color: Colors.white60, fontSize: 13)),
              ])),
      ],
    );
  }

  static const _highlight = Color(0xffbbd9ff);
  Color _fill(bool active) => active ? _highlight : Colors.white.withAlpha(25);

  Widget _tile(String name, String title, IconData icon,
      {bool radio = false, bool shortcut = false}) {
    final enabled = switch (name) {
      'wifi' || 'bluetooth' || 'hotspot' || 'dnd' => widget.info[name] as bool?,
      'battery' => widget.info['powerSave'] as bool?,
      'torch' || 'rotation' => _readings[name]?.enabled,
      _ => null,
    };
    final on = enabled == true;
    final changing = radio && widget.info['${name}Changing'] == true;
    final network = name == 'wifi' && widget.active && on && !changing
        ? widget.info['wifiSsid']
        : null;
    final ssid =
        network is String && network.trim().isNotEmpty ? network : null;
    final compact = MediaQuery.sizeOf(context).width < 365;
    return Expanded(child: Builder(builder: (source) {
      void open() {
        switch (name) {
          case 'torch':
            _set(name, 'toggle');
          case 'rotation':
            if (enabled == null) {
              widget.openSettings(source, 'display');
            } else {
              _set(name, on ? 'off' : 'on');
            }
          case 'display' || 'sound':
            widget.openSettings(source, name);
          default:
            widget.action(name);
        }
      }

      Widget content(Color ink) {
        if (!radio) {
          final diameter = compact ? 51.0 : 59.0;
          return Padding(
              padding: EdgeInsets.symmetric(vertical: shortcut ? 9 : 2),
              child: Column(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    if (shortcut)
                      Icon(icon, color: ink, size: 23)
                    else
                      AnimatedContainer(
                          duration: _shadeDuration(context),
                          curve: Curves.easeOutCubic,
                          width: diameter,
                          height: diameter,
                          decoration: BoxDecoration(
                              shape: BoxShape.circle,
                              color: _fill(on),
                              border: Border.all(
                                  color: Colors.white.withAlpha(on ? 70 : 38),
                                  width: .8)),
                          child:
                              Icon(icon, color: ink, size: compact ? 23 : 25)),
                    SizedBox(height: shortcut ? 6 : 8),
                    FittedBox(
                        fit: BoxFit.scaleDown,
                        child: Text(title,
                            maxLines: 1,
                            style: TextStyle(
                                color: const Color(0xfff2f6ff),
                                fontSize: shortcut || compact ? 12.5 : 14,
                                height: 1.25))),
                  ]));
        }
        return ConstrainedBox(
            constraints: BoxConstraints(minHeight: compact ? 69 : 80),
            child: Padding(
                padding: EdgeInsets.symmetric(
                    horizontal: compact ? 10 : 14, vertical: 10),
                child: Row(children: [
                  Container(
                      width: compact ? 32 : 40,
                      height: compact ? 32 : 40,
                      decoration: BoxDecoration(
                          shape: BoxShape.circle, color: ink.withAlpha(24)),
                      child: Icon(icon, size: compact ? 21 : 24, color: ink)),
                  SizedBox(width: compact ? 8 : 11),
                  Expanded(
                      child: Column(
                          mainAxisSize: MainAxisSize.min,
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                        FittedBox(
                            fit: BoxFit.scaleDown,
                            child: Text(title,
                                maxLines: 1,
                                style: TextStyle(
                                    color: ink,
                                    fontSize: compact ? 14 : 16,
                                    fontWeight: FontWeight.w500,
                                    height: 1.3))),
                        if (ssid != null) ...[
                          const SizedBox(height: 3),
                          Text(ssid,
                              key: const Key('shade-wifi-ssid'),
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                  color: ink.withAlpha(207),
                                  fontSize: 12.5,
                                  height: 1.25))
                        ]
                      ])),
                  if (changing)
                    SizedBox.square(
                        dimension: 16,
                        child: MediaQuery.disableAnimationsOf(context)
                            ? Icon(Icons.sync_rounded, color: ink, size: 16)
                            : CircularProgressIndicator(
                                strokeWidth: 2, color: ink))
                  else
                    Icon(Icons.chevron_right_rounded,
                        color: ink.withAlpha(168), size: 18)
                ])));
      }

      return Semantics(
          key: ValueKey('shade-$name'),
          button: true,
          toggled: enabled,
          value: changing ? '切换中' : null,
          child: _ShadeButton(
              onTap: open,
              fill: _fill(on),
              radio: radio,
              bare: !radio && !shortcut,
              radius: radio ? 28 : 22,
              child: _animateInk(context, on, content, radio: radio)));
    }));
  }

  Widget _animateInk(
          BuildContext context, bool on, Widget Function(Color) paint,
          {bool radio = false}) =>
      TweenAnimationBuilder<Color?>(
          tween: ColorTween(end: on ? _night : const Color(0xffe7eef9)),
          duration: _shadeDuration(context),
          curve: radio ? Curves.fastOutSlowIn : Curves.easeOutCubic,
          builder: (_, ink, __) => paint(ink!));

  Widget _level(String name, String title, IconData icon, String page) =>
      Builder(
          builder: (source) => _LevelControl(
              key: ValueKey('shade-$name'),
              title: title,
              icon: icon,
              value: _readings[name]?.value,
              panel: true,
              onChanged: (v) => _set(name, 'set', v),
              onSettings: () => widget.openSettings(source, page)));

  Widget _autoBrightness() => Builder(builder: (source) {
        final automatic = _readings['brightness']?.enabled;
        return Semantics(
            button: true,
            toggled: automatic,
            child: Tooltip(
                message: '自动亮度',
                child: _ShadeButton(
                    key: const Key('shade-auto'),
                    fill: _fill(automatic == true),
                    radius: 28,
                    child: SizedBox.square(
                        dimension: 52,
                        child: _animateInk(
                            context,
                            automatic == true,
                            (ink) => Icon(Icons.brightness_auto_rounded,
                                color: ink, size: 23))),
                    onTap: () async {
                      if (automatic == null)
                        return widget.openSettings(source, 'display');
                      await _set('brightness', automatic ? 'manual' : 'auto');
                      // The Android ambient-light controller may settle after the setting changes.
                      await Future<void>.delayed(
                          const Duration(milliseconds: 850));
                      if (mounted &&
                          widget.active &&
                          !_busy.contains('brightness')) {
                        await _read('brightness', _generation);
                      }
                    })));
      });

  // Reuse the same position for pull, settle and interruption. These small
  // offsets relax as the tray lands. The controls never run an entrance timer.
  Widget _layer(double offset, double revealAfter, Widget child) {
    final page = widget.page;
    if (page == null) return child;
    final still =
        MediaQuery.disableAnimationsOf(context) || conservePower(widget.info);
    final height = MediaQuery.sizeOf(context).height;
    // Avoid inflating all switches, sliders and gesture detectors on the
    // first frame. Each group is mounted ahead of the moving lower edge.
    // Keep it alive during reversal, including a second drag before settling.
    var ready = widget.active || revealAfter == 0;
    return AnimatedBuilder(
        animation: page,
        child: RepaintBoundary(child: child),
        builder: (_, content) {
          final remaining = page.value.clamp(0.0, 1.0);
          if (!ready && (1 - remaining) * height < revealAfter) {
            return const SizedBox.shrink();
          }
          ready = true;
          if (still) return content!;
          return Transform.translate(
              offset: Offset(0, -offset * remaining * remaining),
              child: content);
        });
  }

  @override
  Widget build(BuildContext context) {
    final battery = widget.info['battery'];
    final muted = _readings['volume']?.enabled == false;
    final compact = MediaQuery.sizeOf(context).width < 365;
    const gap = SizedBox(width: 8);
    const rowGap = SizedBox(height: 8);
    return ListView(
        padding:
            EdgeInsets.fromLTRB(compact ? 14 : 20, 10, compact ? 14 : 20, 10),
        children: [
          _layer(
              24,
              0,
              Column(children: [
                Row(children: [
                  const SizedBox(width: 4),
                  const Expanded(
                      child: FittedBox(
                          fit: BoxFit.scaleDown,
                          alignment: Alignment.centerLeft,
                          child: Text('控制中心',
                              style: TextStyle(
                                  fontSize: 25,
                                  color: Color(0xffeef4ff),
                                  fontWeight: FontWeight.w500,
                                  letterSpacing: .2)))),
                  if (battery is num) ...[
                    Icon(
                        widget.info['charging'] == true
                            ? Icons.battery_charging_full_rounded
                            : Icons.battery_std_rounded,
                        size: 17,
                        color: _muted),
                    const SizedBox(width: 3),
                    Text('$battery%',
                        style: const TextStyle(
                            fontSize: 14, color: Color(0xffe1ebfa))),
                    const SizedBox(width: 6),
                  ],
                  Builder(
                      builder: (source) => IconButton(
                          key: widget.settingsKey,
                          tooltip: '系统设置',
                          onPressed: () =>
                              widget.openSettings(source, 'osSettings'),
                          icon: const Icon(Icons.settings_outlined))),
                  _more(),
                ]),
                const SizedBox(height: 20),
                Row(children: [
                  _tile('wifi', '无线网络', Icons.wifi_rounded, radio: true),
                  gap,
                  _tile('bluetooth', '蓝牙', Icons.bluetooth_rounded, radio: true)
                ]),
              ])),
          const SizedBox(height: 18),
          _layer(
              16,
              70,
              Column(children: [
                Row(children: [
                  Expanded(
                      child: _level('brightness', '亮度',
                          Icons.light_mode_rounded, 'display')),
                  gap,
                  _autoBrightness()
                ]),
                rowGap,
                _level(
                    'volume',
                    '媒体音量',
                    muted ? Icons.volume_off_rounded : Icons.volume_up_rounded,
                    'sound'),
              ])),
          const SizedBox(height: 24),
          _layer(
              10,
              188,
              Column(children: [
                Row(children: [
                  _tile(
                      'torch',
                      '手电筒',
                      _readings['torch']?.enabled == true
                          ? Icons.flashlight_on_rounded
                          : Icons.flashlight_off_outlined),
                  gap,
                  _tile('rotation', '自动旋转', Icons.screen_rotation_rounded),
                  gap,
                  _tile('dnd', '勿扰', Icons.do_not_disturb_on_outlined),
                  gap,
                  _tile('hotspot', '热点', Icons.wifi_tethering_rounded)
                ]),
                const SizedBox(height: 16),
                Row(children: [
                  _tile('battery', '电池', Icons.battery_saver_outlined),
                  gap,
                  _tile('camera', '相机', Icons.camera_alt_outlined),
                  gap,
                  _tile('display', '显示', Icons.brightness_6_outlined),
                  gap,
                  _tile('sound', '声音', Icons.music_note_rounded)
                ])
              ])),
          const SizedBox(height: 24),
          _layer(
              6,
              340,
              Column(children: [
                _EnergyStrip(
                    info: widget.info,
                    onProfile: widget.profile,
                    onPrivacy: () => widget.action('privacy')),
                if (widget.info['global'] == true) ...[
                  const SizedBox(height: 16),
                  Row(children: [
                    _tile(
                        'notifications', '通知', Icons.notifications_none_rounded,
                        shortcut: true),
                    gap,
                    _tile('quickSettings', '快捷设置',
                        Icons.dashboard_customize_outlined,
                        shortcut: true),
                    gap,
                    _tile('recents', '最近任务', Icons.view_carousel_outlined,
                        shortcut: true),
                    gap,
                    _tile('lock', '锁屏', Icons.lock_outline_rounded,
                        shortcut: true)
                  ]),
                ],
              ])),
        ]);
  }
}

Duration _shadeDuration(BuildContext context) =>
    MediaQuery.disableAnimationsOf(context)
        ? Duration.zero
        : const Duration(milliseconds: 350);

class _ShadeButton extends StatefulWidget {
  const _ShadeButton(
      {super.key,
      required this.onTap,
      required this.fill,
      required this.child,
      this.radius = 28,
      this.bare = false,
      this.radio = false});
  final VoidCallback onTap;
  final Color fill;
  final double radius;
  final bool radio, bare;
  final Widget child;

  @override
  State<_ShadeButton> createState() => _ShadeButtonState();
}

class _ShadeButtonState extends State<_ShadeButton> {
  bool _held = false;
  @override
  Widget build(BuildContext context) {
    final corner = BorderRadius.circular(widget.radius);
    final duration = _shadeDuration(context);
    final press = Material(
        color: widget.radio ? widget.fill : Colors.transparent,
        borderRadius: corner,
        animateColor: true,
        animationDuration: duration,
        child: InkWell(
            onTap: widget.onTap,
            onHighlightChanged: (v) {
              if (mounted && _held != v) setState(() => _held = v);
            },
            borderRadius: corner,
            splashFactory: duration == Duration.zero
                ? NoSplash.splashFactory
                : InkRipple.splashFactory,
            child: widget.child));
    return AnimatedScale(
        scale: _held && duration != Duration.zero ? .963 : 1,
        curve: Curves.easeOutCubic,
        duration: duration == Duration.zero
            ? duration
            : Duration(milliseconds: _held ? 90 : 190),
        child: widget.radio || widget.bare
            ? press
            : AnimatedContainer(
                duration: duration,
                curve: Curves.easeOutCubic,
                decoration:
                    BoxDecoration(color: widget.fill, borderRadius: corner),
                child: press));
  }
}

/// Drag locally, then send a single system write and display its read-back.
class _LevelControl extends StatefulWidget {
  const _LevelControl(
      {super.key,
      required this.title,
      this.panel = false,
      required this.icon,
      required this.value,
      required this.onChanged,
      required this.onSettings});
  final String title;
  final bool panel;
  final IconData icon;
  final int? value;
  final Future<void> Function(int) onChanged;
  final VoidCallback onSettings;
  @override
  State<_LevelControl> createState() => _LevelControlState();
}

enum _TrackIntent { tap, slide, ignore }

class _LevelControlState extends State<_LevelControl> {
  double? _drag;
  bool _saving = false;
  int? _finger;
  Offset _origin = Offset.zero;
  _TrackIntent _intent = _TrackIntent.ignore;

  Future<void> _commit(double value) async {
    if (_saving) return;
    if (value.round() == widget.value) {
      _discardPreview();
      return;
    }
    _saving = true;
    try {
      await widget.onChanged(value.round());
    } finally {
      if (mounted)
        setState(() {
          _drag = null;
          _saving = false;
        });
    }
  }

  void _discardPreview() {
    if (mounted && !_saving && _drag != null) setState(() => _drag = null);
  }

  // A Material slider also calls onChangeEnd for pointer cancellation. Keep
  // its semantics and keyboard actions, but only accept pointer-up on a real
  // tap or a winning horizontal drag. A vertical scroll must never persist
  // the initial touch position as brightness, media, alarm or ring volume.
  Widget _pointerTrack(BuildContext context, BoxConstraints bounds) {
    final rtl = Directionality.of(context) == TextDirection.rtl;
    final gestures = MediaQuery.gestureSettingsOf(context);
    double level(Offset point) {
      final fraction =
          (point.dx / math.max(1.0, bounds.maxWidth)).clamp(0.0, 1.0);
      return (rtl ? 1.0 - fraction : fraction) * 100;
    }

    void preview(Offset point) {
      if (!_saving && _intent == _TrackIntent.slide) {
        setState(() => _drag = level(point));
      }
    }

    return Listener(
        onPointerDown: (event) {
          if (_finger != null || _saving) {
            _intent = _TrackIntent.ignore;
            _discardPreview();
            return;
          }
          _finger = event.pointer;
          _origin = event.position;
          _intent = _TrackIntent.tap;
        },
        onPointerMove: (event) {
          // On a short page there may be no vertical scroll recognizer.
          // The horizontal recognizer can win by default when a vertical
          // movement rejects the tap. Check the first real motion ourselves.
          if (_intent != _TrackIntent.tap || event.pointer != _finger) return;
          final delta = event.position - _origin;
          if (delta.distance <= computeHitSlop(event.kind, gestures)) return;
          _intent = delta.dx.abs() > delta.dy.abs()
              ? _TrackIntent.slide
              : _TrackIntent.ignore;
        },
        onPointerUp: (event) {
          if (_finger == event.pointer) _finger = null;
        },
        onPointerCancel: (event) {
          if (_finger == event.pointer) _finger = null;
          _intent = _TrackIntent.ignore;
          _discardPreview();
        },
        child: GestureDetector(
          behavior: HitTestBehavior.opaque,
          excludeFromSemantics: true,
          onTapUp: (details) {
            if (_intent == _TrackIntent.tap) {
              unawaited(_commit(level(details.localPosition)));
            }
          },
          onHorizontalDragStart: (details) => preview(details.localPosition),
          onHorizontalDragUpdate: (details) => preview(details.localPosition),
          onHorizontalDragEnd: (_) {
            final level = _drag;
            if (_intent == _TrackIntent.slide && level != null) {
              unawaited(_commit(level));
            }
          },
          onHorizontalDragCancel: _discardPreview,
        ));
  }

  @override
  Widget build(BuildContext context) {
    final value = (_drag ?? widget.value?.toDouble() ?? 0.0).clamp(0.0, 100.0);
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final track = widget.panel
        ? Colors.white.withAlpha(30)
        : colors.surfaceContainerHighest;
    final active = widget.panel ? const Color(0xffc1dcff) : colors.primary;
    final text = widget.panel ? const Color(0xfff1f6ff) : colors.onSurface;
    final activeText = widget.panel ? _night : colors.onPrimary;
    final radius = BorderRadius.circular(30);
    final available = widget.value != null;
    Widget title(Color ink) => Padding(
        padding: const EdgeInsets.symmetric(horizontal: 15),
        child: Row(children: [
          Icon(widget.icon, color: ink, size: 22),
          const SizedBox(width: 13),
          Expanded(
              child: Align(
                  alignment: Alignment.centerLeft,
                  child: FittedBox(
                      fit: BoxFit.scaleDown,
                      child: Text(widget.title,
                          style: TextStyle(
                              color: ink,
                              fontSize: 15,
                              fontWeight: FontWeight.w500))))),
          if (_drag != null)
            Text('${value.round()}%',
                style: TextStyle(color: ink, fontWeight: FontWeight.w600)),
          if (!available)
            Icon(Icons.chevron_right_rounded, size: 20, color: ink)
        ]));
    // Paint both inks at the same coordinates. A moving clip keeps labels
    // legible even when the thumb crosses a glyph. No offscreen blend pass.
    return SizedBox(
        height: 52,
        child: ClipRRect(
            borderRadius: radius,
            child: Stack(fit: StackFit.expand, children: [
              ColoredBox(
                  color: track, child: ExcludeSemantics(child: title(text))),
              if (available) ...[
                TweenAnimationBuilder<double>(
                    duration:
                        _drag != null || MediaQuery.disableAnimationsOf(context)
                            ? Duration.zero
                            : const Duration(milliseconds: 200),
                    curve: Curves.easeOutCubic,
                    tween: Tween<double>(end: value / 100),
                    child: ExcludeSemantics(
                        child: ColoredBox(
                            color: active, child: title(activeText))),
                    builder: (_, amount, child) => ClipRRect(
                        clipper: _LevelClip(amount, Directionality.of(context)),
                        child: child)),
                MergeSemantics(
                    child: Semantics(
                        label: widget.title,
                        child: SliderTheme(
                            data: SliderTheme.of(context).copyWith(
                                trackHeight: 0,
                                overlayShape: SliderComponentShape.noOverlay,
                                thumbShape: SliderComponentShape.noThumb,
                                tickMarkShape: SliderTickMarkShape.noTickMark),
                            child: Slider(
                                padding: EdgeInsets.zero,
                                min: 0,
                                max: 100,
                                value: value,
                                onChanged: _saving
                                    ? null
                                    : (v) => setState(() => _drag = v),
                                onChangeEnd: _commit)))),
                LayoutBuilder(builder: _pointerTrack),
              ] else
                Semantics(
                    button: true,
                    label: widget.title,
                    child: Material(
                        color: Colors.transparent,
                        child: InkWell(
                            borderRadius: radius, onTap: widget.onSettings)))
            ])));
  }
}

class _LevelClip extends CustomClipper<RRect> {
  const _LevelClip(this.fraction, this.direction);
  final double fraction;
  final TextDirection direction;
  @override
  RRect getClip(Size size) {
    // The leading icon is the zero position on Android's pill-shaped slider.
    final cap = math.min(size.height, size.width);
    final width = cap + (size.width - cap) * fraction;
    final x = direction == TextDirection.rtl ? size.width - width : 0.0;
    return RRect.fromRectAndRadius(
        Rect.fromLTWH(x, 0, width, size.height), Radius.circular(cap * .5));
  }

  @override
  bool shouldReclip(_LevelClip old) =>
      old.fraction != fraction || old.direction != direction;
}
