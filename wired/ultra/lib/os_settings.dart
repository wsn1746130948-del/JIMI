part of 'wired_ultra.dart';

// Animate a window crop, not the layout of every list tile. A uniform transform
// lets a circular launcher icon become a portrait window without stretching it.
// Evaluating the same curve on pop also handles back during the opening flight.
class _SettingsCrop extends CustomClipper<RRect> {
  const _SettingsCrop(this.crop);
  final RRect crop;
  @override
  RRect getClip(Size size) => crop;
  @override
  bool shouldReclip(_SettingsCrop old) => crop != old.crop;
}

Widget _revealSettings(BuildContext context, Animation<double> animation,
    Rect? source, Widget child) {
  if (MediaQuery.disableAnimationsOf(context)) return child;
  final size = MediaQuery.sizeOf(context);
  final screen = Offset.zero & size;
  if (screen.isEmpty) return child;
  final visible = source?.intersect(screen);
  final start = visible != null && !visible.isEmpty
      ? visible
      : Rect.fromCenter(
          center: Offset(size.width / 2, size.height * .1),
          width: 48,
          height: 48);
  final t = Curves.easeInOutCubicEmphasized.transform(animation.value);
  final rect = Rect.lerp(start, screen, t)!;
  final corners =
      Radius.circular(math.min(28.0, start.shortestSide * .5) * (1 - t));
  final scale =
      math.max(rect.width / screen.width, rect.height / screen.height);
  return ClipRRect(
      key: const Key('os-window'),
      clipper: _SettingsCrop(RRect.fromRectAndRadius(rect, corners)),
      clipBehavior: t == 1 ? Clip.none : Clip.antiAlias,
      child: Transform.translate(
          offset: rect.center - screen.center,
          child: Transform.scale(
              scale: scale,
              child: Opacity(
                  opacity: (t * 6).clamp(0.0, 1.0),
                  child: RepaintBoundary(child: child)))));
}

extension _SystemPanel on _SurfaceState {
  Future<void> _osSettings(
      {Rect? origin, String initial = 'osSettings'}) async {
    if (_sheetContext != null) return;
    final button = _settingsKey.currentContext;
    final start = origin ?? (button == null ? null : _bounds(button));
    final still = MediaQuery.disableAnimationsOf(context);
    final saving = conservePower(_info);
    String? target;
    try {
      // An opaque route retires the animated desktop after the reveal. Keep
      // this route on the stack when Android opens an external settings page.
      target = await Navigator.of(context).push(PageRouteBuilder<String>(
          transitionDuration: still
              ? Duration.zero
              : Duration(milliseconds: saving ? 220 : 400),
          reverseTransitionDuration: still
              ? Duration.zero
              : Duration(milliseconds: saving ? 180 : 300),
          transitionsBuilder: (context, animation, _, child) =>
              _revealSettings(context, animation, start, child),
          pageBuilder: (sheet, _, __) {
            _sheetContext = sheet;
            return _OsSettings(
                host: host,
                initial: initial,
                android: _androidCenter,
                saving: saving,
                chooseCenter: _switchCenter,
                profile: _profiles[_info['profile']]?.$1 ?? '普通');
          }));
    } finally {
      _sheetContext = null;
    }
    if (!mounted) return;
    if (_index == 0) _controlKey.currentState?._refresh();
    if (target == 'style') return _personalize();
    if (target == 'profile') return _chooseProfile();
    if (target == 'guide') return _showGuide(replay: true);
  }
}

// Match the quick settings surfaces and accent of the MIX 2 overlay.
const _lightSurface = Color(0xffdceaf9);
const _darkSurface = Color(0xff10141b);
const _lightCard = Color(0xfff9f9fc);
const _darkCard = Color(0xff1a222f);
const _lightAccent = Color(0xff19578c);
const _darkAccent = Color(0xffa7c8ff);
const _lightInk = Color(0xff101b2c);

