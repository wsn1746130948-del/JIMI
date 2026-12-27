# engine_network_android 0.1.0 · Android 默认网络切换

可选配套模块，面向 Android 8.0 及以上的 Flutter 宿主。依赖 [engine_network](../engine_network/README.md) ^0.1.0 和 engine_core ^0.1.0。只关注当前应用的默认路由变动。路由变化本身无法证明服务器可达或服务已经恢复。

## 启用方式

1. 在宿主的 pubspec 里依赖 engine_core、engine_network 和 engine_network_android。按标准 Flutter 插件注册流程重新编译 Android 宿主。
2. 需要联网的宿主自行决定是否在应用清单声明 `android.permission.INTERNET`。需要本观察器时另行声明 `android.permission.ACCESS_NETWORK_STATE`。插件本身不声明这两个权限，不请求授权，不打开系统设置。
3. Flutter 初始化后，由宿主显式装配。仅编译插件不会启动监听。普通 wired 验收程序使用空许可列表，默认不装配此模块。

```dart
import 'package:engine_core/engine_core.dart';
import 'package:engine_network/engine_network.dart';
import 'package:engine_network_android/engine_network_android.dart';

Future<EngineCore> startHost(Uri trustedOrigin) async {
  final core = EngineCore()
    ..register(NetworkModule(allowedOrigins: [trustedOrigin]))
    ..register(AndroidNetworkModule());
  await core.start();
  return core;
}
```

已有 NetworkModule 的宿主也可在运行时 `await core.attach(AndroidNetworkModule())`。查看 `core.service<AndroidNetworkStatus>().state`。每个 Flutter 引擎的同一通道只允许一个活动观察者。停止时先 `await core.detach('engine_network_android')` 再替换网络模块，或直接 `await core.stop()`。重新接入时获取新的状态对象。

| 状态 | 含义 |
| --- | --- |
| offline | 网络许可来源列表为空，没有调用平台通道 |
| permissionMissing | 宿主未声明或未获得读取网络状态的权限 |
| unavailable | 插件未注册、设备不支持或平台服务未能启动监听 |
| monitoring | 正在监听默认网络。不会检查服务器地址或发起探测请求 |
| stopped | 观察会话已退出，旧对象不再接收事件 |

`revision` 为当前观察会话的变更序号。Android 只在内存中比较默认网络对象。首次网络和重复报告不触发重连。若先收到新网络、再收到旧网络消失，后者不会清除新网络。当前网络断开后，在下一次报告可用网络时只触发一次变更。停止、卸载或 Flutter 引擎分离时注销回调，迟到事件按观察实例和序号丢弃。

通道只传观察实例编号和变更序号，不读取 Wi-Fi 名称、IP 地址、网络传输类型或位置。收到有效变更后调用 `NetworkClient.networkChanged()` 淘汰旧连接。只允许尚有重试额度的缓冲型 GET 使用原时限重试。上传、流式读取和其他 POST 不会自动重放。宿主如有额外的手动网络监听，不应为同一事件重复调用。

## 验证

包内执行 `flutter pub get --offline`、`dart analyze` 和 `flutter test --no-pub`。在已加入插件依赖的验收宿主 example 中更新依赖，再从 example/android 运行以下命令。

```powershell
.\gradlew.bat --offline "-Pandroid.overridePathCheck=true" :engine_network_android:compileDebugKotlin :engine_network_android:testDebugUnitTest
```

Flutter 通道测试使用隔离响应，覆盖空来源、缺权限、缺插件、模块依赖、重复所有者及旧会话事件。Kotlin 单元测试用合成网络标识验证首次、重复、换网、迟到的丢失事件和重新连接。实际设备仍需在获得相应权限的联网宿主中验证 Android 默认路由回调。
