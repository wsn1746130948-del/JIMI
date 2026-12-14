# 数据配套模块

宿主用 `package:engine_usage/engine_usage.dart` 装配 EngineUsageModule，注入 UsagePlatformAdapter。功能板块导入 `package:engine_usage/usage_information.dart`，从 UsageInformation 打开会话，订阅读取状态和只读报告。会话可检查授权，只有用户主动读取时才请求用量。离开时通知失去前台，销毁时关闭会话。

[授权与会话示例](../engine_motion/doc/manual/usage.md) · [替换适配器](../engine_motion/doc/manual/extend.md)。本目录运行 `dart pub get` 和 `dart test`。
