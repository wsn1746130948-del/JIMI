import 'dart:math' as math;

import 'package:flet/flet.dart';
import 'package:flutter/material.dart';

import 'music_deck.dart';
import 'music_host.dart';
import 'music_library.dart';
import 'music_navigation.dart';
import 'music_session.dart';

/// The Python row only supplies the account scope and the committed search
/// query. There is no audio, file path or per-frame update in the Flet tree.
class LifeMusicControl extends StatelessWidget {
  const LifeMusicControl({super.key, required this.control});
  final Control control;

  @override
  Widget build(BuildContext context) {
    final music = MusicHost.of(context, control.getString('cache_scope', '')!);
    final query = control.getString('query', '')!.trim();
    final empty = query.isEmpty ? null : control.buildWidget('empty_state');
    return LayoutControl(control: control, child: music == null
        ? empty ?? const SizedBox.shrink()
        : LifeMusicView(key: ObjectKey(music), music: music, query: query,
            dark: control.getBool('dark', false)!, empty: empty));
  }
}

class LifeMusicView extends StatefulWidget {
  const LifeMusicView({super.key, required this.music, this.query = '', this.dark = false, this.empty});
  final MusicSession music;
  final String query;
  final bool dark;
  final Widget? empty;

  @override
  State<LifeMusicView> createState() => _LifeMusicViewState();
}

