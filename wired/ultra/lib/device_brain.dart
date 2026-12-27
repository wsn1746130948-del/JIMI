import 'dart:async';
import 'dart:math' show Random;
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'device_command.dart';
import 'device_navigation.dart';
import 'device_proposal.dart';
import 'rig_host.dart';

export 'device_proposal.dart';

/// Device commands stay local. One explicit question can start one AI call.
class DeviceBrain extends ChangeNotifier {
  DeviceBrain(this.host,
      {this.changeCharacter, this.onRoute, this.systemAssistant = false});
  final bool systemAssistant;
  final Future<bool> Function(String)? onRoute;
  final RigHost host;
  final Future<bool> Function(String value)? changeCharacter;
  static const _channel = MethodChannel('dev.wired.ultra/host');
  String state = 'idle', answer = '', transcript = '';
  String problem = '';
  // The local AI bridge recognizes this prefix as a stateless, silent request.
  // Keep the existing 32-hex-character wire format.
  static const _planPrefix = '706c616e';
  static String _newThread({bool plan = false}) {
    final random = Random.secure();
    String thread;
    do {
      thread = List.generate(
              16, (_) => random.nextInt(256).toRadixString(16).padLeft(2, '0'))
          .join();
    } while (thread.startsWith(_planPrefix));
    return plan ? _planPrefix + thread.substring(_planPrefix.length) : thread;
  }

  String _thread = _newThread();
  bool _asking = false;
  String? _previous;
  Timer? _forget;
  bool hasCloudHistory = false;
  void forgetTarget() {
    _forget?.cancel();
    _previous = null;
  }

  void clearConversation() {
    cancel();
    forgetTarget();
    hasCloudHistory = false;
    _thread = _newThread();
    transcript = answer = problem = '';
    notifyListeners();
  }

  int _turn = 0;
  bool _closed = false;
  Timer? _timeout;
  bool _current(int turn) => !_closed && _turn == turn;
  void _set(int turn, String next, String message) {
    if (!_current(turn)) return;
    if (next == 'idle' || next == 'error') _clearPlan();
    state = next;
    answer = message;
    notifyListeners();
  }

  // Only the native assistant can consume a fresh power-button invocation.
  // A delayed focus grant must not replace an interaction already in progress.
  Future<void> listenOnAssist({bool Function()? stillReady}) async {
    if (_closed) return;
    final turn = _turn;
    try {
      final ready = await _channel.invokeMethod<bool>('consumeAssist');
      if (ready == true && _current(turn) && (stillReady?.call() ?? true)) {
        await startListening();
      }
    } on PlatformException {
      // An unavailable system gesture leaves manual input available.
    } on MissingPluginException {
      // Older hosts only support the microphone button.
    }
  }

  bool _voiceActive = false;
  bool get voiceActive => _voiceActive;

  Future<void> startListening({bool forPlan = false}) async {
    if (_closed || state == 'listening' || state == 'thinking') return;
    _clearPlan(keepScreen: forPlan && state == 'preview');
    _planning = forPlan;
    final turn = ++_turn;
    _voiceActive = true;
    problem = '';
    transcript = '';
    _set(turn, 'thinking', '正在准备麦克风…');
    if (!_current(turn)) return;
    try {
      final ok = await _channel.invokeMethod<bool>('listenStart');
      if (!_current(turn)) return;
      if (ok != true) {
        _voiceActive = false;
        _set(turn, 'error', '没有开始录音，请检查麦克风权限。');
        return;
      }
      _set(turn, 'listening', '');
      if (!_current(turn) || state != 'listening') return;
      _timeout = Timer(const Duration(seconds: 10), () {
        if (_current(turn)) unawaited(stopListening());
      });
      unawaited(_watchEndpoint(turn));
    } on PlatformException catch (e) {
      _speechError(turn, e.code);
    } catch (_) {
      if (_current(turn)) _voiceActive = false;
      _set(turn, 'error', '麦克风不可用，请检查权限，或使用键盘。');
    }
  }

