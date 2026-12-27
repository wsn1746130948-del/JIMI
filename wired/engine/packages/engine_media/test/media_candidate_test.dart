import 'dart:async';

import 'package:engine_media/engine_media.dart';
import 'package:fake_async/fake_async.dart';
import 'package:test/test.dart';

const _delay = Duration(milliseconds: 320);

extension on MediaCandidate<String> {
  void choose(String? key) => update(key, foreground: true, visible: true);
}

void main() {
  test('only stable, visible, settled foreground selections create resources',
      () {
    fakeAsync((time) {
      final events = <String>[];
      final slot = MediaCandidate<String>(
        load: (key) {
          events.add('load $key');
          return key;
        },
        release: (item) => events.add('drop $item'),
        onChanged: (item) => events.add('view $item'),
        onError: (error, _) => fail('$error'),
      );
      slot.update('A', foreground: false, visible: true);
      time.elapse(_delay);
      slot.update('A', foreground: true, visible: false);
      time.elapse(_delay);
      slot.update('A', foreground: true, visible: true, settled: false);
      time.elapse(_delay);
      slot.choose('A');
      time.elapse(const Duration(milliseconds: 319));
      slot.choose('B');
      time.elapse(const Duration(milliseconds: 319));
      expect(events, isEmpty);
      slot.choose('B');
      time.elapse(const Duration(milliseconds: 1));
      expect(slot.value, 'B');
      slot.choose('B');
      time.elapse(_delay);
      expect(events, ['load B', 'view B']);
      slot.update('B', foreground: false, visible: true);
      expect(slot.value, isNull);
      slot.choose(null);
      time.flushMicrotasks();
      expect(events, ['load B', 'view B', 'view null', 'drop B']);
      slot.choose('B');
      time.elapse(_delay);
      expect(slot.value, 'B');
      slot.dispose();
      time.flushMicrotasks();
      expect(events.skip(4), ['load B', 'view B', 'drop B']);
      expect(time.nonPeriodicTimerCount, 0);
    });
  });

  test('A → B → A ignores late errors and releases obsolete successes', () {
    fakeAsync((time) {
      final pending = <Completer<String>>[];
      final admitted = <String?>[];
      final released = <String>[];
      final slot = MediaCandidate<String>(
        load: (key) {
          pending.add(Completer<String>());
          return pending.last.future;
        },
        release: released.add,
        onChanged: admitted.add,
        onError: (error, _) => fail('$error'),
      );
      for (final key in ['A', 'B', 'A']) {
        slot.choose(key);
        time.elapse(_delay);
        slot.choose(key);
      }
      expect(pending.length, 3);
      pending.last.complete('new A');
      pending.first.complete('old A');
      pending[1].completeError(StateError('obsolete B'));
      time.flushMicrotasks();
      expect(admitted, ['new A']);
      expect(released, ['old A']);
      expect(slot.value, 'new A');
      slot.choose(null);
      slot.dispose();
      time.flushMicrotasks();
      expect(admitted, ['new A', null]);
      expect(released, ['old A', 'new A']);
    });
  });

  test('hidden then visible restarts the delay even with the same key', () {
    fakeAsync((time) {
      final first = Completer<String>();
      final admitted = <String?>[];
      final released = <String>[];
      final slot = MediaCandidate<String>(
        load: (_) => first.isCompleted ? 'new' : first.future,
        release: released.add,
        onChanged: admitted.add,
        onError: (error, _) => fail('$error'),
      );
      slot.choose('same');
      time.elapse(_delay);
      slot.update('same', foreground: true, visible: false);
      slot.choose('same');
      first.complete('stale');
      time.flushMicrotasks();
      expect(released, ['stale']);
      expect(admitted, isEmpty);
      time.elapse(_delay);
      expect(admitted, ['new']);
      slot.dispose();
      time.flushMicrotasks();
      expect(released, ['stale', 'new']);
    });
  });

  test('dispose cancels timers and waits for late loads and async releases',
      () {
    fakeAsync((time) {
      final pending = Completer<String>();
      final release = Completer<void>();
      final released = <String>[];
      var drained = false;
      final slot = MediaCandidate<String>(
        load: (_) => pending.future,
        release: (item) {
          released.add(item);
          return release.future;
        },
        onChanged: (_) => fail('no callback after disposal'),
        onError: (error, _) => fail('$error'),
      );
      slot.choose('A');
      time.elapse(_delay);
      slot.choose('B');
      final end = slot.dispose();
      expect(slot.dispose(), same(end));
      end.then((_) => drained = true);
      slot.choose('C');
      expect(time.nonPeriodicTimerCount, 0);
      pending.complete('late');
      time.elapse(_delay);
      expect(released, ['late']);
      expect(drained, isFalse);
      release.complete();
      time.flushMicrotasks();
      expect(drained, isTrue);
      expect(slot.value, isNull);
    });
  });

  test('current failures allow retry and release errors are observable', () {
    fakeAsync((time) {
      final errors = <String>[];
      var attempts = 0;
      final slot = MediaCandidate<String>(
        load: (key) {
          attempts++;
          if (attempts == 1) throw StateError('sync');
          if (attempts == 2) return Future.error(StateError('async'));
          return key;
        },
        onChanged: (_) {},
        onError: (error, _) => errors.add((error as StateError).message),
        release: (_) async => throw StateError('release'),
      );
      for (var i = 0; i < 3; i++) {
        slot.choose('retry');
        time.elapse(_delay);
      }
      expect(slot.value, 'retry');
      expect(errors, ['sync', 'async']);
      slot.dispose();
      time.flushMicrotasks();
      expect(errors, ['sync', 'async', 'release']);
    });
  });

  test('synchronous reselection from the view does not leak a resource', () {
    fakeAsync((time) {
      final events = <String?>[];
      late final MediaCandidate<String> slot;
      slot = MediaCandidate<String>(
        load: (key) => key,
        release: (item) => events.add('release $item'),
        onChanged: (item) {
          events.add(item);
          if (item == 'A') slot.choose('B');
        },
        onError: (error, _) => fail('$error'),
      );
      slot.choose('A');
      time.elapse(_delay * 2);
      expect(events, ['A', null, 'release A', 'B']);
      slot.dispose();
      time.flushMicrotasks();
      expect(events.last, 'release B');
    });
  });

  test('negative stability intervals are invalid', () {
    expect(
      () => MediaCandidate<String>(
        delay: const Duration(milliseconds: -1),
        load: (key) => key,
        release: (_) {},
        onChanged: (_) {},
        onError: (_, __) {},
      ),
      throwsArgumentError,
    );
  });
}
