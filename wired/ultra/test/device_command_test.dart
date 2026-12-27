import 'package:flutter_test/flutter_test.dart';
import 'package:wired_ultra/device_command.dart';

void main() {
  void check(List<String> texts, String target, String operation,
      {int? value, String? previous}) {
    for (final text in texts) {
      final command = DeviceCommand.parse(text, previous: previous);
      expect((
        command?.target,
        command?.operation,
        command?.value,
        command?.hint
      ), (
        target,
        operation,
        value,
        null
      ), reason: text);
    }
  }

  test('natural torch requests and recognizer variants work in either order',
      () {
    check([
      '开灯',
      '把灯打开',
      '照个亮',
      '麻烦你，开下手电。',
      '打开一下手机的手电筒',
      '请帮我把闪光灯点亮吧',
      '开个照明灯',
      'Jimi，你能不能帮我把手电打开一下？',
      '小机器人给我打开手电桶',
      '芙莉莲，能开一下手电筒吗？',
      '打开收电筒',
      '开一个手电筒',
      '打开下手电筒呗',
      '手电筒给我开一下',
      '我想开一下手电筒',
      '太暗了帮我开个灯',
      '福利帮我开灯',
      '请打开手电筒功能',
    ], 'torch', 'on');
    check([
      '关灯',
      '把手电关了',
      '手电筒关掉吧',
      '请你帮我关一下闪光灯啊',
      '能否关闭照明灯',
      '把灯关掉好吗？',
      '小助手，关上手电通',
      '几米关灯',
    ], 'torch', 'off');
    check(['切换一下手电筒'], 'torch', 'toggle');
  });

  test('questions about current state never turn into writes', () {
    check([
      '查一下手电筒',
      '灯亮着吗',
      '手电开没开',
      '现在手电筒关着吗？',
      '手电筒打开了吗',
      '有没有打开手电筒',
      '手电筒开着马',
      '手电现在是不是开着的',
      '闪光灯是否开启',
      '手电筒关了没',
      '手电筒开了煤',
    ], 'torch', 'query');
    check(['当前音量是多少？', '媒体音量多大', '静音了吗'], 'volume', 'query');
    check(['亮度百分之几', '自动亮度开启了吗'], 'brightness', 'query');
    check(['自动旋转开着吗'], 'rotation', 'query');
  });

  test('speaker controls only affect media volume', () {
    check(['大声点', '调大声', '音量大一点', '麻烦把媒体音量调高一点点', '把声音调大'], 'volume', 'up');
    check(
        ['小声一点', '调小声一点儿', '降低音量', '声音调小点', '音量小些', '音量小点'], 'volume', 'down');
    check(['静音', '帮我把声音关了', '媒体静音', '把音量调成静音'], 'volume', 'mute');
    check(['取消静音', '恢复声音', '打开声音', '解除静音'], 'volume', 'unmute');
  });

  test(
      'short light requests default to the screen unless the torch is in focus',
      () {
    check([
      '调亮一些',
      '再亮点',
      '帮我调亮',
      '稍微亮一点儿',
      '帮我再调亮一点',
      '麻烦你把屏幕调亮一点',
      '把屏幕弄亮点',
      '屏幕稍微调得亮些',
      '把屏幕的亮度调高一些',
      '调亮屏幕一点点',
      '帮我把自动亮度调亮一点',
      '把屏幕的自动亮度调亮点',
      '屏幕亮多调高一点',
    ], 'brightness', 'up');
    check(['调暗一点', '再暗一些', '给我调暗', '把屏幕弄暗些', '把自动亮度调低点'], 'brightness', 'down');
    check(['调亮10%'], 'brightness', 'up', value: 10);
    check(['屏幕亮多', '屏幕的亮度', '屏幕现在亮着吗'], 'brightness', 'query');
    check(['调亮屏幕', '屏幕亮一点'], 'brightness', 'up', previous: 'torch');
    check(['调亮一些'], 'brightness', 'up', previous: 'volume');
    check(['调大声'], 'volume', 'up', previous: 'brightness');
    for (final text in ['再亮一点', '再亮点', '帮我调亮', '调暗一些']) {
      expect(DeviceCommand.parse(text, previous: 'torch')?.hint, isNotEmpty,
          reason: text);
    }
  });

  test('uncertain light requests stay local without changing settings', () {
    for (final text in [
      '不要把屏幕调亮一点',
      '别调暗一些',
      '不要再亮点',
      '先别调大声',
      '调亮一点了吗',
      '调亮一点还是暗一点',
      '调亮再调暗',
      '调亮一点并开灯',
      '调亮一些然后调小声',
      '把屏幕调暗一点再锁屏',
      '调暗101%',
    ]) {
      expect(DeviceCommand.parse(text)?.hint, isNotEmpty, reason: text);
    }
    for (final text in ['调亮一些怎么说', '调暗图片的方法是什么', '故事的亮点', '暗物质']) {
      expect(DeviceCommand.parse(text), isNull, reason: text);
    }
  });

  test('absolute and relative percentages distinguish 到 from increments', () {
    check(['把音量调到百分之五十', '声音设为一半', '音量 50％', '音量调成五成'], 'volume', 'set',
        value: 50);
    check(['音量调低到20%', '把音量降至两成'], 'volume', 'set', value: 20);
    check(['把音量调低20%', '音量减少二十个百分点'], 'volume', 'down', value: 20);
    check(['增大音量百分之十五'], 'volume', 'up', value: 15);
    check(['屏幕亮度调至百分之九十九', '设置屏幕亮度为99%'], 'brightness', 'set', value: 99);
    check(['亮度调为百分之零'], 'brightness', 'set', value: 0);
    check(['亮度调到最大', '亮度拉满', '亮度百分之一百'], 'brightness', 'set', value: 100);
    check(['亮度降低百分之十'], 'brightness', 'down', value: 10);
  });

  test('display and rotation do not depend on keyword order', () {
    check(['屏幕亮一点', '提高亮度', '把亮度调亮点', '调亮屏幕'], 'brightness', 'up');
    check(['屏幕再暗一点', '亮度调低点', '屏幕亮度降低'], 'brightness', 'down');
    check(['开启自动调节亮度', '自动亮度打开', '将亮度调成自动'], 'brightness', 'auto');
    check(['关闭自动亮度', '亮度调成手动', '关掉自动调光'], 'brightness', 'manual');
    check(['打开屏幕自动旋转', '开启自动转屏', '自动旋转大开'], 'rotation', 'on');
    check(['自动旋转关一下', '把自动旋转关了'], 'rotation', 'off');
  });

  test('ellipses require compatible short-lived context', () {
    check(['关掉它', '关掉他', '把她关了', '关掉吧'], 'torch', 'off', previous: 'torch');
    check(['再大一点', '调高点'], 'volume', 'up', previous: 'volume');
    check(['再调高10%'], 'volume', 'up', value: 10, previous: 'volume');
    check(['恢复'], 'volume', 'unmute', previous: 'volume');
    check(['调到一半'], 'brightness', 'set', value: 50, previous: 'brightness');
    check(['再暗一点'], 'brightness', 'down', previous: 'brightness');
    check(['手电筒打开'], 'torch', 'on', previous: 'volume');
    for (final text in ['关掉它', '再大一点', '恢复', '调到一半']) {
      expect(DeviceCommand.parse(text)?.hint, isNotNull, reason: text);
    }
    expect(DeviceCommand.parse('再亮一点', previous: 'torch')?.hint, isNotNull);
  });

  test('no partial execution on denial, unsupported or malformed actions', () {
    for (final text in [
      '不要开灯',
      '别帮我关手电筒',
      '先不要静音',
      '我没说要把亮度调高',
      '把手电打开再关闭',
      '打开手电筒然后锁屏',
      '开灯并且调高音量',
      '打开手电筒还是关闭手电筒',
      '关卧室的灯',
      '把手电筒亮度调成50%',
      '通话音量调大',
      '关掉静音模式',
      '把铃声音量调到80%',
      '亮度调到101%',
      '音量调到-1%',
      '亮度调至百分之一百一十',
      '音量调到两百',
      '音量十七成',
      '音量下降到-3',
      '音量 5.5%',
      '音量 5，5%',
      '把亮度调到20%到30%',
      '亮度调到百分之十成',
      '亮度提高0%',
    ]) {
      final parsed = DeviceCommand.parse(text, previous: 'torch');
      expect(parsed?.operation, 'hint', reason: text);
      expect(parsed?.hint, isNotEmpty, reason: text);
    }
  });

  test('handoff to app, setting, account and AI handlers is preserved', () {
    for (final text in [
      '怎么开手电筒',
      '声音是如何传播的',
      '为什么灯会亮？',
      '解释屏幕亮度的原理',
      '如果开灯会耗多少电',
      '写一个关于手电筒的故事',
      '它是谁',
      '今天它会下雨吗',
      '打开声音设置',
      '打开亮度设置',
      '打开蓝牙',
      '切换到芙莉莲',
      '打开聊天',
      '手机还有多少电',
      '提到她的时候要怎么回答',
      '75',
    ]) {
      expect(DeviceCommand.parse(text, previous: 'volume'), isNull,
          reason: text);
    }
  });
}