class _LifeMusicViewState extends State<LifeMusicView> {
  bool _attached = false, _expanded = false;
  final _deckKey = GlobalKey(debugLabel: 'life-music-origin');
  MusicSession get music => widget.music;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    // A retained primary tab may be offstage. It needs neither a position
    // stream nor an animation, but its shared session must keep playing.
    final visible = TickerMode.valuesOf(context).enabled;
    if (_attached == visible) return;
    _attached = visible;
    if (visible) {
      music.attach(playback: widget.query.isEmpty);
    } else {
      music.detach();
    }
  }

  @override
  void dispose() {
    if (_attached) music.detach();
    super.dispose();
  }

  Future<void> _play(LibrarySong song) async {
    final nav = MusicNavigation.of(context);
    final request = nav.generation;
    if (await _startSong(music, song) && mounted && _attached &&
        request == nav.generation) _full(context, music.reading);
  }

  Future<void> _showLibrary(BuildContext anchor, {bool focus = false, String query = ''}) async {
    final nav = MusicNavigation.of(anchor);
    final request = nav.generation;
    final started = await _pickSong(anchor, music, focus: focus, query: query);
    if (started && mounted && _attached && request == nav.generation &&
        widget.query.isNotEmpty) _full(context, music.reading);
  }

  Future<void> _full(BuildContext anchor, bool reading) async {
    if (_expanded || music.closed.value) return;
    final theme = Theme.of(anchor);
    final owner = music;
    final navigator = Navigator.of(anchor, rootNavigator: true);
    final overlay = navigator.overlay!.context.findRenderObject();
    final box = _deckKey.currentContext?.findRenderObject();
    final reduce = MediaQuery.disableAnimationsOf(anchor);
    Rect? origin;
    if (box is RenderBox && box.attached && box.hasSize &&
        overlay is RenderBox && overlay.attached && overlay.hasSize) {
      final rect = box.localToGlobal(Offset.zero, ancestor: overlay) & box.size;
      if (rect.isFinite && !rect.isEmpty && rect.overlaps(Offset.zero & overlay.size)) {
        origin = rect;
      }
    }
    _expanded = true;
    owner.reading = reading;
    try {
      await navigator.push<void>(PageRouteBuilder<void>(
        transitionDuration: reduce ? Duration.zero : const Duration(milliseconds: 410),
        reverseTransitionDuration: reduce ? Duration.zero : const Duration(milliseconds: 310),
        pageBuilder: (_, _, _) => MusicRouteGuard(session: owner, player: true, child: Theme(data: theme,
          child: Material(color: const Color(0xff111326),
            child: Builder(builder: (context) => _deck(context, owner, full: true,
                expand: (_) => Navigator.of(context).pop()))))),
        transitionsBuilder: (_, animation, _, child) => reduce ? child :
            _PlayerExpansion(animation: animation, origin: origin, child: child),
      ));
    } finally {
      _expanded = false;
      if (mounted && !owner.closed.value) setState(() {});
    }
  }

  Widget _content(BuildContext context) {
    if (widget.query.isNotEmpty) {
      return MusicMatches(music: music, query: widget.query, compact: true,
        empty: widget.empty, play: _play,
        more: () => _showLibrary(context, query: widget.query));
    }
    Widget button(IconData icon, String name, VoidCallback action) => Expanded(
      child: TextButton.icon(
        onPressed: action, icon: Icon(icon, size: 20),
        style: TextButton.styleFrom(minimumSize: const Size(0, 46),
            padding: const EdgeInsets.symmetric(horizontal: 3),
            foregroundColor: Theme.of(context).colorScheme.onSurface.withValues(alpha: .78)),
        label: FittedBox(fit: BoxFit.scaleDown, child: Text(name, maxLines: 1)),
      ),
    );
    return LayoutBuilder(builder: (context, constraints) {
      final limit = (constraints.maxHeight - 56) * 1.623;
      final width = math.min(560.0, math.min(constraints.maxWidth, math.max(0.0, limit)));
      return Align(alignment: Alignment.topCenter, heightFactor: 1, child: MusicCardBoundary(child: SizedBox(
        width: width, child: Column(mainAxisSize: MainAxisSize.min, children: [
          KeyedSubtree(key: _deckKey,
            child: _deck(context, music, expand: (reading) => _full(context, reading))),
          const SizedBox(height: 4),
          Material(type: MaterialType.transparency, child: Row(children: [
            button(Icons.search_rounded, '搜歌', () => _showLibrary(context, focus: true)),
            button(Icons.queue_music_rounded, '播放列表', () => _showLibrary(context)),
            button(Icons.open_in_full_rounded, '全屏', () => _full(context, music.reading)),
          ])),
        ]),
      )));
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final brightness = widget.dark ? Brightness.dark : Brightness.light;
    if (theme.brightness == brightness) return _content(context);
    return Theme(data: theme.copyWith(colorScheme: ColorScheme.fromSeed(
        seedColor: theme.colorScheme.primary, brightness: brightness)),
        child: Builder(builder: _content));
  }
}

/// Clip a single full-size player to the actual on-screen card. Keeping the
/// child at its final dimensions avoids reflowing lyrics and swapping layouts
/// for every intermediate width. No screenshot or second audio session.
class _PlayerExpansion extends StatelessWidget {
  const _PlayerExpansion({required this.animation, required this.origin, required this.child});
  final Animation<double> animation;
  final Rect? origin;
  final Widget child;

  @override
  Widget build(BuildContext context) => LayoutBuilder(builder: (_, constraints) {
    final size = constraints.biggest;
    final screen = Offset.zero & size;
    final start = origin ?? Rect.fromLTWH(16, size.height * .72,
        math.max(1, size.width - 32), size.height * .28);
    return AnimatedBuilder(
      animation: animation,
      child: RepaintBoundary(child: child),
      builder: (_, content) {
        final t = const Cubic(.22, .78, .18, 1).transform(animation.value);
        final rect = Rect.lerp(start, screen, t)!;
        final radius = start.width * .067 * (1 - t);
        return Stack(fit: StackFit.expand, children: [
          Positioned.fromRect(rect: rect, child: ClipRRect(
            key: const ValueKey('music-expansion-window'),
            borderRadius: BorderRadius.circular(radius),
            child: OverflowBox(
              minWidth: size.width, maxWidth: size.width,
              minHeight: size.height, maxHeight: size.height,
              child: Transform.scale(
                scale: math.max(rect.width / size.width, rect.height / size.height),
                child: Opacity(opacity: (t * 2.1).clamp(0.0, 1.0), child: content),
              ),
            ),
          )),
        ]);
      },
    );
  });
}

// A search may finish refreshing while a route opened from its first rows is
// still on screen. Full-screen actions must not capture a recycled row State.
Future<bool> _startSong(MusicSession music, LibrarySong song) async {
  if (music.closed.value) return false;
  if (song.openId.isNotEmpty) return music.playOpen(song);
  if (song.ref.isNotEmpty) return music.playSource(song);
  if (song.index >= 0 && (!music.hasTrack || music.external || song.index != music.index)) {
    return await music.call('choose', {'index': song.index}) == true;
  }
  if (!music.playing) return await music.call('play') == true;
  return true;
}

Future<bool> _pickSong(BuildContext anchor, MusicSession music,
    {bool focus = false, String query = '', bool favorites = false}) async {
  final song = await musicSheet<LibrarySong>(anchor, music,
      MusicLibrary(music: music, focus: focus, query: query, favorites: favorites));
  return song != null && await _startSong(music, song);
}

Widget _deck(BuildContext anchor, MusicSession music,
    {bool full = false, required ValueChanged<bool> expand}) => MusicDeck(
  music: music, fullscreen: full, startLyrics: music.reading,
  library: () => _pickSong(anchor, music),
  favorites: () => _pickSong(anchor, music, favorites: true),
  sources: () => musicSheet<void>(anchor, music, MusicSources(music: music)),
  search: () => _pickSong(anchor, music, focus: true),
  settings: () {
    if (music.hasTrack) {
      musicSheet<void>(anchor, music, LyricSettings(music: music));
    } else {
      _pickSong(anchor, music);
    }
  },
  expand: expand,
);