  Future<void> _watchEndpoint(int turn) async {
    try {
      final speech = await _channel.invokeMethod<bool>('listenEndpoint');
      if (!_current(turn) || state != 'listening' || speech == null) return;
      if (speech) {
        await stopListening();
      } else {
        _speechError(turn, 'voice_silent');
      }
    } on PlatformException catch (e) {
      if (_current(turn) && state == 'listening') _speechError(turn, e.code);
    } on MissingPluginException {
      // Keep the hard timeout and manual stop on older hosts.
    }
  }

  Future<void> stopListening() async {
    if (_closed || state != 'listening') return;
    _timeout?.cancel();
    final turn = _turn;
    _set(turn, 'thinking', '正在本机识别…');
    if (!_current(turn)) return;
    try {
      final text = (await _channel
                  .invokeMethod<String>('listenStop')
                  .timeout(const Duration(seconds: 35)))
              ?.trim() ??
          '';
      if (!_current(turn)) return;
      _voiceActive = false;
      if (text.isEmpty) {
        _speechError(turn, 'voice_silent');
      } else if (_planning) {
        await plan(text);
      } else {
        await ask(text);
      }
    } on PlatformException catch (e) {
      _speechError(turn, e.code);
    } catch (_) {
      if (_current(turn)) _voiceActive = false;
      _set(turn, 'error', '本机识别未完成，请重试或输入文字。');
    }
  }

  void _speechError(int turn, String code) {
    if (!_current(turn)) return;
    _timeout?.cancel();
    _voiceActive = false;
    if (code == 'voice_silent' || code == 'voice_cancelled') {
      _set(turn, 'idle', code == 'voice_silent' ? '没听清，点麦克风再试。' : '');
      return;
    }
    _set(
        turn,
        'error',
        switch (code) {
          'microphone_permission' => '允许麦克风权限后，请再点一次麦克风。',
          'voice_no_signal' => '麦克风没有拾到声音。',
          'voice_muted' => '麦克风已静音或被占用。',
          'voice_short' => '录音太短，请再说一次。',
          'voice_busy' => '上次识别还在结束，请稍后再试。',
          'voice_timeout' => '语音识别超时，请再说一次或打字。',
          'voice_record' => '无法录音，请检查麦克风权限和占用情况。',
          'voice_model' || 'voice_unavailable' => '本机语音识别暂不可用，请先打字。',
          _ => '语音识别未完成，请再试一次或打字。',
        });
  }

  Future<void> _control(int turn, DeviceCommand command) async {
    if (command.hint != null) {
      _set(turn, 'idle', command.hint!);
      return;
    }
    final reply = await host.control(command.target, command.operation,
        value: command.value);
    if (!_current(turn)) return;
    if (reply.ok) {
      _previous = command.target;
      _forget = Timer(const Duration(seconds: 30), forgetTarget);
    }
    _set(turn, reply.ok ? 'idle' : 'error', reply.message);
  }

