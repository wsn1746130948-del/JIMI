/// A local request from either speech or text. Only dispatch when [hint] is null.
/// The caller owns the short lifetime of [parse]'s previous target.
class DeviceCommand {
  const DeviceCommand._(this.target, this.operation, [this.value, this.hint]);
  const DeviceCommand._hint(String text) : this._('', 'hint', null, text);

  final String target, operation;
  final int? value;
  final String? hint;

  static final _names = {
    'torch': RegExp(r'手电[筒桶通同铜简灯]?|收电筒|闪[光关]灯|照明灯?|电筒|灯'),
    'volume': RegExp(r'(?:媒体)?(?:音量|声音)|声儿'),
    'brightness': RegExp(r'(?:(?:屏幕?|显示屏|显示器)的?)?亮度'),
    'rotation': RegExp(r'(?:屏幕)?自动旋转(?:屏幕)?|自动转屏|屏幕旋转|旋转屏幕'),
  };
  static const _examples = {
    'torch': '你可以说“开灯”“关手电”或“手电筒开着吗”。',
    'volume': '你可以说“声音小一点”“音量调到一半”或“取消静音”。',
    'brightness': '你可以说“屏幕亮一点”“亮度调到五成”或“开启自动亮度”。',
    'rotation': '你可以说“打开自动旋转”或“关闭自动旋转”。',
  };

  static final _prefix = RegExp(
    r'^(?:你好|嘿|嗨|jimi(?:rig)?|[基鸡吉几]米|小助手|小?机器人|芙莉莲|福利(?=帮我)|'
    r'麻烦你?|请你?|你?(?:能不能|可不可以|可以|能否|能|帮忙|帮我|给我|替我)|我想要?|我要|'
    r'现在|把|将|我的|这个|手机上?的?|再|稍微|稍稍|太[黑暗]了)+',
  );
  static final _screen = RegExp(r'(?:屏幕?|显示屏|显示器)的?');
  static final _lightRequest = RegExp(
    r'^(?:调得?|弄得?)[亮暗]|^[亮暗](?:一点点?|点|一些|些|一格)儿?(?:[吗了]|再|然后|同时|$)',
  );
  static final _negative = RegExp(r'不要|别|不用|不想|不许|禁止|先不|不是|无需|暂不');

