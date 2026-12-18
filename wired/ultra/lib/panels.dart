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
        enabled: !_editing && _index == 1 && !_inConversation,
        child: ValueListenableBuilder<bool>(
          valueListenable: _playing,
          builder: (_, reading, child) => _CompanionButton(
              info: _info,
              onTap: _talk,
              reading: reading,
              anime: illustrated,
              sceneActive: shared ? _paintScene : null,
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
                          width: 58,
                          height: 48,
                          child: Align(
                              alignment: Alignment.centerLeft,
                              child: Text('Jimi',
                                  style: TextStyle(
                                      color: Color(0xffeef5ff),
                                      fontSize: 21,
                                      fontWeight: FontWeight.w600,
                                      letterSpacing: -.65)))))),
              const Spacer(),
              Builder(
                  builder: (source) => IconButton(
                      key: const Key('home-settings'),
                      onPressed: () => _osSettings(origin: _bounds(source)),
                      tooltip: 'JIMI OS 设置',
                      icon: const Icon(Icons.settings_outlined,
                          size: 22, color: Color(0xddeff5ff)))),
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
                        letterSpacing: -3.5,
                        fontWeight: FontWeight.w300,
                        fontFeatures: const [FontFeature.tabularFigures()],
                      ))),
              Tooltip(
                  message: '桌面偏好',
                  child: InkWell(
                      borderRadius: BorderRadius.circular(18),
                      onTap: _personalize,
                      child: Padding(
                          padding: const EdgeInsets.symmetric(
                              horizontal: 14, vertical: 4),
                          child: Text(
                              '${now.month}月${now.day}日   星期${'一二三四五六日'[now.weekday - 1]}',
                              style: const TextStyle(
                                  color: Color(0xffe3edfa),
                                  fontSize: 16,
                                  letterSpacing: .35))))),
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
            builder: (_, child) {
              final a = _LauncherMotion.workspace((_page.value - 1).abs());
              return Opacity(
                  opacity: a,
                  child: Transform.translate(
                      offset: Offset(
                          0,
                          MediaQuery.disableAnimationsOf(context)
                              ? 0
                              : 6 * (1 - a)),
                      child: child));
            },
          )
        else
          ...heading,
        if (illustrated)
          Expanded(
            child: _ArtworkPlane(
                motion: _paintScene,
                sampleHeight: shared ? bottomExtension + _glassOverscan : null,
                child: Stack(fit: StackFit.expand, children: [
                  // Keep the decoded desktop figure mounted for the way back.
                  // Only the portrait inside the sheet animates while open.
                  AnimatedOpacity(
                      key: const Key('desktop-character-fade'),
                      duration: MediaQuery.disableAnimationsOf(context) ||
                              conservePower(_info)
                          ? Duration.zero
                          : const Duration(milliseconds: 160),
                      curve: Curves.easeOutCubic,
                      opacity: _inConversation ? 0 : 1,
                      child: Padding(
                          padding: const EdgeInsets.only(top: 7),
                          child: companion)),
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
          Center(
              child: Builder(
                  builder: (ctx) => Material(
                      color: Colors.white.withAlpha(23),
                      borderRadius: BorderRadius.circular(26),
                      child: InkWell(
                          key: const Key('jimi'),
                          borderRadius: BorderRadius.circular(26),
                          onTap: () => _run(
                              () => host.jimi(_bounds(ctx)), '无法打开 JIMI OS'),
                          child: const Padding(
                              padding: EdgeInsets.symmetric(
                                  horizontal: 22, vertical: 15),
                              child: Row(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    Text('JIMI OS',
                                        semanticsLabel: '打开 JIMI OS',
                                        style: TextStyle(fontSize: 17)),
                                    SizedBox(width: 12),
                                    Icon(Icons.north_east_rounded, size: 18),
                                  ])))))),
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

  Widget _tile(RigApp app, bool drawer) => _LaunchTile(
      key: ValueKey((drawer ? 'grid-' : 'pin-') + app.id),
      app: app,
      icon: _appIcon(app.id),
      pinned: _pins.contains(app.id),
      drawer: drawer,
      open: (bounds) => app.packageName == 'com.android.settings'
          ? _osSettings(origin: bounds)
          : _run(() => host.launch(app.id, bounds), '无法打开 ' + app.name),
      pin: () => _pin(app));

  Widget _drawer(bool keyboard) {
    final brightness = MediaQuery.platformBrightnessOf(context);
    final light = brightness == Brightness.light;
    final ink = light ? const Color(0xff263343) : const Color(0xffe6eefc);
    final card = light ? const Color(0xffdfe6f0) : const Color(0xff243042);
    final accent = light ? const Color(0xff215f97) : const Color(0xffa6cdff);
    final width = math.min(590.0, MediaQuery.sizeOf(context).width);
    final scale = MediaQuery.textScalerOf(context);
    final columns =
        ((width - 18) / math.max(80, scale.scale(12) * 5)).floor().clamp(3, 6);
    return Padding(
        padding: EdgeInsets.only(
            bottom: keyboard ? MediaQuery.viewInsetsOf(context).bottom : 0),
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
                Padding(
                    padding: const EdgeInsets.fromLTRB(14, 16, 14, 4),
                    child: Material(
                        color: card,
                        borderRadius: BorderRadius.circular(32),
                        child: Row(children: [
                          Expanded(
                              child: TextField(
                                  key: const Key('search'),
                                  controller: _query,
                                  enableIMEPersonalizedLearning: false,
                                  cursorColor: accent,
                                  style: TextStyle(color: ink, fontSize: 16),
                                  textInputAction: TextInputAction.search,
                                  autocorrect: false,
                                  enableSuggestions: false,
                                  decoration: InputDecoration(
                                      hintText: '搜索应用',
                                      hintStyle:
                                          TextStyle(color: ink.withAlpha(215)),
                                      border: InputBorder.none,
                                      prefixIcon: Icon(Icons.search_rounded,
                                          color: ink),
                                      contentPadding:
                                          const EdgeInsets.symmetric(
                                              vertical: 16),
                                      suffixIcon: value.text.isEmpty
                                          ? null
                                          : IconButton(
                                              tooltip: '清除搜索',
                                              icon: Icon(Icons.close_rounded,
                                                  color: ink),
                                              onPressed: _query.clear)))),
                          if (!keyboard) ...[
                            IconButton(
                                key: const Key('drawer-tasks'),
                                tooltip: '最近任务',
                                onPressed: () => _action('recents'),
                                icon: Icon(Icons.view_carousel_outlined,
                                    color: ink)),
                            Container(
                                height: 18, width: 1, color: ink.withAlpha(38)),
                            IconButton(
                                key: const Key('drawer-return'),
                                tooltip: '返回桌面',
                                onPressed: () => _select(1),
                                icon: Icon(Icons.keyboard_arrow_down_rounded,
                                    color: ink)),
                            const SizedBox(width: 5)
                          ]
                        ]))),
                Expanded(
                    child: _loading
                        ? Center(
                            child: CircularProgressIndicator(color: accent))
                        : _failed
                            ? Center(
                                child: TextButton(
                                    onPressed: _loadApps,
                                    child: Text('重新读取应用',
                                        style: TextStyle(color: accent))))
                            : matches.isEmpty
                                ? Center(
                                    child: Text('未找到应用',
                                        style: TextStyle(color: ink)))
                                : GridView.builder(
                                    key: ValueKey('query-' + text),
                                    controller: _drawerScroll,
                                    physics:
                                        const AlwaysScrollableScrollPhysics(
                                            parent: ClampingScrollPhysics()),
                                    scrollCacheExtent:
                                        const ScrollCacheExtent.pixels(48),
                                    padding:
                                        const EdgeInsets.fromLTRB(9, 10, 9, 12),
                                    keyboardDismissBehavior:
                                        ScrollViewKeyboardDismissBehavior
                                            .onDrag,
                                    gridDelegate:
                                        SliverGridDelegateWithFixedCrossAxisCount(
                                            crossAxisCount: columns,
                                            mainAxisExtent:
                                                83 + scale.scale(12) * 1.15),
                                    itemCount: matches.length,
                                    itemBuilder: (_, i) =>
                                        _tile(matches[i], true)))
              ]);
            }));
  }

  Widget _controls() => _ControlCenter(
      key: _controlKey,
      host: host,
      page: _page,
      openSettings: (ctx, name) =>
          _osSettings(origin: _bounds(ctx), initial: name),
      settingsKey: _settingsKey,
      info: _info,
      active: _index == 0,
      profile: _chooseProfile,
      action: _action,
      error: _tip);
}
