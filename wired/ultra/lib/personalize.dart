part of 'wired_ultra.dart';

// GlassBottomTabs has a 64 dp track and room above and below for lens travel.
const _dockPadding = EdgeInsets.fromLTRB(26, 11, 26, 10);
const _dockTrackHeight = 64.0;
const _glassOverscan = 48.0;

const _sections = <String, (String, IconData)>{
  'life': ('生活', Icons.eco_outlined),
  'video': ('视频', Icons.play_circle_outline_rounded),
  'anime': ('动漫', Icons.auto_awesome_outlined),
};

extension _Personalize on _SurfaceState {
  String _frameSignature(BuildContext context) {
    final m = MediaQuery.of(context);
    return [
      'v1',
      _character.value,
      m.size.width,
      m.size.height,
      m.devicePixelRatio,
      m.viewPadding.top,
      m.viewPadding.bottom,
      m.textScaler.scale(16)
    ].join('/');
  }

  Future<String> _syncWallpapers() async {
    final signature = _frameSignature(context);
    final size = MediaQuery.sizeOf(context);
    final ratio = MediaQuery.devicePixelRatioOf(context);
    final extension = math.max(14.0, MediaQuery.viewPaddingOf(context).bottom) +
        _dockTrackHeight +
        _dockPadding.vertical;
    final box = _figureKey.currentContext?.findRenderObject();
    Rect? figure;
    if (box is RenderBox && box.hasSize && box.size.height > extension) {
      figure = box.localToGlobal(Offset.zero) &
          Size(box.size.width, box.size.height - extension);
    }
    final anime = _character.value == 'anime';
    if (anime && figure == null) return 'failed';
    final scale = await host.wallpaperScale();
    final images = await renderRigWallpapers(
        size: size,
        pixelRatio: ratio,
        homeScale: scale,
        anime: anime,
        figure: figure);
    if (!mounted || signature != _frameSignature(context)) return 'failed';
    final answer = await host.applyWallpaper(images['home']!, signature);
    if (mounted) await _refreshSharedArt();
    return answer;
  }

  Future<bool> _setCharacter(String value) async {
    if (!const {'fox', 'anime'}.contains(value)) return false;
    try {
      if (!await host.preference('character', value) || !mounted) return false;
      _character.value = value;
      HapticFeedback.selectionClick();
      return true;
    } catch (_) {
      return false;
    }
  }

