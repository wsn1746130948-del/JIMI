// 测试阅读说明：本文件覆盖“liquid_capability_test”的回归场景。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_liquid_glass/src/liquid_capability_probe.dart';

const workingShader = <String, dynamic>{
  'available': true,
  'shader_ready': true,
  'reason': '',
};

void main() {
  test(
    'glass and motion probes also work without a browser extension',
    () async {
      final result = await probeLiquidCapabilities(
        shader: () async => workingShader,
        compose: () async => {'compose_primary': true},
      );
      expect(result['available'], true);
      expect(result['compose_primary'], true);
      expect(result['embedded_browser'], false);
      final motion = await probeMotionCapabilities();
      expect(motion['native_page_motion'], true);
      expect(motion['chat_avatar_flight'], true);
      expect(motion['floating_chat'], true);
      expect(motion['embedded_browser'], false);
      expect(motion['anime_player'], false);
      final withPlayer = await probeMotionCapabilities(animePlayer: () async => true);
      expect(withPlayer['anime_player'], true);
    },
  );

  testWidgets('a stalled browser cannot exhaust the motion bridge budget', (
    tester,
  ) async {
    Map<String, dynamic>? result;
    final done = probeMotionCapabilities(
      browser: () => Completer<bool>().future,
    ).then((value) => result = value);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));
    await done;
    expect(result?['embedded_browser'], false);
    expect(result?['native_page_motion'], true);
    expect(result?['scene_snapshot_motion'], true);
    expect(result?['direct_primary_motion'], true);
  });

  test(
    'motion remains available when an optional browser probe throws',
    () async {
      final result = await probeMotionCapabilities(
        browser: () => throw StateError('temporary WebView error'),
      );
      expect(result['embedded_browser'], false);
      expect(result['primary_motion_scope'], true);
    },
  );

  test(
    'warm-up shares pending work, retries failures and caches success',
    () async {
      var calls = 0;
      final initial = Completer<Map<String, dynamic>>();
      final warmup = RecoverableCapabilityWarmup(() {
        calls++;
        return calls == 1 ? initial.future : Future.value(workingShader);
      });
      final first = warmup();
      final concurrent = warmup();
      expect(identical(first, concurrent), true);
      initial.complete({'available': false, 'shader_ready': false});
      expect((await first)['available'], false);
      expect((await concurrent)['available'], false);
      expect((await warmup())['shader_ready'], true);
      expect((await warmup())['shader_ready'], true);
      expect(calls, 2);
    },
  );

  test(
    'a synchronous warm-up error does not poison the next request',
    () async {
      var calls = 0;
      final warmup = RecoverableCapabilityWarmup(() {
        if (++calls == 1) throw StateError('temporary initialization failure');
        return Future.value(workingShader);
      });
      await expectLater(warmup(), throwsStateError);
      expect(await warmup(), workingShader);
      expect(calls, 2);
    },
  );

  test('all probes start before any result arrives', () async {
    final started = <String>[];
    final shader = Completer<Map<String, dynamic>>();
    final compose = Completer<Map<String, dynamic>>();
    final browser = Completer<bool>();
    final result = probeLiquidCapabilities(
      shader: () {
        started.add('shader');
        return shader.future;
      },
      compose: () {
        started.add('compose');
        return compose.future;
      },
      browser: () {
        started.add('browser');
        return browser.future;
      },
    );
    expect(started, ['shader', 'compose', 'browser']);
    shader.complete(workingShader);
    compose.complete({'compose_primary': true, 'compose_protocol': 1});
    browser.complete(true);
    expect(await result, {
      ...workingShader,
      'compose_primary': true,
      'compose_protocol': 1,
      'embedded_browser': true,
      'native_browser': false,
    });
  });

  testWidgets('slow startup can finish beyond the former 3.5 second gate', (
    tester,
  ) async {
    final shader = Completer<Map<String, dynamic>>();
    Map<String, dynamic>? result;
    final done = probeLiquidCapabilities(
      shader: () => shader.future,
      compose: () async => {'compose_primary': true},
      browser: () async => true,
    ).then((value) => result = value);
    await tester.pump(const Duration(seconds: 4));
    expect(result, null);
    shader.complete(workingShader);
    await tester.pump();
    await done;
    expect(result?['available'], true);
    expect(result?['shader_ready'], true);
  });

  testWidgets('unresponsive optional channels cannot reject working glass', (
    tester,
  ) async {
    Map<String, dynamic>? result;
    final done = probeLiquidCapabilities(
      shader: () async => workingShader,
      compose: () => Completer<Map<String, dynamic>>().future,
      browser: () => Completer<bool>().future,
    ).then((value) => result = value);
    await tester.pump();
    await tester.pump(const Duration(seconds: 2));
    await done;
    expect(result?['available'], true);
    expect(result?['shader_ready'], true);
    expect(result?['compose_primary'], false);
    expect(result?['embedded_browser'], false);
    expect(result?['compose_reason'], contains('TimeoutException'));
  });

  testWidgets('a hung GPU probe returns a retryable bounded failure', (
    tester,
  ) async {
    Map<String, dynamic>? result;
    final done = probeLiquidCapabilities(
      shader: () => Completer<Map<String, dynamic>>().future,
      compose: () async => {'compose_primary': true},
      browser: () async => true,
    ).then((value) => result = value);
    await tester.pump();
    await tester.pump(const Duration(seconds: 8));
    await done;
    expect(result?['available'], false);
    expect(result?['shader_ready'], false);
    expect(result?['retryable'], true);
    expect(result?['compose_primary'], true);
  });

  test(
    'optional errors leave the shader rejection and reason intact',
    () async {
      final result = await probeLiquidCapabilities(
        shader: () async => {
          'available': false,
          'shader_ready': false,
          'retryable': false,
          'reason': 'Impeller shader image filter unavailable',
        },
        compose: () => throw StateError('optional Compose unavailable'),
        browser: () => throw StateError('optional browser unavailable'),
      );
      expect(result['available'], false);
      expect(result['shader_ready'], false);
      expect(result['retryable'], false);
      expect(result['reason'], contains('Impeller'));
    },
  );

  test(
    'native Activity support is independent of shader and Compose support',
    () async {
      final result = await probeLiquidCapabilities(
        shader: () async => {'available': false, 'shader_ready': false},
        compose: () async => {'compose_primary': false},
        browser: () async => false,
        nativeBrowser: () async => true,
      );
      expect(result['available'], false);
      expect(result['compose_primary'], false);
      expect(result['embedded_browser'], false);
      expect(result['native_browser'], true);
      final motion = await probeMotionCapabilities(
        nativeBrowser: () async => true,
      );
      expect(motion['native_browser'], true);
    },
  );

  testWidgets('both browser probes share one bounded motion budget', (
    tester,
  ) async {
    Map<String, dynamic>? result;
    final done = probeMotionCapabilities(
      browser: () => Completer<bool>().future,
      nativeBrowser: () => Completer<bool>().future,
    ).then((value) => result = value);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));
    await done;
    expect(result?['embedded_browser'], false);
    expect(result?['native_browser'], false);
  });
}
