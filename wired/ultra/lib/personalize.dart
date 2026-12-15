part of 'wired_ultra.dart';

// GlassBottomTabs has a 64 dp track and room above and below for lens travel.
const _dockPadding = EdgeInsets.fromLTRB(26, 11, 26, 10);
const _dockTrackHeight = 64.0;

const _sections = <String, (String, IconData)>{
  'life': ('生活', Icons.eco_outlined),
  'video': ('视频', Icons.play_circle_outline_rounded),
  'anime': ('动漫', Icons.auto_awesome_outlined),
};

extension _Personalize on _SurfaceState {
  Future<void> _loadAppearance() async {
    try {
      final p = await host.preferences();
      if (!mounted) return;
      if (_sections.containsKey(p['left'])) _setLeft(p['left']!);
      _character.value = p['character'] == 'anime' ? 'anime' : 'fox';
    } on PlatformException {
      _tip('桌面偏好暂时无法读取');
    } on MissingPluginException {
      // A host without preferences still supports the original assistant.
    }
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
    HapticFeedback.selectionClick();
    try {
      await showModalBottomSheet<void>(
        context: context,
        backgroundColor: const Color(0xff101f36),
        barrierColor: const Color(0x96061325),
        showDragHandle: true,
        useSafeArea: true,
        isScrollControlled: true,
        builder: (sheet) {
          _sheetContext = sheet;
          return StatefulBuilder(builder: (ctx, refresh) {
            var saving = false;
            Future<void> change(String key, String v) async {
              if (saving) return;
              saving = true;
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
                                          ? const Color(0x2500f2d0)
                                          : const Color(0x0fffffff),
                                      borderRadius: BorderRadius.circular(22),
                                      border: Border.all(
                                          color: _character.value == kind
                                              ? _mint
                                              : Colors.white12)),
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
                        const SizedBox(height: 14),
                        const Text('点伙伴后按麦克风，说“换成芙莉莲”或“换回小助手”。',
                            style: TextStyle(color: _muted, height: 1.5)),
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
    return Padding(
        padding: _dockPadding,
        child: GlassBottomTabs(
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
        ));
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
