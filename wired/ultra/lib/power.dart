part of 'wired_ultra.dart';

const _profiles = <String, (String, IconData, String, Color)>{
  'ultra': (
    '超级省电',
    Icons.battery_1_bar_rounded,
    '极简桌面，保留电话、短信、时钟和设置',
    Color(0xffb3c4d7)
  ),
  'save': ('省电', Icons.eco_outlined, '限制主频，减轻玻璃折射和角色动效', Color(0xff98ebbe)),
  'normal': ('普通', Icons.tune_rounded, '由系统按负载调节，保留完整动效', Color(0xffbbd9ff)),
  'performance': (
    '性能',
    Icons.speed_rounded,
    '优先为前台任务分配空闲核心',
    Color(0xffc6b9ff)
  ),
  'boost': (
    'Boost',
    Icons.bolt_rounded,
    '八核最高频率请求，温度或供电异常时退出',
    Color(0xffffc792)
  ),
};

String _policyText(Map<String, dynamic> info) => switch (info['policy']) {
      'pending' => '正在切换',
      'running' => '内核调度生效中',
      'local' => '仅桌面节能',
      'hot' => '温度保护已触发',
      'low' => '电池保护已触发',
      'restore' => '未确认频率恢复，请重启',
      'error' => '调度未生效',
      _ => '',
    };

class _EnergyStrip extends StatelessWidget {
  const _EnergyStrip(
      {required this.info, required this.onProfile, required this.onPrivacy});
  final Map<String, dynamic> info;
  final VoidCallback onProfile, onPrivacy;

  @override
  Widget build(BuildContext context) {
    final profile = _profiles[info['profile']] ?? _profiles['normal']!;
    final note = _policyText(info);
    Widget entry(String key, IconData icon, Color color, String title,
        String detail, VoidCallback action) {
      return Expanded(
          child: InkWell(
              key: Key(key),
              borderRadius: BorderRadius.circular(24),
              onTap: action,
              child: Padding(
                  padding:
                      const EdgeInsets.symmetric(horizontal: 13, vertical: 15),
                  child: Row(children: [
                    Icon(icon, size: 24, color: color),
                    const SizedBox(width: 10),
                    Expanded(
                        child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                          FittedBox(
                              fit: BoxFit.scaleDown,
                              child: Text(title,
                                  style: const TextStyle(
                                      fontSize: 15,
                                      fontWeight: FontWeight.w600))),
                          const SizedBox(height: 3),
                          FittedBox(
                              fit: BoxFit.scaleDown,
                              child: Text(detail,
                                  style:
                                      TextStyle(fontSize: 12, color: color))),
                        ])),
                    const Icon(Icons.chevron_right_rounded,
                        size: 16, color: Colors.white54),
                  ]))));
    }

    return DecoratedBox(
        decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(26),
            border: Border.all(color: Colors.white.withAlpha(38)),
            gradient: LinearGradient(
                begin: Alignment.topLeft,
                end: Alignment.bottomRight,
                colors: [
                  profile.$4.withAlpha(41),
                  const Color(0x13ffffff),
                  const Color(0x1b9abfea)
                ])),
        child: Material(
            color: Colors.transparent,
            child: Row(children: [
              entry(
                  'shade-profile',
                  profile.$2,
                  profile.$4,
                  '性能模式',
                  note.isEmpty || info['policy'] == 'running'
                      ? profile.$1
                      : note,
                  onProfile),
              Container(width: 1, height: 30, color: Colors.white12),
              entry('shade-privacy', Icons.shield_outlined, _mint, '隐私保护',
                  '通讯录', onPrivacy),
            ])));
  }
}

