import 'dart:async';
import 'dart:collection';
import 'dart:isolate';

import 'package:engine_core/engine_core.dart';

import 'backend.dart';
import 'timed_text.dart';

/// No decoder or channel is opened at registration or startup.
final class MediaModule extends EngineModule {
  MediaModule({required this.createBackend});

  final MediaBackend Function() createBackend;
  MediaPlayback? _service;

  @override
  String get id => 'engine_media';
  @override
  Version get version => Version(0, 1, 0);
  @override
  VersionConstraint get supportedCore => VersionConstraint.parse('^0.1.0');

  @override
  void start(EngineContext context) {
    _service = MediaPlayback._(createBackend);
    context.provide<MediaPlayback>(_service!);
  }

  @override
  Future<void> stop() async {
    final service = _service;
    _service = null;
    await service?._close();
  }
}

enum PlaybackPhase { idle, preparing, paused, playing, completed, failed }

/// The holder owns the interruption, never the underlying decoder. Releasing
/// the last hold makes playback available again without restarting any audio.
final class MediaHold {
  MediaHold._(this._release, this.paused);
  void Function()? _release;
  final Future<void> paused;
  void release() {
    _release?.call();
    _release = null;
  }
}

/// One host-owned session. Backend commands are ordered, file pickers are not
/// put in that queue so backgrounding and account changes never wait for a UI.
final class MediaPlayback {
  MediaPlayback._(this._create);
  final MediaBackend Function() _create;
  MediaBackend? _backend;
  StreamSubscription<MediaEvent>? _subscription;
  Timer? _preparation;
  Completer<void>? _loadBarrier;
  final _changes = StreamController<void>.broadcast();
  final _progress = StreamController<Duration>.broadcast();
  final _blocks = <Object>{};
  final _texts = LinkedHashMap<Uri, TimedText>();
  final _clock = Stopwatch();
  Future<void> _tail = Future.value();
  int _token = 0, _picker = 0, _index = -1;
  bool _closed = false, _foreground = true, _visible = true, _wanted = false;
  List<MediaItem> _queue = const [];
  Duration _position = Duration.zero, _duration = Duration.zero;
  PlaybackPhase _phase = PlaybackPhase.idle;

  /// Read properties on notification. No URI or caption is enqueued in a
  /// notification, and position samples never invalidate the whole library.
  Stream<void> get changes => _changes.stream;
  Stream<Duration> get progress => _progress.stream;
  PlaybackPhase get phase => _phase;
  List<MediaItem> get queue => _queue;
  int get index => _index;
  MediaItem? get current => _index < 0 ? null : _queue[_index];
  Duration get duration => _duration;
  Duration get position => _position;
  bool get playing => _phase == PlaybackPhase.playing;
  bool get blocked => _closed || !_foreground || _blocks.isNotEmpty;
  bool get _observed => _foreground && _visible;
  TimedText get text => _texts[current?.source] ?? TimedText.empty;

  /// Read on demand. Never extrapolate indefinitely through a decoder stall.
  Duration get estimatedPosition => _clamp(_position +
      Duration(milliseconds: _clock.elapsedMilliseconds.clamp(0, 500)));

  Duration _clamp(Duration value) {
    if (value.isNegative) return Duration.zero;
    return _duration > Duration.zero && value > _duration ? _duration : value;
  }

  void _sample(Duration value) {
    _position = _clamp(value);
    _clock.reset();
    if (playing && _observed) {
      _clock.start();
    } else {
      _clock.stop();
    }
    if (_observed) _progress.add(_position);
  }

  Future<void> _serial(Future<void> Function() action) {
    final work = _tail.then((_) => action());
    _tail = work.catchError((Object _) {});
    return work;
  }

  MediaBackend _ensureBackend() {
    if (_backend != null) return _backend!;
    final backend = _create();
    try {
      _subscription = backend.events.listen(_receive, onError: (Object _) {
        if (identical(backend, _backend)) _fail(_token);
      }, onDone: () {
        if (!identical(backend, _backend)) return;
        _fail(_token);
        _backend = null;
        _subscription = null;
        _serial(backend.dispose).ignore();
      });
      return _backend = backend;
    } catch (_) {
      _serial(backend.dispose).ignore();
      rethrow;
    }
  }

  // The native ready event may arrive before the method reply. A missing
  // reply must not prevent stop, shutdown or a replacement track.
  void _endPreparation() {
    _preparation?.cancel();
    _preparation = null;
    _loadBarrier?.complete();
    _loadBarrier = null;
  }

  void _fail(int token) {
    if (_closed ||
        token != _token ||
        current == null ||
        _phase == PlaybackPhase.failed) return;
    _endPreparation();
    _wanted = false;
    _clock
      ..stop()
      ..reset();
    _phase = PlaybackPhase.failed;
    _changes.add(null);
    final backend = _backend;
    if (backend != null) {
      _serial(() => backend.stop(token)).ignore();
    }
  }

