part of 'wired_ultra.dart';

/// Listen for Jimi's empty marker instead of waking the desktop every second.
/// No speech, credentials or file contents cross into the launcher.
Stream<bool> rigPlaybackSignal(Directory cache) {
  final marker = File('${cache.path}${Platform.pathSeparator}rig-playing');
  final state = StreamController<bool>();
  StreamSubscription<FileSystemEvent>? events;
  Timer? expiry, fallback;
  int generation = 0;

  Future<void> read() async {
    final request = ++generation;
    final stamp = await marker.stat();
    if (!state.hasListener || request != generation) return;
    expiry?.cancel();
    final age = DateTime.now().difference(stamp.modified).inMilliseconds;
    final playing = stamp.size == 0 && age >= 0 && age < 1800;
    state.add(playing);
    if (playing) {
      expiry =
          Timer(Duration(milliseconds: 1800 - age), () => state.add(false));
    }
  }

  void unavailable() {
    if (!state.hasListener) return;
    fallback ??= Timer.periodic(const Duration(seconds: 1), (_) => read());
  }

  state.onListen = () {
    try {
      // A file watcher misses first creation and replacement. Observe only
      // the immediate cache directory and discard unrelated notifications.
      events = cache.watch().listen((event) {
        if (event.path == marker.path) unawaited(read());
      },
          onError: (_) => unavailable(),
          onDone: unavailable,
          cancelOnError: true);
    } on Exception {
      unavailable();
    } on UnsupportedError {
      unavailable();
    }
    unawaited(read());
  };
  state.onCancel = () async {
    generation++;
    expiry?.cancel();
    fallback?.cancel();
    await events?.cancel();
  };
  return state.stream.distinct();
}

/// A single reversible progress for workspace, scrim and drawer. Coordinates
/// are logical pixels. The 300 dp travel is independent of the grid height.
class _LauncherMotion {
  static double range(double height) => math.min(300, height * .55);
  static double phase(double progress, double begin, double end) =>
      ((progress - begin) / (end - begin)).clamp(0.0, 1.0);
  static double grid(double p) => phase(p, .34, .76);
  static double workspace(double p) => 1 - phase(p, 0, .38);
  static double scrim(double p) => Curves.easeInOut.transform(phase(p, 0, .58));
  static Color surface(Brightness brightness) => brightness == Brightness.dark
      ? const Color(0xff10141b)
      : const Color(0xffeff5fd);

  // Keep the release tangent continuous when the user flings. The last
  // control point is horizontal so a stop never overshoots a page boundary.
  static (Duration, Curve) settle(double remaining, double rate, bool save) {
    final base = save ? 235.0 : 320.0;
    final duration = (base * math.sqrt(remaining)).clamp(96.0, base);
    final ms = rate <= .1
        ? duration
        : math.min(duration, (2400 * remaining / rate).clamp(90.0, base));
    final slope = (rate * ms / (1000 * remaining)).clamp(0.0, 4.5);
    final curve = rate > .1
        ? Cubic(.2, .2 * slope, .28, 1)
        : const Cubic(.18, .72, .22, 1);
    return (Duration(milliseconds: ms.round()), curve);
  }
}

/// Give the same drag to the panel only after the grid reaches the first row.
/// ScrollPosition handles upward scrolling and ballistic deceleration normally.
class _DrawerScroll extends ScrollController {
  _DrawerScroll(
      {required this.canPull, required this.move, required this.release})
      : super(keepScrollOffset: false);
  final bool Function() canPull;
  final ValueChanged<double> move, release;
  @override
  ScrollPosition createScrollPosition(ScrollPhysics physics,
          ScrollContext context, ScrollPosition? oldPosition) =>
      _DrawerPosition(
          owner: this,
          physics: physics,
          context: context,
          oldPosition: oldPosition);
}

class _DrawerPosition extends ScrollPositionWithSingleContext {
  _DrawerPosition(
      {required this.owner,
      required super.physics,
      required super.context,
      super.oldPosition})
      : super(keepScrollOffset: false);
  final _DrawerScroll owner;
  bool _pulling = false;
  @override
  void applyUserOffset(double delta) {
    if (!_pulling &&
        delta > 0 &&
        pixels <= minScrollExtent &&
        owner.canPull()) {
      _pulling = true;
    }
    if (_pulling) {
      owner.move(delta);
    } else {
      super.applyUserOffset(delta);
    }
  }

  @override
  void goBallistic(double velocity) {
    if (_pulling) {
      _pulling = false;
      goIdle();
      if (owner.canPull()) owner.release(-velocity);
    } else {
      super.goBallistic(velocity);
    }
  }
}

class _LaunchTile extends StatefulWidget {
  const _LaunchTile(
      {super.key,
      required this.app,
      required this.icon,
      required this.pinned,
      required this.drawer,
      required this.open,
      required this.pin});
  final RigApp app;
  final Widget icon;
  final bool pinned, drawer;
  final ValueChanged<Rect> open;
  final VoidCallback pin;
  @override
  State<_LaunchTile> createState() => _LaunchTileState();
}

class _LaunchTileState extends State<_LaunchTile> {
  final _anchor = GlobalKey();
  bool _pressed = false;
  void _launch() {
    final box = _anchor.currentContext?.findRenderObject();
    if (box is RenderBox && box.hasSize && box.attached) {
      widget.open(box.localToGlobal(Offset.zero) & box.size);
    }
  }

  @override
  Widget build(BuildContext context) {
    final light = widget.drawer &&
        MediaQuery.platformBrightnessOf(context) == Brightness.light;
    final ink = light ? const Color(0xff18202b) : Colors.white;
    return Semantics(
        button: true,
        label: widget.app.name,
        excludeSemantics: true,
        onTap: _launch,
        onLongPress: widget.pin,
        onLongPressHint: widget.pinned ? '从桌面移除' : '固定到桌面',
        child: InkWell(
            key: ValueKey('app-' + widget.app.id),
            onTap: _launch,
            onLongPress: widget.pin,
            highlightColor: Colors.transparent,
            splashFactory: NoSplash.splashFactory,
            onHighlightChanged: (v) {
              if (mounted && v != _pressed) setState(() => _pressed = v);
            },
            borderRadius: BorderRadius.circular(18),
            child:
                Column(mainAxisAlignment: MainAxisAlignment.center, children: [
              SizedBox.square(
                  key: _anchor,
                  dimension: 52,
                  child: AnimatedScale(
                      scale: _pressed ? .91 : 1,
                      duration: MediaQuery.disableAnimationsOf(context)
                          ? Duration.zero
                          : Duration(milliseconds: _pressed ? 75 : 165),
                      curve: Curves.easeOutCubic,
                      child: Stack(fit: StackFit.expand, children: [
                        widget.icon,
                        if (widget.drawer && widget.pinned)
                          const Positioned(
                              right: 0,
                              top: 0,
                              child: CircleAvatar(
                                  radius: 8,
                                  backgroundColor: _mint,
                                  child: Icon(Icons.push_pin_rounded,
                                      color: _night, size: 11))),
                      ]))),
              const SizedBox(height: 6),
              Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 3),
                  child: Text(widget.app.name,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                          fontSize: 12.5,
                          fontWeight: FontWeight.w500,
                          color: ink,
                          shadows: widget.drawer
                              ? null
                              : const [Shadow(color: _night, blurRadius: 8)])))
            ])));
  }
}
