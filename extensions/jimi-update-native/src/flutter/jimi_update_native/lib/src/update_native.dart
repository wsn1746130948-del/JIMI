// 维护说明（职责与约束）
// Flet 服务到 Android 平台方法的参数与结果适配，包含更新、存储、图标、消息和聊天能力。
// 平台不支持时返回能力缺失，不能让桌面预览或旧 APK 接收到不可用的原生控件。

import 'package:flet/flet.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'voice_engine.dart';

/// The platform guard is evaluated in the client, not on the Python host.
class UpdateNativeBridge {
  UpdateNativeBridge({MethodChannel? channel, bool? isAndroid})
    : _channel = channel ?? const MethodChannel('jimi/update_native'),
      _isAndroid =
          isAndroid ??
          (!kIsWeb && defaultTargetPlatform == TargetPlatform.android);

  final MethodChannel _channel;
  final bool _isAndroid;

  // 审阅说明：消息点击由单一平台通道转成 Flet 事件；服务销毁时要清除 handler 防止重复接收。
  void listenMessageClick(VoidCallback listener) {
    if (_isAndroid)
      _channel.setMethodCallHandler((call) async {
        if (call.method == 'background_messages_click') listener();
      });
  }

  void dispose() {
    if (_isAndroid) _channel.setMethodCallHandler(null);
  }

  Future<Map<String, dynamic>> showWelcome(
    String path,
    String edition, {
    bool replay = false,
  }) => _invoke('show_welcome', {
    'path': path,
    'edition': edition,
    'replay': replay,
  });

  Future<Map<String, dynamic>> installedPackage() =>
      _invoke('installed_package');

  Future<Map<String, dynamic>> generateLocalQuestion(String path, String prompt, int seed, String prefix, List choices) =>
      _invoke('minimind_generate', {'model_path': path, 'prompt': prompt, 'seed': seed, 'prefix': prefix, 'choices': choices});

  Future<Map<String, dynamic>> installApk(String path, String expectedSha256) =>
      _invoke('install_apk', {'path': path, 'expected_sha256': expectedSha256});

  Future<Map<String, dynamic>> installStatus() => _invoke('install_status');

  Future<Map<String, dynamic>> clearBrowserCache() =>
      _invoke('clear_browser_cache');

  Future<Map<String, dynamic>> cacheStorageInfo() =>
      _invoke('cache_storage_info');

  Future<Map<String, dynamic>> launcherIconState() =>
      _invoke('launcher_icon_state');

  Future<Map<String, dynamic>> backgroundMessages(
    String method, [
    Map<String, dynamic>? arguments,
  ]) => _invoke(method, arguments);

  Future<Map<String, dynamic>> privateChat(String method, Map<String, dynamic> arguments) =>
      _invoke(method, arguments);

  Future<Map<String, dynamic>> chatAttachment(String method, [Map<String, dynamic>? arguments]) =>
      _invoke(method, arguments);

  /// 语音气泡的无对话框播放；状态由 Python 轮询，不在原生侧逐帧回传。
  Future<Map<String, dynamic>> chatAudio(String method, [Map<String, dynamic>? arguments]) =>
      _invoke(method, arguments);

  Future<Map<String, dynamic>> setLauncherIcon(String icon) {
    if (!const {'classic', 'cat'}.contains(icon)) {
      return Future.value({'available': false, 'reason': 'invalid_icon'});
    }
    return _invoke('set_launcher_icon', {'icon': icon});
  }

  Future<Map<String, dynamic>> _invoke(
    String method, [
    Map<String, dynamic>? arguments,
  ]) async {
    Map<String, dynamic> unavailable(String reason) => method == 'install_apk'
        ? {'status': 'unsupported', 'reason': reason}
        : {'available': false, 'reason': reason};
    if (!_isAndroid) return unavailable('android_only');
    try {
      final value = await _channel.invokeMapMethod<String, dynamic>(
        method,
        arguments,
      );
      if (value == null) return unavailable('invalid_native_result');
      if (method == 'show_welcome' &&
          (value['available'] is! bool ||
              (value['available'] == true && value['shown'] is! bool))) {
        return unavailable('invalid_native_result');
      }
      if (method == 'install_apk' &&
          !const {
            'submitted',
            'permission_required',
            'unsupported',
          }.contains(value['status'])) {
        return unavailable('invalid_native_result');
      }
      if ((method == 'launcher_icon_state' || method == 'set_launcher_icon') &&
          (value['available'] is! bool ||
              (value['available'] == true &&
                  !const {'classic', 'cat'}.contains(value['icon'])))) {
        return unavailable('invalid_native_result');
      }
      if (method == 'clear_browser_cache' &&
          (value['available'] is! bool ||
              (value['available'] == true &&
                  (value['cache_cleared'] != true ||
                      value['bytes_measured'] != false ||
                      value['reclaimed_bytes'] is! int ||
                      value['reclaimed_bytes'] != 0)))) {
        return unavailable('invalid_native_result');
      }
      if (method == 'cache_storage_info' && !_validCacheStorage(value)) {
        return unavailable('invalid_native_result');
      }
      return value;
    } on MissingPluginException {
      return unavailable('native_plugin_missing');
    } on PlatformException catch (error) {
      return unavailable(error.code);
    } on TypeError {
      return unavailable('invalid_native_result');
    }
  }