  Future<void> _command(Future<void> Function(MediaBackend, int) run) {
    final token = _token;
    return _serial(() async {
      if (_closed || token != _token || _phase == PlaybackPhase.failed) return;
      try {
        await run(_ensureBackend(), token);
      } catch (_) {
        _fail(token);
      }
    });
  }

  void _receive(MediaEvent event) {
    if (_closed ||
        event.token != _token ||
        current == null ||
        _phase == PlaybackPhase.failed) return;
    final before = _phase;
    final oldDuration = _duration;
    if (event.duration != null && event.duration! > Duration.zero) {
      _duration = event.duration!;
    }
    switch (event.kind) {
      case MediaEventKind.ready:
        if (_phase != PlaybackPhase.preparing) return;
        _endPreparation();
        _phase = PlaybackPhase.paused;
        if (_wanted && !blocked) unawaited(play());
      case MediaEventKind.playing:
        if (blocked || !_wanted) {
          unawaited(pause());
          return;
        }
        _phase = PlaybackPhase.playing;
      case MediaEventKind.paused:
        // A pause acknowledgement may arrive after the next play command
        // was requested. Only the host's intent can cancel that command.
        _phase = PlaybackPhase.paused;
      case MediaEventKind.progress:
        break;
      case MediaEventKind.completed:
        if (_phase == PlaybackPhase.completed) return;
        if (playing && _wanted && !blocked && index + 1 < queue.length) {
          unawaited(select(index + 1));
          return;
        }
        _wanted = false;
        _phase = PlaybackPhase.completed;
      case MediaEventKind.failed:
        _fail(event.token);
        return;
    }
    _sample(event.position ??
        (_phase == PlaybackPhase.completed ? _duration : _position));
    if (before != _phase || oldDuration != _duration) _changes.add(null);
  }

  /// Keep a bounded, immutable in-memory queue. Replacing it also drops
  /// captions for files that are no longer selected by the host.
  Future<void> setQueue(Iterable<MediaItem> items,
      {int start = 0, bool autoplay = true}) {
    _checkOpen();
    final next = List<MediaItem>.unmodifiable(items.take(81));
    if (next.isEmpty) return clear();
    RangeError.checkValidIndex(start, next, 'start');
    if (next.length > 80 ||
        next.any((item) => item.id.trim().isEmpty) ||
        next.map((item) => item.id).toSet().length != next.length) {
      throw ArgumentError('Expected up to 80 distinct, non-empty media IDs.');
    }
    final previous = current != null;
    _queue = next;
    _texts.removeWhere((source, _) => !next.any((e) => e.source == source));
    return _load(start, previous, autoplay);
  }

  Future<void> select(int index, {bool autoplay = true}) {
    _checkOpen();
    RangeError.checkValidIndex(index, _queue);
    return _load(index, current != null, autoplay);
  }

  Future<void> _load(int index, bool previous, bool autoplay) {
    _endPreparation();
    final old = _token++;
    _picker++;
    _index = index;
    _wanted = autoplay && !blocked;
    _phase = PlaybackPhase.preparing;
    _duration = Duration.zero;
    _sample(Duration.zero);
    _changes.add(null);
    final backend = _backend;
    if (previous && backend != null) {
      _serial(() => backend.stop(old)).ignore();
    }
    return _command((backend, token) async {
      final barrier = _loadBarrier = Completer<void>();
      // A provider that never finishes preparing must not leave the host
      // stuck indefinitely. This timer never runs during normal playback.
      _preparation = Timer(const Duration(seconds: 20), () {
        if (_phase == PlaybackPhase.preparing) _fail(token);
      });
      Future<void> prepare() async {
        await backend.setVisible(_observed);
        if (token == _token && !_closed && _phase == PlaybackPhase.preparing) {
          await backend.load(current!, token);
        }
      }

      // Future.any also consumes a late error from the invalidated command.
      await Future.any([prepare(), barrier.future]);
      if (identical(barrier, _loadBarrier)) _loadBarrier = null;
    });
  }

  Future<void> play() async {
    _checkOpen();
    if (current == null || blocked) return;
    if (_phase == PlaybackPhase.failed) return select(index);
    _wanted = true;
    if (_phase == PlaybackPhase.preparing) return;
    return _command((backend, token) async {
      if (_phase == PlaybackPhase.completed)
        await backend.seek(token, Duration.zero);
      if (_wanted && !blocked && token == _token) await backend.play(token);
    });
  }

  Future<void> pause() async {
    _checkOpen();
    _wanted = false;
    if (_phase == PlaybackPhase.playing ||
        _phase == PlaybackPhase.paused ||
        _phase == PlaybackPhase.completed) {
      await _command((backend, token) => backend.pause(token));
    }
  }

  Future<void> seek(Duration target) async {
    _checkOpen();
    if (_duration <= Duration.zero || _phase == PlaybackPhase.preparing) return;
    final bounded = _clamp(target);
    await _command((backend, token) async {
      await backend.seek(token, bounded);
      if (token != _token || _closed) return;
      if (_phase == PlaybackPhase.completed) {
        _phase = PlaybackPhase.paused;
        _changes.add(null);
      }
      _sample(bounded);
    });
  }