  Future<void> ask(String text) async {
    if (_closed || text.trim().isEmpty) return;
    cancel();
    final turn = ++_turn;
    problem = '';
    transcript = text.trim();
    final key = devicePhrase(transcript);
    if (systemAssistant && _clickIntent.hasMatch(key)) {
      forgetTarget();
      _set(turn, 'screenRequest', '');
      return;
    }
    final previous = _previous;
    forgetTarget();
    _set(turn, 'thinking', '正在查看设备…');
    try {
      // A change requires an explicit request. Mere mention of a character
      // in an open question should not reconfigure the desktop.
      final normalized = key.replaceAll(RegExp(r'[呀吧嘛啊呢啦呗]$'), '');
      if (changeCharacter != null &&
          RegExp(r'^(?:我想|我要|给我|可不可以|能不能|把你|把小助手)?(?:换|切换|变|更换|改|使用|显示)')
              .hasMatch(normalized)) {
        final girl = RegExp(
                r'(?:芙莉莲|芙丽莲|弗利莲|福利莲|福利连|芙莉连|精灵|二次元|纸片人|美少女|动漫女孩|动漫少女|动画女孩|女孩子|虚拟女友)(?:形象|模式|角色)?$')
            .hasMatch(normalized);
        final fox =
            RegExp(r'(狐狸|狐狐|小助手|机器人|原来那个|原来的助手|默认角色)$').hasMatch(normalized);
        if (girl || fox) {
          final target = fox ? 'fox' : 'anime';
          final ok = await changeCharacter!(target);
          _set(turn, ok ? 'idle' : 'error',
              ok ? (fox ? '小助手回来啦。' : '已换成芙莉莲。') : '暂时无法保存角色。');
          return;
        }
      }
      if (const {
        '你能做什么',
        '你会什么',
        '你能干什么',
        '有什么指令',
        '设备指令',
        '使用帮助',
        '能控制什么',
        '控制哪些设置'
      }.contains(key)) {
        _set(turn, 'idle',
            '试试“帮我开灯”“声音小一点”或“亮度调到一半”。蓝牙、热点等开关需在系统设置里确认。\n\n设备指令在本机处理，其他问题会发送给 Jimi AI 并使用账号额度。');
        return;
      }
      if (RegExp(
              r'^(?:你|助手|设备|手机|应用)?(?:有|拥有|获得了|有了)?(?:哪些|什么|多少)?权限(?:状态|情况)?$')
          .hasMatch(key)) {
        final d = await host.snapshot();
        const abilities = {
          'home': '默认桌面',
          'assistant': '默认助手',
          'global': '全局侧栏',
          'writeSettings': '修改系统设置',
          'camera': '相机',
          'microphone': '麦克风',
        };
        final rows = [
          for (final item in abilities.entries)
            if (d[item.key] is bool)
              '${item.value} · ${d[item.key] == true ? '已启用' : '未启用'}',
          if (d['permissions'] is String) d['permissions'],
        ];
        _set(turn, 'idle', rows.isEmpty ? '请下拉控制中心查看权限。' : rows.join('\n'));
        return;
      }
      final route = const {
        '打开生活': 'life',
        '打开视频': 'video',
        '打开动漫': 'anime',
        '打开番剧': 'anime',
        '打开动漫库': 'anime',
        '打开番剧库': 'anime',
        '打开天气': 'weather',
        '查看天气': 'weather',
        '打开聊天': 'chat'
      }[key];
      if (route != null) {
        final ok = route == 'weather'
            ? await host.route('life')
            : await (onRoute ?? host.route)(route);
        _set(turn, ok ? 'idle' : 'error', ok ? '已请求打开。' : '请检查 Jimi 的登录状态。');
        return;
      }
      final action = deviceAction(key);
      // Explicit system pages take precedence over a mention of “声音” or “夜灯”.
      if (action == null) {
        final command = DeviceCommand.parse(transcript, previous: previous);
        if (command != null) {
          await _control(turn, command);
          return;
        }
      }
      if (action != null) {
        final ok = await host.action(action);
        final global = const {
          'notifications',
          'quickSettings',
          'recents',
          'lock'
        }.contains(action);
        _set(
            turn,
            ok ? 'idle' : 'error',
            ok
                ? deviceActionReply(action)
                : global
                    ? '请先在无障碍设置中启用 Jimi 全局侧栏。'
                    : '当前系统无法打开这个入口。');
        return;
      }
      if (const {'打开jimi', '打开jimios', '打开jimirig', '打开小基米', '打开基米', '打开鸡米'}
          .contains(key.toLowerCase())) {
        final ok = await host.jimi(const Rect.fromLTWH(0, 0, 1, 1));
        _set(turn, ok ? 'idle' : 'error', ok ? '已打开 Jimi。' : 'Jimi 暂时无法打开。');
        return;
      }
      if (key.startsWith('打开') &&
          key.length > 2 &&
          key.length <= 40 &&
          !RegExp(r'如何|怎么|为什么|什么|以前|以后|之后|会|应该|需要|有用|能不能|吗$|没$|没有$')
              .hasMatch(key)) {
        final apps = await host.apps();
        if (!_current(turn)) return;
        String label(String value) =>
            value.toLowerCase().replaceAll(RegExp(r'[\s·.\-]'), '');
        final requested = label(key.substring(2));
        final matches =
            apps.where((app) => label(app.name) == requested).toList();
        if (matches.length == 1) {
          final ok = await host.launch(
              matches.first.id, const Rect.fromLTWH(0, 0, 1, 1));
          _set(turn, ok ? 'idle' : 'error',
              ok ? '已打开' + matches.first.name : '应用无法启动。');
          return;
        }
        _set(
            turn,
            'error',
            matches.length > 1
                ? '有多个同名应用，请上滑后选择要打开的应用。'
                : '没有找到这个应用或设置，请使用应用列表里的名称。');
        return;
      }
      if (key.startsWith('关闭') && !RegExp(r'怎么|如何|为什么|会|吗$').hasMatch(key)) {
        _set(turn, 'idle', '这个操作还不能直接执行。可以说“打开系统设置”。');
        return;
      }
      // A topic like “时间旅行” or “网络协议” isn't a device query.
      if (!_isDeviceQuery(key)) {
        await _askCloud(turn);
        return;
      }
      final d = await host.snapshot();
      final info = <String>[];
      final all =
          RegExp('设备状态|手机状态|系统状态|现在怎么样|设备情况|设备现在怎么样|手机怎么样|^状态').hasMatch(key);
      final battery = d['battery'], temp = d['temp'];
      if ((all || RegExp('电量|充电|多少电|电池').hasMatch(key)) && battery is num) {
        info.add('电量 $battery%' + (d['charging'] == true ? '，正在充电' : ''));
      }
      if ((all || RegExp('温度|发热|烫|热不热').hasMatch(key)) && temp is num) {
        info.add('电池温度 ' + temp.toStringAsFixed(1) + ' °C');
      }
      String gb(num bytes) => (bytes / 1073741824).toStringAsFixed(1);
      if ((all || key.contains('内存')) && d['ramFree'] is num) {
        info.add('可用内存 ' + gb(d['ramFree']) + ' GiB');
      }
      if ((all || RegExp('存储|空间|容量').hasMatch(key)) &&
          d['storageFree'] is num) {
        info.add('可用存储 ' + gb(d['storageFree']) + ' GiB');
      }
      if (RegExp('几点|时间|日期|校时|几号').hasMatch(key)) {
        info.add(DateTime.now().toString().substring(0, 16));
        if (d['autoTime'] is bool) {
          info.add(d['autoTime'] == true ? '已开启自动校时' : '自动校时已关闭');
        }
      }
      final online = d['online'] as bool?;
      if ((all || RegExp('联网|网络|连网').hasMatch(key)) && online != null) {
        // VALIDATED may be false even when the phone can reach regional services.
        info.add(online ? '网络已连接' : '系统尚未确认外网连通');
      }
      if (info.isNotEmpty) {
        _set(turn, 'idle', info.join('，') + '。');
      } else {
        _set(turn, 'error', '手机暂时没有返回这项数据。');
      }
    } catch (_) {
      _set(turn, 'error', '设备暂时无法完成这次操作。');
    }
  }

