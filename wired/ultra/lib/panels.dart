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
                          _run(() => host.jimi(_bounds(ctx)), '无法打开 JIMI OS'),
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
              Builder(
                  builder: (source) => IconButton(
                      key: const Key('home-settings'),
                      onPressed: () => _osSettings(origin: _bounds(source)),
                      tooltip: 'JIMI OS 设置',
                      icon: const Icon(Icons.settings_outlined))),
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
                    semanticLabel: '打开 JIMI OS',
                    radius: 28,
                    tint: const Color(0xbb152641),
                    padding: const EdgeInsets.symmetric(
                        horizontal: 18, vertical: 18),
                    onPressed: () =>
                        _run(() => host.jimi(_bounds(ctx)), '无法打开 JIMI OS'),
                    child: Row(children: [
                      const CustomPaint(
                          size: Size.square(42), painter: RigMark()),
                      const SizedBox(width: 16),
                      const Expanded(
                          child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                            Text('JIMI OS',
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

  Widget _appIcon(String id) {
    const fallback = Icon(Icons.apps_rounded, size: 34, color: _muted);
    Widget image(Uint8List bytes) => Image(
          image: _iconProvider(bytes),
          gaplessPlayback: true,
          errorBuilder: (_, error, trace) => fallback,
        );
    // A completed Future still gives FutureBuilder a waiting frame when
    // a scrolled-out tile is recreated. Render warm icons synchronously.
    final icon = _loadIcon(id);
    if (icon is Uint8List) return image(icon);
    if (icon is! Future<Uint8List?>) return fallback;
    return FutureBuilder<Uint8List?>(
      future: icon,
      builder: (_, snapshot) =>
          snapshot.hasData ? image(snapshot.data!) : fallback,
    );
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
            onTap: app.packageName == 'com.android.settings'
                ? () => _osSettings(origin: _bounds(ctx))
                : () => _run(() => host.launch(app.id, _bounds(ctx)),
                    '无法打开 ' + app.name),
            onLongPress: () => _pin(app),
            child:
                Column(mainAxisAlignment: MainAxisAlignment.center, children: [
              SizedBox.square(
                  dimension: 52,
                  child: Stack(fit: StackFit.expand, children: [
                    _appIcon(app.id),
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
            final matches = text.isEmpty
                ? _apps
                : _apps
                    .where((app) =>
                        app.name.toLowerCase().contains(text) ||
                        app.packageName.toLowerCase().contains(text))
                    .toList();
            return Column(children: [
              if (!keyboard)
                _header(
                    '应用',
                    Row(mainAxisSize: MainAxisSize.min, children: [
                      IconButton(
                          key: const Key('drawer-tasks'),
                          tooltip: '最近任务',
                          onPressed: () => _action('recents'),
                          icon: const Icon(Icons.view_carousel_outlined)),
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
                  hintText: '搜索应用',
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
                                scrollCacheExtent:
                                    const ScrollCacheExtent.pixels(72),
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

  Widget _controls() => _ControlCenter(
      key: _controlKey,
      host: host,
      settingsKey: _settingsKey,
      info: _info,
      active: _index == 0,
      profile: _chooseProfile,
      action: _action,
      error: _tip);
}