  /// Hide all progress consumers while allowing audio in other app pages.
  Future<void> setVisible(bool visible) async {
    _checkOpen();
    if (_visible == visible) return;
    _visible = visible;
    await _visibility();
  }

  /// The host forwards real app background/resume here, separately from tabs.
  Future<void> setForeground(bool foreground) async {
    _checkOpen();
    if (_foreground == foreground) return;
    _foreground = foreground;
    _changes.add(null);
    final stop = foreground ? null : pause();
    await _visibility();
    await stop;
  }

  Future<void> _visibility() async {
    _clock
      ..stop()
      ..reset();
    if (_backend != null && current != null) {
      await _command((backend, _) => backend.setVisible(_observed));
    }
  }

  /// A recorder, video or speech client may hold its own lease. Release is
  /// idempotent. The host should await hold.paused before starting capture.
  MediaHold interrupt() {
    _checkOpen();
    final key = Object();
    _blocks.add(key);
    _changes.add(null);
    return MediaHold._(() {
      if (_blocks.remove(key) && !_closed) _changes.add(null);
    }, _pauseForHold(key));
  }

  Future<void> _pauseForHold(Object key) async {
    await pause();
    await _tail;
    if (_phase == PlaybackPhase.failed || _closed || !_blocks.contains(key)) {
      throw StateError('Playback interruption could not be confirmed');
    }
  }

  Future<T?> _pick<T>(
      int request, Future<T?> Function(MediaFilePicker) pick) async {
    await _tail;
    if (_closed || request != _picker) return null;
    final backend = _ensureBackend();
    if (backend is! MediaFilePicker)
      throw UnsupportedError('File picker unavailable');
    try {
      return await pick(backend as MediaFilePicker);
    } catch (_) {
      if (_closed || request != _picker) return null;
      rethrow;
    }
  }

  /// A single explicit pick appends or selects an existing item.
  Future<bool> pickAudio() async {
    _checkOpen();
    final request = ++_picker;
    final item = await _pick(request, (picker) => picker.pickAudio());
    if (_closed || request != _picker || item == null) return false;
    final existing =
        queue.indexWhere((e) => e.id == item.id || e.source == item.source);
    if (existing >= 0) {
      await select(existing);
    } else {
      if (queue.length == 80) throw StateError('Media queue is full');
      await setQueue([...queue, item], start: queue.length);
    }
    return true;
  }

  /// Attach to the exact load that requested text. A stale picker must not
  /// attach to a new instance of the same file after A -> B -> A.
  Future<bool> pickTimedText() async {
    _checkOpen();
    if (current == null) return false;
    final request = ++_picker;
    final source = await _pick(request, (picker) => picker.pickTimedText());
    if (_closed || request != _picker || source == null) return false;
    final parsed = const bool.fromEnvironment('dart.library.io') &&
            source.length >= 16 * 1024
        ? await _parseOffThread(source)
        : _parseText(source);
    if (_closed || request != _picker) return false;
    if (parsed.cues.isEmpty) throw const FormatException('No timed cues');
    attachText(parsed);
    return true;
  }

  /// Only the last four attachments stay in memory. No file is written.
  void attachText(TimedText timed) {
    _checkOpen();
    if (current == null) throw StateError('No selected item');
    final source = current!.source;
    _texts.remove(source);
    if (timed.cues.isNotEmpty) _texts[source] = timed;
    if (_texts.length > 4) _texts.remove(_texts.keys.first);
    _changes.add(null);
  }

  void _checkOpen() {
    if (_closed) throw StateError('Media service has stopped');
  }

  /// Call on logout. Invalidate pending events before the asynchronous release.
  Future<void> clear() {
    _checkOpen();
    return _reset();
  }

  Future<void> _reset() {
    _token++;
    _picker++;
    _endPreparation();
    _blocks.clear();
    _wanted = false;
    _clock
      ..stop()
      ..reset();
    _texts.clear();
    _index = -1;
    _queue = const [];
    _phase = PlaybackPhase.idle;
    _position = _duration = Duration.zero;
    final backend = _backend;
    final subscription = _subscription;
    _backend = null;
    _subscription = null;
    if (!_closed) _changes.add(null);
    return _serial(() async {
      try {
        await subscription?.cancel();
      } finally {
        await backend?.dispose();
      }
    });
  }

  Future<void> _close() async {
    _closed = true;
    try {
      await _reset();
    } finally {
      unawaited(_changes.close());
      unawaited(_progress.close());
    }
  }
}

// A top-level closure captures only text, never the player or its channels.
Future<TimedText> _parseOffThread(String source) =>
    Isolate.run(() => _parseText(source));

TimedText _parseText(String source) {
  if (source.contains('-->')) {
    final parsed = TimedText.parseSrt(source);
    if (parsed.cues.isNotEmpty) return parsed;
  }
  return TimedText.parseLrc(source);
}
