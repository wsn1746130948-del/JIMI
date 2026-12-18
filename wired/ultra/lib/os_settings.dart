part of 'wired_ultra.dart';

// Both directions use the same geometry. Keep text at its final layout while
// the visible surface grows out of the initiating button or row.
Widget _revealSettings(BuildContext context, Animation<double> animation,
    Rect? source, Widget child) {
  if (MediaQuery.disableAnimationsOf(context)) return child;
  return AnimatedBuilder(
    animation: animation,
    child: RepaintBoundary(child: child),
    builder: (context, panel) {
      final t = const Cubic(.18, .76, .2, 1).transform(animation.value);
      final size = MediaQuery.sizeOf(context);
      final start = source ??
          Rect.fromCenter(
              center: Offset(size.width * .5, size.height * .1),
              width: 56,
              height: 56);
      final point = Alignment(
          (start.center.dx * 2 / size.width - 1).clamp(-1, 1),
          (start.center.dy * 2 / size.height - 1).clamp(-1, 1));
      return Opacity(
          opacity: (t * 2.8).clamp(0, 1),
          child: Transform.scale(
              scale: .28 + .72 * t,
              alignment: point,
              child: ClipRRect(
                  clipBehavior: t == 1 ? Clip.none : Clip.antiAlias,
                  borderRadius: BorderRadius.circular(52 * (1 - t)),
                  child: Align(alignment: point, child: panel))));
    },
  );
}

extension _SystemPanel on _SurfaceState {
  Future<void> _osSettings(
      {Rect? origin, String initial = 'osSettings'}) async {
    if (_sheetContext != null) return;
    final button = _settingsKey.currentContext;
    final start = origin ?? (button == null ? null : _bounds(button));
    String? target;
    try {
      target = await showGeneralDialog<String>(
          context: context,
          barrierLabel: '退出设置',
          barrierDismissible: true,
          barrierColor: const Color(0x73030a17),
          transitionDuration: Duration(milliseconds: _save ? 210 : 330),
          transitionBuilder: (context, animation, _, child) =>
              _revealSettings(context, animation, start, child),
          pageBuilder: (sheet, _, __) {
            _sheetContext = sheet;
            return _OsSettings(
                host: host,
                initial: initial,
                android: _androidCenter,
                chooseCenter: _switchCenter,
                profile: _profiles[_info['profile']]?.$1 ?? '普通');
          });
    } finally {
      _sheetContext = null;
    }
    if (!mounted) return;
    if (_index == 0) _controlKey.currentState?._refresh();
    if (target == null) return;
    if (target == 'style') return _personalize();
    if (target == 'profile') return _chooseProfile();
    final action = target;
    _run(() => host.action(action));
  }
}

class _OsSettings extends StatefulWidget {
  const _OsSettings(
      {required this.host,
      required this.initial,
      required this.android,
      required this.chooseCenter,
      required this.profile});
  final RigHost host;
  final String initial, profile;
  final bool android;
  final Future<bool> Function(bool) chooseCenter;
  @override
  State<_OsSettings> createState() => _OsSettingsState();
}

