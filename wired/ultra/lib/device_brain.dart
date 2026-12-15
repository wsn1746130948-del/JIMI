import 'dart:async';
import 'dart:math' show Random;
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'rig_host.dart';

/// Device commands stay local. One explicit question can start one AI call.
class DeviceBrain extends ChangeNotifier {
  DeviceBrain(this.host, {this.changeCharacter, this.onRoute});
  final Future<bool> Function(String)? onRoute;
  final RigHost host;
  final Future<bool> Function(String value)? changeCharacter;
  static const _channel = MethodChannel('dev.wired.ultra/host');
  String state = 'idle', answer = '', transcript = '';
  String problem = '';
  static String _newThread() {
    final random = Random.secure();
    return List.generate(
            16, (_) => random.nextInt(256).toRadixString(16).padLeft(2, '0'))
        .join();
  }

  String _thread = _newThread();
  bool _asking = false;
  void clearConversation() {
    cancel();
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
    state = next;
    answer = message;
    notifyListeners();
  }

  Future<void> startListening() async {
    if (_closed || state == 'listening' || state == 'thinking') return;
    final turn = ++_turn;
    problem = '';
    transcript = '';
    _set(turn, 'thinking', '正在准备麦克风…');
    try {
      final ok = await _channel.invokeMethod<bool>('listenStart');
      if (!_current(turn)) return;
      if (ok != true) {
        _set(turn, 'error', '没有开始录音，请检查麦克风权限。');
        return;
      }
      _set(turn, 'listening', '我在听，点一下结束。');
      _timeout = Timer(const Duration(seconds: 10), () {
        if (_current(turn)) unawaited(stopListening());
      });
    } catch (_) {
      _set(turn, 'error', '麦克风不可用，请检查权限，或使用键盘。');
    }
  }

  Future<void> stopListening() async {
    if (_closed || state != 'listening') return;
    _timeout?.cancel();
    final turn = _turn;
    _set(turn, 'thinking', '正在本机识别…');
    try {
      final text = (await _channel
                  .invokeMethod<String>('listenStop')
                  .timeout(const Duration(seconds: 35)))
              ?.trim() ??
          '';
      if (!_current(turn)) return;
      if (text.isEmpty) {
        _set(turn, 'idle', '没听清，请再说一次。');
      } else {
        await ask(text);
      }
    } catch (_) {
      _set(turn, 'error', '本机识别未完成，请重试或输入文字。');
    }
  }

