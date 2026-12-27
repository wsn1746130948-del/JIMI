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
  const _EnergyStrip({
    required this.info,
    required this.onProfile,
    required this.onPrivacy,
  });
  final Map<String, dynamic> info;
  final VoidCallback onProfile, onPrivacy;

  @override
  Widget build(BuildContext context) {
    final profile = _profiles[info['profile']] ?? _profiles['normal']!;
    final note = _policyText(info);
    final compact = MediaQuery.sizeOf(context).width < 365;
    Widget entry(String key, IconData icon, Color color, String title,
        VoidCallback action,
        {String? detail, String? label}) {
      return Expanded(
          child: Semantics(
              button: true,
              label: label,
              child: _ShadeButton(
                  key: Key(key),
                  onTap: action,
                  fill: color.withAlpha(24),
                  radius: 24,
                  child: ConstrainedBox(
                      constraints: const BoxConstraints(minHeight: 64),
                      child: Padding(
                          padding: EdgeInsets.fromLTRB(
                              compact ? 12 : 16, 10, compact ? 8 : 12, 10),
                          child: Row(children: [
                            Icon(icon, size: compact ? 21 : 24, color: color),
                            SizedBox(width: compact ? 8 : 12),
                            Expanded(
                                child: Column(
                                    mainAxisSize: MainAxisSize.min,
                                    crossAxisAlignment:
                                        CrossAxisAlignment.start,
                                    children: [
                                  FittedBox(
                                      fit: BoxFit.scaleDown,
                                      child: Text(title,
                                          style: TextStyle(
                                              fontSize: compact ? 14 : 15,
                                              fontWeight: FontWeight.w500,
                                              height: 1.25,
                                              color: Colors.white))),
                                  if (detail != null) ...[
                                    const SizedBox(height: 3),
                                    Text(detail,
                                        style: TextStyle(
                                            fontSize: 12,
                                            color: color,
                                            height: 1.3))
                                  ],
                                ])),
                            if (!compact)
                              Icon(Icons.chevron_right_rounded,
                                  size: 18, color: color.withAlpha(175)),
                          ]))))));
    }

    return Row(children: [
      entry(
          'shade-profile', profile.$2, profile.$4, '${profile.$1}模式', onProfile,
          label: '性能模式',
          detail: note.isEmpty || info['policy'] == 'running' ? null : note),
      const SizedBox(width: 8),
      entry('shade-privacy', Icons.shield_outlined, _mint, '隐私保护', onPrivacy),
    ]);
  }
}

extension _PowerPanel on _SurfaceState {
  Future<void> _openPowerPicker() async {
    // Let a previous route finish closing. The tile never chooses a profile.
    await WidgetsBinding.instance.endOfFrame;
    if (mounted && !_floating && _sheetContext == null) await _chooseProfile();
  }

