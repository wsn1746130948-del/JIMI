part of '../engine_motion.dart';

class CardMotionModule extends EngineModule {
  CardMotionModule({this.transitions = const FlutterMotionTransitions()});
  CardMotionModule.instant()
      : transitions = const FlutterMotionTransitions(duration: Duration.zero);
  final MotionTransitions transitions;
  ManagedMotionTransitions? _flows;
  @override
  String get id => 'engine_motion';

  @override
  Version get version => Version(0, 7, 3);

  @override
  VersionConstraint get supportedCore => VersionConstraint.parse('^0.1.0');

  CardMotionService? _service;

  @override
  void start(EngineContext context) {
    final flows = _flows = ManagedMotionTransitions(transitions);
    context.provide<MotionTransitions>(flows);
    final service = CardMotionService._();
    _service = service;
    context.provide<CardMotionService>(service);
  }

  @override
  void stop() {
    _flows?.stop();
    _flows = null;
    _service?._stop();
    _service = null;
  }
}

/// Creates independent sessions for surfaces owned by this engine instance.
class CardMotionService {
  CardMotionService._();

  final _sessions = <CardMotionSession>{};
  final _players = <PlayerMotionController>{};
  bool _stopped = false;

  CardMotionSession createSession() {
    if (_stopped) throw StateError('CardMotionService has stopped.');
    final session = CardMotionSession._(this);
    _sessions.add(session);
    return session;
  }

  /// Creates a controller bound to this module's lifetime.
  PlayerMotionController createPlayerController() {
    if (_stopped) throw StateError('CardMotionService has stopped.');
    final player = PlayerMotionController(onDispose: _players.remove);
    _players.add(player);
    return player;
  }

  void _stop() {
    _stopped = true;
    for (final session in _sessions.toList()) {
      session.dispose();
    }
    for (final player in _players.toList()) {
      player.dispose();
    }
  }
}

enum CardMotionResult {
  expanded,
  collapsed,

  /// Superseded by an intent in the opposite direction.
  interrupted,

  /// The session has no mounted surface, or the session was disposed.
  detached,
}

/// Send coarse intents only. A single mounted stage owns the animation clock.
class CardMotionSession {
  CardMotionSession._(this._owner);

  final CardMotionService _owner;
  final _active = ValueNotifier(false);
  _SharedCardStageState? _stage;
  bool _disposed = false;
  bool _wasMounted = false;
  bool _desiredActive = false;

  /// True while opening, expanded, dragging or returning. Suitable for PopScope.
  ValueListenable<bool> get active => _active;

  Future<CardMotionResult> open() => _request(true);
  Future<CardMotionResult> close() => _request(false);

  Future<CardMotionResult> _request(bool expand) =>
      _stage?._drive(expand) ?? Future.value(CardMotionResult.detached);

  void _attach(_SharedCardStageState stage) {
    if (_disposed) throw StateError('CardMotionSession was already disposed.');
    if (_stage != null && !identical(_stage, stage)) {
      throw StateError(
          'CardMotionSession is already attached to another stage.');
    }
    _stage = stage;
    _wasMounted = true;
  }

  void _detach(_SharedCardStageState stage) {
    if (!identical(_stage, stage)) return;
    _stage = null;
    _setActive(false);
  }

  void _setActive(bool value) {
    _desiredActive = value;
    if (_active.value == value) return;
    // Dependency changes (e.g. reduced motion) and unmounts may occur while
    // the framework is building an ancestor that listens for back navigation.
    if (SchedulerBinding.instance.schedulerPhase ==
        SchedulerPhase.persistentCallbacks) {
      SchedulerBinding.instance.addPostFrameCallback((_) {
        _active.value = _desiredActive;
      });
    } else {
      _active.value = value;
    }
  }

  void dispose() {
    if (_disposed) return;
    _disposed = true;
    final stage = _stage;
    _stage = null;
    _owner._sessions.remove(this);
    stage?._resetSurface();
    _setActive(false);
    // Listeners may still be mounted until the end of this frame. In
    // particular, don't dispose their notifier from inside a notification.
    if (!_wasMounted) {
      _active.dispose();
      return;
    }
    SchedulerBinding.instance.addPostFrameCallback((_) => _active.dispose());
    SchedulerBinding.instance.ensureVisualUpdate();
  }
}
