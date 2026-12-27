// 维护说明（职责与约束）
// Flet 扩展注册表：根据控件／服务类型创建项目对应的原生实现。
// 类型名称是跨 Python 与 Flutter 的协议，不可只改一端；未识别类型交回宿主处理。

import 'package:flet/flet.dart';
import 'package:flutter/widgets.dart';

import 'chat_composer.dart';
import 'oxygen_search.dart';
import 'oxygen_suggestion.dart';
import 'update_native.dart';

class Extension extends FletExtension {
  @override
  Widget? createWidget(Key? key, Control control) =>
      control.type == 'JimiChatComposer'
      ? ChatComposerControl(key: key, control: control)
      : control.type == 'JimiOxygenSearch'
      ? OxygenSearchControl(key: key, control: control)
      : control.type == 'JimiOxygenSuggestion'
      ? OxygenSuggestionAnchorControl(key: key, control: control)
      : null;

  @override
  FletService? createService(Control control) =>
      control.type == 'JimiUpdateNative'
      ? UpdateNativeService(control: control)
      : null;
}