  // 审阅说明：原生返回路径也需要验证绝对路径、无点段和唯一性；体积只是快照而非已回收字节。
  static bool _validCacheStorage(Map<String, dynamic> value) {
    if (value['available'] is! bool) return false;
    if (value['available'] == false) return true;
    final roots = value['cache_roots'];
    if (roots is! List ||
        roots.isEmpty ||
        roots.length > 32 ||
        roots.any(
          (root) =>
              root is! String ||
              !root.startsWith('/') ||
              root.contains('\\') ||
              root.contains('\u0000') ||
              root
                  .split('/')
                  .skip(1)
                  .any((part) => part.isEmpty || part == '.' || part == '..'),
        ) ||
        roots.toSet().length != roots.length) {
      return false;
    }
    return value['total_bytes'] is int &&
        value['total_bytes'] >= 0 &&
        value['failed_files'] is int &&
        value['failed_files'] >= 0;
  }
}

class UpdateNativeService extends FletService {
  UpdateNativeService({required super.control})
    : _bridge = UpdateNativeBridge();

  final UpdateNativeBridge _bridge;
  final LocalVoiceTools _voiceTools = LocalVoiceTools();

  @override
  void init() {
    super.init();
    _bridge.listenMessageClick(() => control.triggerEvent('message_click', {}));
    control.addInvokeMethodListener(_invoke);
  }