  static DeviceCommand? parse(String text, {String? previous}) {
    // Keep decimal points, minus signs and other unrecognised tokens. A
    // malformed percentage must never become a different, valid percentage.
    var s = text
        .toLowerCase()
        .replaceAllMapped(RegExp(r'(\d)[，。 、,](?=\d)'), (m) => m[1]! + '.')
        .replaceAll(RegExp(r'[\s，。！？,!?、]'), '')
        .replaceAll('％', '%')
        .replaceFirst(RegExp(r'[啦吧呀呢啊哈呗嘛哦.]+$'), '');
    if (s.isEmpty ||
        s.length > 100 ||
        RegExp(r'设置$|怎么|怎样|如何|为什么|原理|解释|介绍|教程|什么|区别|哪[个里种些]|翻译|写一|假如|如果|假设')
            .hasMatch(s)) {
      return null;
    }
    s = s.replaceFirst(RegExp(r'(?:可以吗|好吗|行吗|好不好|行不行|谢谢)$'), '');
    if (RegExp(r'能|可以|帮我|给我|替我|麻烦').hasMatch(s)) {
      s = s.replaceFirst(RegExp(r'吗$'), '');
    }
    s = s
        .replaceFirst(_prefix, '')
        .replaceFirst(RegExp(r'手机上?的?'), '')
        .replaceFirst(RegExp(r'着马$'), '着吗')
        .replaceFirst(RegExp(r'了煤$'), '了没')
        .replaceFirst(RegExp(r'^媒体(?=静音)'), '')
        // Only correct the recognizer's “亮多” next to a screen noun.
        .replaceFirstMapped(RegExp(r'^(屏幕?的?)亮多(?=调|$)'), (m) => '${m[1]}亮度')
        .replaceAll('自动调光', '自动亮度')
        .replaceAll('自动调节', '自动')
        .replaceFirst(RegExp(r'(?:屏幕?|显示屏|显示器)的?(?=自动亮度)'), '');
    if (RegExp(r'^(?:照个亮|照一下路|照亮一下|照照路)$').hasMatch(s)) {
      return const DeviceCommand._('torch', 'on');
    }
    if (RegExp(r'(?:铃声|闹钟|通话|通知|麦克风|系统)(?:的)?(?:音量|声音|静音)|静音模式').hasMatch(s)) {
      return const DeviceCommand._hint('我可以直接调媒体音量。其他声音请说“打开声音设置”。');
    }

    // Remove exactly one subject, so both 把灯打开 and 打开灯 leave the same
    // operation. Parse the whole remainder, never just a substring.
    String? subject;
    var action = s;
    for (final entry in _names.entries) {
      final matches = entry.value.allMatches(s);
      if (matches.isEmpty) continue;
      if (subject != null || matches.length > 1) {
        return const DeviceCommand._hint('请一次只说一个操作，例如“打开手电筒”。');
      }
      subject = entry.key;
      action = s.replaceFirst(matches.first[0]!, '');
    }

    if (_negative.hasMatch(s) && !s.contains('是不是')) {
      if (subject != null ||
          s.contains('它') ||
          RegExp(r'(?:调得?|弄得?)[亮暗]|[亮暗](?:一点|点|一些|些)|[大小]声|静音').hasMatch(s)) {
        return const DeviceCommand._hint('没有更改任何设置。');
      }
      return null;
    }
    if (subject == null) {
      if (s.contains('静音') || RegExp(r'^调?[大小]声').hasMatch(s)) {
        subject = 'volume';
      } else if (_screen.hasMatch(s) && RegExp(r'调|弄|亮|暗').hasMatch(s)) {
        subject = 'brightness';
        action = s.replaceFirst(_screen, '');
      } else if (_lightRequest.hasMatch(s)) {
        // A bare “再亮点” after using the torch might refer to the LED.
        if (previous == 'torch') {
          return const DeviceCommand._hint('要调屏幕，请说“调亮屏幕”或“调暗屏幕”。');
        }
        subject = 'brightness';
      }
    }
    final target = subject ?? previous;
    final example = _examples[target];
    if (subject == null) {
      action = action.replaceFirst(RegExp(r'[它他她]'), '');
      if (!_followUp.hasMatch(action)) return null;
    }
    if (example == null || target == null) {
      return const DeviceCommand._hint('你想调什么？请说“打开手电筒”或“音量大一点”。');
    }

    action =
        action.replaceFirst(_prefix, '').replaceFirst(RegExp(r'(?:的|功能)$'), '');
    if ((action.isEmpty || action == '自动' || _question.hasMatch(action)) &&
        _query.hasMatch(action)) {
      return DeviceCommand._(target, 'query');
    }
    action = action
        .replaceAll(RegExp(r'一下下?|下(?!降)|一个(?!百分点)|个(?!百分点)|一盏|帮我|给我'), '')
        .replaceFirst(RegExp(r'了$'), '');
    final command = _operation(target, action);
    if (command != null) return command;
    return DeviceCommand._hint(example);
  }

  static final _followUp = RegExp(
    r'^(?:调[成到至大小亮暗高低]|[大小亮暗高低](?:一点点?|点|一些|些)$|恢复$|关[闭掉上]?了?$|打开$)',
  );
  static final _question = RegExp(r'查|看|告诉|状态|多少|多[大高]|百分之几|有没有|是否|是不是|没|吗');
  static final _query = RegExp(
    r'^(?:查一下|查查|检查一下|看一下|看看|查询|告诉我|知道)?'
    r'(?:现在|目前|当前|的)?(?:是不是|是否|有没有|有)?(?:自动)?'
    r'(?:开没开|关没关|开启?|打开|启用|关闭?|关掉|亮|静音|锁定|自动|多少|是多少|多大|多高|百分之几|状态|怎么样)?'
    r'(?:着|的|了)*(?:没|没有|了吗|吗|嘛|呢)?$',
  );
  static const _on = {'开', '打开', '大开', '开启', '启用', '开开', '开起来', '点亮', '亮起来'};
  static const _off = {'关', '关闭', '关掉', '关上', '停用', '熄灭', '关起来'};

