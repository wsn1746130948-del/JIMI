part of 'wired_ultra.dart';

class _ControlCenter extends StatefulWidget {
  const _ControlCenter(
      {super.key,
      required this.host,
      required this.settingsKey,
      required this.info,
      required this.active,
      required this.profile,
      required this.action,
      required this.error});
  final RigHost host;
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
  static const _fade = Duration(milliseconds: 160);
  Color _fill(bool active) => active ? _highlight : Colors.white.withAlpha(25);

  Widget _link(IconData icon, String title, String name) {
    final enabled = widget.info[name] as bool?;
    final on = enabled == true;
    final changing = widget.info['${name}Changing'] == true;
    final network = name == 'wifi' && widget.active && on && !changing
        ? widget.info['wifiSsid']
        : null;
    final ssid =
        network is String && network.trim().isNotEmpty ? network : null;
    final ink = on ? _night : Colors.white;
    final corners = BorderRadius.circular(24);
    final label = FittedBox(
        fit: BoxFit.scaleDown,
        alignment: Alignment.centerLeft,
        child: Text(title,
            style: TextStyle(
                color: ink, fontSize: 16, fontWeight: FontWeight.w500)));
    return Expanded(
        child: Semantics(
            key: ValueKey('shade-$name'),
            button: true,
            toggled: enabled,
            value: changing ? '切换中' : null,
            child: Material(
                color: _fill(on),
                animateColor: true,
                animationDuration: _fade,
                borderRadius: corners,
                child: InkWell(
                    onTap: () => widget.action(name),
                    borderRadius: corners,
                    child: Padding(
                        padding: ssid == null
                            ? const EdgeInsets.symmetric(
                                horizontal: 16, vertical: 22)
                            : const EdgeInsets.symmetric(
                                horizontal: 12, vertical: 15),
                        child: Row(children: [
                          Icon(icon, color: ink, size: 26),
                          SizedBox(width: ssid == null ? 10 : 8),
                          Expanded(
                              child: ssid == null
                                  ? label
                                  : Column(
                                      mainAxisSize: MainAxisSize.min,
                                      crossAxisAlignment:
                                          CrossAxisAlignment.start,
                                      children: [
                                          label,
                                          Text(ssid,
                                              key: const Key('shade-wifi-ssid'),
                                              maxLines: 1,
                                              overflow: TextOverflow.ellipsis,
                                              style: TextStyle(
                                                  color: ink.withAlpha(190),
                                                  fontSize: 13)),
                                        ])),
                          if (changing)
                            const SizedBox.square(
                                dimension: 18,
                                child: CircularProgressIndicator(
                                    strokeWidth: 2, color: Colors.white70))
                          else
                            Icon(Icons.chevron_right_rounded,
                                color: on ? _night : Colors.white54, size: 18)
                        ]))))));
  }

  Widget _button(IconData icon, String title, String name) {
    // Camera, display and sound open destinations, not binary switches.
    final enabled = switch (name) {
      'battery' => widget.info['powerSave'] as bool?,
      'hotspot' || 'dnd' => widget.info[name] as bool?,
      _ => _readings[name]?.enabled,
    };
    final on = enabled == true;
    return Expanded(
        child: Semantics(
            button: true,
            toggled: enabled,
            child: InkWell(
                key: ValueKey('shade-$name'),
                borderRadius: BorderRadius.circular(20),
                onTap: () {
                  if (name == 'torch') {
                    _set(name, 'toggle');
                  } else if (name == 'rotation') {
                    if (_readings[name]?.enabled == null) {
                      widget.action('display');
                    } else {
                      _set(name, on ? 'off' : 'on');
                    }
                  } else {
                    widget.action(name);
                  }
                },
                child: Column(children: [
                  AnimatedContainer(
                      duration: _fade,
                      width: 57,
                      height: 57,
                      decoration: BoxDecoration(
                          shape: BoxShape.circle, color: _fill(on)),
                      child: Icon(icon,
                          size: 25, color: on ? _night : Colors.white)),
                  const SizedBox(height: 7),
                  Text(title,
                      style: const TextStyle(
                          fontSize: 13, color: Color(0xffdee6f2)),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis),
                ]))));
  }

  Widget _level(String name, String title, IconData icon, String page) {
    final data = _readings[name];
    return _LevelControl(
      key: ValueKey('shade-$name'),
      title: title,
      icon: icon,
      value: data?.value,
      onChanged: (v) => _set(name, 'set', v),
      onSettings: () => widget.action(page),
    );
  }