  static bool _isDeviceQuery(String key) {
    final subject = key.replaceFirst(
        RegExp(
            r'^(?:看一下|看看|查一下|查查|查询|显示|告诉我|我想知道|检查一下|检查|报告)?(?:我这台|这台|我的|这部)?(?:当前|现在|今天)?(?:手机的?|设备的?)?(?:现在|目前|还有|还剩|剩余|的)?'),
        '');
    return RegExp(
                r'^(?:系统状态|现在怎么样|状态|情况|电量|充电|多少电(?:量)?|电池(?:电量|温度)?|温度|发热|烫|热不热|可用内存|内存|存储(?:空间)?|空间|几点(?:钟)?|时间|日期|自动校时|校时|联网(?:状态)?|网络(?:状态)?|连网)(?:现在|还剩|还有|有|是|剩余)?(?:正常|怎么样|如何|多少|多少度|连上|充满|可用)?(?:了吗|了|啊|呢|吗)?$')
            .hasMatch(subject) ||
        RegExp(r'^(?:设备状态|手机状态|设备情况|网络状态|联网状态|现在怎么样|现在几点了|今天几号|手机还有多少电|手机电量还剩多少|还有多少电量|有没有联网|是否联网|现在有网络吗)$')
            .hasMatch(key);
  }