extension _PowerPanel on _SurfaceState {
  Future<void> _osSettings() async {
    if (_sheetContext != null) return;
    String? chosen;
    try {
      chosen = await showModalBottomSheet<String>(
          context: context,
          useSafeArea: true,
          isScrollControlled: true,
          backgroundColor: Colors.transparent,
          elevation: 0,
          builder: (sheet) {
            _sheetContext = sheet;
            return Container(
                constraints: BoxConstraints(
                    maxHeight: MediaQuery.sizeOf(sheet).height * .88,
                    maxWidth: 590),
                decoration: BoxDecoration(
                    borderRadius:
                        const BorderRadius.vertical(top: Radius.circular(34)),
                    border: Border.all(color: Colors.white24, width: .6),
                    gradient: const LinearGradient(
                        begin: Alignment.topLeft,
                        end: Alignment.bottomRight,
                        colors: [
                          Color(0xf22a415d),
                          Color(0xf6101929),
                          Color(0xf4192a40)
                        ])),
                child: SafeArea(
                    top: false,
                    child: Column(mainAxisSize: MainAxisSize.min, children: [
                      Padding(
                          padding: const EdgeInsets.fromLTRB(25, 16, 14, 8),
                          child: Row(children: [
                            const CustomPaint(
                                size: Size.square(26), painter: RigMark()),
                            const SizedBox(width: 12),
                            const Expanded(
                                child: Text('JIMI OS',
                                    style: TextStyle(
                                        fontSize: 24,
                                        fontWeight: FontWeight.w600,
                                        letterSpacing: .4))),
                            IconButton(
                                onPressed: () => Navigator.pop(sheet),
                                tooltip: '关闭',
                                icon: const Icon(Icons.close_rounded)),
                          ])),
                      Flexible(
                          child: ListView(
                              shrinkWrap: true,
                              padding: const EdgeInsets.fromLTRB(15, 4, 15, 16),
                              children: [
                            for (final group in const [
                              [
                                ('profile', '性能模式', Icons.speed_rounded),
                                (
                                  'desktopChoice',
                                  '切换桌面',
                                  Icons.dashboard_customize_outlined
                                ),
                                ('style', '桌面与锁屏', Icons.wallpaper_rounded),
                                ('privacy', '通讯录保护', Icons.shield_outlined)
                              ],
                              [
                                ('wifi', '无线网络', Icons.wifi_rounded),
                                ('bluetooth', '蓝牙', Icons.bluetooth_rounded),
                                (
                                  'hotspot',
                                  '热点与共享',
                                  Icons.wifi_tethering_rounded
                                ),
                                ('cast', '投屏', Icons.cast_rounded)
                              ],
                              [
                                ('display', '显示', Icons.light_mode_outlined),
                                ('sound', '声音与振动', Icons.volume_up_outlined),
                                ('appsSettings', '应用管理', Icons.apps_rounded),
                                ('security', '安全', Icons.lock_outline_rounded),
                                ('settings', '全部系统设置', Icons.settings_outlined)
                              ],
                            ])
                              Padding(
                                  padding: const EdgeInsets.only(bottom: 12),
                                  child: Material(
                                      color: Colors.white.withAlpha(18),
                                      borderRadius: BorderRadius.circular(24),
                                      clipBehavior: Clip.antiAlias,
                                      child: Column(children: [
                                        for (final row in group)
                                          ListTile(
                                              key: Key('os-${row.$1}'),
                                              onTap: () =>
                                                  Navigator.pop(sheet, row.$1),
                                              leading: Icon(row.$3,
                                                  color:
                                                      const Color(0xffc4dfff)),
                                              title: Text(row.$2),
                                              trailing: Row(
                                                  mainAxisSize:
                                                      MainAxisSize.min,
                                                  children: [
                                                    if (row.$1 == 'profile')
                                                      Text(
                                                          _profiles[_info[
                                                                      'profile']]
                                                                  ?.$1 ??
                                                              '普通',
                                                          style:
                                                              const TextStyle(
                                                                  color:
                                                                      _muted)),
                                                    const Icon(
                                                        Icons
                                                            .chevron_right_rounded,
                                                        size: 20,
                                                        color: Colors.white54)
                                                  ]))
                                      ]))),
                          ]))
                    ])));
          });
    } finally {
      _sheetContext = null;
    }
    if (!mounted || chosen == null) return;
    if (chosen == 'profile') {
      await _chooseProfile();
      return;
    }
    if (chosen == 'style') {
      await _personalize();
      return;
    }
    _action(chosen);
  }

  Future<void> _chooseProfile() async {
    if (_sheetContext != null) return;
    String? choice;
    try {
      choice = await showModalBottomSheet<String>(
          context: context,
          useSafeArea: true,
          isScrollControlled: true,
          backgroundColor: Colors.transparent,
          elevation: 0,
          barrierColor: const Color(0x88040d1b),
          builder: (sheet) {
            _sheetContext = sheet;
            return _PowerPicker(info: _info);
          });
    } finally {
      _sheetContext = null;
    }
    if (mounted &&
        choice != null &&
        WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed) {
      await _run(() => host.action('profile.$choice'));
      if (mounted) await _sync();
    }
  }