class _OsSettingsState extends State<_OsSettings>
    with SingleTickerProviderStateMixin, WidgetsBindingObserver {
  static const _titles = {
    'osSettings': '设置',
    'appearance': '外观',
    'display': '显示与亮度',
    'sound': '声音与触感',
    'connections': '更多连接',
    'system': '系统与应用'
  };
  static const _blue = Color(0xffa7d2ff),
      _peach = Color(0xffffc99c),
      _lilac = Color(0xffcfbdff);
  static const _fields = {
    'display': ['brightness', 'rotation', 'sleepAfter'],
    'sound': ['volume', 'ringVolume', 'alarmVolume', 'haptics', 'touchSounds']
  };
  late String _page = widget.initial;
  late bool _android = widget.android;
  late final AnimationController _step;
  Rect? _source;
  bool _showTimeout = false;
  final _values = <String, RigControlResult>{};
  final _busy = <String>{};
  int _generation = 0;
  String? _error;
  bool get _detail => _page != widget.initial;
  @override
  void initState() {
    super.initState();
    _step = AnimationController(
        vsync: this,
        duration: const Duration(milliseconds: 300),
        reverseDuration: const Duration(milliseconds: 245));
    WidgetsBinding.instance.addObserver(this);
    _readPage();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _step.dispose();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) _readPage();
  }

  void _readPage() {
    final id = ++_generation;
    for (final field in _fields[_page] ?? const <String>[]) {
      if (!_busy.contains(field)) unawaited(_read(field, id));
    }
  }

  Future<void> _read(String field, int id) async {
    try {
      final value = await widget.host.control(field, 'query');
      if (mounted && id == _generation && !_busy.contains(field))
        setState(() => _values[field] = value);
    } on Exception {
      if (mounted && id == _generation) setState(() => _values.remove(field));
    }
  }

  Future<void> _apply(String field, String operation, [int? value]) async {
    if (!_busy.add(field)) return;
    final id = _generation;
    try {
      final result = await widget.host.control(field, operation, value: value);
      if (!mounted || id != _generation) return;
      _error = result.ok ? null : result.message;
      if (result.ok) _values[field] = result;
    } on Exception {
      if (mounted && id == _generation) _error = '未能更新设置';
    } finally {
      _busy.remove(field);
      if (mounted) {
        setState(() {});
        if ((_fields[_page] ?? []).contains(field))
          unawaited(_read(field, _generation));
      }
    }
  }

  Future<void> _choose(bool android) async {
    if (_android == android || !_busy.add('center')) return;
    try {
      if (await widget.chooseCenter(android)) {
        _android = android;
        _error = null;
      } else {
        _error = '未能保存控制中心偏好';
      }
    } on Exception {
      _error = '未能保存控制中心偏好';
    } finally {
      _busy.remove('center');
      if (mounted) setState(() {});
    }
  }

  void _open(BuildContext source, String name) {
    if (!_titles.containsKey(name)) {
      Navigator.pop(context, name);
      return;
    }
    final box = source.findRenderObject()! as RenderBox;
    _source = box.localToGlobal(Offset.zero) & box.size;
    setState(() {
      _page = name;
      _error = null;
    });
    _readPage();
    _step.forward(from: 0);
  }

  Future<void> _back() async {
    if (_showTimeout) {
      setState(() => _showTimeout = false);
      return;
    }
    if (!_detail) {
      Navigator.pop(context);
      return;
    }
    if (_step.isAnimating && _step.status == AnimationStatus.reverse) return;
    await _step.reverse();
    if (mounted)
      setState(() {
        _page = widget.initial;
        _generation++;
        _error = null;
      });
  }

  Widget _group(List<Widget> rows) => Container(
      margin: const EdgeInsets.only(bottom: 16),
      decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(26),
          border: Border.all(color: Colors.white.withAlpha(30), width: .8),
          gradient: const LinearGradient(
              begin: Alignment.topLeft,
              end: Alignment.bottomRight,
              colors: [Color(0x23ffffff), Color(0x0e93bded)])),
      child: Material(
          color: Colors.transparent,
          clipBehavior: Clip.antiAlias,
          borderRadius: BorderRadius.circular(26),
          child: Column(children: [
            for (final (i, row) in rows.indexed) ...[
              if (i > 0)
                const Divider(
                    height: 1,
                    indent: 61,
                    endIndent: 18,
                    color: Colors.white10),
              row
            ]
          ])));
  Widget _row(String id, String title, IconData icon,
          {Color color = _blue,
          String? detail,
          Widget? trailing,
          VoidCallback? onTap}) =>
      Builder(
          builder: (source) => InkWell(
              key: Key('os-' + id),
              onTap: onTap ?? () => _open(source, id),
              child: Padding(
                  padding:
                      const EdgeInsets.symmetric(horizontal: 15, vertical: 11),
                  child: Row(children: [
                    Container(
                        width: 34,
                        height: 34,
                        decoration: BoxDecoration(
                            color: color.withAlpha(32),
                            borderRadius: BorderRadius.circular(12)),
                        child: Icon(icon, color: color, size: 21)),
                    const SizedBox(width: 13),
                    Expanded(
                        child: Text(title,
                            style: const TextStyle(
                                fontSize: 16, fontWeight: FontWeight.w500))),
                    if (detail != null)
                      Text(detail,
                          style: const TextStyle(fontSize: 13, color: _muted)),
                    if (trailing != null)
                      trailing
                    else
                      const Icon(Icons.chevron_right_rounded,
                          size: 20, color: Colors.white54)
                  ]))));
  Widget _level(String field, String label, IconData icon) => Padding(
      padding: const EdgeInsets.only(bottom: 12),
      child: _LevelControl(
          key: Key('os-' + field),
          icon: icon,
          title: label,
          value: _values[field]?.value,
          onChanged: (v) => _apply(field, 'set', v),
          onSettings: () => Navigator.pop(context, _page)));
  Widget _switch(String field, String label, IconData icon) {
    final active = _values[field]?.enabled;
    void change() {
      if (active == null) {
        Navigator.pop(context, _page);
        return;
      }
      unawaited(_apply(
          field,
          field == 'brightness'
              ? (active ? 'manual' : 'auto')
              : (active ? 'off' : 'on')));
    }

    return _row(field == 'brightness' ? 'auto' : field, label, icon,
        onTap: change,
        color: _mint,
        trailing: active == null
            ? null
            : Switch.adaptive(value: active, onChanged: (_) => change()));
  }

  String _timeout(int n) => n % 60 == 0 ? '${n ~/ 60} 分钟' : '$n 秒';
  Widget _sleep() {
    final seconds = _values['sleepAfter']?.value;
    return Column(children: [
      _row('sleepAfter', '自动熄屏', Icons.bedtime_outlined, color: _lilac,
          onTap: () {
        if (seconds == null) {
          Navigator.pop(context, 'display');
          return;
        }
        setState(() => _showTimeout = !_showTimeout);
      },
          detail: seconds == null ? null : _timeout(seconds),
          trailing: AnimatedRotation(
              turns: _showTimeout ? .25 : 0,
              duration: const Duration(milliseconds: 220),
              child: const Icon(Icons.chevron_right_rounded,
                  size: 20, color: Colors.white54))),
      AnimatedSize(
          alignment: Alignment.topCenter,
          duration: const Duration(milliseconds: 240),
          curve: Curves.easeOutCubic,
          child: !_showTimeout
              ? const SizedBox(width: double.infinity)
              : Padding(
                  padding:
                      const EdgeInsets.only(left: 46, right: 15, bottom: 12),
                  child: Column(children: [
                    for (final n in [15, 30, 60, 120, 300, 600])
                      ListTile(
                          key: Key('timeout-$n'),
                          title: Text(_timeout(n)),
                          dense: true,
                          trailing: n == seconds
                              ? const Icon(Icons.check_rounded, color: _mint)
                              : null,
                          onTap: () {
                            setState(() => _showTimeout = false);
                            if (seconds != n)
                              unawaited(_apply('sleepAfter', 'set', n));
                          })
                  ])))
    ]);
  }

  Widget _centerChoice(bool android) {
    final selected = android == _android;
    final color = selected ? _mint : _muted;
    return Expanded(
        child: Semantics(
            selected: selected,
            child: InkWell(
                key: Key(android ? 'center-android' : 'center-jimi'),
                onTap: () => _choose(android),
                borderRadius: BorderRadius.circular(22),
                child: AnimatedContainer(
                    duration: const Duration(milliseconds: 220),
                    padding: const EdgeInsets.symmetric(
                        vertical: 14, horizontal: 10),
                    decoration: BoxDecoration(
                        borderRadius: BorderRadius.circular(22),
                        border: Border.all(
                            color: selected ? _mint : Colors.white12,
                            width: 1.2),
                        color: selected
                            ? _mint.withAlpha(21)
                            : Colors.white.withAlpha(12)),
                    child: Column(children: [
                      Container(
                          width: 86,
                          height: 112,
                          decoration: BoxDecoration(
                              color: _night.withAlpha(150),
                              borderRadius: BorderRadius.circular(18),
                              border: Border.all(color: Colors.white24)),
                          padding: const EdgeInsets.all(9),
                          child: Column(children: [
                            Container(
                                width: 20,
                                height: 3,
                                decoration: BoxDecoration(
                                    color: color,
                                    borderRadius: BorderRadius.circular(3))),
                            const SizedBox(height: 10),
                            if (android) _mockBar(color, 10),
                            for (int i = 0; i < (android ? 3 : 1); i++)
                              Row(children: [
                                Expanded(
                                    child: _mockBar(
                                        i == 0 ? color : Colors.white24,
                                        android ? 14 : 22)),
                                const SizedBox(width: 4),
                                Expanded(
                                    child: _mockBar(
                                        Colors.white24, android ? 14 : 22))
                              ]),
                            if (!android) ...[
                              _mockBar(color.withAlpha(170), 12),
                              _mockBar(Colors.white24, 12)
                            ]
                          ])),
                      const SizedBox(height: 12),
                      Row(
                          mainAxisAlignment: MainAxisAlignment.center,
                          children: [
                            Icon(
                                selected
                                    ? Icons.check_circle_rounded
                                    : Icons.circle_outlined,
                                size: 17,
                                color: color),
                            const SizedBox(width: 5),
                            Flexible(
                                child: Text(android ? '系统原生' : 'JIMI OS',
                                    style: TextStyle(color: color)))
                          ])
                    ])))));
  }

  Widget _mockBar(Color color, double height) => Container(
      height: height,
      margin: const EdgeInsets.only(bottom: 5),
      decoration:
          BoxDecoration(color: color, borderRadius: BorderRadius.circular(9)));

  List<Widget> _content(String page) => switch (page) {
        'appearance' => [
            const Padding(
                padding: EdgeInsets.fromLTRB(6, 4, 0, 14),
                child: Text('桌面下拉控制中心',
                    style: TextStyle(fontSize: 16, color: _muted))),
            Row(children: [
              _centerChoice(false),
              const SizedBox(width: 12),
              _centerChoice(true)
            ]),
            const SizedBox(height: 22),
            _group([
              _row('style', '桌面与锁屏', Icons.wallpaper_outlined, color: _lilac),
              _row('dark', '深色主题', Icons.dark_mode_outlined)
            ])
          ],
        'display' => [
            _level('brightness', '屏幕亮度', Icons.light_mode_rounded),
            _group([
              _switch('brightness', '自动亮度', Icons.brightness_auto_outlined),
              _switch('rotation', '自动旋转', Icons.screen_rotation_rounded),
              _sleep()
            ]),
            _group([
              _row('night', '夜间护眼', Icons.nightlight_round, color: _peach),
              _row('dark', '深色主题', Icons.dark_mode_outlined),
              _row('display', '更多显示设置', Icons.display_settings_outlined,
                  onTap: () => Navigator.pop(context, 'display'))
            ])
          ],
        'sound' => [
            _level('volume', '媒体', Icons.music_note_rounded),
            _level('ringVolume', '铃声', Icons.phone_in_talk_rounded),
            _level('alarmVolume', '闹钟', Icons.alarm_rounded),
            const SizedBox(height: 8),
            _group([
              _switch('haptics', '触摸振动', Icons.vibration_rounded),
              _switch('touchSounds', '触摸提示音', Icons.touch_app_outlined)
            ]),
            _group([
              _row('dnd', '勿扰模式', Icons.do_not_disturb_on_outlined,
                  color: _lilac),
              _row('sound', '更多声音设置', Icons.tune_rounded,
                  onTap: () => Navigator.pop(context, 'sound'))
            ])
          ],
        'connections' => [
            _group([
              _row('hotspot', '热点与共享', Icons.wifi_tethering_rounded),
              _row('cast', '投屏', Icons.cast_rounded),
              _row('vpn', 'VPN', Icons.vpn_key_outlined),
              _row('nfc', 'NFC', Icons.nfc_rounded)
            ]),
            _group([
              _row('wifiNamePermission', '无线网络名称权限', Icons.location_on_outlined,
                  color: _mint)
            ])
          ],
        'system' => [
            _group([
              _row('appsSettings', '应用管理', Icons.apps_rounded),
              _row('notificationSettings', '通知管理',
                  Icons.notifications_none_rounded,
                  color: _peach),
              _row('storage', '存储空间', Icons.storage_rounded),
              _row('security', '安全', Icons.lock_outline_rounded, color: _mint)
            ]),
            _group([
              _row('assistantSettings', '默认助手', Icons.mic_none_rounded),
              _row('keyboard', '输入法', Icons.keyboard_outlined),
              _row('dateSettings', '日期和时间', Icons.schedule_rounded),
              _row('accessibility', '无障碍', Icons.accessibility_new_rounded)
            ]),
            _group([_row('settings', '全部系统设置', Icons.settings_outlined)])
          ],
        _ => [
            _group([
              _row('appearance', '外观', Icons.palette_outlined,
                  color: _lilac, detail: _android ? '系统原生' : 'JIMI OS'),
              _row('desktopChoice', '切换桌面', Icons.dashboard_customize_outlined),
              _row('recents', '最近任务', Icons.view_carousel_outlined,
                  color: _mint)
            ]),
            _group([
              _row('wifi', '无线网络', Icons.wifi_rounded),
              _row('bluetooth', '蓝牙', Icons.bluetooth_rounded),
              _row('connections', '更多连接', Icons.hub_outlined, color: _mint)
            ]),
            _group([
              _row('display', '显示与亮度', Icons.light_mode_outlined,
                  color: _peach),
              _row('sound', '声音与触感', Icons.volume_up_outlined, color: _lilac),
              _row('profile', '性能模式', Icons.bolt_rounded,
                  color: _peach, detail: widget.profile),
              _row('privacy', '隐私保护', Icons.shield_outlined, color: _mint)
            ]),
            _group([
              _row('system', '系统与应用', Icons.tune_rounded),
              _row('settings', '全部系统设置', Icons.settings_outlined)
            ])
          ]
      };
  Widget _body(String page) => DecoratedBox(
      decoration: const BoxDecoration(
          gradient: LinearGradient(
              begin: Alignment.topLeft,
              end: Alignment.bottomRight,
              colors: [Color(0xff213e60), Color(0xff101e33), Color(0xff081323)],
              stops: [0, .52, 1])),
      child: SafeArea(
          child: Center(
              child: ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 610),
                  child: Column(children: [
                    Padding(
                        padding: const EdgeInsets.fromLTRB(18, 16, 22, 16),
                        child: Row(children: [
                          IconButton.filledTonal(
                              style: IconButton.styleFrom(
                                  backgroundColor: Colors.white.withAlpha(28),
                                  foregroundColor: Colors.white),
                              key: Key(page == _page
                                  ? 'os-back'
                                  : 'os-background-back'),
                              onPressed: _back,
                              tooltip: '返回',
                              icon: const Icon(Icons.arrow_back_rounded)),
                          const SizedBox(width: 15),
                          Expanded(
                              child: Text(_titles[page]!,
                                  style: const TextStyle(
                                      fontSize: 27,
                                      fontWeight: FontWeight.w600))),
                          if (page == 'osSettings')
                            const CustomPaint(
                                size: Size.square(26), painter: RigMark())
                        ])),
                    if (_error != null && page == _page)
                      Text(_error!, style: const TextStyle(color: _peach)),
                    Expanded(
                        child: ListView(
                            key: PageStorageKey('system-' + page),
                            primary: false,
                            padding: const EdgeInsets.fromLTRB(18, 4, 18, 20),
                            children: _content(page)))
                  ])))));
  @override
  Widget build(BuildContext context) => PopScope<String>(
      canPop: !_detail && !_showTimeout,
      onPopInvokedWithResult: (popped, _) {
        if (!popped && (_detail || _showTimeout)) _back();
      },
      child: Material(
          color: _night,
          child: Stack(fit: StackFit.expand, children: [
            ExcludeSemantics(
                excluding: _detail,
                child: IgnorePointer(
                    ignoring: _detail, child: _body(widget.initial))),
            if (_detail) _revealSettings(context, _step, _source, _body(_page))
          ])));
}
