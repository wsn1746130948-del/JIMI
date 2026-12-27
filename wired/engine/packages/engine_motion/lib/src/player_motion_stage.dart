import 'dart:async';
import 'dart:math' as math;
import 'dart:ui' show lerpDouble;

import 'package:flutter/foundation.dart' show ValueListenable;
import 'package:flutter/material.dart';
import 'package:flutter/scheduler.dart';

import 'motion_flow.dart' show MotionBinding;

import '../glass.dart'
    show GlassScene, GlassControl, GlassIconButton, GlassButton;

/// Host commands select a destination. Layout, interpolation and touch handling
/// stay together in the Flutter stage.
enum PlayerLevel { mini, player, lyrics }

class PlayerMotionController extends ChangeNotifier {
  PlayerMotionController({
    PlayerLevel initialLevel = PlayerLevel.mini,
    this.onDispose,
  }) : _level = initialLevel;

  final ValueChanged<PlayerMotionController>? onDispose;
  PlayerLevel _level;
  bool _disposed = false;
  PlayerLevel get level => _level;
  bool get isDisposed => _disposed;

  void showPlayer() => _go(PlayerLevel.player);
  void showLyrics() => _go(PlayerLevel.lyrics);
  void minimize() => _go(PlayerLevel.mini);
  void stepBack() {
    switch (level) {
      case PlayerLevel.lyrics:
        showPlayer();
      case PlayerLevel.player:
        minimize();
      case PlayerLevel.mini:
        break;
    }
  }

  void _go(PlayerLevel level) {
    if (_disposed) return;
    _level = level;
    notifyListeners();
  }

  @override
  void dispose() {
    if (_disposed) return;
    _disposed = true;
    _level = PlayerLevel.mini;
    notifyListeners();
    super.dispose();
    onDispose?.call(this);
  }
}

/// Optional controlled mode for any backend. Positions only rebuild the time
/// display. A negative active line means there is currently no caption.
final class PlayerTransport {
  const PlayerTransport({
    required this.playing,
    required this.onToggle,
    required this.position,
    required this.activeLine,
    this.followActiveLine = true,
    this.onSeek,
    this.onLine,
    this.onPrevious,
    this.onNext,
    this.onAdd,
    this.onImport,
  });

  final bool playing;
  final VoidCallback onToggle;
  final ValueListenable<Duration> position;
  final ValueListenable<int> activeLine;
  final bool followActiveLine;
  final ValueChanged<Duration>? onSeek;
  final ValueChanged<int>? onLine;
  final VoidCallback? onPrevious, onNext, onAdd, onImport;
}

/// An inline mini player whose *same* cover, title and artist expand to a
/// full player, then move into a lyrics header. Pass the entire window bounds:
/// only the controls and collapsed source respect system safe insets.
///
/// Without [transport] this retains the standalone motion preview. In
/// controlled mode the host owns playback, timestamps and audio lifecycle.
class PlayerMotionStage extends StatefulWidget {
  const PlayerMotionStage({
    super.key,
    required this.artwork,
    required this.title,
    required this.artist,
    required this.lyrics,
    this.transport,
    this.background,
    this.miniBottomInset = 0,
    this.controller,
    this.binding,
    this.onSettled,
    this.trackDuration = const Duration(minutes: 3, seconds: 24),
    this.initialPosition = Duration.zero,
    this.transitionDuration = const Duration(milliseconds: 470),
  })  : assert(controller == null || binding == null),
        assert(trackDuration > Duration.zero),
        assert(transitionDuration >= Duration.zero);

  final Widget artwork;
  final String title;
  final String artist;
  final List<String> lyrics;
  final PlayerTransport? transport;
  final Widget? background;

  /// Additional clearance for floating bottom navigation in the mini pose.
  /// Expanded playback and lyrics use only the actual platform insets.
  final double miniBottomInset;
  final PlayerMotionController? controller;

  /// Binds mini, player and lyrics (in that order) to a host navigation flow.
  /// That flow owns timing, drag arbitration and the system back destination.
  final MotionBinding? binding;
  final ValueChanged<PlayerLevel>? onSettled;
  final Duration trackDuration;
  final Duration initialPosition;
  final Duration transitionDuration;

  static const miniKey = ValueKey('engine_motion.player.open');
  static const coverKey = ValueKey('engine_motion.player.cover');
  static const titleKey = ValueKey('engine_motion.player.title');
  static const handleKey = ValueKey('engine_motion.player.handle');
  static const backKey = ValueKey('engine_motion.player.back');
  static const lyricsKey = ValueKey('engine_motion.player.lyrics');
  static const playKey = ValueKey('engine_motion.player.play');
  static const progressKey = ValueKey('engine_motion.player.progress');

