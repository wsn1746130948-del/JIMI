part of '../engine_usage.dart';

/// A data source supplies current authorization and one manually requested
/// whole-window snapshot. Implementations must not start a collector or cache
/// the raw history. Denial during an in-flight read is [UsageAccessDenied].
abstract interface class UsagePlatformAdapter {
  Future<bool> hasAccess();
  Future<bool> openSettings();
  Future<UsageSnapshot> readRecent();
}

final class UsageAccessDenied implements Exception {
  const UsageAccessDenied();
}

class _UnavailableAdapter implements UsagePlatformAdapter {
  const _UnavailableAdapter();
  @override
  Future<bool> hasAccess() async => throw UnsupportedError('No usage adapter.');
  @override
  Future<bool> openSettings() async => false;
  @override
  Future<UsageSnapshot> readRecent() async =>
      throw UnsupportedError('No usage adapter.');
}

/// Resolve this public capability from the main module. Each consumer opens
/// a view-scoped session; opening a session alone performs no platform call.
abstract interface class UsageInformation {
  UsageSession openSession();
}

enum UsageAccess { checking, denied, granted, unavailable }

enum UsageNotice { cleared, settingsUnavailable }

/// Read-only published state. An empty report is a successful query with zero
/// measurable time. A null report means there is no result to display.
final class UsageState {
  const UsageState({
    this.access = UsageAccess.checking,
    this.reading = false,
    this.report,
    this.notice,
    this.revision = 0,
  });
  final UsageAccess access;
  final bool reading;
  final UsageReport? report;
  final UsageNotice? notice;

  /// Invalidates view resources (including textures) that showed older data.
  final int revision;
}

abstract interface class UsageSession {
  UsageState get state;

  /// Broadcasts the current state on change. Read [state] for the initial value.
  Stream<UsageState> get changes;

  /// Tell the module whether this consumer is visible on a foreground host.
  /// Losing visibility clears results and cancels permission checks.
  Future<void> setForeground(bool visible);

  Future<void> checkAccess();
  Future<void> openSettings();

  /// The only command that queries usage. Requires a visible, granted session.
  Future<void> refresh();

  void clear();
  void close();
}

class _UsageInformation implements UsageInformation {
  _UsageInformation(this.adapter, this.analysis);
  final UsagePlatformAdapter adapter;
  final UsageAnalysisService analysis;
  final _sessions = <_UsageSession>{};
  bool _disposed = false;

  @override
  UsageSession openSession() {
    if (_disposed) throw StateError('The usage module has stopped.');
    final session = _UsageSession(this);
    _sessions.add(session);
    return session;
  }

  // A denial observed by any live consumer invalidates all visible reports.
  void _denied() {
    for (final session in _sessions) {
      if (session._visible) session._reset(UsageAccess.denied);
    }
  }

  void dispose() {
    _disposed = true;
    for (final session in _sessions.toList()) {
      session.close();
    }
  }
}

class _UsageSession implements UsageSession {
  _UsageSession(this._owner);
  final _UsageInformation _owner;
  // Queue change signals, never reports. Even a paused subscription gets
  // the current scrubbed state when it eventually receives a notification.
  final _changed = StreamController<void>.broadcast();
  UsageState _state = const UsageState();
  bool _closed = false;
  bool _visible = false;
  int _request = 0;
  Timer? _guard;

  @override
  UsageState get state => _state;
  @override
  Stream<UsageState> get changes => _changed.stream.map((_) => _state);

  bool _current(int request) => !_closed && _visible && request == _request;

  int _reset(UsageAccess access, {UsageNotice? notice, bool reading = false}) {
    _guard?.cancel();
    _guard = null;
    final request = ++_request;
    _publish(UsageState(
        access: access, notice: notice, reading: reading, revision: request));
    return request;
  }

  void _publish(UsageState state) {
    _state = state;
    _changed.add(null);
  }

  @override
  Future<void> setForeground(bool visible) async {
    if (_closed || _visible == visible) return;
    _visible = visible;
    if (visible) {
      await checkAccess();
    } else {
      _reset(UsageAccess.checking);
    }
  }

  @override
  Future<void> checkAccess() async {
    if (_closed || !_visible) return;
    final request = _reset(UsageAccess.checking);
    if (await _check(request) && _current(request)) _reset(UsageAccess.granted);
  }

  /// Permission may change during *each* await. Obsolete replies cannot
  /// publish state, start reads, or affect another consumer.
  Future<bool> _check(int request) async {
    try {
      final allowed = await _owner.adapter.hasAccess();
      if (!_current(request)) return false;
      if (allowed) return true;
      _owner._denied();
    } catch (_) {
      if (_current(request)) _reset(UsageAccess.unavailable);
    }
    return false;
  }

  @override
  Future<void> openSettings() async {
    if (_closed || !_visible) return;
    final request = _reset(UsageAccess.checking);
    try {
      final opened = await _owner.adapter.openSettings();
      if (!_current(request)) return;
      if (!opened) {
        _reset(UsageAccess.unavailable,
            notice: UsageNotice.settingsUnavailable);
      } else {
        await checkAccess();
      }
    } catch (_) {
      if (_current(request)) _reset(UsageAccess.unavailable);
    }
  }

  @override
  Future<void> refresh() async {
    if (_closed ||
        !_visible ||
        state.access != UsageAccess.granted ||
        state.reading) return;
    final request = _reset(UsageAccess.granted, reading: true);
    if (!await _check(request) || !_current(request)) return;
    try {
      final snapshot = await _owner.adapter.readRecent();
      if (!_current(request)) return;
      if (!await _check(request) || !_current(request)) return;
      final report = _owner.analysis.analyze(snapshot);
      _publish(UsageState(
          access: UsageAccess.granted, revision: request, report: report));
      _guardAccess(request);
    } on UsageAccessDenied {
      if (_current(request)) _owner._denied();
    } catch (_) {
      if (_current(request)) _reset(UsageAccess.unavailable);
    }
  }

  // Only probe authorization while this result is visible. Never read usage
  // from a timer. Re-arm only after the last permission probe has completed.
  void _guardAccess(int request) {
    _guard = Timer(const Duration(seconds: 3), () async {
      if (await _check(request) && _current(request)) _guardAccess(request);
    });
  }

  @override
  void clear() {
    if (_closed || state.access == UsageAccess.checking) return;
    _reset(state.access, notice: UsageNotice.cleared);
  }

  @override
  void close() {
    if (_closed) return;
    _closed = true;
    _visible = false;
    _reset(UsageAccess.checking);
    _owner._sessions.remove(this);
    unawaited(_changed.close());
  }
}
