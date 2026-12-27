# engine_cache 0.1.0 · 可再获取资源的分层缓存

`CacheModule` 直接注册到唯一的 `EngineCore`，服务类型为 `ResourceCache`，模块 ID 为 `engine_cache`，支持主模块 ^0.1.0。无 Flutter 依赖，无后台定时器，不访问网络。模块可单独启动、卸载和重新装配。

适合缓存已获准复用的头像缩略图、信息流预览图、视频封面和音频封面。主应用决定来源、授权、内容版本、失效时机和加载方式，同一个加载器可以来自网络、资产或应用私有文件。

**数据边界**　不要传入登录凭证、密钥、未公开的聊天内容、加密群解密结果、私人原图、用户搜索词或携带授权信息的地址。磁盘模式会将资源字节原样保存到宿主提供的目录。摘要只用于命名和损坏检查，无法替代加密。敏感记录交给相应的专用存储。只临时展示、没有复用授权的内容应跳过缓存。

## 最小接入

在宿主的 pubspec 中声明 `engine_core` 与 `engine_cache` 的依赖。已有引擎只需在装配处增加一次模块注册。所有功能板块通过公开接口获取同一个缓存服务。

```dart
import 'dart:typed_data';
import 'package:engine_core/engine_core.dart';
import 'package:engine_cache/engine_cache.dart';

Future<EngineCore> startApp() async {
  final core = EngineCore()..register(CacheModule(memoryBytes: 4 << 20));
  await core.start();
  return core;
}

Future<Uint8List> cover(
  EngineCore core,
  String sessionScope,
  String assetId,
  int revision,
  Future<List<int>> Function() authorizedLoad,
) {
  return core.service<ResourceCache>().getOrLoad(
    sessionScope,
    'feed/cover/320/$assetId/v$revision',
    authorizedLoad,
    ttl: const Duration(minutes: 20),
  );
}

Future<void> signOut(EngineCore core, String sessionScope) async {
  await core.service<ResourceCache>().clearScope(sessionScope);
}
```

作用域由宿主从服务站点、账号和本次登录关系派生，使用无凭证的不透明标识。为不同资源类别、尺寸和版本设计不同的键。JIMI 可复用已有的账号作用域，氧模式首页的图片预取和展示使用同一键。推荐、预读取舍、观看计数及播放器生命周期继续由功能板块处理。视频和整首音频建议采用流式读取，避免把大文件整体装入内存。

## 容量与内存压力

- 默认只启用 8 MiB 内存缓存。配置 `directory` 后额外启用 64 MiB 文件缓存。两层分别最多 512 条，可用 `maxEntries` 调整。设置某层的初始字节数为零可禁用该层。
- `defaultTtl` 默认一小时，调用时的 `ttl` 覆盖此设置，最小为 1 毫秒。写入时计算绝对到期时间，命中不会续期。读取会拒绝已过期数据，写入或重建索引时回收过期文件，没有周期清理任务。
- 内存按资源字节计量。文件按有效文件长度计量，每项含 32 字节校验信息。单项超过某层预算就跳过该层，调用方仍然能取得已加载结果。预算不包括调用方副本、解码纹理、底层网络缓冲区和文件系统分配单元。宿主要在下载阶段限制响应大小。
- 两层按最近使用顺序回收。内存命中会在当前进程中同步更新文件层顺序，无需写盘。下次启动在首次文件访问时按最后写入或实际文件读取时间重建索引。内存命中不等待其他文件读取或写入。

```dart
import 'package:engine_cache/engine_cache.dart';

void applyLowMemoryPolicy(ResourceCache cache, bool constrained) {
  final bytes = constrained ? cache.memoryCapacity ~/ 2 : cache.memoryCapacity;
  cache.setMemoryLimit(bytes);
}

void onCriticalPressure(ResourceCache cache) {
  cache.trimMemory();
}
```