  @override
  State<PlayerMotionStage> createState() => _PlayerMotionStageState();
}

class _PlayerMotionStageState extends State<PlayerMotionStage>
    with TickerProviderStateMixin, WidgetsBindingObserver {
  AnimationController? _standaloneClock;
  AnimationController get _motion => _standaloneClock!;
  Listenable get _progress => widget.binding ?? _motion;
  double get _position => widget.binding?.position ?? _motion.value;
  bool get _detached => widget.binding?.detached ?? _intent.isDisposed;
  PlayerLevel get _level {
    final binding = widget.binding;
    return binding == null
        ? _intent.level
        : PlayerLevel.values[binding.targetLevel];
  }

  void _select(PlayerLevel level) {
    final binding = widget.binding;
    if (binding != null) {
      unawaited(binding.select(level.index));
    } else {
      _intent._go(level);
    }
  }

  void _back() {
    if (_level != PlayerLevel.mini)
      _select(PlayerLevel.values[_level.index - 1]);
  }

  late PlayerMotionController _intent;
  late int _elapsedMs;
  int get _totalMs => math.max(1, widget.trackDuration.inMilliseconds);

  Timer? _timer;
  final _lyricScroll = ScrollController(keepScrollOffset: false);
  int? _lastFollowed;
  bool _playing = false;
  bool _reduce = false;
  bool _tickersEnabled = true;
  bool _foreground = true;
  PlayerLevel _lastSettled = PlayerLevel.mini;
  double? _drag;
  int? _dragBase;
  double _dragFloor = 0;
  int _sequence = 0;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    final lifecycle = WidgetsBinding.instance.lifecycleState;
    _foreground = lifecycle == null || lifecycle == AppLifecycleState.resumed;
    _bind();
    _elapsedMs = widget.initialPosition.inMilliseconds.clamp(0, _totalMs);
  }

  void _bind() {
    final binding = widget.binding;
    if (binding != null) {
      if (binding.levels != PlayerLevel.values.length) {
        throw ArgumentError(
          'PlayerMotionStage.binding needs mini, player and lyrics destinations.',
        );
      }
      _lastSettled = PlayerLevel.values[binding.settledLevel];
      binding.addListener(_bindingChanged);
      return;
    }
    _standaloneClock = AnimationController(
      vsync: this,
      upperBound: 2,
      animationBehavior: AnimationBehavior.preserve,
    )..addStatusListener(_motionStatus);
    _intent = widget.controller ?? PlayerMotionController();
    if (!_intent.isDisposed) _intent.addListener(_handleIntent);
    _lastSettled = _intent.level;
    _motion.value = _lastSettled.index.toDouble();
  }

  void _bindingChanged() {
    final binding = widget.binding!;
    if (binding.detached) {
      _playing = false;
      _syncPlayback();
      return;
    }
    final settled = PlayerLevel.values[binding.settledLevel];
    if (_lastSettled == settled) return;
    _lastSettled = settled;
    final sequence = ++_sequence;
    scheduleMicrotask(() {
      if (mounted && sequence == _sequence && !binding.detached) {
        widget.onSettled?.call(settled);
      }
    });
  }

  void _unbind(PlayerMotionStage previous) {
    ++_sequence;
    final binding = previous.binding;
    if (binding != null) {
      binding.removeListener(_bindingChanged);
      return;
    }
    _intent.removeListener(_handleIntent);
    if (previous.controller == null) _intent.dispose();
    _standaloneClock?.dispose();
    _standaloneClock = null;
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _reduce = MediaQuery.disableAnimationsOf(context);
    _tickersEnabled = TickerMode.valuesOf(context).enabled;
    if (widget.binding == null &&
        _reduce &&
        (_motion.isAnimating || _drag != null)) {
      _drag = null;
      _drive();
    }
    _syncPlayback();
  }

  @override
  void didUpdateWidget(PlayerMotionStage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.transport != widget.transport) {
      _playing = false;
      _syncPlayback();
    }
    if (oldWidget.controller != widget.controller ||
        oldWidget.binding != widget.binding) {
      _unbind(oldWidget);
      _drag = null;
      _bind();
    }
    _elapsedMs = _elapsedMs.clamp(0, _totalMs);
    if (widget.binding == null &&
        oldWidget.transitionDuration != widget.transitionDuration &&
        _motion.isAnimating) {
      _drive();
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _foreground = state == AppLifecycleState.resumed;
    _syncPlayback();
  }

  void _syncPlayback() {
    if (widget.transport != null ||
        !_playing ||
        !_foreground ||
        !_tickersEnabled ||
        _detached) {
      _timer?.cancel();
      _timer = null;
      return;
    }
    var lastTick = 0;
    _timer ??= Timer.periodic(const Duration(seconds: 1), (timer) {
      final delta = timer.tick - lastTick;
      lastTick = timer.tick;
      setState(() {
        _elapsedMs = math.min(_totalMs, _elapsedMs + 1000 * delta);
        if (_elapsedMs == _totalMs) _playing = false;
      });
      if (!_playing) _syncPlayback();
    });
  }

  void _togglePlay() {
    final transport = widget.transport;
    if (transport != null) {
      transport.onToggle();
      return;
    }
    setState(() {
      if (!_playing && _elapsedMs >= _totalMs) _elapsedMs = 0;
      _playing = !_playing;
    });
    _syncPlayback();
  }

  void _seek(double fraction) {
    setState(() => _elapsedMs = (fraction.clamp(0.0, 1.0) * _totalMs).round());
  }

  void _handleIntent() {
    // An engine may release its controller while an ancestor is unmounting.
    if (SchedulerBinding.instance.schedulerPhase ==
        SchedulerPhase.persistentCallbacks) {
      final owner = _intent;
      SchedulerBinding.instance.addPostFrameCallback((_) {
        if (mounted && widget.binding == null && identical(_intent, owner))
          _handleIntent();
      });
      return;
    }
    if (_intent.isDisposed) {
      _playing = false;
      _syncPlayback();
    }
    final wasDragging = _drag != null;
    _drag = null;
    if (!wasDragging &&
        _motion.isAnimating &&
        _intent.level == _target &&
        !_intent.isDisposed) return;
    setState(_drive);
  }

  PlayerLevel? _target;
  void _motionStatus(AnimationStatus status) {
    if (status == AnimationStatus.completed ||
        status == AnimationStatus.dismissed) _settled();
  }

  void _settled() {
    if (_drag != null ||
        _motion.value != _intent.level.index.toDouble() ||
        _lastSettled == _intent.level) return;
    final level = _lastSettled = _intent.level;
    final sequence = _sequence;
    scheduleMicrotask(() {
      if (mounted && sequence == _sequence && !_intent.isDisposed) {
        widget.onSettled?.call(level);
      }
    });
  }

  void _drive() {
    final level = _target = _intent.level;
    final to = level.index.toDouble();
    _sequence++;
    final distance = (to - _motion.value).abs();
    if (distance == 0 ||
        _reduce ||
        _intent.isDisposed ||
        widget.transitionDuration == Duration.zero) {
      _motion.value = to;
      _settled();
      return;
    }
    _motion.animateTo(
      to,
      duration: widget.transitionDuration * distance,
      curve: const Cubic(.45, 0, .55, 1),
    );
  }

  void _beginDrag(DragStartDetails _) {
    final binding = widget.binding;
    if (binding != null) {
      binding.beginReturn();
      return;
    }
    if (_intent.level == PlayerLevel.mini || _intent.isDisposed) return;
    _motion.stop();
    _dragBase = _intent.level.index;
    _drag = _motion.value;
    _dragFloor = math.min(_motion.value, (_dragBase! - 1).toDouble());
  }

  void _updateDrag(DragUpdateDetails details, double height) {
    final delta = details.delta.dy / math.max(1, height * .76);
    final binding = widget.binding;
    if (binding != null) {
      binding.dragBy(delta);
      return;
    }
    if (_drag == null) return;
    // The lower bound may already lie behind the current pose during a rapid
    // multi-level command. Never jump forward to it at pointer-down.
    _drag = (_drag! - delta).clamp(_dragFloor, _dragBase!.toDouble());
    if (!_reduce) _motion.value = _drag!;
  }

  void _endDrag([DragEndDetails? details]) {
    final binding = widget.binding;
    if (binding != null) {
      binding.endReturn(
        confirm: details != null &&
            (binding.returnDistance > .30 ||
                (details.primaryVelocity ?? 0) > 780),
      );
      return;
    }
    final drag = _drag;
    if (drag == null) return;
    final moveBack = details != null &&
        (drag < _dragBase! - .30 || (details.primaryVelocity ?? 0) > 780);
    _drag = null;
    if (moveBack) {
      _intent.stepBack();
    } else {
      _drive();
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _lyricScroll.dispose();
    _timer?.cancel();
    _unbind(widget);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final safe = MediaQuery.paddingOf(context);
    final inherited = GlassScene.themeOf(context);
    final glassTheme = inherited.copyWith(
      refraction: math.min(inherited.refraction, .26),
      specularStrength: math.min(inherited.specularStrength, .22),
    );
    return LayoutBuilder(
      builder: (context, constraints) {
        final size = constraints.biggest;
        if (!size.isFinite) {
          throw FlutterError(
            'PlayerMotionStage requires finite width and height.',
          );
        }
        if (size.isEmpty) return const SizedBox.shrink();
        final layout = _PlayerLayout(size, safe, widget.miniBottomInset);
        // A pose only repositions these sections. Create them lazily once
        // per layout, playback update or host change, keeping touch/scroll
        // states and the actual transform live through every movement.
        late final controls = _controls();
        late final lines = _lines();
        return AnimatedBuilder(
          animation: _progress,
          builder: (context, _) {
            final p = _position.clamp(0.0, 1.0);
            final l = (_position - 1).clamp(0.0, 1.0);
            final active = !_detached && (_level != PlayerLevel.mini || p > 0);
            final surface = Rect.lerp(layout.mini, Offset.zero & size, p)!;
            final cover = layout.mix(
              layout.miniCover,
              layout.playerCover,
              layout.lyricCover,
              p,
              l,
            );
            final title = layout.mix(
              layout.miniTitle,
              layout.playerTitle,
              layout.lyricTitle,
              p,
              l,
            );
            final titleSize = lerpDouble(lerpDouble(17, 32, p), 22, l)!;
            final artistSize = lerpDouble(lerpDouble(12, 17, p), 13, l)!;
            final timelineOpacity = (p * (1 - l)).clamp(0.0, 1.0);
            final local = -surface.topLeft;
            final radius = lerpDouble(25, 0, p)!;
            final showBack = active && _level != PlayerLevel.mini;
            final source = Stack(
              fit: StackFit.expand,
              children: [
                DecoratedBox(
                  decoration: BoxDecoration(
                    gradient: LinearGradient(
                      begin: Alignment.topLeft,
                      end: Alignment.bottomRight,
                      colors: [
                        Color.lerp(
                          const Color(0xFF472A49),
                          const Color(0xFF604052),
                          p,
                        )!,
                        const Color(0xFF35283B),
                        const Color(0xFF251E32),
                      ],
                    ),
                  ),
                ),
                const Positioned.fill(
                  child: CustomPaint(painter: _SleeveLines()),
                ),
              ],
            );
            final content = Listener(
              onPointerCancel: (_) => _endDrag(),
              child: GestureDetector(
                onVerticalDragStart: active ? _beginDrag : null,
                onVerticalDragUpdate:
                    active ? (d) => _updateDrag(d, size.height) : null,
                onVerticalDragEnd: active ? _endDrag : null,
                onVerticalDragCancel: active ? () => _endDrag() : null,
                child: Stack(
                  fit: StackFit.expand,
                  children: [
                    if (widget.background != null)
                      IgnorePointer(ignoring: active, child: widget.background),
                    if (!_detached)
                      Positioned.fromRect(
                        rect: surface,
                        child: ClipRRect(
                          borderRadius: BorderRadius.circular(radius),
                          child: GlassScene(
                            theme: glassTheme,
                            backdrop: source,
                            backdropChanges: _progress,
                            child: Stack(
                              fit: StackFit.expand,
                              children: [
                                if (_level == PlayerLevel.mini)
                                  Positioned.fill(
                                    child: GlassControl(
                                      key: PlayerMotionStage.miniKey,
                                      onPressed: () =>
                                          _select(PlayerLevel.player),
                                      semanticLabel: '展开播放器',
                                      surfaceSize: const Size.square(32),
                                      surfaceAlignment: AlignmentDirectional(
                                        (1 -
                                                130 /
                                                    math.max(
                                                      1.0,
                                                      surface.width - 32,
                                                    ))
                                            .clamp(-1.0, 1.0),
                                        0,
                                      ),
                                      radius: 16,
                                      constraints: const BoxConstraints(),
                                      tint: const Color(0x15543856),
                                      foregroundColor: Colors.white,
                                      child: const Icon(
                                        Icons.expand_less_rounded,
                                        size: 21,
                                        color: Colors.white,
                                      ),
                                    ),
                                  ),
                                // The original sleeve is composited once above the
                                // optical layer and never enters its input sampler.
                                Positioned.fromRect(
                                  key: const ValueKey(
                                    'engine_motion.player.cover_slot',
                                  ),
                                  rect: cover.shift(local),
                                  child: IgnorePointer(
                                    child: RepaintBoundary(
                                      key: PlayerMotionStage.coverKey,
                                      child: ClipRRect(
                                        borderRadius: BorderRadius.circular(
                                          lerpDouble(
                                            lerpDouble(13, 24, p),
                                            12,
                                            l,
                                          )!,
                                        ),
                                        child: widget.artwork,
                                      ),
                                    ),
                                  ),
                                ),
                                Positioned.fromRect(
                                  key: const ValueKey(
                                    'engine_motion.player.caption_slot',
                                  ),
                                  rect: title.shift(local),
                                  child: IgnorePointer(
                                    child: Column(
                                      crossAxisAlignment:
                                          CrossAxisAlignment.start,
                                      children: [
                                        Expanded(
                                          flex: 3,
                                          child: _TrackLabel(
                                            widget.title,
                                            titleSize,
                                            bold: true,
                                            key: PlayerMotionStage.titleKey,
                                          ),
                                        ),
                                        Expanded(
                                          flex: 2,
                                          child: _TrackLabel(
                                            widget.artist,
                                            artistSize,
                                          ),
                                        ),
                                      ],
                                    ),
                                  ),
                                ),
                                if (timelineOpacity > 0)
                                  Positioned.fromRect(
                                    rect: layout.controls
                                        .shift(local)
                                        .translate(0, (1 - p) * 32 + l * 32),
                                    child: IgnorePointer(
                                      ignoring: _level != PlayerLevel.player,
                                      child: ExcludeSemantics(
                                        excluding: _level != PlayerLevel.player,
                                        child: Opacity(
                                          opacity: timelineOpacity,
                                          child: controls,
                                        ),
                                      ),
                                    ),
                                  ),
                                if (l > 0)
                                  Positioned.fromRect(
                                    rect: layout.lyricLines
                                        .shift(local)
                                        .translate(0, (1 - l) * 52),
                                    child: IgnorePointer(
                                      ignoring: _level != PlayerLevel.lyrics,
                                      child: Opacity(
                                        opacity: l,
                                        child: lines,
                                      ),
                                    ),
                                  ),
                                if (_level == PlayerLevel.mini && p < .2)
                                  Positioned(
                                    right:
                                        surface.right - layout.mini.right + 12,
                                    top: layout.mini.center.dy + local.dy - 24,
                                    child: _playButton(),
                                  ),
                                if (showBack) ...[
                                  Positioned(
                                    left: layout.left + local.dx + 2,
                                    top: layout.top + local.dy + 3,
                                    child: GlassIconButton(
                                      key: PlayerMotionStage.backKey,
                                      tooltip: _level == PlayerLevel.lyrics
                                          ? '返回播放器'
                                          : '收起播放器',
                                      icon: _level == PlayerLevel.lyrics
                                          ? Icons.arrow_back_rounded
                                          : Icons.expand_more_rounded,
                                      foregroundColor: Colors.white,
                                      tint: _controlTint,
                                      onPressed: _back,
                                    ),
                                  ),
                                  Positioned(
                                    left: size.width / 2 + local.dx - 32,
                                    top: layout.top + local.dy,
                                    child: GlassControl(
                                      key: PlayerMotionStage.handleKey,
                                      passThrough: true,
                                      constraints:
                                          const BoxConstraints.tightFor(
                                        width: 64,
                                        height: 34,
                                      ),
                                      surfaceSize: const Size(46, 14),
                                      surfaceAlignment: Alignment.center,
                                      radius: 7,
                                      tint: _controlTint,
                                      child: SizedBox(
                                        width: 64,
                                        height: 34,
                                        child: Center(
                                          child: Container(
                                            width: 28,
                                            height: 3,
                                            decoration: BoxDecoration(
                                              color: Colors.white70,
                                              borderRadius:
                                                  BorderRadius.circular(4),
                                            ),
                                          ),
                                        ),
                                      ),
                                    ),
                                  ),
                                ],
                              ],
                            ),
                          ),
                        ),
                      ),
                  ],
                ),
              ),
            );
            if (widget.binding != null) return content;
            return PopScope<Object?>(
              canPop: !active,
              onPopInvokedWithResult: (didPop, _) {
                if (!didPop && active) _back();
              },
              child: content,
            );
          },
        );
      },
    );
  }

  static const _controlTint = Color(0x12584059);

  bool get _isPlaying => widget.transport?.playing ?? _playing;

  Widget _playButton() => GlassIconButton(
        key: PlayerMotionStage.playKey,
        onPressed: _togglePlay,
        tooltip: _isPlaying ? '暂停' : '播放',
        foregroundColor: Colors.white,
        iconSize: 28,
        tint: _controlTint,
        icon: _isPlaying ? Icons.pause_rounded : Icons.play_arrow_rounded,
      );

  static String _time(int ms) {
    final seconds = ms ~/ 1000;
    return '${seconds ~/ 60}:${(seconds % 60).toString().padLeft(2, '0')}';
  }

  Widget _controls() {
    final transport = widget.transport;
    final seek = transport?.onSeek;
    double? drag;
    Widget timeline(int ms) => StatefulBuilder(builder: (context, setLocal) {
          final elapsed =
              drag == null ? ms.clamp(0, _totalMs) : (drag! * _totalMs).round();
          return Column(mainAxisSize: MainAxisSize.min, children: [
            GlassControl(
              passThrough: true,
              key: const ValueKey('engine_motion.player.seek_glass'),
              constraints: const BoxConstraints(),
              radius: 22,
              tint: _controlTint,
              child: SliderTheme(
                data: SliderTheme.of(context).copyWith(
                  trackHeight: 3,
                  thumbShape: const RoundSliderThumbShape(
                    enabledThumbRadius: 6,
                  ),
                  overlayShape: const RoundSliderOverlayShape(
                    overlayRadius: 15,
                  ),
                  activeTrackColor: Colors.white,
                  thumbColor: Colors.white,
                  inactiveTrackColor: Colors.white24,
                ),
                child: Slider(
                  key: PlayerMotionStage.progressKey,
                  semanticFormatterCallback: (v) =>
                      _time((v * _totalMs).round()),
                  value: elapsed / _totalMs,
                  onChanged: transport == null
                      ? _seek
                      : seek == null
                          ? null
                          : (v) => setLocal(() => drag = v),
                  onChangeEnd: seek == null
                      ? null
                      : (v) {
                          setLocal(() => drag = null);
                          seek(Duration(milliseconds: (v * _totalMs).round()));
                        },
                ),
              ),
            ),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 10),
              child: Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  Text(_time(elapsed), style: _timeStyle),
                  Text(_time(_totalMs), style: _timeStyle),
                ],
              ),
            ),
          ]);
        });
    return LayoutBuilder(
      builder: (context, box) {
        final compact = box.maxHeight < 125;
        return FittedBox(
          fit: BoxFit.scaleDown,
          alignment: Alignment.topCenter,
          child: SizedBox(
            width: box.maxWidth,
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              if (transport == null)
                timeline(_elapsedMs)
              else
                ValueListenableBuilder<Duration>(
                  valueListenable: transport.position,
                  builder: (_, value, child) => timeline(value.inMilliseconds),
                ),
              SizedBox(height: compact ? 0 : 8),
              FittedBox(
                fit: BoxFit.scaleDown,
                child: SizedBox(
                  width: transport == null
                      ? box.maxWidth
                      : math.max(box.maxWidth, 244),
                  child: Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      if (transport?.onAdd case final add?)
                        _action('添加音频', Icons.playlist_add_rounded, add),
                      if (transport?.onPrevious case final previous?)
                        _action('上一首', Icons.skip_previous_rounded, previous),
                      _playButton(),
                      if (transport?.onNext case final next?)
                        _action('下一首', Icons.skip_next_rounded, next),
                      if (transport != null && box.maxWidth < 306)
                        GlassIconButton(
                          key: PlayerMotionStage.lyricsKey,
                          onPressed: () => _select(PlayerLevel.lyrics),
                          icon: Icons.notes_rounded,
                          tooltip: '歌词',
                          tint: _controlTint,
                          foregroundColor: Colors.white,
                        )
                      else
                        GlassButton(
                          key: PlayerMotionStage.lyricsKey,
                          onPressed: () => _select(PlayerLevel.lyrics),
                          icon: Icons.notes_rounded,
                          label: '歌词',
                          tint: _controlTint,
                          foregroundColor: Colors.white,
                        ),
                    ],
                  ),
                ),
              ),
            ]),
          ),
        );
      },
    );
  }

  static const _timeStyle = TextStyle(color: Color(0xFFD0C4D1), fontSize: 13);

  Widget _action(String label, IconData icon, VoidCallback invoke) =>
      GlassIconButton(
        tooltip: label,
        onPressed: invoke,
        foregroundColor: Colors.white,
        tint: _controlTint,
        icon: icon,
      );

  Widget _lines() {
    final transport = widget.transport;
    if (transport == null) return _lineList();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if (transport.onImport case final pick?)
          Padding(
            padding: const EdgeInsets.only(bottom: 12),
            child: GlassButton(
              icon: Icons.subtitles_outlined,
              label: '导入歌词或字幕',
              foregroundColor: Colors.white,
              tint: _controlTint,
              onPressed: pick,
            ),
          ),
        Expanded(
          child: ValueListenableBuilder<int>(
            valueListenable: transport.activeLine,
            builder: (_, current, child) => _lineList(current),
          ),
        ),
      ],
    );
  }

  Widget _lineList([int? active]) {
    if (widget.lyrics.isEmpty) {
      return const Align(
        alignment: Alignment.topLeft,
        child: Text('暂无歌词', style: TextStyle(color: Colors.white70)),
      );
    }
    final current = active ??
        math.min(
          widget.lyrics.length - 1,
          (_elapsedMs / _totalMs * widget.lyrics.length).floor(),
        );
    final timed = widget.transport?.followActiveLine == true && active != null;
    final height = MediaQuery.textScalerOf(context).scale(22) * 2.5 + 30;
    if (timed &&
        current >= 0 &&
        (current != _lastFollowed || !_lyricScroll.hasClients)) {
      final first = !_lyricScroll.hasClients;
      _lastFollowed = current;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted ||
            !_lyricScroll.hasClients ||
            widget.transport?.activeLine.value != current) return;
        final view = _lyricScroll.position;
        if (view.isScrollingNotifier.value) return;
        final offset = (height * (current + .5) - view.viewportDimension * .4)
            .clamp(0.0, view.maxScrollExtent);
        if (_reduce ||
            first ||
            (offset - view.pixels).abs() > view.viewportDimension) {
          _lyricScroll.jumpTo(offset);
        } else {
          unawaited(_lyricScroll.animateTo(offset,
              duration: const Duration(milliseconds: 220),
              curve: Curves.easeOutCubic));
        }
      });
    }
    return ListView.builder(
      controller: _lyricScroll,
      itemExtent: timed ? height : null,
      padding: const EdgeInsets.only(bottom: 18),
      itemCount: widget.lyrics.length,
      itemBuilder: (context, i) {
        final isCurrent = i == current;
        return Padding(
          padding: const EdgeInsets.only(bottom: 8),
          child: GlassControl(
            key: ValueKey('engine_motion.player.lyric.$i'),
            semanticLabel: widget.lyrics[i],
            selected: isCurrent,
            onPressed: widget.transport == null
                ? () => _seek(i / widget.lyrics.length)
                : () => widget.transport!.onLine?.call(i),
            tint: const Color(0x3029384F),
            radius: 15,
            padding: const EdgeInsetsDirectional.fromSTEB(12, 9, 12, 9),
            foregroundColor: Colors.white,
            child: Row(
              children: [
                Expanded(
                  child: Text(
                    widget.lyrics[i],
                    maxLines: timed ? 2 : null,
                    overflow: timed ? TextOverflow.ellipsis : null,
                    style: TextStyle(
                      fontSize: timed ? 22 : 25,
                      height: 1.25,
                      fontWeight: FontWeight.w700,
                      color: isCurrent ? Colors.white : const Color(0xFFE0D4E2),
                    ),
                  ),
                ),
                const SizedBox(width: 7),
                Icon(
                  isCurrent
                      ? Icons.graphic_eq_rounded
                      : Icons.play_arrow_rounded,
                  size: 13,
                ),
              ],
            ),
          ),
        );
      },
    );
  }
}

