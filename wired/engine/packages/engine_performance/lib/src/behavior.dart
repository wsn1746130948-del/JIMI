part of '../engine_performance.dart';

final class _Behavior implements BehaviorService {
  _Behavior(this._physics);
  final SpringPhysics _physics;
  bool _closed = false;
  @override
  PerformanceSession create() {
    if (_closed) throw StateError('Behavior service stopped.');
    return _Session(this);
  }
}

double _ramp(double start, double end, double t) {
  final x = ((t - start) / (end - start)).clamp(0.0, 1.0);
  return x * x * (3 - 2 * x);
}

double _pulse(double start, double peak, double end, double t) =>
    _ramp(start, peak, t) - _ramp(peak, end, t);

/// A gesture edits targets. Retained position and velocity in each motor
/// blend from the current pose even on an immediate opposite command.
final class _Session implements PerformanceSession {
  _Session(this._owner);
  final _Behavior _owner;
  SpringChannel _motor(double hz) =>
      _owner._physics.spring(frequency: hz, damping: 1);

  late final _yaw = _motor(4.2),
      _pitch = _motor(5),
      _roll = _motor(4.8),
      _sway = _motor(2.8),
      _smile = _motor(3.5),
      _arm = _motor(6),
      _wrist = _motor(8);
  late final _hair = _owner._physics.spring(frequency: 2.2, damping: .43),
      _hem = _owner._physics.spring(frequency: 1.6, damping: .47);
  late final _channels = [
    _yaw,
    _pitch,
    _roll,
    _sway,
    _smile,
    _arm,
    _wrist,
    _hair,
    _hem
  ];

  bool _closed = false, _reduced = false, _smiling = false;
  double? _lookX, _lookY;
  Act? _action;
  double _time = 0, _elapsed = 0;
  double _armAtCommand = 0, _wristAtCommand = 0;
  double _blinkElapsed = .22, _blinkStart = 0, _untilBlink = 2.64;
  int _interval = 0;
  static const _intervals = [4.18, 3.51, 5.27, 2.87, 3.96];

  PoseFrame _pose = const PoseFrame();
  @override
  PoseFrame get pose => _pose;

  void _check() {
    if (_closed || _owner._closed)
      throw StateError('Character session closed.');
  }

  @override
  void act(Act action) {
    _check();
    if (_reduced) {
      _action = _action == action ? null : action;
      _still();
    } else if (action == Act.blink) {
      _beginBlink();
    } else {
      _armAtCommand = _pose.wave;
      _wristAtCommand = _pose.wrist;
      _action = action;
      _elapsed = 0;
    }
  }

  void _beginBlink() {
    _blinkStart = _pose.blink;
    _blinkElapsed = 0;
    _untilBlink = _intervals[_interval];
    _interval = (_interval + 1) % _intervals.length;
  }

  double _eyelids(double dt) {
    _untilBlink -= dt;
    if (_untilBlink <= 0) _beginBlink();
    if (_blinkElapsed >= .22) return 0;
    final t = _blinkElapsed += dt;
    if (t < .08) return _blinkStart + (1 - _blinkStart) * _ramp(0, .08, t);
    return 1 - _ramp(.10, .22, t);
  }

  @override
  void look(double x, double y) {
    _check();
    if (!x.isFinite || !y.isFinite) throw ArgumentError('Non-finite gaze.');
    _lookX = x.clamp(-1.0, 1.0);
    _lookY = y.clamp(-1.0, 1.0);
    if (_reduced) _still();
  }

  @override
  void releaseLook() {
    _check();
    _lookX = _lookY = null;
    if (_reduced) _still();
  }

  @override
  void setSmile(bool value) {
    _check();
    _smiling = value;
    if (_reduced) _still();
  }

  @override
  void setReduced(bool value) {
    _check();
    if (_reduced == value) return;
    _reduced = value;
    _action = null;
    _armAtCommand = _wristAtCommand = 0;
    _blinkElapsed = .22;
    _untilBlink = 2.64;
    for (final channel in _channels) {
      channel.reset();
    }
    _still();
    // No stale oscillation or replay when restoring regular motion.
    _yaw.reset(_pose.yaw);
    _pitch.reset(_pose.pitch);
    _smile.reset(_pose.smile);
    _hair.reset(_hairDriver(_pose.yaw, _pose.pitch, 0));
    _hem.reset(.04 * _pose.yaw);
    _time = 0;
  }

  void _still() {
    _pose = PoseFrame(
      yaw: _action == Act.shake ? .32 : (_lookX ?? 0) * .46,
      pitch: _action == Act.nod ? .28 : (_lookY ?? 0) * .25,
      roll: _action == Act.tilt ? -.22 : 0,
      wave: _action == Act.wave ? 1 : 0,
      blink: _action == Act.blink ? 1 : 0,
      smile: _smiling ? 1 : 0,
    );
  }

