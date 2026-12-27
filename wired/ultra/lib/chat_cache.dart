part of 'wired_ultra.dart';

/// A foreground-only copy of the ordinary panel's last list and one tail.
/// Session markers are opaque and must be checked by the host before use.
class _ChatCache {
  String? session;
  List<Map<String, dynamic>>? chats;
  String? thread;
  List<Map<String, dynamic>> messages = const [];
  bool offline = false;
  final photos = _ChatPhotos();

  void bind(String? current) {
    if (session == current) return;
    clear();
    session = current;
  }

  void clear() {
    session = null;
    chats = null;
    _forgetMessages();
    photos.clear();
  }

  void _forgetMessages() {
    thread = null;
    messages = const [];
    offline = false;
  }

  void rememberList(List<Map<String, dynamic>> rows) {
    if (session == null) return;
    // A missing room or changed preview can mean a recall or access change.
    // Do not reuse its old tail until the next successful history request.
    final previous = chats?.where((row) => row['id'] == thread).firstOrNull;
    chats = rows.take(40).toList(growable: false);
    final latest = chats!.where((row) => row['id'] == thread).firstOrNull;
    if (latest == null ||
        previous?['text'] != latest['text'] ||
        previous?['time'] != latest['time']) {
      _forgetMessages();
    }
  }

  void rememberTail(String id, List<Map<String, dynamic>> rows,
      {required bool isOffline, required bool recalled}) {
    if (session == null) return;
    if (recalled) {
      // The list preview has no message id. Drop it conservatively so a
      // withdrawn message cannot survive in a subtitle or an avatar.
      chats = null;
      photos.clear();
    }
    thread = id;
    offline = isOffline;
    messages = rows.skip(math.max(0, rows.length - 24)).toList(growable: false);
  }
}

/// Native avatars are 96 px thumbnails. Bound both pending reads and the
/// retained encoded data. A late read may not populate a different session.
class _ChatPhotos {
  final _entries = <String, _ChatPhoto>{};

  _ChatPhoto get(String id, RigHost host) {
    final existing = _entries.remove(id);
    if (existing != null) return _entries[id] = existing;
    if (_entries.length >= 64) _evict(_entries.keys.first);
    final entry = _entries[id] = _ChatPhoto();
    Future<Uint8List?> load() async {
      try {
        final bytes = await host.panelAvatar(id);
        if (_entries[id] == entry &&
            bytes != null &&
            bytes.isNotEmpty &&
            bytes.length <= 65536) {
          entry.bytes = bytes;
          return bytes;
        }
      } catch (_) {
        // Keep initials until the next explicit refresh.
      }
      entry.failed = true;
      return null;
    }

    entry.future = load();
    return entry;
  }

  void _evict(String id) {
    final bytes = _entries.remove(id)?.bytes;
    if (bytes != null) unawaited(MemoryImage(bytes).evict());
  }

  void retryFailures() => _entries.removeWhere((_, entry) => entry.failed);

  void clear() {
    for (final id in _entries.keys.toList()) {
      _evict(id);
    }
  }
}

class _ChatPhoto {
  late final Future<Uint8List?> future;
  Uint8List? bytes;
  bool failed = false;
}
