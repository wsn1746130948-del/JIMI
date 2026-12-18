import 'dart:async';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:wired_ultra/wired_ultra.dart';

void main() {
  test('Playback marker starts on creation and expires after the last touch',
      () async {
    final cache = await Directory('build').absolute.createTemp('rig-pulse-');
    final marker = File('${cache.path}/rig-playing');
    final states = StreamIterator(rigPlaybackSignal(cache));
    Future<void> next(bool value) async {
      expect(
          await states.moveNext().timeout(const Duration(seconds: 5)), isTrue);
      expect(states.current, value);
    }

    try {
      await next(false);
      await marker.create();
      await next(true);
      await next(false);
      // The Python player refreshes mtime without ever writing speech data.
      await marker.setLastModified(DateTime.now());
      await next(true);
      await marker.delete();
      await next(false);
    } finally {
      await states.cancel();
      if (await marker.exists()) await marker.delete();
      await cache.delete();
    }
  });
}