// Printed wave lines are part of the actual player backdrop. They remain
// stationary while the glass above bends their sampled pixels under contact.
class _SleeveLines extends CustomPainter {
  const _SleeveLines();

  @override
  void paint(Canvas canvas, Size size) {
    final w = size.width;
    final h = size.height;
    final ink = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.2;
    final spacing = math.max(17.0, math.min(32.0, h * .055));
    for (var y = -spacing * 2; y <= h + spacing * 2; y += spacing) {
      ink.color = const Color(0x2DCF9AC4);
      final line = Path()
        ..moveTo(0, y)
        ..cubicTo(
          w * .34,
          y - spacing * 1.7,
          w * .58,
          y + spacing * 2.1,
          w,
          y - spacing * .4,
        );
      canvas.drawPath(line, ink);
    }
  }

  @override
  bool shouldRepaint(_SleeveLines oldDelegate) => false;
}

class _TrackLabel extends StatelessWidget {
  const _TrackLabel(this.text, this.size, {this.bold = false, super.key});
  final String text;
  final double size;
  final bool bold;
  @override
  Widget build(BuildContext context) => Align(
        alignment: Alignment.centerLeft,
        child: Text(
          text,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(
            fontSize: size,
            height: 1.05,
            fontWeight: bold ? FontWeight.w700 : FontWeight.w500,
            color: bold ? Colors.white : const Color(0xFFE0D1DF),
          ),
        ),
      );
}

