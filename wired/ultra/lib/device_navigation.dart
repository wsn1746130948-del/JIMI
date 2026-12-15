/// Common wording for routes, installed app names and Android settings.
/// The original transcript is still used for direct hardware commands and AI.
String devicePhrase(String raw) {
  final compact = raw.replaceAll(RegExp(r'[\s，。？！,.?!、：:；;…]'), '');
  if (compact.isEmpty || compact.length > 100) return compact;
  final clean = compact
      .replaceFirst(RegExp(r'[呀吧嘛啊呢啦呗哦哈]+$'), '')
      .replaceFirst(RegExp(r'(?:好吗|好不好|可以吗|行吗|谢谢你?)$'), '');
  var key = clean.replaceFirst(_request, '');
  if (key.isEmpty) return clean;
  final prefix = clean.substring(0, clean.length - key.length);
  if (prefix.endsWith('你能') && (key == '做什么' || key == '干什么')) {
    return '你能$key';
  }
  if (RegExp('能|可以|帮|请|麻烦|给我|替我').hasMatch(prefix)) {
    key = key.replaceFirst(RegExp(r'吗$'), '');
  }
  if (_notAnOrder.hasMatch(key)) return key;

  if (RegExp(
          r'^(?:锁屏|锁一下屏|锁定屏幕|锁上屏幕|(?:把|将)?(?:手机|屏幕)锁(?:住|上|起来|一下)|锁住手机)(?:一下)?$')
      .hasMatch(key)) {
    return '锁屏';
  }
  if (RegExp(r'^(?:切换到|切到|去看|看看?)(生活|聊天|天气|动漫|番剧|视频)$').hasMatch(key)) {
    return '打开${key.substring(key.length - 2)}';
  }
  final forward = _forward.firstMatch(key);
  final reverse = forward == null ? _reverse.firstMatch(key) : null;
  final match = forward ?? reverse;
  if (match == null) return key;
  final verb = match.namedGroup('verb')!;
  var target = match.namedGroup('target')!;
  if (forward != null && (verb == '开' || verb == '关')) {
    target = target.replaceFirst(RegExp(r'^(?:一个|个|下)'), '');
  }
  target = target.replaceFirst(RegExp(r'^(?:手机上?的|我的)'), '');
  target = target.replaceFirstMapped(
      RegExp(r'^(生活|聊天|动漫|视频|番剧)(?:页面|界面|板块)$'), (match) => match[1]!);
  if (target.isEmpty) return key;

  // Bare single characters are often parts of other words (关于、开发、
  // 进化、去年). Require a clear request or a known destination.
  if (verb.length == 1 &&
      !key.contains('一下') &&
      prefix.isEmpty &&
      !_destinations.contains(target.toLowerCase()) &&
      deviceAction('打开$target') == null) return key;
  return verb.startsWith('关') || verb == '停用' ? '关闭$target' : '打开$target';
}

final _request = RegExp(
    r'^(?:你好|嘿|嗨|jimi(?:rig)?|[鸡基吉几]米|小助手|小?机器人|芙莉莲|'
    r'请你?|麻烦你?|劳驾|你?(?:能不能|可不可以|可以|能否|能)|帮忙|帮我|给我|替我|我想要?(?!知道)|我要|马上)+',
    caseSensitive: false);
final _notAnOrder = RegExp(r'不要|不用|不想|不许|别|无需|禁止|先不|暂不|怎么|如何|为什么|是什么|有什么|'
    r'如果|假如|解释|原理|教程|然后|并且|同时|之后|以后|还是|了吗|没有?$|吗$');
final _forward =
    RegExp(r'^(?<verb>打开|开启|启用|启动|进入?|带我进入?|带我去|前往|跳转到|去|开|关闭|关掉|关上|停用|关)'
        r'(?:一下)?(?<target>.+?)(?:一下)?$');
final _reverse = RegExp(
    r'^(?:把|将)?(?<target>.+?)(?:帮我|给我)?(?<verb>打开|开启|启动|启用|关闭|关掉|关上|关了|停用|开|关)(?:一下)?$');
const _destinations = {
  '生活',
  '聊天',
  '天气',
  '视频',
  '动漫',
  '番剧',
  '番剧库',
  '动漫库',
  'jimi',
  'jimirig',
  '基米',
  '小基米',
  '鸡米',
};

