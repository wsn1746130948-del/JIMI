import 'dart:async';

/// Opaque source granted to the host. The engine never opens a URL itself.
final class MediaItem {
  const MediaItem({
    required this.id,
    required this.title,
    this.artist = '',
    required this.source,
  });

  final String id;
  final String title;
  final String artist;
  final Uri source;
}

enum MediaEventKind { ready, playing, paused, progress, completed, failed }

/// All times are absolute samples for this load. Include a token even when
/// the same track plays twice, since late decoder callbacks can overlap.
final class MediaEvent {
  const MediaEvent(this.token, this.kind, {this.position, this.duration});

  final int token;
  final MediaEventKind kind;
  final Duration? position;
  final Duration? duration;
}

/// One player per service. Load starts preparation, then emits ready or failed.
/// Controls are acknowledged by events. Stop and dispose must release resources.
abstract interface class MediaBackend {
  Stream<MediaEvent> get events;
  Future<void> load(MediaItem item, int token);
  Future<void> play(int token);
  Future<void> pause(int token);
  Future<void> seek(int token, Duration position);
  Future<void> setVisible(bool visible);
  Future<void> stop(int token);
  Future<void> dispose();
}

/// Optional system picker. Cancellation does not alter the existing session.
abstract interface class MediaFilePicker {
  Future<MediaItem?> pickAudio();
  Future<String?> pickTimedText();
}