`memoryCapacity` 为本次装配的上限，`memoryLimit` 为当前运行上限。`setMemoryLimit(bytes)` 同步生效，范围为 0 到 `memoryCapacity`。缩小时立即逐出旧条目，增大时不会主动回填。设置为 0 后仍可使用文件层。仅想临时释放时可用 `trimMemory(targetBytes: 0)`，它不改变持续上限。压力信号之前启动的旧加载不会在信号后回填内存。

## 文件模式

宿主可在注册时传入 `CacheModule(directory: privateCacheRoot, diskBytes: 32 << 20)`。使用应用私有的可清理缓存目录，参数类型为 `dart:io` 的 `Directory`。模块只管理其下的 `wired-cache-v1` 子目录中符合格式的文件，不要求外部存储权限。

同一目录同时只交给一个服务实例，跨进程宿主使用不同目录。缓存以文件为单位先写临时内容，再改名。重启时忽略无关文件，回收中断写入留下的临时文件。按文件名绑定内容校验，错放、截断或损坏的内容不会作为命中返回。64 KiB 及以上资源的校验放到独立 isolate。普通文件读写失败按未命中或跳过落盘处理，宿主可查看 `stats.diskErrors`。显式删除出现文件访问错误时抛出 `CacheCleanupException`，请保留失败状态并重新尝试清理。

## 调用约定

文件目录暂时不可用时，替换和删除涉及的键会记在当前会话的待清理列表中。目录恢复后会先清理旧文件，再恢复读取。列表长度受 `maxEntries` 限制。超过上限时，本次运行仅使用内存，直到宿主明确调用 `clear()` 并成功完成。该操作清除整个受管缓存，请不要将单个账号的清理升级为全量删除。待清理列表不会持久化，清理失败时仍需由宿主在退出或下次复用目录之前重试，切勿将内存中的失效状态视为已从磁盘删除。

共享读取可以用 `registerAbort` 接收一个仅针对本次加载的撤销函数。只有发起该次加载的所有者获得该函数。调用后新读取可以立即独立执行，等待者收到 `CacheInvalidated(abandoned: true)`，迟到结果失效。普通清除、账号退出和删除不设置此标志。组合模块的[调用示例](../engine_resources/README.md)只在自身请求仍有效且旧加载被撤销时重试一次。

| 能力 | 行为 |
| --- | --- |
| `get(scope, key)` | 返回独立的 Uint8List 副本，未命中返回 null，不发起外部加载。 |
| `getOrLoad(scope, key, load, ttl: ...)` | 同一作用域和键的并发调用共用首次加载及其 TTL。失败可重试。各调用方收到独立副本，其他键互不等待外部加载。 |
| `put(scope, key, bytes, ttl: ...)` | 复制并替换数据，覆盖当前键上的旧加载。每个字节必须在 0 到 255 之间。 |
| `remove(scope, key)`、`clearScope(scope)`、`clear()` | 分别按单项、账号作用域和本实例整体清理。立即使旧请求失效，返回的 Future 完成时文件清理已结束。 |
| `stats` | 提供 memoryBytes、memoryEntries、diskBytes、diskEntries、memoryHits、diskHits、misses、pendingLoads 和 diskErrors。文件索引首次加载前统计为零。 |
| `core.stop()` | 停止服务并释放内存，等待已排队的文件操作，保留未过期持久文件。再次启动须重新查找服务。旧引用拒绝新调用。 |

被覆盖、清理或停用的读取在返回时抛出 `CacheInvalidated`，功能板块应忽略旧结果。模块不会等待或强制取消宿主已经发出的网络请求，加载器仍需负责超时和取消。不得在加载器内部再次等待同一个键自身。切换账号时先停止旧板块发起新任务，等待 `clearScope`，然后启用新的作用域。若需要彻底清除持久缓存，请在停止模块之前等待 `clear()`。

## 验证

在包目录运行 `dart pub get`、`dart analyze` 和 `dart test -r expanded`。测试在当前包目录内创建独立临时目录，使用合成字节，不连接服务端，不读取真实用户资源。测试覆盖并发去重、切换账号、旧加载回调、过期和容量控制、动态内存预算、重启、文件损坏与读写失败。