// The first entry is also the user-facing name of the settings page.
// These actions only navigate. They must never report a changed switch.
const _pages = {
  'wifi': ['无线网络', '无线网', '五线网络', '五线网', '网络', 'wifi', 'wi-fi', 'wlan'],
  'bluetooth': ['蓝牙', '蓝芽', '兰牙'],
  'hotspot': ['热点', '手机热点', '个人热点', '移动热点', '便携式热点', '无线热点', '网络共享'],
  'airplane': ['飞行模式', '飞行'],
  'mobileData': ['移动网络', '移动数据', '数据流量', '手机流量', '蜂窝数据', '蜂窝网络', '流量'],
  'location': ['位置', '定位', '位置服务', '定位服务', 'gps'],
  'nfc': ['NFC', '近场通信'],
  'cast': ['投屏', '无线投屏', '屏幕投射', '屏幕镜像'],
  'vpn': ['VPN', '虚拟专用网络'],
  'dnd': ['勿扰', '勿扰模式', '免打扰', '免打扰模式', '误扰模式', '扰模式'],
  'night': ['护眼', '护眼模式', '夜间显示', '夜间护眼', '夜灯'],
  'dark': ['深色主题', '深色模式', '暗色模式', '黑暗模式', '夜间模式'],
  'display': ['显示', '屏幕', '屏幕显示', '亮度', '屏幕亮度'],
  'sound': ['声音', '音量', '声音和振动', '铃声'],
  'battery': ['省电', '电池', '省电模式', '节电模式', '省电助手'],
  'storage': ['存储', '存储空间', '储存空间', '储存'],
  'appsSettings': ['应用管理', '应用', '应用列表', '所有应用'],
  'notificationSettings': ['通知管理', '通知', '应用通知'],
  'security': ['安全', '系统安全', '锁屏密码', '屏幕锁定'],
  'keyboard': ['输入法', '键盘', '虚拟键盘'],
  'assistantSettings': ['默认助手', '默认助理', '默认语音助手', '数字助理', '默认数字助理'],
  'writeSettings': ['修改系统设置权限', '允许修改系统设置权限'],
  'permissions': ['应用权限', '权限', 'jimi权限', 'jimirig权限'],
  'dateSettings': ['日期与时间', '日期', '时间', '日期和时间', '自动校时'],
  'homeSettings': ['默认桌面', '桌面', '默认主屏幕'],
  'accessibility': ['无障碍', '辅助功能', '无障碍服务'],
};

const _shortcuts = {
  '打开设置': 'settings',
  '打开系统设置': 'settings',
  '打开手机设置': 'settings',
  '打开修改系统设置': 'writeSettings',
  '打开允许修改系统设置': 'writeSettings',
  '打开拨号': 'phone',
  '打开电话': 'phone',
  '打开拨号盘': 'phone',
  '打开相机': 'camera',
  '打开照相机': 'camera',
  '打开摄像头': 'camera',
  '打开控制中心': 'quickSettings',
  '打开快捷设置': 'quickSettings',
  '打开通知栏': 'notifications',
  '下拉通知栏': 'notifications',
  '展开通知栏': 'notifications',
  '打开最近任务': 'recents',
  '打开多任务': 'recents',
  '打开最近应用': 'recents',
  '打开时钟': 'clock',
  '打开闹钟': 'clock',
  '锁屏': 'lock',
};

/// Accept only complete requests. For example “蓝牙开了吗” is not an order.
String? deviceAction(String key) {
  final direct = _shortcuts[key];
  if (direct != null) return direct;
  if (!key.startsWith('打开') && !key.startsWith('关闭')) return null;
  final subject = key.substring(2).toLowerCase();
  if (const {'声音', '音量', '亮度', '屏幕亮度'}.contains(subject)) return null;
  final page = subject.replaceFirst(RegExp(r'的?设置(?:页面|界面|页)?$'), '');
  for (final entry in _pages.entries) {
    if (entry.value.any((name) => name.toLowerCase() == page)) return entry.key;
  }
  return null;
}

String deviceActionReply(String action) {
  final page = _pages[action]?.first;
  if (action == 'writeSettings') return '请在系统页面手动确认是否允许修改系统设置。';
  if (page != null) return '已进入${page}设置，请在系统页面手动确认。';
  return switch (action) {
    'settings' => '已打开系统设置。',
    'phone' => '已打开拨号盘。',
    'camera' => '已打开相机。',
    'quickSettings' => '已展开快捷设置。',
    'notifications' => '已展开通知栏。',
    'recents' => '已打开最近任务。',
    'clock' => '已打开闹钟。',
    'lock' => '已请求锁屏。',
    _ => '已请求打开。',
  };
}
