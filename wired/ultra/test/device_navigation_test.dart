import 'package:flutter_test/flutter_test.dart';
import 'package:wired_ultra/device_navigation.dart';

void main() {
  String? action(String text) => deviceAction(devicePhrase(text));

  test('keeps app names and existing routes, questions and characters', () {
    for (final example in {
      '小助手，麻烦你帮我打开一下聊天页面吧。': '打开聊天',
      '带我进入生活板块': '打开生活',
      '带我进动漫库': '打开动漫库',
      '去动漫': '打开动漫',
      '去看番剧': '打开番剧',
      '切换到视频': '打开视频',
      '我想看看天气': '打开天气',
      '帮我开一下番剧库': '打开番剧库',
      '开一下微信': '打开微信',
      '进聊天': '打开聊天',
      '请启动 JimiRig': '打开JimiRig',
      '帮我把 Jimi 打开一下': '打开Jimi',
      '带我去 Keep': '打开Keep',
      '打开下厨房': '打开下厨房',
      '请把微信给我打开好吗': '打开微信',
      '帮我看看手机电量吧': '看看手机电量',
      '换成芙莉莲': '换成芙莉莲',
      '换回小助手': '换回小助手',
      '切换到芙莉莲': '切换到芙莉莲',
      '现在怎么样？': '现在怎么样',
      '现在有网络吗？': '现在有网络吗',
      '我想知道现在几点了': '我想知道现在几点了',
      'Jimi，你能做什么？': '你能做什么',
      '你能干什么': '你能干什么',
      '关于天气的诗': '关于天气的诗',
      '开发安卓应用': '开发安卓应用',
      '进化论': '进化论',
      '去年今天': '去年今天',
    }.entries) {
      final key = devicePhrase(example.key);
      expect(key, example.value, reason: example.key);
      expect(deviceAction(key), isNull, reason: example.key);
    }
  });

  test('original actions and conversational forms', () {
    for (final group in {
      'bluetooth': ['打开蓝牙设置', '打开蓝牙', '可以帮我把蓝牙打开吗？', '蓝牙给我开一下', '把蓝牙关了吧'],
      'wifi': [
        '打开 Wi-Fi',
        '打开wifi设置',
        '打开无线网络',
        '打开网络设置',
        '打开无线网络设置',
        '请开启五线网',
        '把WLAN关掉'
      ],
      'display': ['打开显示设置', '带我去屏幕亮度设置'],
      'settings': ['打开设置', '打开系统设置', '去手机设置'],
      'homeSettings': ['打开桌面设置', '进入默认桌面设置'],
      'sound': ['打开声音设置', '打开音量设置', '能帮我打开声音设置吗？', '声音设置打开一下'],
      'battery': ['打开电池设置', '打开省电设置', '帮我开启省电模式'],
      'accessibility': ['打开无障碍设置', '进一下无障碍设置'],
      'phone': ['打开拨号', '打开电话', '拨号盘打开'],
      'camera': ['打开相机', '开一下照相机', '启动相机'],
      'quickSettings': ['打开控制中心', '打开快捷设置'],
      'notifications': ['打开通知栏', '下拉通知栏'],
      'recents': ['打开最近任务', '打开最近应用'],
      'clock': ['打开闹钟', '打开时钟'],
      'dateSettings': ['打开日期设置', '打开日期和时间'],
      'permissions': ['打开权限设置', '打开应用权限'],
      'lock': ['锁屏', '帮我锁一下屏', '请把屏幕锁起来吧', '锁定屏幕', '帮我把手机锁上'],
    }.entries) {
      for (final phrase in group.value) {
        expect(action(phrase), group.key, reason: phrase);
      }
      expect(deviceActionReply(group.key), isNot('已请求打开。'));
    }
  });

  test('panel navigation makes no claim that a switch was changed', () {
    for (final group in {
      'hotspot': ['帮我打开手机热点', '把热点关了', '去个人热点设置'],
      'airplane': ['开启飞行模式', '关闭飞行模式'],
      'mobileData': ['把流量关掉', '打开移动数据', '进入移动网络设置'],
      'location': ['帮我开一下定位', '位置服务打开', '关闭GPS'],
      'nfc': ['开启 NFC', '关闭近场通信'],
      'cast': ['带我去投屏', '打开无线投屏'],
      'vpn': ['打开 VPN 设置', '关闭vpn'],
      'dnd': ['打开勿扰模式', '开启免打扰', '打开误扰模式'],
      'night': ['开启护眼模式', '把夜间显示关掉'],
      'dark': ['开启深色模式', '把深色主题关掉'],
      'storage': ['进入存储设置', '打开存储空间'],
      'appsSettings': ['应用管理打开一下', '打开应用设置'],
      'notificationSettings': ['打开通知设置', '打开通知管理'],
      'security': ['带我进安全设置', '打开系统安全'],
      'keyboard': ['键盘设置打开一下', '打开输入法'],
      'assistantSettings': ['打开默认助手设置', '带我去默认语音助手设置'],
      'writeSettings': ['打开修改系统设置权限', '打开修改系统设置'],
    }.entries) {
      for (final phrase in group.value) {
        expect(action(phrase), group.key, reason: phrase);
      }
      expect(deviceActionReply(group.key), contains('手动确认'));
    }
  });

  test('no side effects from mentions, questions, mixed or negative commands',
      () {
    for (final phrase in [
      '蓝牙',
      '请别打开蓝牙',
      '不用把飞行模式打开了',
      '蓝牙开了吗？',
      '可以解释一下如何打开蓝牙吗',
      '为什么要打开飞行模式',
      '打开蓝牙会耗电吗',
      '打开相机需要什么权限',
      '怎么锁屏',
      '不要锁屏',
      '手机锁屏了吗',
      '打开无线网络还是打开热点',
      '打开相机然后锁屏',
      '帮我打开蓝牙并且打开热点',
      '开灯',
      '关灯',
      '打开手电筒',
      '把声音关掉',
      '打开声音',
      '关闭自动旋转',
      '亮度调高点',
      '关闭摄像头',
      '打开桌面助手',
      '关机',
    ]) {
      expect(action(phrase), isNull, reason: phrase);
    }
  });
}