  static DeviceCommand? _operation(String target, String action) {
    DeviceCommand command(String op, [int? value]) =>
        DeviceCommand._(target, op, value);
    if (target == 'torch' || target == 'rotation') {
      if (_on.contains(action)) return command('on');
      if (_off.contains(action)) return command('off');
      if (target == 'torch' && {'切换', '切换开关'}.contains(action))
        return command('toggle');
      if (target == 'rotation' && action == '锁定') return command('off');
      return null;
    }
    if (target == 'volume') {
      if (_on.contains(action) ||
          {'取消静音', '恢复', '解除静音', '关闭静音'}.contains(action)) {
        return command('unmute');
      }
      if (_off.contains(action) ||
          {'静音', '开启静音', '打开静音', '设为静音', '调成静音', '调到静音'}.contains(action)) {
        return command('mute');
      }
    } else {
      if (RegExp(r'^(?:开启?|打开|启用|调成|调到|设为|切换到?)自动$|^自动(?:打开|开启?)$')
          .hasMatch(action)) {
        return command('auto');
      }
      if (RegExp(r'^(?:关闭?|关掉|取消|停用)自动$|^自动(?:关闭?|关掉)$|^(?:调成|调到|设为|切换到?)手动$')
          .hasMatch(action)) {
        return command('manual');
      }
    }
    final level = action.replaceFirst(
        RegExp(r'^(?:调整?|设置?|提高|降低|拉|升|降|调[高低大小亮暗])?[到成至为]|^设置'), '');
    if ({'最大', '最高', '最亮', '满格', '拉满'}.contains(level))
      return command('set', 100);
    if ({'最小', '最低', '最暗'}.contains(level)) return command('set', 0);
    final amount = _percentage(level);
    if (amount != null) return command('set', amount);

    // A nudge to 自动亮度 is a relative adjustment, not a mode switch.
    if (target == 'brightness') action = action.replaceFirst('自动', '');
    final direction = target == 'volume' ? _volume : _brightness;
    final match = direction.firstMatch(action);
    if (match == null) return null;
    final op = match[1] != null ? 'up' : 'down';
    final step = action.substring(match.end);
    if ({'', '点', '点儿', '一点', '一点儿', '一点点', '一些', '些', '一格'}.contains(step))
      return command(op);
    final delta = _percentage(step);
    return delta != null && delta > 0 ? command(op, delta) : null;
  }

  static final _volume = RegExp(
      r'^(?:调)?(?:(大声?|高|加大?|提高|升高|增大|增加|放大)|(小声?|低|减[小少]?|降低|减弱|减低|下降))');
  static final _brightness =
      RegExp(r'^(?:调得?|弄得?)?(?:(亮|高|加大?|提高|升高|增加)|(暗|低|减[小少]?|降低|减弱|减低|下降))');

  static int? _percentage(String text) {
    if (text == '一半' || text == '半') return 50;
    final match = RegExp(r'^(百分之)?([0-9零一二两三四五六七八九十百]{1,3})(%|成|个百分点)?$')
        .firstMatch(text);
    if (match == null || (match[1] != null && match[3] != null)) return null;
    final token = match[2]!.replaceAll('两', '二');
    const digits = '零一二三四五六七八九';
    int? n = int.tryParse(token);
    if (token == '一百') {
      n = 100;
    } else if (token.length == 1 && digits.contains(token)) {
      n = digits.indexOf(token);
    } else if (RegExp(r'^[一二三四五六七八九]?十[一二三四五六七八九]?$').hasMatch(token)) {
      final sides = token.split('十');
      n = (sides.first.isEmpty ? 1 : digits.indexOf(sides.first)) * 10 +
          (sides.last.isEmpty ? 0 : digits.indexOf(sides.last));
    }
    if (n == null) return null;
    final percent = match[3] == '成' ? n * 10 : n;
    return percent <= 100 ? percent : null;
  }
}
