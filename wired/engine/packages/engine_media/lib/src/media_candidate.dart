import 'dart:async';

/// One visible media slot, e.g. a selected video or a document preview.
///
/// The slot owns every resource returned by [load]. Return a fresh, paused
/// resource for each invocation: an obsolete load can complete after a new
/// one, even for the same key. Only [onChanged] should activate the result.
///
/// [onError] receives current load errors, listener errors and cleanup errors
/// (even during disposal). It must not throw or rely on a mounted view.
final class MediaCandidate<T extends Object> {
  MediaCandidate({
    this.delay = const Duration(milliseconds: 320),
    required this.load,
    required this.release,
    required this.onChanged,
    required this.onError,
  }) {
    if (delay.isNegative) {
      throw ArgumentError.value(delay, 'delay', 'Must not be negative.');
    }
  }

  final Duration delay;
  final FutureOr<T> Function(String key) load;
  final FutureOr<void> Function(T item) release;
  final void Function(T? value) onChanged;
  final void Function(Object error, StackTrace trace) onError;

  Timer? _timer;
  String? _key;
  int _generation = 0;
  T? _value;
  final _jobs = <Future<void>>{};
  Future<void>? _closing;

  /// The currently admitted resource. Treat it as borrowed until invalidated.
  T? get value => _value;

  /// Call when the selection, visibility, app state or transition changes.
  /// Repeating an eligible key does not restart the delay or duplicate a load.
  /// Pass null to clear. After a load fails, repeat the update to retry.
  void update(
    String? key, {
    required bool foreground,
    required bool visible,
    bool settled = true,
  }) {
    if (_closing != null) return;
    final next = foreground && visible && settled ? key : null;
    if (next == _key) return;
    _key = next;
    final ticket = ++_generation;
    _timer?.cancel();
    _timer = null;
    if (next != null) {
      _timer = Timer(delay, () {
        _timer = null;
        _track(() => _resolve(next, ticket));
      });
    }
    _drop(notify: true);
  }

  // Register work before invoking host code. Even a synchronous callback
  // that disposes the slot must see its own pending cleanup in the drain.
  void _track(Future<void> Function() task) {
    late final Future<void> job;
    job = Future<void>.microtask(task).whenComplete(() => _jobs.remove(job));
    _jobs.add(job);
  }

  Future<void> _resolve(String key, int ticket) async {
    if (ticket != _generation) return;
    final T item;
    try {
      item = await load(key);
    } catch (error, trace) {
      if (ticket == _generation) {
        _key = null;
        onError(error, trace);
      }
      return;
    }
    if (ticket != _generation) {
      await _release(item);
      return;
    }
    _value = item;
    _notify(item);
  }

  void _notify(T? item) {
    try {
      onChanged(item);
    } catch (error, trace) {
      onError(error, trace);
    }
  }

  Future<void> _release(T item) async {
    try {
      await release(item);
    } catch (error, trace) {
      onError(error, trace);
    }
  }

  void _drop({required bool notify}) {
    final item = _value;
    if (item == null) return;
    _value = null;
    _track(() => _release(item));
    if (notify) _notify(null);
  }

  /// Immediately invalidate this slot without notifying the departing view.
  /// The returned future waits for outstanding loads and their releases.
  /// A host loader must finish or time out and must not await its own drain.
  Future<void> dispose() {
    final closing = _closing;
    if (closing != null) return closing;
    ++_generation;
    _timer?.cancel();
    _timer = null;
    _key = null;
    _drop(notify: false);
    return _closing = Future.wait(_jobs).then<void>((_) {});
  }
}