  @override
  void reset() {
    _check();
    for (final channel in _channels) {
      channel.reset();
    }
    _time = _elapsed = _blinkStart = 0;
    _armAtCommand = _wristAtCommand = 0;
    _blinkElapsed = .22;
    _untilBlink = 2.64;
    _interval = 0;
    _action = null;
    _smiling = false;
    _lookX = _lookY = null;
    _pose = const PoseFrame();
  }

  @override
  void dispose() => _closed = true;

  @override
  void advance(Duration delta) {
    _check();
    if (delta.isNegative) throw ArgumentError.value(delta, 'delta');
    if (_reduced || delta == Duration.zero) return;
    // Bound catch-up work after a stalled host. Substeps keep the continuous
    // inputs almost identical between low- and high-refresh displays.
    int micros = math.min(delta.inMicroseconds, 2000000);
    while (micros > 0) {
      final step = math.min(5000, micros);
      _step(step / 1e6);
      micros -= step;
    }
  }

  double _hairDriver(double yaw, double pitch, double roll) =>
      roll - .54 * yaw + .21 * pitch;

  void _step(double dt) {
    final t = _time += dt;
    final g = _elapsed += dt;
    // The head lingers on a target between glances. Posture and breathing
    // use different periods to avoid a synchronized pendulum appearance.
    final cycle = t % 15.3;
    final glance = .095 * (_ramp(1.35, 1.72, cycle) - _ramp(2.4, 2.98, cycle)) -
        .118 * (_ramp(6.75, 7.26, cycle) - _ramp(8.52, 9.1, cycle)) +
        .052 * _pulse(11.8, 12.57, 13.66, cycle);
    final breath = .5 - .5 * math.cos(1.5 * t + .11 * math.sin(1.9 * t));
    var yawTarget = _lookX == null ? glance : _lookX! * .46;
    var pitchTarget =
        _lookY == null ? .022 * breath + .13 * glance : _lookY! * .25;
    var rollTarget = .014 * math.sin(.86 * t);
    // Ease down a raised arm while a replacement action is already running.
    // A repeated wave resumes from the in-flight lift rather than dipping.
    var armTarget = _armAtCommand * (1 - _ramp(0, .32, g));
    var wristTarget = _wristAtCommand * (1 - _ramp(0, .16, g));

    switch (_action) {
      case Act.nod:
        pitchTarget += .314 * _pulse(0, .23, .46, g) -
            .052 * _pulse(.32, .47, .56, g) +
            .116 * _pulse(.49, .65, .92, g);
        if (g >= .92) _action = null;
      case Act.shake:
        yawTarget += .367 *
            math.sin(2 * math.pi * g / .64) *
            _ramp(0, .11, g) *
            (1 - _ramp(.50, .96, g));
        if (g >= .96) _action = null;
      case Act.tilt:
        rollTarget -= .23 * (_ramp(0, .38, g) - _ramp(.94, 1.41, g));
        if (g >= 1.41) _action = null;
      case Act.wave:
        armTarget = _armAtCommand +
            (1 - _armAtCommand) * _ramp(0, .42, g) -
            _ramp(1.42, 1.92, g);
        wristTarget += math.sin(4 * math.pi * (g - .47)) *
            (_ramp(.34, .54, g) - _ramp(1.32, 1.54, g));
        rollTarget -= .061 * armTarget;
        if (g >= 1.92) _action = null;
      case null:
      case Act.blink:
        break;
    }

    final yaw = _yaw.step(dt, yawTarget.clamp(-.57, .57));
    final pitch = _pitch.step(dt, pitchTarget.clamp(-.32, .4));
    final roll = _roll.step(dt, rollTarget);
    final wave = _arm.step(dt, armTarget).clamp(0.0, 1.0);
    final wrist = _wrist.step(dt, wristTarget).clamp(-1.0, 1.0);
    final sway = _sway.step(
        dt,
        .015 * math.sin(.96 * t) +
            .006 * math.sin(1.41 * t) -
            .043 * yaw +
            .081 * roll +
            .031 * wave);

    // Follow each parent's angular displacement with an underdamped mass.
    // Emit only the relative deflection, not another copy of the parent pose.
    final scalp = _hairDriver(yaw, pitch, roll);
    final waist = sway + .08 * wave + .04 * yaw;
    final hair = (_hair.step(dt, scalp) - scalp) * .84;
    final hem = (_hem.step(dt, waist) - waist) * 1.19;
    _pose = PoseFrame(
      yaw: yaw,
      pitch: pitch,
      roll: roll,
      breath: breath,
      sway: sway,
      wave: wave,
      wrist: wrist,
      hair: hair.clamp(-.13, .13),
      hem: hem.clamp(-.085, .085),
      smile: _smile.step(dt, _smiling ? 1 : 0).clamp(0.0, 1.0),
      blink: _eyelids(dt),
    );
  }
}