  Future<String> availability() async {
    try {
      return await _channel.invokeMethod<String>('aiStatus') ?? '';
    } on MissingPluginException {
      return '';
    } on PlatformException {
      return 'unavailable';
    }
  }

  static const _errors = {
    'start': '本机账号服务启动失败，请稍后重试。',
    'login': '请先登录 Jimi，再回到桌面提问。',
    'disabled': '当前账号的 AI 助手未启用。',
    'policy': '账号暂不可用或有待确认的协议，请在 Jimi 查看。',
    'model': '请先在 Jimi 选择一个可用的 AI 模型。',
    'unavailable': '本机账号服务暂时不可用，请稍后再试。',
    'busy': '上一个问题仍在处理，请稍后再试。',
    'invalid': '请输入 1 至 2048 个字。',
    'timeout': '等待 AI 回答超时，未自动重试。',
    'session': '账号已切换，请重新提问。',
    'cancelled': '本次提问已停止。',
  };

  DeviceProposal? _proposal;
  DeviceProposal? get proposal => _proposal;
  bool _planning = false;
  bool get planning => _planning;
  static const _lifetime = Duration(seconds: 30);
  Timer? _expiry;
  Stopwatch? _age;
  ScreenMenu? _menu;
  static final _clickIntent =
      RegExp(r'^(?:帮我|请|替我)?(?:点击|点一下|点开|按一下|识别屏幕|识别当前页面)');
  ScreenMenu? get menu => _menu;
  Timer? _screenTimeout;
  bool _scanning = false;

  void _forgetScreen() {
    if (_menu == null && !_scanning) return;
    _menu = null;
    _scanning = false;
    _screenTimeout?.cancel();
    unawaited(_channel.invokeMethod<void>('screenClear').catchError((_) {}));
  }

  Future<void> scanScreen({String request = ''}) async {
    if (_closed || _planning || _scanning) return;
    // Carry the user's current (possibly edited) request across the explicit
    // scan. This never sends a pending request to a remote model.
    final pending = state == 'screenRequest' ? request.trim() : '';
    cancel();
    final turn = ++_turn;
    transcript = problem = '';
    _scanning = true;
    _set(turn, 'thinking', '正在识别按钮…');
    try {
      final result = await _channel
          .invokeMapMethod<String, dynamic>('screenScan')
          .timeout(const Duration(seconds: 5));
      if (!_current(turn)) return;
      _menu = ScreenMenu.read(result);
      if (_menu == null) {
        final message = switch (result?['error']) {
          'disabled' => '请在无障碍设置开启「Jimi 屏幕操作」。',
          'locked' => '解锁后再试。',
          'unsupported' => '请在系统设置或时钟中使用。',
          'empty' => '未找到可点击的菜单，滑动页面后再试。',
          _ => '未能读取当前页面，请重试。',
        };
        _set(turn, 'error', message);
        return;
      }
      _scanning = false;
      _screenTimeout = Timer(const Duration(seconds: 89), () {
        if (_closed || _menu == null) return;
        cancel();
        _set(_turn, 'error', '页面已过期，请重新识别。');
      });
      final menu = _menu!;
      final match = menu.local(devicePhrase(pending));
      if (pending.isNotEmpty && match != null) {
        transcript = pending;
        await _offerLocal(menu, match);
      } else {
        _set(turn, 'preview', '');
      }
    } catch (_) {
      if (_current(turn)) _set(turn, 'error', '无法识别当前页面。');
    }
  }

  Future<bool> _validScreen(ScreenMenu menu) async {
    try {
      return await _channel.invokeMethod<bool>('screenCheck',
              {'token': menu.token}).timeout(const Duration(seconds: 4)) ==
          true;
    } catch (_) {
      return false;
    }
  }