  Widget _essentialHome() {
    final now = DateTime.now();
    final clock =
        '${now.hour.toString().padLeft(2, '0')}:${now.minute.toString().padLeft(2, '0')}';
    final note = _policyText(_info);
    return PopScope(
        canPop: false,
        child: Scaffold(
            key: const Key('essential-home'),
            backgroundColor: const Color(0xff05080d),
            body: SafeArea(
                child: Center(
                    child: SingleChildScrollView(
                        padding: const EdgeInsets.all(22),
                        child: ConstrainedBox(
                            constraints: const BoxConstraints(maxWidth: 400),
                            child: Column(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  Text('JIMI OS',
                                      style: TextStyle(
                                          letterSpacing: 3.5,
                                          fontWeight: FontWeight.w600,
                                          color: Colors.blueGrey.shade200)),
                                  const SizedBox(height: 30),
                                  FittedBox(
                                      fit: BoxFit.scaleDown,
                                      child: Text(clock,
                                          style: const TextStyle(
                                              fontSize: 100,
                                              fontWeight: FontWeight.w200,
                                              height: 1.0,
                                              letterSpacing: -4,
                                              fontFeatures: [
                                                FontFeature.tabularFigures()
                                              ]))),
                                  const SizedBox(height: 16),
                                  Text(
                                      '${now.month}月${now.day}日    星期${'一二三四五六日'[now.weekday - 1]}'
                                      '${_info['battery'] is num ? '     ${_info['battery']}%' : ''}',
                                      style: const TextStyle(
                                          color: _muted, fontSize: 16)),
                                  const SizedBox(height: 52),
                                  Row(children: [
                                    for (final item in const [
                                      ('phone', '电话', Icons.phone_outlined),
                                      (
                                        'sms',
                                        '短信',
                                        Icons.chat_bubble_outline_rounded
                                      ),
                                      ('clock', '时钟', Icons.alarm_rounded),
                                      (
                                        'settings',
                                        '设置',
                                        Icons.settings_outlined
                                      )
                                    ])
                                      Expanded(
                                          child: InkWell(
                                              key: Key('essential-${item.$1}'),
                                              onTap: () => _action(item.$1),
                                              borderRadius:
                                                  BorderRadius.circular(19),
                                              child: Padding(
                                                  padding: const EdgeInsets
                                                      .symmetric(vertical: 12),
                                                  child: Column(children: [
                                                    Icon(item.$3, size: 30),
                                                    const SizedBox(height: 10),
                                                    Text(item.$2)
                                                  ])))),
                                  ]),
                                  const SizedBox(height: 60),
                                  FilledButton.tonalIcon(
                                      key: const Key('essential-exit'),
                                      onPressed: () =>
                                          _action('profile.normal'),
                                      icon: const Icon(
                                          Icons.power_settings_new_rounded),
                                      label: const Text('退出超级省电')),
                                  if (note.isNotEmpty &&
                                      _info['policy'] != 'running')
                                    Padding(
                                        padding: const EdgeInsets.only(top: 12),
                                        child: Text(note,
                                            style: const TextStyle(
                                                fontSize: 13, color: _muted))),
                                ])))))));
  }
}

class _PowerPicker extends StatefulWidget {
  const _PowerPicker({required this.info});
  final Map<String, dynamic> info;
  @override
  State<_PowerPicker> createState() => _PowerPickerState();
}

