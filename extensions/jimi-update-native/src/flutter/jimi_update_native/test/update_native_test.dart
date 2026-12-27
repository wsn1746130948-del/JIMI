// 测试阅读说明：本文件覆盖“原生服务参数、能力与生命周期”的回归场景。
// 这里使用替身／模拟宿主隔离外部依赖；通过测试不代表真实设备、生产网络或后台系统调度已验收。
// 维护时先核对产品规格与断言是否一致，再区分行为回归和过期预期；勿通过删断言掩盖失败。

import 'package:flet/flet.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:jimi_update_native/jimi_update_native.dart';

class OfflineBackend extends FletBackend {
  OfflineBackend()
    : super(
        pageUri: Uri.parse('http://127.0.0.1/offline-update-test'),
        assetsDir: '',
        multiView: false,
        extensions: [Extension()],
      );
}

class MessageBackend extends OfflineBackend {
  final events = <String>[];
  @override
  void triggerControlEvent(Control control, String eventName, [dynamic data]) {
    events.add(eventName);
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('jimi/update_native');
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  tearDown(() {
    messenger.setMockMethodCallHandler(channel, null);
    debugDefaultTargetPlatformOverride = null;
  });

  test('assistant playback forwards only audio controls and stays separate from chat', () async {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    final calls = <MethodCall>[];
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return {'available': true, 'playing': call.method == 'assistant_audio'};
    });
    final control = Control(id: 114, type: 'JimiUpdateNative', properties: {}, backend: OfflineBackend());
    final service = Extension().createService(control)!;
    service.init();
    const timeout = Duration(seconds: 5);
    const clip = {'path': '/private/chat_media/assistant_speech/clip.wav', 'action': 'open'};
    try {
      final state = await control.invokeMethod('assistant_audio',
          {...clip, 'text': 'unused', 'voice': 'unused'}, timeout);
      expect(state['playing'], isTrue);
      expect(calls.single.arguments, clip);
      final chat = await control.invokeMethod('chat_audio_state', {}, timeout);
      expect(chat['playing'], isFalse);
      expect(calls.map((call) => call.method), ['assistant_audio', 'chat_audio_state']);
    } finally {
      service.dispose();
    }
  });

  test('MiniMind plain question and seed reach the Android service in one call', () async {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    final calls = <MethodCall>[];
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return {'text': '接下来听哪首歌？'};
    });
    final control = Control(id: 109, type: 'JimiUpdateNative', properties: {}, backend: OfflineBackend());
    final service = Extension().createService(control)!;
    service.init();
    final arguments = {'model_path': 'models/minimind2/Q4-MiniMind2.gguf', 'prompt': '推荐一首歌',
      'seed': 9, 'prefix': '接下来', 'choices': ['想听什么歌？', '怎样搭配歌单？']};
    const timeout = Duration(seconds: 3);
    expect(await control.invokeMethod('minimind_generate', {'prompt': 'incomplete'}, timeout),
        {'available': false, 'reason': 'invalid_arguments'});
    expect(calls, isEmpty);
    expect(await control.invokeMethod('minimind_generate', arguments, timeout), {'text': '接下来听哪首歌？'});
    expect(calls.single.method, 'minimind_generate');
    expect(calls.single.arguments, arguments);
    service.dispose();
  });

  test('app usage privacy bridge requires consent and a valid start date', () async {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    final calls = <MethodCall>[];
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return {'games': .4};
    });
    final control = Control(
      id: 105,
      type: 'JimiUpdateNative',
      properties: {},
      backend: OfflineBackend(),
    );
    final service = Extension().createService(control)!;
    service.init();
    const since = 1797000000000;
    const timeout = Duration(seconds: 2);

    expect(await control.invokeMethod('app_usage_preferences', {
      'consent': false, 'since_ms': since,
    }, timeout), {'available': false, 'reason': 'invalid_arguments'});
    expect(await control.invokeMethod('app_usage_preferences', {
      'consent': true, 'since_ms': 0,
    }, timeout), {'available': false, 'reason': 'invalid_arguments'});
    expect(calls, isEmpty);

    expect(await control.invokeMethod('app_usage_preferences', {
      'consent': true, 'since_ms': since, 'package_name': 'ignored',
    }, timeout), {'games': .4});
    expect(calls.single.arguments, {'consent': true, 'since_ms': since});
    expect(await control.invokeMethod('app_usage_preferences', {
      'consent': true, 'since_ms': since, 'recent_only': true,
    }, timeout), {'games': .4});
    expect(calls.last.arguments, {'consent': true, 'since_ms': since, 'recent_only': true});
    for (final response in <Map<String, dynamic>>[
      {}, {'available': false}, {'available': false, 'status': 'denied'}
    ]) {
      messenger.setMockMethodCallHandler(channel, (call) async => response);
      expect(await control.invokeMethod('app_usage_preferences',
          {'consent': true, 'since_ms': since}, timeout), response);
    }
    service.dispose();
  });

  test('installed app query forwards only explicit consent without requesting usage', () async {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    final calls = <MethodCall>[];
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return {'scores': {'games': .5}};
    });
    final control = Control(id: 106, type: 'JimiUpdateNative', properties: {}, backend: OfflineBackend());
    final service = Extension().createService(control)!;
    service.init();
    const method = 'installed_app_preferences';
    const timeout = Duration(seconds: 2);
    expect(await control.invokeMethod(method, {'consent': false}, timeout), {'available': false});
    expect(calls, isEmpty);
    expect(await control.invokeMethod(method, {'consent': true, 'unused': 'private'}, timeout),
        {'scores': {'games': .5}});
    expect(calls.single.method, method);
    expect(calls.single.arguments, {'consent': true});
    service.dispose();
  });

  test('installed app access routes a system prompt only with consent', () async {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    final calls = <MethodCall>[];
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return switch (call.method) {
        'installed_app_access_status' => {'status': 'denied'},
        'request_installed_app_access' => {'status': 'blocked'},
        'open_installed_app_settings' => {'opened': true},
        _ => throw MissingPluginException(),
      };
    });
    final control = Control(id: 108, type: 'JimiUpdateNative', properties: {}, backend: OfflineBackend());
    final service = Extension().createService(control)!;
    service.init();
    addTearDown(service.dispose);
    const timeout = Duration(seconds: 2);
    expect(await control.invokeMethod('request_installed_app_access', {'consent': false}, timeout),
        {'status': 'unavailable'});
    expect(calls, isEmpty);
    expect(await control.invokeMethod('installed_app_access_status', {}, timeout), {'status': 'denied'});
    expect(await control.invokeMethod('request_installed_app_access', {'consent': true, 'unused': 1}, timeout),
        {'status': 'blocked'});
    expect(await control.invokeMethod('open_installed_app_settings', {}, timeout), {'opened': true});
    expect(calls.map((call) => call.method), [
      'installed_app_access_status', 'request_installed_app_access', 'open_installed_app_settings',
    ]);
    expect(calls.map((call) => call.arguments), [null, {'consent': true}, null]);
  });

  test('usage settings launch returns the native result separately from the grant', () async {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    final calls = <MethodCall>[];
    var granted = false;
    var opened = true;
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      switch (call.method) {
        case 'app_usage_status':
          return {'status': granted ? 'granted' : 'denied'};
        case 'open_app_usage_settings':
          return {'opened': opened};
        default:
          throw MissingPluginException();
      }
    });
    final control = Control(id: 107, type: 'JimiUpdateNative', properties: {}, backend: OfflineBackend());
    final service = Extension().createService(control)!;
    service.init();
    addTearDown(service.dispose);
    const timeout = Duration(seconds: 2);
    Future<dynamic> invoke(String method) => control.invokeMethod(method, {}, timeout);

    expect(await invoke('app_usage_status'), {'status': 'denied'});
    expect(await invoke('open_app_usage_settings'), {'opened': true});
    expect(await invoke('app_usage_status'), {'status': 'denied'});
    granted = true;
    expect(await invoke('app_usage_status'), {'status': 'granted'});
    opened = false;
    expect(await invoke('open_app_usage_settings'), {'opened': false});
    expect(calls.map((call) => call.method), [
      'app_usage_status', 'open_app_usage_settings', 'app_usage_status',
      'app_usage_status', 'open_app_usage_settings',
    ]);
    expect(calls.every((call) => call.arguments == null), isTrue);
  });

  test('chat media capability and open bridge remain optional and validated', () async {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    final calls = <MethodCall>[];
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return {'available': true, 'opened': true};
    });
    final control = Control(id: 97, type: 'JimiUpdateNative', properties: {}, backend: OfflineBackend());
    final service = Extension().createService(control)!;
    service.init();
    final capability = await control.invokeMethod('chat_composer_capabilities', {}, const Duration(seconds: 2));
    expect(capability, {'available': true, 'revision': 1, 'search_ai': true,
      'oxygen': true, 'oxygen_suggestion_flight': true});
    expect(calls, isEmpty);
    final opened = await control.invokeMethod('chat_attachment_open', {
      'path': '/private/chat_media/voice.wav', 'mime': 'audio/wav', 'title': 'Voice',
    }, const Duration(seconds: 2));
    expect(opened['opened'], true);
    expect(calls.single.method, 'chat_attachment_open');
    final invalid = await control.invokeMethod('chat_attachment_open', {'path': 2}, const Duration(seconds: 2));
    expect(invalid['available'], false);
    expect(calls.length, 1);
    await control.invokeMethod('chat_attachment_stop', {}, const Duration(seconds: 2));
    expect(calls.last.method, 'chat_attachment_stop');
    for (final action in ['open', 'pause', 'play', 'state', 'stop']) {
      final args = {'path': '/private/chat_media/tts.wav', 'action': action};
      final result = await control.invokeMethod('assistant_audio', args, const Duration(seconds: 2));
      expect(result['available'], true);
      expect(calls.last.method, 'assistant_audio');
      expect(calls.last.arguments, args);
    }
    final beforeInvalid = calls.length;
    final rejected = await control.invokeMethod('assistant_audio',
        {'path': '/private/chat_media/tts.wav', 'action': 'unknown'}, const Duration(seconds: 2));
    expect(rejected['available'], false);
    expect(calls.length, beforeInvalid);
    service.dispose();
  });

  test('private chat bridge forwards the friend only, without text or session content', () async {
    debugDefaultTargetPlatformOverride = TargetPlatform.android;
    final calls = <MethodCall>[];
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return {'available': true};
    });
    final control = Control(id: 99, type: 'JimiUpdateNative', properties: {}, backend: OfflineBackend());
    final service = Extension().createService(control)!;
    service.init();
    await control.invokeMethod('private_chat_invite', {'peer': '200', 'text': 'unused'}, const Duration(seconds: 2));
    expect(calls.single.arguments, {'peer':'200'});
    final invalid = await control.invokeMethod('private_chat_configure', {}, const Duration(seconds: 2));
    expect(invalid['available'], false);
    expect(calls.length, 1);
    service.dispose();
  });

  test(
    'background receiver routes opt-in settings and immediate clicks through its own service',
    () async {
      debugDefaultTargetPlatformOverride = TargetPlatform.android;
      final calls = <MethodCall>[];
      messenger.setMockMethodCallHandler(channel, (call) async {
        calls.add(call);
        return {'available': true, 'enabled': false, 'credential_ready': true};
      });
      final backend = MessageBackend();
      final control = Control(
        id: 81,
        type: 'JimiUpdateNative',
        properties: {'on_message_click': true},
        backend: backend,
      );
      final service = Extension().createService(control)!;
      service.init();
      final config = {
        'enabled': false,
        'base_url': 'http://127.0.0.1:5000',
        'phone': '100',
        'token': 'read-only-token',
        'cursor': 'epoch:0',
      };
      await control.invokeMethod(
        'background_messages_configure',
        config,
        const Duration(seconds: 2),
      );
      expect(calls.single.method, 'background_messages_configure');
      expect(calls.single.arguments, config);
      expect(
        (await control.invokeMethod('background_messages_configure', {
              'enabled': 'yes',
            }, const Duration(seconds: 2))
            as Map)['available'],
        false,
      );
      expect(calls.length, 1);
      await control.invokeMethod('background_messages_open_settings', {
        'kind': 'autostart',
      }, const Duration(seconds: 2));
      expect(calls.last.arguments, {'kind': 'autostart'});
      // 分类入口必须贯穿 Python → Dart → Android，不能在中间白名单被误拦。
      for (final kind in ['incoming', 'service']) {
        final count = calls.length;
        final result = await control.invokeMethod('background_messages_open_settings', {
          'kind': kind,
        }, const Duration(seconds: 2)) as Map;
        expect(result['available'], true);
        expect(calls.length, count + 1);
        expect(calls.last.method, 'background_messages_open_settings');
        expect(calls.last.arguments, {'kind': kind});
      }
      final count = calls.length;
      final rejected = await control.invokeMethod('background_messages_open_settings', {
        'kind': 'unknown',
      }, const Duration(seconds: 2)) as Map;
      expect(rejected['reason'], 'invalid_arguments');
      expect(calls.length, count);
      await messenger.handlePlatformMessage(
        channel.name,
        const StandardMethodCodec().encodeMethodCall(
          const MethodCall('background_messages_click'),
        ),
        (_) {},
      );
      expect(backend.events, ['message_click']);
      service.dispose();
      await messenger.handlePlatformMessage(
        channel.name,
        const StandardMethodCodec().encodeMethodCall(
          const MethodCall('background_messages_click'),
        ),
        (_) {},
      );
      expect(backend.events.length, 1);
      backend.dispose();
      messenger.setMockMethodCallHandler(channel, null);
      expect(
        (await UpdateNativeBridge(
          isAndroid: true,
        ).backgroundMessages('background_messages_state'))['reason'],
        'native_plugin_missing',
      );
    },
  );

  test(
    'first-use welcome stays local and handles older renderers safely',
    () async {
      final calls = <MethodCall>[];
      messenger.setMockMethodCallHandler(channel, (call) async {
        calls.add(call);
        return {'available': true, 'shown': true};
      });
      final bridge = UpdateNativeBridge(isAndroid: true);
      expect(
        (await bridge.showWelcome(
          '/private/welcome.mp4',
          'jimi-welcome',
        ))['shown'],
        true,
      );
      expect(calls.single.method, 'show_welcome');
      expect(calls.single.arguments, {
        'path': '/private/welcome.mp4',
        'edition': 'jimi-welcome',
        'replay': false,
      });
      expect(
        (await UpdateNativeBridge(
          isAndroid: false,
        ).showWelcome('/private/welcome.mp4', 'jimi-welcome'))['available'],
        false,
      );
      expect(calls.length, 1);
      messenger.setMockMethodCallHandler(
        channel,
        (call) async => {'available': true, 'shown': 'yes'},
      );
      expect(
        (await bridge.showWelcome(
          '/private/welcome.mp4',
          'jimi-welcome',
        ))['reason'],
        'invalid_native_result',
      );
      messenger.setMockMethodCallHandler(channel, null);
      expect(
        (await bridge.showWelcome(
          '/private/welcome.mp4',
          'jimi-welcome',
        ))['reason'],
        'native_plugin_missing',
      );
    },
  );

  test(
    'installed metadata comes from Android channel without desktop claims',
    () async {
      MethodCall? call;
      messenger.setMockMethodCallHandler(channel, (value) async {
        call = value;
        return {
          'available': true,
          'source_path': '/data/app/test/base.apk',
          'package_name': 'com.jimi.app',
          'version_name': '1.2',
          'version_code': 12,
          'abi': ['arm64-v8a', 'armeabi-v7a'],
        };
      });
      final result = await UpdateNativeBridge(
        isAndroid: true,
      ).installedPackage();
      expect(call!.method, 'installed_package');
      expect(result['source_path'], '/data/app/test/base.apk');
      expect(result['package_name'], 'com.jimi.app');
      expect(result['version_code'], 12);
      expect(result['abi'], ['arm64-v8a', 'armeabi-v7a']);
    },
  );

  test(
    'installation forwards private path and hash and preserves intent results',
    () async {
      final calls = <MethodCall>[];
      var status = 'submitted';
      messenger.setMockMethodCallHandler(channel, (value) async {
        calls.add(value);
        return {'status': status, 'session_id': 41};
      });
      final bridge = UpdateNativeBridge(isAndroid: true);
      final hash = 'a' * 64;
      final value = await bridge.installApk(
        '/data/user/0/app/files/jimi_updates/apk/new.apk',
        hash,
      );
      expect(value['status'], 'submitted');
      expect(value.containsKey('installed'), false);
      expect(calls.single.method, 'install_apk');
      expect(calls.single.arguments, {
        'path': '/data/user/0/app/files/jimi_updates/apk/new.apk',
        'expected_sha256': hash,
      });
      status = 'permission_required';
      expect(
        (await bridge.installApk('/unused.apk', hash))['status'],
        'permission_required',
      );
      status = 'success'; // Completion is only legal in install_status.
      expect(
        (await bridge.installApk('/unused.apk', hash))['status'],
        'unsupported',
      );
    },
  );

  test('persisted installer success is queried separately', () async {
    messenger.setMockMethodCallHandler(channel, (value) async {
      expect(value.method, 'install_status');
      return {
        'available': true,
        'status': 'success',
        'session_id': 41,
        'installer_status': 0,
      };
    });
    final result = await UpdateNativeBridge(isAndroid: true).installStatus();
    expect(result['status'], 'success');
    expect(result['installer_status'], 0);
  });

  test(
    'launcher selection reads native state and forwards both stable IDs',
    () async {
      final calls = <MethodCall>[];
      messenger.setMockMethodCallHandler(channel, (value) async {
        calls.add(value);
        return {
          'available': true,
          'icon': value.method == 'set_launcher_icon'
              ? (value.arguments as Map)['icon']
              : 'cat',
          'consistent': true,
          'changed': value.method == 'set_launcher_icon',
        };
      });
      final bridge = UpdateNativeBridge(isAndroid: true);
      expect((await bridge.launcherIconState())['icon'], 'cat');
      expect(calls.single.method, 'launcher_icon_state');
      expect((await bridge.setLauncherIcon('classic'))['icon'], 'classic');
      expect(calls.last.arguments, {'icon': 'classic'});
      expect((await bridge.setLauncherIcon('cat'))['icon'], 'cat');
      expect(calls.last.arguments, {'icon': 'cat'});
      expect(await bridge.setLauncherIcon('unknown'), {
        'available': false,
        'reason': 'invalid_icon',
      });
      expect(calls.length, 3);
    },
  );

  test(
    'launcher errors remain unavailable rather than fake selection',
    () async {
      final bridge = UpdateNativeBridge(isAndroid: true);
      messenger.setMockMethodCallHandler(
        channel,
        (value) async => {
          'available': false,
          'reason': 'launcher_aliases_missing',
        },
      );
      expect(await bridge.setLauncherIcon('cat'), {
        'available': false,
        'reason': 'launcher_aliases_missing',
      });
      messenger.setMockMethodCallHandler(
        channel,
        (value) async => {'available': true, 'icon': 'unknown'},
      );
      expect(await bridge.launcherIconState(), {
        'available': false,
        'reason': 'invalid_native_result',
      });
      messenger.setMockMethodCallHandler(channel, (value) async {
        throw PlatformException(code: 'launcher_change_denied');
      });
      expect(await bridge.setLauncherIcon('cat'), {
        'available': false,
        'reason': 'launcher_change_denied',
      });
    },
  );

  test(
    'cache storage inspection validates roots, counts and older clients',
    () async {
      final calls = <MethodCall>[];
      final valid = <String, dynamic>{
        'available': true,
        'cache_roots': [
          '/data/user/0/com.jimi/cache',
          '/storage/emulated/0/Android/data/com.jimi/cache',
        ],
        'total_bytes': 4321,
        'failed_files': 0,
      };
      Object? value = valid;
      messenger.setMockMethodCallHandler(channel, (call) async {
        calls.add(call);
        return value;
      });
      final bridge = UpdateNativeBridge(isAndroid: true);
      expect(await bridge.cacheStorageInfo(), valid);
      expect(calls.single.method, 'cache_storage_info');
      expect(calls.single.arguments, isNull);
      for (final invalid in <Object?>[
        null,
        [],
        'invalid',
        {},
        {'available': 1},
        {'available': true},
        {
          ...valid,
          'cache_roots': ['/'],
        },
        {
          ...valid,
          'cache_roots': ['relative/cache'],
        },
        {
          ...valid,
          'cache_roots': ['/cache/../files'],
        },
        {
          ...valid,
          'cache_roots': ['/cache/./images'],
        },
        {
          ...valid,
          'cache_roots': ['/cache\\images'],
        },
        {
          ...valid,
          'cache_roots': ['/cache\u0000bad'],
        },
        {
          ...valid,
          'cache_roots': ['/cache/'],
        },
        {
          ...valid,
          'cache_roots': ['//cache'],
        },
        {
          ...valid,
          'cache_roots': ['/cache', '/cache'],
        },
        {
          ...valid,
          'cache_roots': [null],
        },
        {...valid, 'cache_roots': '/cache'},
        {...valid, 'cache_roots': []},
        {...valid, 'cache_roots': List.generate(33, (i) => '/cache/$i')},
        {...valid, 'total_bytes': -1},
        {...valid, 'total_bytes': true},
        {...valid, 'total_bytes': 1.5},
        {...valid, 'failed_files': false},
        {...valid, 'failed_files': -1},
      ]) {
        value = invalid;
        expect(await bridge.cacheStorageInfo(), {
          'available': false,
          'reason': 'invalid_native_result',
        });
      }
      value = {'available': false, 'reason': 'engine_detached'};
      expect(await bridge.cacheStorageInfo(), value);
      messenger.setMockMethodCallHandler(
        channel,
        (_) async => throw MissingPluginException(),
      );
      expect(await bridge.cacheStorageInfo(), {
        'available': false,
        'reason': 'native_plugin_missing',
      });
    },
  );

  test(
    'browser resource cleanup forwards once and never invents reclaimed bytes',
    () async {
      final calls = <MethodCall>[];
      Map<String, dynamic> value = {
        'available': true,
        'cache_cleared': true,
        'bytes_measured': false,
        'reclaimed_bytes': 0,
      };
      messenger.setMockMethodCallHandler(channel, (call) async {
        calls.add(call);
        return value;
      });
      final bridge = UpdateNativeBridge(isAndroid: true);
      expect(await bridge.clearBrowserCache(), value);
      expect(calls.single.method, 'clear_browser_cache');
      expect(calls.single.arguments, isNull);
      value = {...value, 'reclaimed_bytes': 1000};
      expect(await bridge.clearBrowserCache(), {
        'available': false,
        'reason': 'invalid_native_result',
      });
      value = {'available': false, 'reason': 'browser_cache_unavailable'};
      expect(await bridge.clearBrowserCache(), value);
    },
  );

  test(
    'non-Android refuses all native calls including fake installations',
    () async {
      var calls = 0;
      messenger.setMockMethodCallHandler(channel, (value) async {
        calls++;
        return {'available': true};
      });
      final bridge = UpdateNativeBridge(isAndroid: false);
      expect(await bridge.installedPackage(), {
        'available': false,
        'reason': 'android_only',
      });
      expect(await bridge.installStatus(), {
        'available': false,
        'reason': 'android_only',
      });
      expect(await bridge.launcherIconState(), {
        'available': false,
        'reason': 'android_only',
      });
      expect(await bridge.setLauncherIcon('cat'), {
        'available': false,
        'reason': 'android_only',
      });
      expect(await bridge.clearBrowserCache(), {
        'available': false,
        'reason': 'android_only',
      });
      expect(await bridge.cacheStorageInfo(), {
        'available': false,
        'reason': 'android_only',
      });
      expect(await bridge.installApk('/test.apk', 'a' * 64), {
        'status': 'unsupported',
        'reason': 'android_only',
      });
      expect(calls, 0);
    },
  );

  test('missing native plugin has a structured unavailable result', () async {
    expect(await UpdateNativeBridge(isAndroid: true).installedPackage(), {
      'available': false,
      'reason': 'native_plugin_missing',
    });
  });

  test(
    'Flet service dispatches its control and removes listeners on dispose',
    () async {
      debugDefaultTargetPlatformOverride = TargetPlatform.android;
      messenger.setMockMethodCallHandler(
        channel,
        (value) async => {'available': true, 'status': 'none'},
      );
      final backend = OfflineBackend();
      final control = Control(
        id: 7,
        type: 'JimiUpdateNative',
        properties: {},
        backend: backend,
      );
      final service = Extension().createService(control)!;
      service.init();
      expect(
        await control.invokeMethod(
          'install_status',
          null,
          const Duration(seconds: 2),
        ),
        {'available': true, 'status': 'none'},
      );
      expect(
        await control.invokeMethod('install_apk', {
          'path': 7,
        }, const Duration(seconds: 2)),
        {'status': 'unsupported', 'reason': 'invalid_arguments'},
      );
      expect(
        await control.invokeMethod('set_launcher_icon', {
          'icon': 7,
        }, const Duration(seconds: 2)),
        {'available': false, 'reason': 'invalid_icon'},
      );
      messenger.setMockMethodCallHandler(
        channel,
        (value) async => {'available': true, 'icon': 'cat', 'consistent': true},
      );
      expect(
        (await control.invokeMethod(
              'launcher_icon_state',
              null,
              const Duration(seconds: 2),
            )
            as Map)['icon'],
        'cat',
      );
      expect(
        (await control.invokeMethod('set_launcher_icon', {
              'icon': 'cat',
            }, const Duration(seconds: 2))
            as Map)['icon'],
        'cat',
      );
      messenger.setMockMethodCallHandler(
        channel,
        (value) async => {
          'available': true,
          'cache_cleared': true,
          'bytes_measured': false,
          'reclaimed_bytes': 0,
        },
      );
      expect(
        (await control.invokeMethod(
              'clear_browser_cache',
              null,
              const Duration(seconds: 2),
            )
            as Map)['cache_cleared'],
        true,
      );
      messenger.setMockMethodCallHandler(
        channel,
        (value) async => {
          'available': true,
          'cache_roots': ['/data/user/0/com.jimi/cache'],
          'total_bytes': 512,
          'failed_files': 0,
        },
      );
      expect(
        (await control.invokeMethod(
              'cache_storage_info',
              null,
              const Duration(seconds: 2),
            )
            as Map)['total_bytes'],
        512,
      );
      service.dispose();
      backend.dispose();
    },
  );
}