  Future<void> selectButton(ScreenMenu shown, String id) async {
    if (_closed || _planning || state != 'preview' || !identical(_menu, shown))
      return;
    final choice = shown.select(id);
    if (choice == null) return;
    await _offerLocal(shown, choice);
  }

  Future<void> _offerLocal(ScreenMenu shown, DeviceProposal choice) async {
    _planning = true;
    final turn = ++_turn;
    _set(turn, 'thinking', '正在核对页面…');
    final valid = await _validScreen(shown);
    if (!_current(turn)) return;
    if (!valid) {
      _set(turn, 'error', '页面已变化，请重新识别。');
      return;
    }
    _offer(turn, choice);
  }

  void _offer(int turn, DeviceProposal choice) {
    _proposal = choice;
    _age = Stopwatch()..start();
    _expiry = Timer(_lifetime, cancelPlan);
    _set(turn, 'confirm', '');
  }

  void _clearPlan({bool keepScreen = false}) {
    if (!keepScreen) _forgetScreen();
    _planning = false;
    _proposal = null;
    _expiry?.cancel();
    _expiry = null;
    _age = null;
  }

  void cancelPlan() {
    if ((!_planning && !_scanning && _menu == null) || _closed) return;
    cancel();
    transcript = problem = '';
    notifyListeners();
  }

  /// Explicit opt-in for one turn. A preview may resolve one exact visible
  /// label locally. No general device command is executed from plan text.
  Future<void> plan(String text) async {
    if (_closed) return;
    if (systemAssistant &&
        _menu == null &&
        _clickIntent.hasMatch(devicePhrase(text))) {
      cancel();
      transcript = text.trim();
      _set(_turn, 'screenRequest', '');
      return;
    }
    final menu = _menu;
    if (menu != null &&
        (state == 'preview' ||
            (_planning && state == 'thinking' && !_asking))) {
      _clearPlan(keepScreen: true);
      final phrase = devicePhrase(text);
      if (RegExp(
              r'^(?:取消|取消操作|算了|停下|停止)$|(?:不要|不用|别|不许|先不)(?:再|去)?(?:点|按|打开|选择)')
          .hasMatch(phrase)) {
        cancelPlan();
        return;
      }
      if (RegExp(r'然后|并且|再(?:点|按|打开|选择|去)|同时(?:点|按|打开|选择)').hasMatch(phrase)) {
        _set(++_turn, 'error', '一次只能选择一个按钮。');
        return;
      }
      final choice = menu.local(phrase);
      if (choice != null) {
        forgetTarget();
        transcript = text.trim();
        problem = '';
        await _offerLocal(menu, choice);
        return;
      }
    } else {
      cancel();
    }
    forgetTarget();
    _planning = true;
    problem = '';
    transcript = text.trim();
    await _askCloud(++_turn, asPlan: true);
  }

  /// A callback from an older confirmation card cannot approve a newer one.
  Future<void> confirmProposal(DeviceProposal shown) async {
    if (_closed || state != 'confirm' || !identical(_proposal, shown)) return;
    final age = _age!;
    if (age.elapsed >= _lifetime) {
      cancelPlan();
      return;
    }
    _proposal = null;
    final turn = ++_turn;
    _set(turn, 'thinking', '正在执行…');
    if (!_current(turn)) return;
    try {
      final permission = switch (shown.target) {
        'brightness' || 'rotation' => 'writeSettings',
        'torch' => 'camera',
        _ => null,
      };
      if (permission != null) {
        // Check locally after consent. Never send the snapshot to the model.
        final data = await host.snapshot(scope: 'capabilities');
        if (!_current(turn)) return;
        if (data[permission] != true) {
          _set(turn, 'error', '没有所需的系统权限，本次操作已取消。');
          return;
        }
      }
      if (age.elapsed >= _lifetime) {
        cancelPlan();
        return;
      }
      if (shown.target == 'screen') {
        final menu = _menu;
        final accepted = menu != null &&
            menu.items.containsKey(shown.operation) &&
            await _channel.invokeMethod<bool>('screenClick',
                    {'token': menu.token, 'id': shown.operation}) ==
                true;
        _set(turn, accepted ? 'idle' : 'error', accepted ? '' : '页面已变化，未点击。');
        return;
      }
      _clearPlan();
      if (shown.target == 'open') {
        final ok = await host.action(shown.operation);
        _set(turn, ok ? 'idle' : 'error',
            ok ? '已${shown.description}。' : '无法打开这项设置。');
      } else {
        final result = await host.control(shown.target, shown.operation,
            value: shown.value);
        _set(turn, result.ok ? 'idle' : 'error', result.message);
      }
    } catch (_) {
      _set(turn, 'error', '未能确认本次操作的结果。');
    }
  }