ThemeData _settingsTheme(BuildContext context) {
  final brightness = MediaQuery.platformBrightnessOf(context);
  final dark = brightness == Brightness.dark;
  final colors = ColorScheme.fromSeed(
    seedColor: _lightAccent,
    brightness: brightness,
    contrastLevel: MediaQuery.highContrastOf(context) ? 1 : 0,
  ).copyWith(
    surface: dark ? _darkSurface : _lightSurface,
    surfaceContainer: dark ? _darkCard : _lightCard,
    onSurface: dark ? const Color(0xffe6eaf1) : _lightInk,
    primary: dark ? _darkAccent : _lightAccent,
    onPrimary: dark ? const Color(0xff062f50) : Colors.white,
    primaryContainer: dark ? const Color(0xff264b71) : const Color(0xffbbd9ff),
  );
  return ThemeData(
      useMaterial3: true,
      colorScheme: colors,
      scaffoldBackgroundColor: colors.surface);
}

class _OsSettings extends StatefulWidget {
  const _OsSettings(
      {required this.host,
      required this.initial,
      required this.android,
      required this.saving,
      required this.chooseCenter,
      required this.profile});
  final RigHost host;
  final String initial, profile;
  final bool android, saving;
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
    'dataProtection': '数据安全',
    'system': '系统与应用'
  };
  late ThemeData _theme;
  ColorScheme get _colors => _theme.colorScheme;
  bool _still = false;
  Duration _duration(int ms) =>
      _still ? Duration.zero : Duration(milliseconds: ms);

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _still = MediaQuery.disableAnimationsOf(context);
    if (_still && _draggingTitle) {
      _draggingTitle = false;
      _step.value = 1;
    }
    _theme = _settingsTheme(context);
  }

  static const _fields = {
    'display': ['brightness', 'rotation', 'sleepAfter'],
    'sound': ['volume', 'ringVolume', 'alarmVolume', 'haptics', 'touchSounds']
  };
  late String _page = widget.initial;
  late bool _android = widget.android;
  late final AnimationController _step;
  bool _draggingTitle = false;
  bool _showTimeout = false;
  final _values = <String, RigControlResult>{};
  Map<String, dynamic>? _protection;
  final _busy = <String>{};
  int _generation = 0;
  String? _error;
  bool get _detail => _page != widget.initial;
  @override
  void initState() {
    super.initState();
    _step = AnimationController(
        vsync: this,
        duration: Duration(milliseconds: widget.saving ? 205 : 335),
        reverseDuration: Duration(milliseconds: widget.saving ? 175 : 285));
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
    if (_page == 'dataProtection') {
      _protection = null;
      unawaited(_inspectProtection(id));
    }
    for (final field in _fields[_page] ?? const <String>[]) {
      if (!_busy.contains(field)) unawaited(_read(field, id));
    }
  }

  Future<void> _inspectProtection(int generation) async {
    Map<String, dynamic> info;
    try {
      info = await widget.host.snapshot(scope: 'dataProtection');
    } on Exception {
      info = const {};
    }
    if (!mounted || _generation != generation || _page != 'dataProtection')
      return;
    setState(() => _protection = info);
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

  Future<void> _external(String name) async {
    if (!_busy.add('external')) return;
    try {
      final ok = await widget.host.action(name);
      if (mounted) setState(() => _error = ok ? null : '系统暂时无法打开此项');
    } on Exception {
      if (mounted) setState(() => _error = '暂时无法打开此项');
    } finally {
      _busy.remove('external');
    }
  }

  void _open(String name) {
    if (name == 'style' || name == 'profile' || name == 'guide') {
      Navigator.pop(context, name);
    } else if (!_titles.containsKey(name)) {
      unawaited(_external(name));
    } else {
      setState(() {
        _page = name;
        _error = null;
      });
      _readPage();
      if (_still) {
        _step.value = 1;
      } else {
        _step.value = 0;
        _step.animateTo(1, curve: const Cubic(.22, .65, .19, 1));
      }
    }
  }

  Future<void> _back() async {
    if (_showTimeout) {
      setState(() => _showTimeout = false);
      return;
    }
    if (!_detail) {
      Navigator.maybePop(context);
      return;
    }
    if (_step.status == AnimationStatus.reverse) return;
    _draggingTitle = false;
    if (_still) {
      _step.value = 0;
    } else {
      try {
        await _step.animateBack(0, curve: Curves.easeOutCubic).orCancel;
      } on TickerCanceled {
        return;
      }
    }
    if (mounted) {
      setState(() {
        _page = widget.initial;
        _generation++;
        _error = null;
      });
    }
  }

  Widget _group(List<Widget> rows, {String? title}) => Padding(
      padding: const EdgeInsets.symmetric(vertical: 6, horizontal: 16),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        if (title != null)
          Padding(
              padding: const EdgeInsetsDirectional.fromSTEB(16, 6, 16, 9),
              child: Semantics(
                  header: true,
                  child: Text(title,
                      style: _theme.textTheme.labelLarge?.copyWith(
                          color: _colors.primary,
                          fontWeight: FontWeight.w500,
                          letterSpacing: 0)))),
        Material(
            color: _colors.surfaceContainer,
            borderRadius: BorderRadius.circular(24),
            clipBehavior: Clip.antiAlias,
            child: Column(children: [
              for (final (i, row) in rows.indexed) ...[
                if (i > 0)
                  Divider(
                      height: 1,
                      thickness: .5,
                      indent: 58,
                      endIndent: 16,
                      color: _colors.onSurface.withAlpha(22)),
                row,
              ]
            ]))
      ]));

  Widget _row(String id, String title, IconData icon,
          {String? detail,
          Widget? trailing,
          VoidCallback? onTap,
          bool readOnly = false,
          bool attention = false}) =>
      InkWell(
          key: Key('os-$id'),
          onTap: readOnly ? null : onTap ?? () => _open(id),
          child: ConstrainedBox(
              constraints: const BoxConstraints(minHeight: 59),
              child: Padding(
                  padding: EdgeInsetsDirectional.fromSTEB(
                      17, 8, trailing == null ? 18 : 12, 8),
                  child: Row(children: [
                    Icon(icon, color: _colors.onSurfaceVariant, size: 23),
                    const SizedBox(width: 18),
                    Expanded(
                        child: Wrap(
                            alignment: WrapAlignment.spaceBetween,
                            crossAxisAlignment: WrapCrossAlignment.center,
                            spacing: 12,
                            children: [
                          Text(title,
                              style: _theme.textTheme.titleMedium?.copyWith(
                                  fontSize: 17,
                                  fontWeight: FontWeight.w400,
                                  letterSpacing: 0)),
                          if (detail != null)
                            Text(detail,
                                style: _theme.textTheme.bodyMedium?.copyWith(
                                    color: attention
                                        ? _colors.error
                                        : _colors.onSurfaceVariant,
                                    letterSpacing: 0)),
                        ])),
                    if (trailing != null) ...[
                      const SizedBox(width: 8),
                      trailing
                    ],
                  ]))));

  Widget _level(String field, String label, IconData icon) => Padding(
      padding: const EdgeInsets.fromLTRB(20, 0, 20, 12),
      child: _LevelControl(
          key: Key('os-' + field),
          title: label,
          icon: icon,
          value: _values[field]?.value,
          onChanged: (v) => _apply(field, 'set', v),
          onSettings: () => _external(_page)));
  Widget _switch(String field, String label, IconData icon) {
    final active = _values[field]?.enabled;
    void change() {
      if (active == null) {
        unawaited(_external(_page));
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
        trailing: active == null
            ? null
            : Switch.adaptive(value: active, onChanged: (_) => change()));
  }

  String _timeout(int n) => n % 60 == 0 ? '${n ~/ 60} 分钟' : '$n 秒';
  Widget _sleep() {
    final seconds = _values['sleepAfter']?.value;
    return Column(children: [
      _row('sleepAfter', '自动熄屏', Icons.screen_lock_portrait_outlined,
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
              duration: _duration(220),
              child: Icon(Icons.chevron_right_rounded,
                  size: 20, color: _colors.onSurfaceVariant))),
      AnimatedSize(
          alignment: Alignment.topCenter,
          duration: _duration(240),
          curve: Curves.easeOutCubic,
          child: !_showTimeout
              ? const SizedBox(width: double.infinity)
              : Padding(
                  padding: const EdgeInsetsDirectional.only(
                      start: 56, end: 15, bottom: 12),
                  child: Column(children: [
                    for (final n in [15, 30, 60, 120, 300, 600])
                      ListTile(
                          key: Key('timeout-$n'),
                          title: Text(_timeout(n)),
                          dense: true,
                          trailing: n == seconds
                              ? Icon(Icons.check_rounded,
                                  color: _colors.primary)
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
    final color = selected ? _colors.onPrimary : _colors.onSurfaceVariant;
    return Expanded(
        child: Semantics(
            selected: selected,
            button: true,
            child: Material(
                color: selected ? _colors.primary : _colors.surfaceContainer,
                animationDuration: _duration(200),
                borderRadius: BorderRadius.circular(24),
                clipBehavior: Clip.antiAlias,
                child: InkWell(
                    key: Key(android ? 'center-android' : 'center-jimi'),
                    onTap: () => _choose(android),
                    child: Padding(
                        padding: const EdgeInsets.symmetric(
                            vertical: 18, horizontal: 8),
                        child: Column(children: [
                          ExcludeSemantics(
                              child: _miniature(
                                  android,
                                  selected
                                      ? _colors.primary
                                      : _colors.onSurfaceVariant)),
                          const SizedBox(height: 14),
                          Row(
                              mainAxisAlignment: MainAxisAlignment.center,
                              children: [
                                Icon(
                                    selected
                                        ? Icons.check_circle_rounded
                                        : Icons.circle_outlined,
                                    size: 19,
                                    color: color),
                                const SizedBox(width: 7),
                                Flexible(
                                    child: Text(android ? '系统原生' : 'Jimi',
                                        style: _theme.textTheme.labelLarge
                                            ?.copyWith(color: color))),
                              ])
                        ]))))));
  }

  // A schematic of each panel rather than a captured notification or setting.
  Widget _miniature(bool android, Color ink) {
    final idle = ink.withAlpha(38);
    Widget bar(Color color, double height) => Container(
        height: height,
        decoration: BoxDecoration(
            color: color, borderRadius: BorderRadius.circular(9)));
    Widget pair(bool first) => Row(children: [
          Expanded(child: bar(first ? ink : idle, android ? 13 : 19)),
          const SizedBox(width: 4),
          Expanded(child: bar(idle, android ? 13 : 19))
        ]);
    return Container(
        width: 86,
        height: 120,
        decoration: BoxDecoration(
            color: _colors.surface, borderRadius: BorderRadius.circular(18)),
        padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 10),
        child: Column(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              SizedBox(width: 20, child: bar(ink, 3)),
              if (android) bar(ink.withAlpha(92), 10),
              pair(true),
              if (android) ...[
                pair(false),
                pair(false)
              ] else ...[
                bar(ink.withAlpha(120), 11),
                bar(idle, 11),
                Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      for (int i = 0; i < 4; i++)
                        SizedBox(width: 12, child: bar(i == 1 ? ink : idle, 12))
                    ]),
              ],
              bar(idle, 10),
            ]));
  }

  List<Widget> _dataProtection() {
    final data = _protection;
    final unknown = data == null ? '…' : '无法确认';
    final locked = data?['credential'];
    final disk = data?['disk'];
    final patch = data?['patch'];
    final key = data?['key'];
    final tasks = data?['tasks'];
    return [
      if (data != null && data.isEmpty)
        Center(
            child: TextButton.icon(
                key: const Key('security-retry'),
                icon: const Icon(Icons.refresh_rounded),
                onPressed: () => setState(_readPage),
                label: const Text('重新检查'))),
      _group([
        _row(
            'security',
            '屏幕锁定',
            locked == true
                ? Icons.lock_outline_rounded
                : Icons.lock_open_rounded,
            detail: locked == true
                ? '已设置'
                : locked == false
                    ? '未设置'
                    : unknown,
            attention: locked == false),
        _row('disk', '设备加密', Icons.phonelink_lock_rounded,
            readOnly: true,
            detail: switch (disk) {
              'perUser' => '按用户加密',
              'active' => '已启用',
              'off' => '未启用',
              _ => unknown
            },
            attention: disk == 'off'),
        _row('patch', '安全补丁', Icons.security_update_good_rounded,
            readOnly: true,
            detail: patch is String && patch.isNotEmpty ? patch : unknown)
      ], title: '设备'),
      _group([
        _row('localTasks', '本机待办', Icons.checklist_rounded,
            readOnly: true,
            detail: switch (tasks) {
              'legacy' => '下次保存时加密',
              'empty' => '写入时加密',
              'sealed' => '已加密',
              _ => unknown
            }),
        _row('localKey', '待办密钥', Icons.key_rounded,
            readOnly: true,
            attention: key == 'unavailable',
            detail: switch (key) {
              'tee' => '可信执行环境',
              'hardware' => '硬件保护',
              'strongbox' => 'StrongBox',
              'software' => '软件保护',
              'unavailable' => '暂不可用',
              _ => unknown
            }),
        _row('accessibility', '屏幕操作', Icons.touch_app_outlined,
            detail: switch (data?['screen']) {
              true => '服务已连接',
              false => '未连接',
              _ => unknown
            })
      ], title: 'Jimi'),
      _group([
        _row('permissionManager', '权限管理', Icons.tune_rounded),
        _row('androidPrivacy', '系统隐私设置', Icons.privacy_tip_outlined)
      ], title: '应用权限')
    ];
  }

  List<Widget> _content(String page) => switch (page) {
        'dataProtection' => _dataProtection(),
        'appearance' => [
            Padding(
                padding: const EdgeInsets.fromLTRB(24, 4, 0, 14),
                child: Text('桌面下拉控制中心',
                    style: _theme.textTheme.titleMedium
                        ?.copyWith(color: _colors.primary))),
            Padding(
                padding: const EdgeInsets.symmetric(horizontal: 18),
                child: Row(children: [
                  _centerChoice(true),
                  const SizedBox(width: 12),
                  _centerChoice(false)
                ])),
            const SizedBox(height: 22),
            _group([
              _row('style', '桌面与锁屏', Icons.wallpaper_outlined),
              _row('dark', '深色主题', Icons.dark_mode_outlined)
            ])
          ],
        'display' => [
            _level('brightness', '屏幕亮度', Icons.light_mode_rounded),
            _group([
              _switch('brightness', '自动亮度', Icons.brightness_auto_outlined),
              _switch('rotation', '自动旋转', Icons.screen_rotation_rounded),
              _sleep()
            ], title: '屏幕'),
            _group([
              _row('night', '夜间护眼', Icons.nightlight_round),
              _row('dark', '深色主题', Icons.dark_mode_outlined),
              _row('display', '更多显示设置', Icons.display_settings_outlined,
                  onTap: () => _external('display'))
            ], title: '颜色和外观')
          ],
        'sound' => [
            _level('volume', '媒体', Icons.music_note_rounded),
            _level('ringVolume', '铃声', Icons.phone_in_talk_rounded),
            _level('alarmVolume', '闹钟', Icons.alarm_rounded),
            _group([
              _switch('haptics', '触摸振动', Icons.vibration_rounded),
              _switch('touchSounds', '触摸提示音', Icons.touch_app_outlined)
            ], title: '触摸反馈'),
            _group([
              _row('dnd', '勿扰模式', Icons.do_not_disturb_on_outlined),
              _row('sound', '更多声音设置', Icons.tune_rounded,
                  onTap: () => _external('sound'))
            ], title: '其他声音设置')
          ],
        'connections' => [
            _group([
              _row('hotspot', '热点与共享', Icons.wifi_tethering_rounded),
              _row('cast', '投屏', Icons.cast_rounded),
              _row('vpn', 'VPN', Icons.vpn_key_outlined),
              _row('nfc', 'NFC', Icons.nfc_rounded)
            ], title: '网络和设备'),
            _group([
              _row('wifiNamePermission', '无线网络名称权限', Icons.location_on_outlined)
            ], title: '权限')
          ],
        'system' => [
            _group([
              _row('appsSettings', '应用管理', Icons.apps_rounded),
              _row('notificationSettings', '通知管理',
                  Icons.notifications_none_rounded),
              _row('storage', '存储空间', Icons.storage_rounded),
              _row('security', '安全', Icons.lock_outline_rounded)
            ], title: '应用与安全'),
            _group([
              _row('assistantSettings', '默认助手', Icons.mic_none_rounded),
              _row('keyboard', '输入法', Icons.keyboard_outlined),
              _row('dateSettings', '日期和时间', Icons.schedule_rounded),
              _row('accessibility', '无障碍', Icons.accessibility_new_rounded)
            ], title: '常用设置'),
            _group([_row('settings', '全部系统设置', Icons.settings_outlined)])
          ],
        _ => [
            _group([
              _row('appearance', '外观', Icons.palette_outlined),
              _row('desktopChoice', '切换桌面', Icons.dashboard_customize_outlined),
              _row('recents', '最近任务', Icons.view_carousel_outlined)
            ], title: '桌面'),
            _group([
              _row('wifi', '无线网络', Icons.wifi_rounded),
              _row('bluetooth', '蓝牙', Icons.bluetooth_rounded),
              _row('connections', '更多连接', Icons.hub_outlined)
            ], title: '连接'),
            _group([
              _row('display', '显示与亮度', Icons.light_mode_outlined),
              _row('sound', '声音与触感', Icons.volume_up_outlined),
              _row('profile', '性能模式', Icons.bolt_rounded,
                  detail: widget.profile),
              _row('dataProtection', '数据安全', Icons.lock_outline_rounded),
              _row('privacy', '隐私保护', Icons.shield_outlined)
            ], title: '设备'),
            _group([
              _row('system', '系统与应用', Icons.tune_rounded),
              _row('guide', '使用指南', Icons.explore_outlined),
              _row('settings', '全部系统设置', Icons.settings_outlined)
            ], title: '系统')
          ]
      };
  Widget _body(String page) {
    final bottom = math.max(24.0, MediaQuery.paddingOf(context).bottom);
    final current = page == _page;
    return Material(
        color: _colors.surface,
        child: Align(
            alignment: Alignment.topCenter,
            child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 660),
                child: CustomScrollView(
                    key: PageStorageKey('system-' + page),
                    primary: false,
                    slivers: [
                      SliverAppBar.large(
                        leading: IconButton(
                            key:
                                Key(current ? 'os-back' : 'os-background-back'),
                            tooltip: '返回',
                            onPressed: _back,
                            icon: const Icon(Icons.arrow_back_rounded)),
                        centerTitle: false,
                        title: Text(_titles[page]!,
                            overflow: TextOverflow.ellipsis, maxLines: 1),
                        backgroundColor: _colors.surface,
                        foregroundColor: _colors.onSurface,
                        surfaceTintColor: _colors.primary,
                        scrolledUnderElevation: 2,
                        expandedHeight:
                            MediaQuery.sizeOf(context).height < 630 ? 124 : 148,
                      ),
                      if (_error != null && current)
                        SliverToBoxAdapter(
                            child: Padding(
                                padding:
                                    const EdgeInsets.fromLTRB(24, 4, 24, 10),
                                child: Text(_error!,
                                    style: TextStyle(color: _colors.error)))),
                      SliverPadding(
                          padding: EdgeInsets.only(bottom: bottom),
                          sliver: SliverList.list(children: _content(page)))
                    ]))));
  }

  // Only the unused toolbar space owns this gesture. Leave the Android edge,
  // arrow, status bar, scroll view and sliders to their own recognizers.
  Widget _titleDrag() {
    final sign = Directionality.of(context) == TextDirection.rtl ? -1.0 : 1.0;
    final width = math.max(1.0, MediaQuery.sizeOf(context).width);
    void restore() {
      if (!_draggingTitle) return;
      _draggingTitle = false;
      _step.animateTo(1, curve: Curves.easeOutCubic);
    }

    return PositionedDirectional(
        start: 64,
        end: 24,
        top: MediaQuery.paddingOf(context).top,
        height: kToolbarHeight,
        child: Listener(
            onPointerCancel: (_) => restore(),
            child: GestureDetector(
              key: const Key('os-pull-back'),
              dragStartBehavior: DragStartBehavior.down,
              excludeFromSemantics: true,
              // Keep the cancel listener in the hit path on empty toolbar space.
              behavior: HitTestBehavior.opaque,
              onHorizontalDragStart: (_) {
                if (_step.isCompleted) _draggingTitle = true;
              },
              onHorizontalDragUpdate: (d) {
                if (_draggingTitle) {
                  _step.value -= sign * d.delta.dx / width;
                }
              },
              onHorizontalDragCancel: restore,
              onHorizontalDragEnd: (d) {
                if (!_draggingTitle) return;
                final speed = sign * (d.primaryVelocity ?? 0);
                if (speed > 520 || (speed >= -410 && _step.value < .66)) {
                  unawaited(_back());
                } else {
                  restore();
                }
              },
            )));
  }

  // Keep both text layers opaque. The leading edge reveals the parent in
  // place, with a small parallax and a gradient instead of a blurred shadow.
  Widget _axis(String page, {required bool incoming}) {
    final sign = Directionality.of(context) == TextDirection.rtl ? -1.0 : 1.0;
    final width = MediaQuery.sizeOf(context).width;
    final density = MediaQuery.devicePixelRatioOf(context);
    final surface = RepaintBoundary(
        key: Key(incoming ? 'os-detail-surface' : 'os-root-surface'),
        child: _body(page));
    return AnimatedBuilder(
        animation: _step,
        child: !incoming || widget.saving || _still
            ? surface
            : Stack(fit: StackFit.expand, clipBehavior: Clip.none, children: [
                const PositionedDirectional(
                    key: Key('os-detail-edge'),
                    top: 0,
                    bottom: 0,
                    start: -18,
                    width: 18,
                    child: DecoratedBox(
                        decoration: BoxDecoration(
                            gradient: LinearGradient(
                                begin: AlignmentDirectional.centerStart,
                                end: AlignmentDirectional.centerEnd,
                                colors: [
                          Color(0x0012243b),
                          Color(0x2412243b)
                        ])))),
                surface,
              ]),
        builder: (context, child) {
          final t = _step.value;
          final rootOffset = widget.saving ? 0.0 : -.24 * t;
          final x = (incoming ? 1 - t : rootOffset) * width * sign;
          return Offstage(
              offstage: !incoming && t == 1,
              child: Transform.translate(
                  offset: Offset((x * density).round() / density, 0),
                  child: IgnorePointer(
                      ignoring: incoming && t < 1, child: child)));
        });
  }

  @override
  Widget build(BuildContext context) => PopScope<String>(
      canPop: !_detail && !_showTimeout,
      onPopInvokedWithResult: (popped, _) {
        if (!popped && (_detail || _showTimeout)) _back();
      },
      child: Theme(
          data: _theme,
          child: JimiSystemBars(
              backgroundBrightness: _theme.brightness,
              transparentNavigation: true,
              child: ColoredBox(
                  color: _colors.surface,
                  child: Stack(fit: StackFit.expand, children: [
                    ExcludeSemantics(
                        excluding: _detail,
                        child: IgnorePointer(
                            ignoring: _detail,
                            child: _axis(widget.initial, incoming: false))),
                    if (_detail) _axis(_page, incoming: true),
                    if (_detail && !_showTimeout && !_still) _titleDrag(),
                  ])))));
}
