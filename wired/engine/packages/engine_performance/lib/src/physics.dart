part of '../engine_performance.dart';

/// A one-dimensional mass on a damped spring. Position uses the caller's
/// units and velocity uses those units per second. Each channel has one owner.
abstract interface class SpringChannel {
  double get position;
  double get velocity;

  /// Treat [target] as constant over the supplied interval, in seconds.
  double step(double seconds, double target);
  void reset([double position = 0]);
}

/// Standalone physics service. A caller can use it without a character.
abstract interface class SpringPhysics {
  /// Return an independent channel. Frequency is in Hz in [0.01, 120] and
  /// damping is a fraction of critical damping in [0.01, 1].
  SpringChannel spring({required double frequency, required double damping});
}

final class _SpringPhysics implements SpringPhysics {
  bool _closed = false;

  @override
  SpringChannel spring({required double frequency, required double damping}) {
    if (_closed) throw StateError('Spring service stopped.');
    if (!frequency.isFinite || frequency < .01 || frequency > 120) {
      throw ArgumentError.value(frequency, 'frequency');
    }
    if (!damping.isFinite || damping < .01 || damping > 1) {
      throw ArgumentError.value(damping, 'damping');
    }
    return _Oscillator(this, 2 * math.pi * frequency, damping);
  }
}

/// Solve x'' + 2ζω x' + ω²(x - target) = 0 over an interval. Avoids the
/// large-frame instability of explicit Euler and retains momentum on reversal.
final class _Oscillator implements SpringChannel {
  _Oscillator(this._service, double omega, double damping)
      : _k = omega * omega,
        _decay = damping * omega,
        _swing = omega * math.sqrt(1 - damping * damping);

  final _SpringPhysics _service;
  final double _k, _decay, _swing;
  double _x = 0, _v = 0;

  @override
  double get position => _x;
  @override
  double get velocity => _v;

  @override
  void reset([double position = 0]) {
    if (_service._closed) throw StateError('Spring service stopped.');
    if (!position.isFinite) throw ArgumentError.value(position, 'position');
    _x = position;
    _v = 0;
  }

  @override
  double step(double seconds, double target) {
    if (_service._closed) throw StateError('Spring service stopped.');
    if (!seconds.isFinite || seconds < 0) {
      throw ArgumentError.value(seconds, 'seconds');
    }
    if (!target.isFinite) throw ArgumentError.value(target, 'target');
    if (seconds == 0 || (_x == target && _v == 0)) return _x;
    final attenuation = math.exp(-_decay * seconds);
    if (attenuation == 0) {
      reset(target);
      return target;
    }
    final x0 = _x - target;
    final a = _swing * seconds;
    // At critical damping sin(wt) / w has limit t.
    final s = _swing == 0 ? seconds : math.sin(a) / _swing;
    final c = math.cos(a);
    final x = target + attenuation * (x0 * c + (_v + _decay * x0) * s);
    final v = attenuation * (_v * c - (_k * x0 + _decay * _v) * s);
    if (!x.isFinite || !v.isFinite) {
      throw StateError('The spring exceeded finite numeric range.');
    }
    _x = x;
    _v = v;
    return x;
  }
}
