# Android 用量适配器

宿主通过 `package:engine_usage_android/engine_usage_android.dart` 构造 AndroidUsageAdapter，交给数据配套模块。宿主还须注册 Kotlin 桥，声明系统使用情况访问和启动项可见性。示例代码在 `example/android/app/src/main/`。

[接入步骤](../../docs/接入指南.md) · [授权、清除与限制](../../docs/安装与隐私.md)。本目录运行 `flutter pub get` 和 `flutter test`。平台通道测试使用合成数据。
