part of 'wired_ultra.dart';

extension _Panels on _SurfaceState {
  Widget _pinnedApps() {
    final apps = {for (final app in _apps) app.id: app};
    return SizedBox(
        height: 96,
        child: Row(mainAxisAlignment: MainAxisAlignment.spaceEvenly, children: [
          for (final id in _pins)
            if (apps[id] != null) Expanded(child: _tile(apps[id]!, false)),
          if (_pins.length < 4)
            Expanded(
                child: Column(
                    mainAxisAlignment: MainAxisAlignment.center,
                    children: [
                  IconButton.filledTonal(
                      onPressed: () => _select(2),
                      tooltip: '固定应用',
                      icon: const Icon(Icons.add_rounded)),
                  const SizedBox(height: 5),
                  const Text('固定应用', style: TextStyle(fontSize: 12)),
                ])),
        ]));
  }

  Widget _homeLayout(bool illustrated,
      {double bottomExtension = 0, bool shared = false}) {
    final now = DateTime.now();
    final clock = now.hour.toString().padLeft(2, '0') +
        ':' +
        now.minute.toString().padLeft(2, '0');
    return LayoutBuilder(builder: (context, size) {
      final short = size.maxHeight - bottomExtension < 560 ||
          MediaQuery.textScalerOf(context).scale(14) > 17;
      final companion = TickerMode(
        key: illustrated ? _figureKey : null,
        enabled: !_inConversation && !_editing && _index == 1,
        child: ValueListenableBuilder<bool>(
          valueListenable: _playing,
          builder: (_, reading, child) => _CompanionButton(
              info: _info,
              onTap: _talk,
              reading: reading,
              anime: illustrated,
              motion: illustrated ? _moving : null,
              bottomExtension: bottomExtension),
        ),
      );
      final heading = <Widget>[
        Padding(
            padding: EdgeInsets.symmetric(horizontal: illustrated ? 24 : 0),
            child: Row(children: [
              Builder(
                  builder: (ctx) => InkWell(
                      key: illustrated ? const Key('jimi') : null,
                      borderRadius: BorderRadius.circular(18),
                      onTap: () =>
                          _run(() => host.jimi(_bounds(ctx)), '无法打开 JimiRig'),
                      child: const SizedBox(
                          height: 46,
                          child: Row(mainAxisSize: MainAxisSize.min, children: [
                            CustomPaint(
                                size: Size.square(22), painter: RigMark()),
                            SizedBox(width: 10),
                            Text('Jimi',
                                style: TextStyle(
                                    fontSize: 18,
                                    fontWeight: FontWeight.w600,
                                    letterSpacing: .1)),
                          ])))),
              const Spacer(),
              IconButton(
                  onPressed: _personalize,
                  tooltip: '桌面偏好',
                  icon: const Icon(Icons.palette_outlined)),
            ])),
        if (!short && !illustrated) const Spacer(),
        Row(mainAxisAlignment: MainAxisAlignment.center, children: [
          Flexible(
              child: GestureDetector(
            onTap: () => _action('clock'),
            child: Column(children: [
              FittedBox(
                  child: Text(clock,
                      style: TextStyle(
                        color: const Color(0xfff2f7ff),
                        fontSize: illustrated
                            ? (short ? 52 : 84)
                            : short
                                ? 80
                                : 107,
                        height: 1.04,
                        letterSpacing: -5,
                        fontWeight: FontWeight.w200,
                        fontFeatures: const [FontFeature.tabularFigures()],
                      ))),
              const SizedBox(height: 8),
              Text('${now.month}月${now.day}日   星期${'一二三四五六日'[now.weekday - 1]}',
                  style: const TextStyle(
                      color: Color(0xffdae7f8),
                      fontSize: 16,
                      letterSpacing: 1.6)),
            ]),
          )),
          if (short && !illustrated) ...[
            const SizedBox(width: 12),
            SizedBox(width: 112, height: 112, child: companion),
          ],
        ]),
      ];
      final inner = Column(children: [
        if (illustrated)
          AnimatedBuilder(
            animation: _page,
            child: RepaintBoundary(
                child:
                    Column(mainAxisSize: MainAxisSize.min, children: heading)),
            builder: (_, child) => Opacity(
                opacity: (1.0 - 4 * (_page.value - 1).abs()).clamp(0.0, 1.0),
                child: child),
          )
        else
          ...heading,
        if (illustrated)
          Expanded(
            child: _ArtworkPlane(
                motion: _paintScene,
                sampleHeight: shared ? bottomExtension + _glassOverscan : null,
                child: Stack(fit: StackFit.expand, children: [
                  Padding(
                      padding: const EdgeInsets.only(top: 7), child: companion),
                  // A soft shadow behind the icons leaves the hem and sleeves
                  // visible all the way through the glass to the gesture area.
                  const IgnorePointer(
                    child: DecoratedBox(
                      decoration: BoxDecoration(
                        gradient: rigFigureGradient,
                      ),
                    ),
                  ),
                ])),
          )
        else ...[
          if (!short)
            Expanded(flex: 12, child: Center(child: companion))
          else
            const SizedBox(height: 18),
          Builder(
              builder: (ctx) => GlassControl(
                    key: const Key('jimi'),
                    semanticLabel: '打开 JimiRig',
                    radius: 28,
                    tint: const Color(0xbb152641),
                    padding: const EdgeInsets.symmetric(
                        horizontal: 18, vertical: 18),
                    onPressed: () =>
                        _run(() => host.jimi(_bounds(ctx)), '无法打开 JimiRig'),
                    child: Row(children: [
                      const CustomPaint(
                          size: Size.square(42), painter: RigMark()),
                      const SizedBox(width: 16),
                      const Expanded(
                          child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                            Text('JimiRig',
                                style: TextStyle(
                                    fontSize: 23,
                                    fontWeight: FontWeight.w600,
                                    height: 1.2)),
                            SizedBox(height: 4),
                            Text('氢模式  ·  氧模式',
                                style: TextStyle(fontSize: 13, color: _muted)),
                          ])),
                      DecoratedBox(
                          decoration: BoxDecoration(
                              shape: BoxShape.circle,
                              color: _mint.withAlpha(36)),
                          child: const Padding(
                              padding: EdgeInsets.all(9),
                              child: Icon(Icons.north_east_rounded,
                                  size: 21, color: _mint))),
                    ]),
                  )),
          const SizedBox(height: 24),
          _pinnedApps(),
          const SizedBox(height: 14),
        ],
      ]);
      return Padding(
          padding: EdgeInsets.symmetric(horizontal: illustrated ? 0 : 24),
          child: short && !illustrated
              ? SingleChildScrollView(
                  physics: const ClampingScrollPhysics(), child: inner)
              : inner);
    });
  }

  Widget _tile(RigApp app, bool drawer) => Builder(builder: (ctx) {
        final pinned = _pins.contains(app.id);
        return Semantics(
          button: true,
          label: app.name,
          onLongPressHint: pinned ? '从桌面移除' : '固定到桌面',
          child: InkWell(
            key: ValueKey('app-' + app.id),
            borderRadius: BorderRadius.circular(18),
            onTap: () => _run(
                () => host.launch(app.id, _bounds(ctx)), '无法打开 ' + app.name),
            onLongPress: () => _pin(app),
            child:
                Column(mainAxisAlignment: MainAxisAlignment.center, children: [
              SizedBox.square(
                  dimension: 52,
                  child: Stack(fit: StackFit.expand, children: [
                    FutureBuilder<Uint8List?>(
                      future:
                          _icons.putIfAbsent(app.id, () => _loadIcon(app.id)),
                      builder: (context, snapshot) {
                        const fallback =
                            Icon(Icons.apps_rounded, size: 34, color: _muted);
                        return snapshot.hasData
                            ? Image.memory(snapshot.data!,
                                cacheWidth: 140,
                                gaplessPlayback: true,
                                errorBuilder: (_, error, trace) => fallback)
                            : fallback;
                      },
                    ),
                    if (drawer && pinned)
                      const Positioned(
                          right: 0,
                          top: 0,
                          child: CircleAvatar(
                              radius: 9,
                              backgroundColor: _mint,
                              child: Icon(Icons.push_pin_rounded,
                                  color: _night, size: 13))),
                  ])),
              const SizedBox(height: 6),
              Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 3),
                  child: Text(app.name,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                          fontSize: 12.5,
                          color: Colors.white,
                          shadows: [Shadow(color: _night, blurRadius: 8)]))),
            ]),
          ),
        );
      });

  Widget _header(String title, Widget trailing) => Padding(
        padding: const EdgeInsets.fromLTRB(4, 8, 4, 14),
        child: Row(children: [
          Expanded(
              child: Text(title,
                  style: const TextStyle(
                      fontSize: 29, fontWeight: FontWeight.w500))),
          trailing,
        ]),
      );
  Widget _drawer(bool keyboard) => Padding(
        padding: EdgeInsets.fromLTRB(
            18, 0, 18, keyboard ? MediaQuery.viewInsetsOf(context).bottom : 0),
        child: ValueListenableBuilder(
          valueListenable: _query,
          builder: (context, value, _) {
            final text = value.text.toLowerCase().trim();
            final matches = _apps
                .where((app) =>
                    app.name.toLowerCase().contains(text) ||
                    app.packageName.toLowerCase().contains(text))
                .toList();
            return Column(children: [
              if (!keyboard)
                _header(
                    '应用',
                    Row(mainAxisSize: MainAxisSize.min, children: [
                      const Text('长按固定或移除', style: TextStyle(color: _muted)),
                      IconButton(
                          key: const Key('drawer-return'),
                          tooltip: '返回桌面',
                          icon: const Icon(Icons.keyboard_arrow_down_rounded),
                          onPressed: () => _select(1)),
                    ])),
              TextField(
                controller: _query,
                key: const Key('search'),
                cursorColor: _mint,
                textInputAction: TextInputAction.search,
                autocorrect: false,
                enableSuggestions: false,
                decoration: InputDecoration(
                  hintText: '搜索应用或包名',
                  filled: true,
                  fillColor: const Color(0xaa213449),
                  border: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(28),
                      borderSide: BorderSide.none),
                  prefixIcon: const Icon(Icons.search_rounded),
                  suffixIcon: value.text.isEmpty
                      ? null
                      : IconButton(
                          tooltip: '清除搜索',
                          icon: const Icon(Icons.close_rounded),
                          onPressed: _query.clear),
                ),
              ),
              Expanded(
                child: _loading
                    ? const Center(child: CircularProgressIndicator())
                    : _failed
                        ? Center(
                            child: TextButton(
                                onPressed: _loadApps,
                                child: const Text('重新读取应用')))
                        : matches.isEmpty
                            ? const Center(child: Text('未找到应用'))
                            : GridView.builder(
                                padding: const EdgeInsets.only(top: 12),
                                keyboardDismissBehavior:
                                    ScrollViewKeyboardDismissBehavior.onDrag,
                                gridDelegate:
                                    SliverGridDelegateWithFixedCrossAxisCount(
                                  crossAxisCount:
                                      MediaQuery.sizeOf(context).width < 340
                                          ? 3
                                          : 4,
                                  mainAxisExtent: 88 +
                                      MediaQuery.textScalerOf(context)
                                          .scale(12),
                                ),
                                key: ValueKey('query-' + text),
                                itemCount: matches.length,
                                itemBuilder: (_, i) => _tile(matches[i], true),
                              ),
              ),
            ]);
          },
        ),
      );

  Widget _controls() {
    final d = _info;
    final enabled = d['global'] == true;
    String format(String key, String unit, [double ratio = 1]) => d[key] is num
        ? ((d[key] as num) / ratio)
                .toStringAsFixed(ratio == 1 && key != 'temp' ? 0 : 1) +
            unit
        : '—';
    const gb = 1073741824.0;
    return ListView(
      physics: const ClampingScrollPhysics(),
      padding: const EdgeInsets.symmetric(horizontal: 20),
      children: [
        _header(
            '控制中心',
            IconButton(
                icon: const Icon(Icons.settings_outlined),
                tooltip: '系统设置',
                onPressed: () => _action('settings'))),
        _panel(Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Expanded(
                child: Text(d['model'] ?? '设备',
                    style: const TextStyle(
                        fontSize: 21, fontWeight: FontWeight.w600))),
            Text('Android ${d['android'] ?? '—'}',
                style: const TextStyle(color: _muted)),
          ]),
          const SizedBox(height: 16),
          Row(children: [
            _reading(
                d['charging'] == true ? '充电中' : '电池', format('battery', '%')),
            _reading('电池温度', format('temp', '°C')),
            _reading('刷新率', format('hz', ' Hz')),
          ]),
          const Divider(color: Colors.white12, height: 28),
          _gauge('内存', d['ramFree'], d['ramTotal'],
              format('ramFree', ' GiB 可用', gb)),
          const SizedBox(height: 12),
          _gauge('存储', d['storageFree'], d['storageTotal'],
              format('storageFree', ' GiB 可用', gb)),
        ])),
        const SizedBox(height: 14),
        _panel(Column(children: [
          Row(children: [
            _shortcut(Icons.flashlight_on_outlined, '手电筒', 'torch'),
            _shortcut(Icons.wifi_tethering_rounded, '热点', 'hotspot'),
            _shortcut(Icons.do_not_disturb_on_outlined, '勿扰', 'dnd'),
          ]),
          const SizedBox(height: 12),
          Row(children: [
            _shortcut(Icons.wifi_rounded, '无线网络', 'wifi'),
            _shortcut(Icons.bluetooth_rounded, '蓝牙', 'bluetooth'),
            _shortcut(Icons.volume_up_rounded, '声音', 'sound')
          ]),
          const SizedBox(height: 12),
          Row(children: [
            _shortcut(Icons.brightness_6_rounded, '显示', 'display'),
            _shortcut(Icons.battery_charging_full_rounded, '电池', 'battery'),
            _shortcut(Icons.camera_alt_outlined, '相机', 'camera')
          ]),
        ])),
        const SizedBox(height: 14),
        _panel(Column(children: [
          _setting(
              '默认助手',
              d['assistant'] == true
                  ? d['assistPowerMs'] is int
                      ? 'Jimi · 长按电源键 ${(d["assistPowerMs"] as int) / 1000} 秒，或轻点桌面角色'
                      : 'Jimi · 可从其他应用唤起'
                  : '在系统的数字助理设置中选择 Jimi',
              'assistantSettings',
              d['assistant'] == true),
          const Divider(color: Colors.white12, height: 24),
          _setting(
              '修改系统设置',
              d['writeSettings'] == true ? '已允许调节屏幕亮度和自动旋转' : '允许后可调节亮度和自动旋转',
              'writeSettings',
              d['writeSettings'] == true),
          const Divider(color: Colors.white12, height: 24),
          _setting(
              '全局侧栏',
              enabled
                  ? (d['overlayReady'] == false ? '已连接，侧栏当前不可见' : '轻触展开，拖动调整位置')
                  : '可选 · 在屏幕边缘显示可拖动的快捷菜单',
              'accessibility',
              enabled),
          if (enabled)
            Padding(
                padding: const EdgeInsets.only(top: 12),
                child: Row(children: [
                  _shortcut(
                      Icons.notifications_none_rounded, '通知', 'notifications'),
                  _shortcut(Icons.dashboard_customize_outlined, '快捷设置',
                      'quickSettings'),
                  _shortcut(Icons.view_carousel_outlined, '最近任务', 'recents'),
                  _shortcut(Icons.lock_outline_rounded, '锁屏', 'lock'),
                ])),
          const Divider(color: Colors.white12, height: 24),
          _setting('默认桌面', d['home'] == true ? 'Jimi' : '在系统设置中选择桌面',
              'homeSettings', d['home'] == true),
          const Divider(color: Colors.white12, height: 24),
          _setting(
              '应用权限',
              [
                if (d['microphone'] is bool)
                  d['microphone'] == true ? '麦克风已允许' : '麦克风未授权',
                if (d['camera'] is bool)
                  d['camera'] == true ? '相机已允许' : '相机未授权',
                d['permissions'] ?? '查看已授予的权限'
              ].join(' · '),
              'permissions',
              false),
          const Divider(color: Colors.white12, height: 24),
          _setting('自动校时', d['autoTime'] == true ? '已开启 · 使用系统网络时间' : '检查日期与时间',
              'dateSettings', d['autoTime'] == true),
        ])),
        const SizedBox(height: 12),
      ],
    );
  }

  Widget _setting(String title, String detail, String action, bool enabled) =>
      InkWell(
        onTap: () => _action(action),
        child: Row(children: [
          Expanded(
              child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                Text(title,
                    style: const TextStyle(
                        fontSize: 16, fontWeight: FontWeight.w500)),
                const SizedBox(height: 4),
                Text(detail,
                    style: const TextStyle(fontSize: 12, color: _muted)),
              ])),
          if (enabled)
            const Icon(Icons.check_circle_outline_rounded,
                color: _mint, size: 18),
          const Icon(Icons.chevron_right_rounded, color: _muted),
        ]),
      );
  Widget _shortcut(IconData icon, String label, String name) => Expanded(
          child: InkWell(
        onTap: name == 'torch' ? _toggleTorch : () => _action(name),
        borderRadius: BorderRadius.circular(16),
        child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 6),
            child: Column(children: [
              Icon(icon, color: _mint),
              const SizedBox(height: 6),
              Text(label, style: const TextStyle(fontSize: 13)),
            ])),
      ));
  Widget _reading(String label, String value) => Expanded(
          child:
              Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(label, style: const TextStyle(fontSize: 12, color: _muted)),
        FittedBox(
            child: Text(value,
                style: const TextStyle(fontSize: 21, color: _mint))),
      ]));
  Widget _gauge(String title, dynamic free, dynamic total, String label) =>
      Row(children: [
        Text(title),
        const SizedBox(width: 12),
        Expanded(
            child: free is num && total is num && total > 0
                ? LinearProgressIndicator(
                    value: (1 - free / total).clamp(0.0, 1.0),
                    borderRadius: BorderRadius.circular(3),
                    color: _mint,
                    backgroundColor: Colors.white12,
                  )
                : const SizedBox.shrink()),
        const SizedBox(width: 12),
        Text(label, style: const TextStyle(fontSize: 12, color: _muted)),
      ]);
  Widget _panel(Widget content) => Container(
        padding: const EdgeInsets.all(18),
        decoration: BoxDecoration(
            color: const Color(0xbc15263e),
            border: Border.all(color: Colors.white12),
            borderRadius: BorderRadius.circular(26)),
        child: content,
      );
}