  @override
  Widget build(BuildContext context) {
    final battery = widget.info['battery'];
    final muted = _readings['volume']?.enabled == false;
    return ListView(
      padding: const EdgeInsets.fromLTRB(22, 12, 22, 16),
      children: [
        Row(children: [
          const Expanded(
              child: FittedBox(
                  fit: BoxFit.scaleDown,
                  alignment: Alignment.centerLeft,
                  child: Text('控制中心',
                      style: TextStyle(
                          fontSize: 27, fontWeight: FontWeight.w500)))),
          if (battery is num) ...[
            Icon(
                widget.info['charging'] == true
                    ? Icons.battery_charging_full_rounded
                    : Icons.battery_std_rounded,
                size: 18),
            const SizedBox(width: 3),
            Text('$battery%', style: const TextStyle(fontSize: 14)),
            const SizedBox(width: 6),
          ],
          IconButton(
              key: widget.settingsKey,
              tooltip: '系统设置',
              onPressed: () => widget.action('osSettings'),
              icon: const Icon(Icons.settings_outlined)),
          _more(),
        ]),
        const SizedBox(height: 27),
        Row(children: [
          _link(Icons.wifi_rounded, '无线网络', 'wifi'),
          const SizedBox(width: 12),
          _link(Icons.bluetooth_rounded, '蓝牙', 'bluetooth'),
        ]),
        const SizedBox(height: 23),
        Row(children: [
          Expanded(
              child: _level(
                  'brightness', '亮度', Icons.light_mode_rounded, 'display')),
          const SizedBox(width: 12),
          IconButton.filled(
            key: const Key('shade-auto'),
            tooltip: '自动亮度',
            icon: const Icon(Icons.brightness_auto_rounded),
            isSelected: _readings['brightness']?.enabled == true,
            style: IconButton.styleFrom(
                fixedSize: const Size.square(56),
                backgroundColor: _readings['brightness']?.enabled == true
                    ? _highlight
                    : Colors.white.withAlpha(28),
                foregroundColor: _readings['brightness']?.enabled == true
                    ? _night
                    : Colors.white),
            onPressed: () async {
              final automatic = _readings['brightness']?.enabled;
              if (automatic == null) return widget.action('display');
              await _set('brightness', automatic ? 'manual' : 'auto');
              // Ambient light adaptation can follow the system setting asynchronously.
              await Future<void>.delayed(const Duration(milliseconds: 850));
              if (mounted && widget.active && !_busy.contains('brightness')) {
                await _read('brightness', _generation);
              }
            },
          ),
        ]),
        const SizedBox(height: 12),
        _level(
            'volume',
            '媒体音量',
            muted ? Icons.volume_off_rounded : Icons.volume_up_rounded,
            'sound'),
        const SizedBox(height: 32),
        Row(children: [
          _button(Icons.flashlight_on_rounded, '手电筒', 'torch'),
          _button(Icons.screen_rotation_rounded, '自动旋转', 'rotation'),
          _button(Icons.wifi_tethering_rounded, '热点', 'hotspot'),
          _button(Icons.camera_alt_outlined, '相机', 'camera'),
        ]),
        const SizedBox(height: 23),
        Row(children: [
          _button(Icons.do_not_disturb_on_outlined, '勿扰', 'dnd'),
          _button(Icons.battery_saver_outlined, '电池', 'battery'),
          _button(Icons.brightness_6_outlined, '显示', 'display'),
          _button(Icons.music_note_rounded, '声音', 'sound'),
        ]),
        const SizedBox(height: 25),
        _EnergyStrip(
            info: widget.info,
            onProfile: widget.profile,
            onPrivacy: () => widget.action('privacy')),
        if (widget.info['global'] == true) ...[
          const SizedBox(height: 23),
          Row(children: [
            _button(Icons.notifications_none_rounded, '通知', 'notifications'),
            _button(
                Icons.dashboard_customize_outlined, '快捷设置', 'quickSettings'),
            _button(Icons.view_carousel_outlined, '最近任务', 'recents'),
            _button(Icons.lock_outline_rounded, '锁屏', 'lock'),
          ]),
        ],
      ],
    );
  }
}

/// Drag locally, then send a single system write and display its read-back.
class _LevelControl extends StatefulWidget {
  const _LevelControl(
      {super.key,
      required this.title,
      required this.icon,
      required this.value,
      required this.onChanged,
      required this.onSettings});
  final String title;
  final IconData icon;
  final int? value;
  final Future<void> Function(int) onChanged;
  final VoidCallback onSettings;
  @override
  State<_LevelControl> createState() => _LevelControlState();
}

class _LevelControlState extends State<_LevelControl> {
  double? _drag;
  bool _saving = false;

  Future<void> _commit(double value) async {
    if (_saving) return;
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

  @override
  Widget build(BuildContext context) {
    final value = (_drag ?? widget.value?.toDouble() ?? 0.0).clamp(0.0, 100.0);
    return ClipRRect(
        borderRadius: BorderRadius.circular(30),
        child: SizedBox(
            height: 56,
            child: Stack(fit: StackFit.expand, children: [
              ColoredBox(color: Colors.white.withAlpha(28)),
              FractionallySizedBox(
                  alignment: Alignment.centerLeft,
                  widthFactor: value / 100,
                  child: const ColoredBox(color: Color(0xff47658b))),
              Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 19),
                  child: Row(children: [
                    Icon(widget.icon, size: 24),
                    const SizedBox(width: 13),
                    Expanded(
                        child: Text(widget.title,
                            style: const TextStyle(fontSize: 15))),
                    if (_drag != null) Text('${value.round()}%'),
                    if (widget.value == null)
                      const Icon(Icons.chevron_right_rounded, size: 20),
                  ])),
              if (widget.value != null)
                Semantics(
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
                          onChanged:
                              _saving ? null : (v) => setState(() => _drag = v),
                          onChangeEnd: _commit,
                        )))
              else
                GestureDetector(
                    behavior: HitTestBehavior.opaque, onTap: widget.onSettings),
            ])));
  }
}
