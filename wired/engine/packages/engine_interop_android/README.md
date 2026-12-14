# engine_interop_android · Flutter 平台适配器

在宿主中引用此包和 [engine_interop](../engine_interop/README.md)。从 [Android 入口](../../example/android/app/src/main/kotlin/dev/example/engine_acceptance/MainActivity.kt) 移植 InteropBridge 的初始化、onStart、onStop、onRequestPermissionsResult 和 cleanUpFlutterEngine。复制同目录下的 InteropBridge.kt、BleRadio.kt、InteropWire.kt，修改 Kotlin 包名。本例使用 SDK 37 编译，最低 26，实际蓝牙路径要求 API 31 或更高，旧系统在申请权限前返回 unsupported，主程序和离线演练可用。注册 AndroidInteropAdapter 时保留通道名或双方同时修改。由宿主统一管理实例，一个 FlutterEngine 使用一条通道。

按[验收清单](../../example/android/app/src/main/AndroidManifest.xml)声明可选 BLE 硬件和 SCAN、ADVERTISE、CONNECT 三项附近设备权限。扫描只用于发现兼容会话，不用于定位。只点开启才请求权限。前后台双侧清理，原生端在独立工作线程执行蓝牙操作，最多持续 10 分钟。无后台服务、系统悬浮窗或网络依赖。

## v1 线格式

服务 UUID 为 `d6f8cf9b-ed59-4c5b-86fa-e83b12906d01`，特征为同前缀尾号 02。所有多字节整型使用大端序。广播携带 8 字节随机代号、1 字节功能掩码。设备名称与系统地址不通过 MethodChannel 传递。Android 层每个代号每秒至多发布一次，单会话最多登记 128 个不同代号。

GATT 写入为源代号 8 字节、目标代号 8 字节、单能力位 1 字节、操作码 1 字节、递增序号 2 字节。接收端拒绝已见或更早的序号，要求已发现且能力匹配的临时代号，等 Dart 给出接收结果才回复 GATT。每次只处理一条出站写入，连接超时 10 秒。短报文不具备身份认证，序号只用于本次会话的重复过滤，不能抵御有意仿冒。

在本目录运行 `flutter pub get`、`flutter test` 检查通道契约。原生协议单测见 [VerifyInterop.kt](../../example/tool/VerifyInterop.kt) 文件头，需 Kotlin 2.2 或更高版本。正式接入前用两台目标设备验证互相发现、同意与断开。无对应硬件可点「单机演练」检查界面。
