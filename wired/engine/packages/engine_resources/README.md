# engine_resources 0.1.0 · 资源加载

这个配套模块把其他四个已登记服务组合成一个加载入口。使用场景包括相册预览、公开封面和可重新获取的字节资源。单独使用网络、缓存、调度或性能模块时无需登记它。数据库是独立能力，资源加载不读写数据库。

## 装配

```dart
import 'package:engine_adaptive/engine_adaptive.dart';
import 'package:engine_cache/engine_cache.dart';
import 'package:engine_core/engine_core.dart';
import 'package:engine_network/engine_network.dart';
import 'package:engine_resources/engine_resources.dart';
import 'package:engine_scheduler/engine_scheduler.dart';

Future<EngineCore> startHost(Uri allowedOrigin) async {
  final core = EngineCore()
    ..register(SchedulerModule())
    ..register(NetworkModule(allowedOrigins: [allowedOrigin]))
    ..register(CacheModule())
    ..register(AdaptiveModule())
    ..register(ResourceModule());
  await core.start();
  return core;
}

Future<List<int>> poster(EngineCore core, String scope, Uri url) =>
    core.service<ResourceLoader>().download(scope, url,
      priority: WorkPriority.interactive, ttl: const Duration(minutes: 30));
```

上述示例由宿主向 AdaptiveBudget 提供实际帧数据。Flutter 宿主可换用[系统观察器](../engine_adaptive/README.md)。不需要外网的宿主传 `NetworkModule()`，继续用 `load` 读取已授权的资源。

## 调用约定

两种读取接口都支持可选的 `timeout`，同时覆盖调度排队、缓存读取和等待来源的时间。它和网络模块自身的传输期限分别生效。加载截止后会触发工作令牌的取消。宿主主动暂停队列时，画质变化、内存警告和重新装配不会擅自重启派发。真实的前后台切换按宿主转发的生命周期处理。

- `load(scope, key, source)` 适合本地文件。键应包含资源版本与展示规格。`source` 接收工作令牌，只有未命中时才加载。重复请求共享进行中的读取，返回的字节数组彼此独立。
- `download(scope, uri)` 读取许可来源的公开资源，读取缓存前也会重新检查来源。接口不接受认证头。请勿用于带授权参数的私有链接、不可缓存的响应或保密内容。可见性、缓存授权和 TTL 由应用决定。
- `cancel(scope)` 取消指定作用域中的工作，已完成的缓存仍可使用。`await clearScope(scope)` 同时清除资源缓存并使在途读取失效。宿主应在切账号时取消旧页面事件，区分站点和账号。不要把完整授权信息用作标识。
- 预取被取消时，已经等待同一数据的有效交互请求可以独立重试一次。清除账号、显式删除或真实网络错误不会触发这条重试。网络中断还会通知对应的 `NetworkCancel`。
- 资源模块订阅预算，在原始上限内调整调度和缓存。退后台取消预取，暂停派发新工作，内存上限缩为初始值的 1/8。内存压力会立即清除可丢弃的内存副本。卸载时取消本模块持有的任务，恢复先前容量，避免从后台唤醒工作。
- 要替换缓存或网络服务，先卸载 `engine_resources`，再卸载并替换对应依赖，最后重新接入 `ResourceModule()`。旧页面需重新取服务。主模块会拒绝直接拔除仍被依赖的提供方。

在包内执行 `flutter test --no-pub`。使用本机 HTTP 回环服务、固定字节和可控的异步操作，验证并发去重、来源撤销、跨账号隔离、取消中的预取与用户点按、超预算限流、后台卸载和运行中装配。没有使用线上账号或生产服务器。