  Future<void> _personalize() async {
    if (_editing || !mounted) return;
    _edit(true);
    var saving = false;
    String? status;
    HapticFeedback.selectionClick();
    try {
      await showModalBottomSheet<void>(
        context: context,
        backgroundColor: const Color(0xff151e2b),
        barrierColor: const Color(0x96061325),
        showDragHandle: true,
        useSafeArea: true,
        isScrollControlled: true,
        builder: (sheet) {
          _sheetContext = sheet;
          return StatefulBuilder(builder: (ctx, refresh) {
            Future<void> systemChange(String action,
                [bool enabled = false]) async {
              if (saving) return;
              refresh(() {
                saving = true;
                status = action == 'wallpaper' ? '正在同步壁纸…' : null;
              });
              try {
                if (action == 'wallpaper') {
                  status = switch (await _syncWallpapers()) {
                    'ok' => '已更新主屏和锁屏壁纸',
                    'homeOnly' => '主屏已更新，系统未接受锁屏壁纸',
                    _ => '壁纸设置失败，请检查系统限制后重试',
                  };
                } else if (action == 'preview') {
                  if (!await host.previewLock()) status = '无法预览锁屏';
                } else if (await host.customLock(enabled)) {
                  _customLock = enabled;
                } else {
                  status = '无法更改锁屏设置';
                }
              } catch (_) {
                status = '设置失败，请稍后重试';
              } finally {
                saving = false;
                if (ctx.mounted) refresh(() {});
              }
            }

            Future<void> change(String key, String v) async {
              if (saving) return;
              saving = true;
              status = null;
              bool ok = false;
              try {
                ok = key == 'left'
                    ? await host.preference('left', v)
                    : await _setCharacter(v);
                if (!mounted) return;
                if (ok && key == 'left') {
                  _setLeft(v);
                  HapticFeedback.selectionClick();
                }
              } on PlatformException {
                ok = false;
              } finally {
                saving = false;
                if (ctx.mounted) refresh(() {});
              }
              if (!ok && mounted) _tip('偏好保存失败，请重试');
            }

            return SafeArea(
                top: false,
                child: SingleChildScrollView(
                  padding: const EdgeInsets.fromLTRB(24, 0, 24, 24),
                  child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Row(children: [
                          const Expanded(
                              child: Text('桌面偏好',
                                  style: TextStyle(
                                      fontSize: 23,
                                      fontWeight: FontWeight.w600))),
                          IconButton(
                              key: const Key('desktop-choice'),
                              tooltip: '切换桌面',
                              onPressed: saving
                                  ? null
                                  : () {
                                      Navigator.pop(sheet);
                                      _action('desktopChoice');
                                    },
                              icon: const Icon(
                                  Icons.dashboard_customize_outlined)),
                          TextButton(
                              onPressed: () => Navigator.pop(sheet),
                              child: const Text('完成')),
                        ]),
                        const SizedBox(height: 16),
                        const Text('左侧入口',
                            style: TextStyle(color: _muted, fontSize: 14)),
                        const SizedBox(height: 9),
                        SegmentedButton<String>(
                          segments: [
                            for (final e in _sections.entries)
                              ButtonSegment(
                                  value: e.key,
                                  label: Text(e.value.$1,
                                      key: ValueKey('choose-' + e.key))),
                          ],
                          showSelectedIcon: false,
                          selected: {_left},
                          onSelectionChanged: (values) =>
                              change('left', values.single),
                        ),
                        const SizedBox(height: 24),
                        const Text('桌面伙伴',
                            style: TextStyle(color: _muted, fontSize: 14)),
                        const SizedBox(height: 12),
                        Row(children: [
                          for (final kind in ['fox', 'anime']) ...[
                            if (kind == 'anime') const SizedBox(width: 12),
                            Expanded(
                                child: Semantics(
                              button: true,
                              selected: _character.value == kind,
                              child: InkWell(
                                key: ValueKey('character-' + kind),
                                onTap: () => change('character', kind),
                                borderRadius: BorderRadius.circular(22),
                                child: AnimatedContainer(
                                  duration: const Duration(milliseconds: 190),
                                  decoration: BoxDecoration(
                                      color: _character.value == kind
                                          ? Colors.white12
                                          : const Color(0x0fffffff),
                                      borderRadius: BorderRadius.circular(22),
                                      border: Border.all(
                                          color: _character.value == kind
                                              ? Colors.white70
                                              : Colors.transparent)),
                                  padding: const EdgeInsets.all(9),
                                  child: Column(children: [
                                    SizedBox(
                                        height: 132,
                                        width: double.infinity,
                                        child: TickerMode(
                                            enabled: false,
                                            child: _portrait(kind == 'anime',
                                                'idle', _info))),
                                    Text(kind == 'anime' ? '芙莉莲' : '小助手',
                                        style: const TextStyle(fontSize: 16)),
                                    const SizedBox(height: 5),
                                  ]),
                                ),
                              ),
                            )),
                          ],
                        ]),
                        const Divider(height: 32, color: Colors.white12),
                        SwitchListTile(
                          key: const Key('custom-lock'),
                          contentPadding: EdgeInsets.zero,
                          activeThumbColor: _mint,
                          title: const Text('Jimi 锁屏'),
                          value: _customLock,
                          onChanged:
                              saving ? null : (v) => systemChange('lock', v),
                        ),
                        const SizedBox(height: 10),
                        Wrap(spacing: 8, children: [
                          FilledButton.tonalIcon(
                              key: const Key('sync-wallpaper'),
                              onPressed: saving
                                  ? null
                                  : () async {
                                      final confirmed = await showDialog<bool>(
                                          context: ctx,
                                          builder: (popup) => AlertDialog(
                                                  title:
                                                      const Text('替换主屏和锁屏壁纸？'),
                                                  actions: [
                                                    TextButton(
                                                        onPressed: () =>
                                                            Navigator.pop(
                                                                popup, false),
                                                        child:
                                                            const Text('取消')),
                                                    FilledButton(
                                                        onPressed: () =>
                                                            Navigator.pop(
                                                                popup, true),
                                                        child:
                                                            const Text('替换')),
                                                  ]));
                                      if (confirmed == true &&
                                          ctx.mounted &&
                                          ModalRoute.of(ctx)?.isCurrent ==
                                              true) {
                                        await systemChange('wallpaper');
                                      }
                                    },
                              icon:
                                  const Icon(Icons.wallpaper_rounded, size: 19),
                              label: const Text('同步壁纸')),
                          TextButton(
                              key: const Key('preview-lock'),
                              onPressed:
                                  saving ? null : () => systemChange('preview'),
                              child: const Text('预览锁屏')),
                        ]),
                        if (status != null)
                          Padding(
                              padding: const EdgeInsets.only(top: 8),
                              child: Text(status!,
                                  style: const TextStyle(color: _mint))),
                      ]),
                ));
          });
        },
      );
    } finally {
      _edit(false);
      _sheetContext = null;
    }
  }

  Widget _navigation() {
    final left = _sections[_left]!;
    final dock = GlassBottomTabs(
      selectedIndex: _tab,
      onSelected: _openTab,
      items: [
        GlassTabItem(label: left.$1, key: const Key('left'), icon: left.$2),
        const GlassTabItem(
            label: '桌面',
            key: Key('desktop'),
            icon: Icons.home_outlined,
            selectedIcon: Icons.home_rounded),
        const GlassTabItem(
            label: '聊天',
            key: Key('chat'),
            icon: Icons.chat_bubble_outline_rounded),
      ],
    );
    // Leave alpha and every neutral tone intact. Lighten the blue selection
    // within the dock only, without turning off refraction or overriding the
    // user's high-contrast preference. No extra wallpaper capture or blur.
    return Padding(
      padding: _dockPadding,
      child: MediaQuery.highContrastOf(context)
          ? dock
          : ColorFiltered(
              key: const Key('dock-ink'),
              colorFilter: const ColorFilter.matrix([
                .35,
                0,
                .65,
                0,
                0,
                0,
                .46,
                .54,
                0,
                0,
                0,
                0,
                1,
                0,
                0,
                0,
                0,
                0,
                1,
                0,
              ]),
              child: dock,
            ),
    );
  }

  Widget _dismissHandle({required bool controls}) => Semantics(
        button: true,
        label: '收起控制中心',
        child: GestureDetector(
          key: const Key('shade-grip'),
          behavior: HitTestBehavior.opaque,
          onTap: () => _select(1),
          child: SizedBox(
              width: double.infinity,
              height: 48,
              child: Icon(
                  controls
                      ? Icons.keyboard_arrow_up_rounded
                      : Icons.keyboard_arrow_down_rounded,
                  size: 32,
                  color: _muted)),
        ),
      );
}