  Future<void> _askCloud(int turn, {bool asPlan = false}) async {
    if (!_current(turn)) return;
    if (transcript.isEmpty || transcript.runes.length > 2048) {
      _set(turn, 'error', _errors['invalid']!);
      return;
    }
    final menu = asPlan ? _menu : null;
    final text = asPlan
        ? (menu?.prompt(transcript) ?? DeviceProposal.prompt(transcript))
        : transcript;
    if (text.runes.length > 2048) {
      _set(turn, 'error', '请简短描述一项操作。');
      return;
    }
    _set(turn, 'thinking', asPlan ? '正在准备操作…' : '正在思考…');
    if (!_current(turn)) return;
    if (menu != null) {
      final valid = await _validScreen(menu);
      if (!_current(turn)) return;
      if (!valid) {
        _set(turn, 'error', '页面已变化，请重新识别。');
        return;
      }
    }
    _asking = true;
    try {
      final reply = await _channel.invokeMapMethod<String, dynamic>('aiAsk', {
        'text': text,
        'thread': asPlan ? _newThread(plan: true) : _thread
      }).timeout(const Duration(seconds: 110));
      if (!_current(turn)) return;
      _asking = false;
      final response = (reply?['answer'] as String?)?.trim() ?? '';
      problem = (reply?['error'] as String?)?.trim() ?? '';
      if (asPlan) {
        if (problem.isNotEmpty) {
          if (!_errors.containsKey(problem)) problem = '';
          _set(turn, 'error', _errors[problem] ?? '暂时无法获取操作建议。');
          return;
        }
        final choice = menu == null
            ? DeviceProposal.parse(response)
            : menu.parse(response);
        if (choice == null) {
          _set(turn, 'error', '未能匹配单个可用的操作。');
          return;
        }
        if (menu != null) {
          final valid = await _validScreen(menu);
          if (!_current(turn)) return;
          if (!valid) {
            _set(turn, 'error', '页面已变化，请重新识别。');
            return;
          }
        }
        _offer(turn, choice);
      } else if (problem.isEmpty && response.isNotEmpty) {
        hasCloudHistory = true;
        _set(turn, 'idle', response);
      } else {
        _set(
            turn,
            'error',
            _errors[problem] ??
                (problem.isNotEmpty ? problem : 'AI 没有返回内容，请稍后重试。'));
      }
    } on TimeoutException {
      if (!_current(turn)) return;
      _cancelCloud();
      _set(turn, 'error', _errors['timeout']!);
    } catch (_) {
      _set(turn, 'error', '暂时无法连接 Jimi 的 AI 服务，请稍后重试。');
    } finally {
      if (_current(turn)) _asking = false;
    }
  }

  void _cancelCloud() {
    unawaited(_channel.invokeMethod<void>('aiCancel').catchError((_) {}));
    _asking = false;
  }

  void cancel() {
    _clearPlan();
    _turn++;
    _voiceActive = false;
    _timeout?.cancel();
    if (_asking) {
      _cancelCloud();
    } else if (state == 'listening' || state == 'thinking') {
      unawaited(_channel.invokeMethod<void>('listenCancel').catchError((_) {}));
    }
    state = 'idle';
    answer = '';
  }

  @override
  void dispose() {
    forgetTarget();
    cancel();
    _closed = true;
    super.dispose();
  }
}