class _PlayerLayout {
  _PlayerLayout(Size size, EdgeInsets safe, double miniInset) {
    top = safe.top;
    left = safe.left;
    final w = math.max(1.0, size.width - safe.horizontal);
    final h = math.max(1.0, size.height - safe.vertical);
    final padding = math.min(24.0, w * .07);
    final inset = math.min(14.0, w * .05);
    final miniH = math.min(72.0, h * .40);
    mini = Rect.fromLTWH(
      left + inset,
      top + math.max(0, h - miniH - 12 - math.max(0.0, miniInset)),
      math.max(1, w - inset * 2),
      miniH,
    );
    final miniSide = math.max(1.0, miniH - 16);
    miniCover = Rect.fromLTWH(
      mini.left + 9,
      mini.center.dy - miniSide / 2,
      miniSide,
      miniSide,
    );
    miniTitle = Rect.fromLTWH(
      miniCover.right + 12,
      mini.center.dy - 21,
      math.max(1, mini.right - miniCover.right - 118),
      42,
    );
    if (w > h * 1.05) {
      final side = math.max(1.0, math.min(w * .39, h - 76));
      playerCover = Rect.fromLTWH(
        left + padding,
        top + 54 + (h - 58 - side) / 2,
        side,
        side,
      );
      final x = playerCover.right + padding;
      final width = math.max(1.0, size.width - safe.right - padding - x);
      final y = top + math.max(54.0, (h - 178) / 2);
      playerTitle = Rect.fromLTWH(x, y, width, 62);
      controls = Rect.fromLTWH(
        x,
        playerTitle.bottom + 8,
        width,
        math.max(1, top + h - playerTitle.bottom - 12),
      );
    } else {
      // The back control occupies y=3..51 within the safe area. Give the
      // cover a fixed 5dp gap there and let the artwork absorb spare height.
      const coverTop = 56.0;
      final compact = h < 500;
      final titleGap = compact ? 10.0 : 20.0;
      final titleHeight = compact ? 56.0 : 66.0;
      const controlsGap = 8.0;
      const bottomGap = 12.0;
      const transportHeight = 122.0;
      final available = h -
          coverTop -
          titleGap -
          titleHeight -
          controlsGap -
          transportHeight -
          bottomGap;
      final contentWidth = w - padding * 2;
      final side = math.max(1.0, math.min(contentWidth, available));
      playerCover = Rect.fromLTWH(
        left + (w - side) / 2,
        top + coverTop,
        side,
        side,
      );
      playerTitle = Rect.fromLTWH(
        left + padding,
        playerCover.bottom + titleGap,
        contentWidth,
        titleHeight,
      );
      final controlsTop = playerTitle.bottom + controlsGap;
      controls = Rect.fromLTWH(
        left + padding,
        controlsTop,
        contentWidth,
        math.max(1, top + h - controlsTop - bottomGap),
      );
    }
    final lyricSide = math.min(52.0, h * .17);
    lyricCover = Rect.fromLTWH(left + padding, top + 57, lyricSide, lyricSide);
    lyricTitle = Rect.fromLTWH(
      lyricCover.right + 12,
      lyricCover.top,
      math.max(1, left + w - padding - lyricCover.right - 12),
      lyricSide,
    );
    final lineTop = lyricCover.bottom + 20;
    lyricLines = Rect.fromLTWH(
      left + padding,
      lineTop,
      w - padding * 2,
      math.max(1, top + h - lineTop - 10),
    );
  }

  late final double top, left;
  late final Rect mini, miniCover, miniTitle, playerCover, playerTitle;
  late final Rect lyricCover, lyricTitle, controls, lyricLines;

  Rect mix(Rect a, Rect b, Rect c, double p, double l) {
    final first = Rect.lerp(a, b, p)!;
    final from = l == 0 ? a : b;
    final to = l == 0 ? b : c;
    final t = l == 0 ? p : l;
    final rect = Rect.lerp(first, c, l)!;
    // Bend the move slightly; reverse samples the same function of position.
    final lift = math.min(18.0, (from.center - to.center).distance * .07);
    return rect.translate(0, -lift * 4 * t * (1 - t));
  }
}