  Future<void> ask(String text) async {
    if (_closed || text.trim().isEmpty) return;
    cancel();
    final turn = ++_turn;
    problem = '';
    transcript = text.trim();
    final key = transcript
        .replaceAll(RegExp(r'[\s，。？！,.?!]'), '')
        .replaceFirst(RegExp(r'^(请帮我|帮我|麻烦你|请)'), '');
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
      if (const {'你能做什么', '你会什么', '你能干什么', '有什么指令', '设备指令', '使用帮助'}
          .contains(key)) {
        _set(turn, 'idle',
            '我能查电量、温度、网络和存储，打开应用或系统设置，也能切换桌面伙伴。试试“设备状态”“打开声音设置”或“换成芙莉莲”。登录后可以直接问 AI、继续追问。');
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
        _set(turn, ok ? 'idle' : 'error', ok ? '已请求打开。' : '请检查 JimiRig 的登录状态。');
        return;
      }
      final action = const {
        '打开蓝牙设置': 'bluetooth',
        '打开蓝牙': 'bluetooth',
        '打开显示设置': 'display',
        '打开设置': 'settings',
        '打开系统设置': 'settings',
        '打开桌面设置': 'homeSettings',
        '打开声音设置': 'sound',
        '打开音量设置': 'sound',
        '打开电池设置': 'battery',
        '打开省电设置': 'battery',
        '打开无障碍设置': 'accessibility',
        '打开拨号': 'phone',
        '打开电话': 'phone',
        '打开wifi': 'wifi',
        '打开wifi设置': 'wifi',
        '打开无线网络': 'wifi',
        '打开网络设置': 'wifi',
        '打开无线网络设置': 'wifi',
        '打开相机': 'camera',
        '打开控制中心': 'quickSettings',
        '打开通知栏': 'notifications',
        '打开最近任务': 'recents',
        '打开闹钟': 'clock',
        '打开时钟': 'clock',
        '打开日期设置': 'dateSettings',
        '打开权限设置': 'permissions',
      }[key.toLowerCase()];
      if (action != null) {
        final ok = await host.action(action);
        _set(turn, ok ? 'idle' : 'error', ok ? '已请求打开。' : '暂不可用，请检查全局侧栏和系统权限。');
        return;
      }
      if (const {'打开jimi', '打开jimirig', '打开小基米', '打开基米', '打开鸡米'}
          .contains(key.toLowerCase())) {
        final ok = await host.jimi(const Rect.fromLTWH(0, 0, 1, 1));
        _set(turn, ok ? 'idle' : 'error',
            ok ? '已打开 JimiRig。' : 'JimiRig 暂时无法打开。');
        return;
      }
      if (key.startsWith('打开') && key.length > 2 && key.length <= 24) {
        final apps = await host.apps();
        if (!_current(turn)) return;
        final matches = apps
            .where(
                (a) => a.name.toLowerCase() == key.substring(2).toLowerCase())
            .toList();
        if (matches.length == 1) {
          final ok = await host.launch(
              matches.first.id, const Rect.fromLTWH(0, 0, 1, 1));
          _set(turn, ok ? 'idle' : 'error',
              ok ? '已打开' + matches.first.name : '应用无法启动。');
          return;
        }
        if (key.length <= 14 &&
            !RegExp('如何|怎么|为什么|什么|以后|之后|会|应该|需要|有什么|能不能').hasMatch(key)) {
          _set(
              turn,
              'error',
              matches.length > 1
                  ? '有多个同名应用，请上滑后选择要打开的应用。'
                  : '没有找到这个应用或设置，请使用应用列表里的名称。');
          return;
        }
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
    'start': '请先启动一次 JimiRig，等账号加载后回到桌面提问。',
    'login': '请先登录 JimiRig，再回到桌面提问。',
    'disabled': '当前账号的 AI 助手未启用。',
    'policy': '账号暂不可用或有待确认的协议，请在 JimiRig 查看。',
    'model': '请先在 JimiRig 选择一个可用的 AI 模型。',
    'unavailable': 'AI 尚未就绪，请启动 JimiRig，等账号加载后回到桌面提问。',
    'busy': '上一个问题仍在处理，请稍后再试。',
    'invalid': '请输入 1 至 2048 个字。',
    'timeout': '等待 AI 回答超时，未自动重试。',
    'session': '账号已切换，请重新提问。',
    'cancelled': '本次提问已停止。',
  };

  Future<void> _askCloud(int turn) async {
    if (!_current(turn)) return;
    if (transcript.runes.length > 2048) {
      _set(turn, 'error', _errors['invalid']!);
      return;
    }
    _asking = true;
    _set(turn, 'thinking', '正在思考…');
    try {
      final reply = await _channel.invokeMapMethod<String, dynamic>('aiAsk', {
        'text': transcript,
        'thread': _thread
      }).timeout(const Duration(seconds: 110));
      if (!_current(turn)) return;
      final response = (reply?['answer'] as String?)?.trim() ?? '';
      problem = (reply?['error'] as String?)?.trim() ?? '';
      if (problem.isEmpty && response.isNotEmpty) {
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
      _set(turn, 'error', '暂时无法连接 JimiRig 的 AI 服务，请稍后重试。');
    } finally {
      if (_current(turn)) _asking = false;
    }
  }

  void _cancelCloud() {
    unawaited(_channel.invokeMethod<void>('aiCancel').catchError((_) {}));
    _asking = false;
  }

  void cancel() {
    _turn++;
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
    cancel();
    _closed = true;
    super.dispose();
  }
}