  Future<void> _chooseProfile({bool fromGuide = false}) async {
    final parent = _sheetContext;
    if (parent != null && !(fromGuide && _guiding)) return;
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
      _sheetContext = parent != null && parent.mounted ? parent : null;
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
                                  Text('Jimi',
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

  String get _summary {
    final detail = (_profiles[selected] ?? _profiles['normal']!).$3;
    if (selected == 'normal') return '$detail。';
    final limits = switch (selected) {
      'save' || 'ultra' => '未授权时仅调整桌面。',
      'boost' => '不设时限，耗电高。锁屏或监测中断也会退出。',
      _ => '锁屏或监测中断时退出。',
    };
    return '$detail。$limits';
  }

  Widget _choice(String name, ColorScheme colors, bool reduced) {
    final entry = _profiles[name]!;
    final active = selected == name;
    final ink = active ? colors.onPrimary : colors.onSurface;
    return Padding(
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 3),
        child: Material(
            color: active ? colors.primary : colors.surfaceContainer,
            animationDuration:
                reduced ? Duration.zero : const Duration(milliseconds: 160),
            borderRadius: BorderRadius.circular(22),
            clipBehavior: Clip.antiAlias,
            child: RadioListTile<String>(
                key: Key('profile-$name'),
                value: name,
                selected: active,
                activeColor: ink,
                fillColor: WidgetStatePropertyAll(
                    active ? ink : colors.onSurfaceVariant),
                controlAffinity: ListTileControlAffinity.trailing,
                contentPadding:
                    const EdgeInsetsDirectional.fromSTEB(18, 0, 10, 0),
                minLeadingWidth: 24,
                horizontalTitleGap: 16,
                secondary: Icon(entry.$2, color: ink, size: 23),
                title: Text(entry.$1,
                    style: TextStyle(
                        color: ink,
                        fontSize: 17,
                        fontWeight: FontWeight.w400,
                        letterSpacing: 0)))));
  }

  @override
  Widget build(BuildContext context) {
    final theme = _settingsTheme(context);
    final colors = theme.colorScheme;
    final note = _policyText(widget.info);
    final reduced =
        MediaQuery.disableAnimationsOf(context) || conservePower(widget.info);
    return Theme(
        data: theme,
        child: Material(
            color: colors.surface,
            clipBehavior: Clip.antiAlias,
            borderRadius: const BorderRadius.vertical(top: Radius.circular(28)),
            child: ConstrainedBox(
                constraints: BoxConstraints(
                    maxHeight: MediaQuery.sizeOf(context).height * .92,
                    maxWidth: 590),
                child: SafeArea(
                    top: false,
                    child: Column(mainAxisSize: MainAxisSize.min, children: [
                      Padding(
                          padding: const EdgeInsets.fromLTRB(24, 16, 12, 8),
                          child: Row(children: [
                            Expanded(
                                child: Text('性能模式',
                                    style: theme.textTheme.headlineSmall
                                        ?.copyWith(
                                            fontSize: 23,
                                            fontWeight: FontWeight.w500,
                                            color: colors.onSurface))),
                            IconButton(
                                tooltip: '关闭',
                                onPressed: () => Navigator.pop(context),
                                icon: const Icon(Icons.close_rounded))
                          ])),
                      Flexible(
                          child: SingleChildScrollView(
                              child: Column(
                                  crossAxisAlignment:
                                      CrossAxisAlignment.stretch,
                                  children: [
                            if (note.isNotEmpty)
                              Padding(
                                  padding:
                                      const EdgeInsets.fromLTRB(24, 0, 24, 8),
                                  child: Text(note,
                                      style: theme.textTheme.bodyMedium
                                          ?.copyWith(
                                              color: widget.info['policy'] ==
                                                      'restore'
                                                  ? colors.error
                                                  : colors.onSurfaceVariant))),
                            RadioGroup<String>(
                                groupValue: selected,
                                onChanged: (value) {
                                  if (value != null && value != selected)
                                    setState(() => selected = value);
                                },
                                child: Column(children: [
                                  for (final name in _profiles.keys)
                                    _choice(name, colors, reduced),
                                ])),
                            Padding(
                                padding:
                                    const EdgeInsets.fromLTRB(24, 12, 24, 8),
                                child: ConstrainedBox(
                                    constraints:
                                        const BoxConstraints(minHeight: 52),
                                    child: Semantics(
                                        liveRegion: true,
                                        child: AnimatedSwitcher(
                                            duration: reduced
                                                ? Duration.zero
                                                : const Duration(
                                                    milliseconds: 170),
                                            layoutBuilder:
                                                (current, outgoing) => Stack(
                                                        alignment:
                                                            Alignment.topLeft,
                                                        children: [
                                                          ...outgoing,
                                                          if (current != null)
                                                            current
                                                        ]),
                                            child: Text(_summary,
                                                key: ValueKey(selected),
                                                style: theme.textTheme.bodyMedium
                                                    ?.copyWith(
                                                        height: 1.5,
                                                        color: colors
                                                            .onSurfaceVariant)))))),
                          ]))),
                      Padding(
                          padding: const EdgeInsets.fromLTRB(16, 8, 16, 16),
                          child: SizedBox(
                              width: double.infinity,
                              height: 52,
                              child: FilledButton(
                                  key: const Key('profile-apply'),
                                  onPressed: () =>
                                      Navigator.pop(context, selected),
                                  child: FittedBox(
                                      fit: BoxFit.scaleDown,
                                      child: Text(
                                          selected == 'boost'
                                              ? '启用 Boost'
                                              : '应用',
                                          style: const TextStyle(
                                              fontSize: 16,
                                              fontWeight: FontWeight.w500)))))),
                    ])))));
  }
}