class _PowerPickerState extends State<_PowerPicker> {
  late String selected = widget.info['profile'] as String? ?? 'normal';
  @override
  Widget build(BuildContext context) {
    final tint = (_profiles[selected] ?? _profiles['normal']!).$4;
    final note = _policyText(widget.info);
    final saving = selected == 'save' || selected == 'ultra';
    return Container(
        constraints: BoxConstraints(
            maxHeight: MediaQuery.sizeOf(context).height * .92, maxWidth: 590),
        decoration: BoxDecoration(
            borderRadius: const BorderRadius.vertical(top: Radius.circular(34)),
            border: Border(top: BorderSide(color: tint.withAlpha(90))),
            gradient: LinearGradient(
                begin: Alignment.topLeft,
                end: Alignment.bottomRight,
                colors: [
                  Color.alphaBlend(tint.withAlpha(32), const Color(0xf3101b30)),
                  const Color(0xfa101827),
                  const Color(0xfc16273b)
                ])),
        child: SafeArea(
            top: false,
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              Padding(
                  padding: const EdgeInsets.fromLTRB(24, 16, 12, 8),
                  child: Row(children: [
                    const Expanded(
                        child: Text('性能模式',
                            style: TextStyle(
                                fontSize: 23, fontWeight: FontWeight.w600))),
                    IconButton(
                        tooltip: '关闭',
                        onPressed: () => Navigator.pop(context),
                        icon: const Icon(Icons.close_rounded))
                  ])),
              Flexible(
                  child: SingleChildScrollView(
                      padding: const EdgeInsets.symmetric(horizontal: 14),
                      child: Column(
                          crossAxisAlignment: CrossAxisAlignment.stretch,
                          children: [
                            if (note.isNotEmpty)
                              Padding(
                                  padding:
                                      const EdgeInsets.fromLTRB(12, 0, 12, 12),
                                  child: Text(note,
                                      style: const TextStyle(color: _muted))),
                            for (final item in _profiles.entries)
                              _row(item.key, item.value),
                            Padding(
                                padding:
                                    const EdgeInsets.fromLTRB(12, 10, 12, 12),
                                child: Text(
                                    selected == 'normal'
                                        ? '释放 JIMI OS 的频率和调度请求。'
                                        : '内核调度需在 Magisk 授权「JIMI OS 守护」。${saving ? '未授权时仅调整桌面。' : selected == 'boost' ? '无倒计时，持续高耗电。锁屏或监测中断也会退出。' : '锁屏或监测中断时退出。'}',
                                    style: const TextStyle(
                                        fontSize: 12.5,
                                        height: 1.5,
                                        color: _muted))),
                          ]))),
              Padding(
                  padding: const EdgeInsets.fromLTRB(22, 4, 22, 16),
                  child: SizedBox(
                      width: double.infinity,
                      height: 52,
                      child: FilledButton(
                          key: const Key('profile-apply'),
                          style: FilledButton.styleFrom(
                              backgroundColor: tint, foregroundColor: _night),
                          onPressed: () => Navigator.pop(context, selected),
                          child: Text(
                              selected == 'boost'
                                  ? '启用 Boost'
                                  : '应用${_profiles[selected]?.$1 ?? ''}模式',
                              style: const TextStyle(
                                  fontSize: 16,
                                  fontWeight: FontWeight.w600))))),
            ])));
  }

  Widget _row(String key, (String, IconData, String, Color) profile) {
    final on = key == selected;
    final tint = profile.$4;
    return Semantics(
        selected: on,
        button: true,
        child: Material(
            color: Colors.transparent,
            child: InkWell(
                key: Key('profile-$key'),
                onTap: () => setState(() => selected = key),
                borderRadius: BorderRadius.circular(21),
                child: Ink(
                    decoration: BoxDecoration(
                        borderRadius: BorderRadius.circular(21),
                        border: Border.all(
                            color:
                                on ? tint.withAlpha(90) : Colors.transparent),
                        color: on ? tint.withAlpha(33) : Colors.transparent),
                    padding: const EdgeInsets.symmetric(
                        horizontal: 12, vertical: 13),
                    child: Row(children: [
                      Icon(profile.$2, color: tint, size: 26),
                      const SizedBox(width: 14),
                      Expanded(
                          child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                            Text(profile.$1,
                                style: TextStyle(
                                    color: on ? tint : Colors.white,
                                    fontSize: 16,
                                    fontWeight: FontWeight.w600)),
                            const SizedBox(height: 4),
                            Text(profile.$3,
                                style: const TextStyle(
                                    color: _muted,
                                    fontSize: 12.5,
                                    height: 1.4)),
                          ])),
                      const SizedBox(width: 6),
                      Icon(
                          on
                              ? Icons.check_circle_rounded
                              : Icons.circle_outlined,
                          size: 20,
                          color: on ? tint : Colors.white30),
                    ])))));
  }
}