  Future<dynamic> _invoke(String method, dynamic arguments) async {
    switch (method) {
      case 'chat_composer_capabilities':
        return {'available': true, 'revision': 1, 'search_ai': true, 'oxygen': true,
          'oxygen_suggestion_flight': true};
      case 'chat_attachment_stop':
        return _bridge.chatAttachment(method);
      case 'oxygen_grant':
        if (arguments is! Map || arguments['scope'] is! String ||
            arguments['action'] is! String || arguments['token'] is! String) {
          return {'available': false};
        }
        return _bridge._invoke(method, Map<String, dynamic>.from(arguments));
      case 'chat_attachment_open':
        if (arguments is! Map || arguments['path'] is! String ||
            arguments['mime'] is! String || arguments['title'] is! String) {
          return {'available': false, 'reason': 'invalid_arguments'};
        }
        return _bridge.chatAttachment(method, Map<String, dynamic>.from(arguments));
      case 'secure_groups':
        if (arguments is! Map || arguments['action'] is! String || arguments['scope'] is! String) {
          return {'available': false};
        }
        return _bridge._invoke(method, Map<String, dynamic>.from(arguments));
      case 'private_chat_configure':
        if (arguments is! Map || arguments['account'] is! String ||
            arguments['nickname'] is! String || arguments['friends'] is! Map ||
            arguments['server_url'] is! String || arguments['credential'] is! String) {
          return {'available': false, 'reason': 'invalid_arguments'};
        }
        return _bridge.privateChat(method, {
          'account': arguments['account'], 'nickname': arguments['nickname'], 'friends': arguments['friends'],
          'server_url': arguments['server_url'], 'credential': arguments['credential'],
        });
      case 'private_chat_invite':
        if (arguments is! Map || arguments['peer'] is! String) {
          return {'available': false, 'reason': 'invalid_arguments'};
        }
        return _bridge.privateChat(method, {'peer': arguments['peer']});
      case 'background_messages_state':
      case 'background_messages_request_permission':
      case 'background_messages_pending_click':
        return _bridge.backgroundMessages(method);
      case 'weather_location':
        if (arguments is! Map || arguments['request_permission'] is! bool) {
          return {'available': false, 'reason': 'invalid_arguments'};
        }
        return _bridge._invoke(method, {'request_permission': arguments['request_permission']});
      case 'weather_location_cancel':
        return _bridge._invoke(method);
      case 'weather_location_settings':
        if (arguments is! Map || arguments['location_service'] is! bool) {
          return {'available': false, 'reason': 'invalid_arguments'};
        }
        return _bridge._invoke(method, {'location_service': arguments['location_service']});
      case 'app_usage_status':
      case 'open_app_usage_settings':
      case 'installed_app_access_status':
      case 'open_installed_app_settings':
        return _bridge._invoke(method);
      case 'request_installed_app_access':
        if (arguments is! Map || arguments['consent'] != true) {
          return {'status': 'unavailable'};
        }
        return _bridge._invoke(method, {'consent': true});
      case 'installed_app_preferences':
        if (arguments is! Map || arguments['consent'] != true) {
          return {'available': false};
        }
        return _bridge._invoke(method, {'consent': true});
      case 'app_usage_preferences':
        if (arguments is! Map ||
            arguments['consent'] != true ||
            arguments['since_ms'] is! int ||
            (arguments['since_ms'] as int) <= 0) {
          return {'available': false, 'reason': 'invalid_arguments'};
        }
        return _bridge._invoke(method, {
          'consent': true,
          'since_ms': arguments['since_ms'],
          if (arguments['recent_only'] == true) 'recent_only': true,
        });
      // 审阅说明：此白名单是 Python 到 Android 的中间门槛，必须与两端支持的设置分类保持一致。
      case 'background_messages_open_settings':
        if (arguments is! Map ||
            !const {
              'notifications',
              'incoming',
              'service',
              'autostart',
              'battery',
            }.contains(arguments['kind'])) {
          return {'available': false, 'reason': 'invalid_arguments'};
        }
        return _bridge.backgroundMessages(method, {'kind': arguments['kind']});
      case 'background_messages_configure':
        if (arguments is! Map ||
            arguments['enabled'] is! bool ||
            (arguments.containsKey('clear') && arguments['clear'] is! bool) ||
            (arguments.containsKey('visible') &&
                arguments['visible'] is! bool) ||
            ['base_url', 'phone', 'token', 'cursor', 'active_conversation'].any(
              (key) => arguments.containsKey(key) && arguments[key] is! String,
            )) {
          return {'available': false, 'reason': 'invalid_arguments'};
        }
        return _bridge.backgroundMessages(
          method,
          Map<String, dynamic>.from(arguments),
        );
      case 'show_welcome':
        if (arguments is! Map ||
            arguments['path'] is! String ||
            arguments['edition'] is! String ||
            arguments['replay'] is! bool) {
          return {'available': false, 'reason': 'invalid_arguments'};
        }
        return _bridge.showWelcome(
          arguments['path'] as String,
          arguments['edition'] as String,
          replay: arguments['replay'] as bool,
        );
      case 'installed_package':
        return _bridge.installedPackage();
      case 'install_status':
        return _bridge.installStatus();
      case 'clear_browser_cache':
        return _bridge.clearBrowserCache();
      case 'cache_storage_info':
        return _bridge.cacheStorageInfo();
      case 'launcher_icon_state':
        return _bridge.launcherIconState();
      case 'set_launcher_icon':
        if (arguments is! Map || arguments['icon'] is! String) {
          return {'available': false, 'reason': 'invalid_icon'};
        }
        return _bridge.setLauncherIcon(arguments['icon'] as String);
      // 审阅说明：系统安装结果只接受规定状态；提交会话不能当作已经升级成功。
      case 'install_apk':
        if (arguments is! Map ||
            arguments['path'] is! String ||
            arguments['expected_sha256'] is! String) {
          return {'status': 'unsupported', 'reason': 'invalid_arguments'};
        }
        return _bridge.installApk(
          arguments['path'] as String,
          arguments['expected_sha256'] as String,
        );
      case 'chat_audio_state':
        return _bridge.chatAudio('chat_audio_state');
      case 'minimind_generate':
        if (arguments is! Map || arguments['model_path'] is! String ||
            arguments['prompt'] is! String || arguments['seed'] is! int ||
            (arguments['prefix'] != null && arguments['prefix'] is! String) ||
            (arguments['choices'] != null && arguments['choices'] is! List)) {
          return {'available': false, 'reason': 'invalid_arguments'};
        }
        return _bridge.generateLocalQuestion(arguments['model_path'], arguments['prompt'],
            arguments['seed'], arguments['prefix'] ?? '', arguments['choices'] ?? const []);
      case 'assistant_audio':
        if (arguments is! Map || arguments['path'] is! String ||
            !const {'open', 'pause', 'play', 'state', 'stop'}.contains(arguments['action'])) {
          return {'available': false, 'reason': 'invalid_arguments'};
        }
        return _bridge.chatAudio('assistant_audio', {
          'path': arguments['path'], 'action': arguments['action'],
        });
      case 'chat_audio_open':
        if (arguments is! Map || arguments['path'] is! String) {
          return {'available': false, 'reason': 'invalid_arguments'};
        }
        return _bridge.chatAudio('chat_audio_open', {
          'path': arguments['path'],
        });
      case 'chat_audio_command':
        if (arguments is! Map ||
            arguments['action'] is! String ||
            (arguments.containsKey('position') && arguments['position'] is! int)) {
          return {'available': false, 'reason': 'invalid_arguments'};
        }
        return _bridge.chatAudio('chat_audio_command', {
          'action': arguments['action'],
          'position': arguments['position'] ?? 0,
        });
      case 'voice_prepare_model':
        final allowDownload = arguments is Map && arguments['allow_download'] == true;
        return _voiceTools.prepare(allowDownload: allowDownload);
      case 'voice_transcribe':
        if (arguments is! Map || arguments['path'] is! String) {
          return {'available': false, 'reason': 'invalid_arguments'};
        }
        return _voiceTools.transcribe(arguments['path'] as String);
      default:
        throw ArgumentError('Unknown update service method: $method');
    }
  }

  @override
  void dispose() {
    _bridge.dispose();
    control.removeInvokeMethodListener(_invoke);
    super.dispose();
  }
}
