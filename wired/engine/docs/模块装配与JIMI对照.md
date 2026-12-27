# 从手机版 JIMI 的需求选择 wired 配套模块

这次只修改普通 wired。所有配套模块面向通用应用，保持一个 `EngineCore`。模块拥有各自的包、版本、服务与测试。宿主决定装哪些模块，功能板块保留产品规则、权限判断和用户交互。独立验收程序使用正式公开接口。正式 JIMI 的存储、网络、账号、四套主题和发布渠道没有切换。

## 从实际功能选择

| JIMI 源码中的使用场景 | 对应服务 | 功能板块仍负责的内容 |
| --- | --- | --- |
| `jimi_performance.py` 在空闲时预读最近会话，转场期间暂停准备 | [WorkScheduler](../packages/engine_scheduler/README.md) | 选择预读对象、预览字段、账号和页面有效性 |
| `jimitalk_phone.py` 读取列表、主备线路、发消息，附件上传下载 | [NetworkClient](../packages/engine_network/README.md) | 确认身份、受信线路、请求格式、幂等性与服务器业务错误 |
| 离线索引、公开内容摘要、播放位置和目录分页 | [RecordDatabase](../packages/engine_database/README.md) | 记录结构、可落盘字段、稳定排序、修订号和账号切换 |
| `jimi_oxygen_feed.py` 配图、公开封面和预览资源 | [ResourceCache](../packages/engine_cache/README.md) | 确定能否缓存、资源版本、过期时间和账号范围 |
| JIMI 帧统计、玻璃采样、交互期间的资源预算 | [AdaptiveBudget](../packages/engine_adaptive/README.md) | 选取目标刷新率和可调整的视觉效果 |
| 同一封面从预取到点开，网络和缓存只加载一次 | [ResourceLoader](../packages/engine_resources/README.md) | 提供已授权的资源或允许的公开 URL，取消旧页面任务 |
| 听歌、歌词、录音或朗读时暂停、视频流延迟挂载 | [MediaPlayback 和 MediaCandidate](../packages/engine_media/README.md) | 用户选曲、外部播放器、语音服务、观看确认和推荐 |
| 可逆页面、手势、液态材质 | [MotionTransitions](API与迁移.md) | 目标页面、业务栈、键盘、完成和取消后收尾 |
| 自动登录与保密资料 | [SecureVault](加密区接入.md) | 登录验证、后台消息协议和密钥恢复策略 |

`engine_scheduler`、`engine_network`、`engine_database`、`engine_cache`、`engine_adaptive` 分别只依赖主模块提供的引擎契约，不互相要求安装。可选 `engine_resources` 在自己内部声明对调度、网络、缓存、自适应四个模块的直接依赖。只用数据库或只用网络时，无需装资源加载模块。物理与角色行为配套模块名称仍为 `engine_performance`，不承担设备资源调度。

## 从空主模块开始

下面的例子只依赖 `engine_core` 和 `engine_scheduler`。将它们加入宿主 pubspec，使用本次源码快照。可先空载运行，再单独挂上调度模块，更换实现后重新取服务。

```dart
import 'package:engine_core/engine_core.dart';
import 'package:engine_scheduler/engine_scheduler.dart';

Future<void> main() async {
  final engine = EngineCore();
  await engine.start();
  try {
    assert(engine.optional<WorkScheduler>() == null);
    await engine.attach(SchedulerModule(concurrency: 2));
    final jobs = engine.service<WorkScheduler>();
    final result = await jobs.run('preview', (token) {
      token.check();
      return 42;
    });
    assert(result == 42);
    await engine.detach('engine_scheduler');
    await engine.attach(SchedulerModule(concurrency: 3));
    assert(engine.service<WorkScheduler>().concurrency == 3);
  } finally {
    await engine.stop();
  }
}
```

- 启动前可通过 `register` 一次登记多个模块，再由 `start` 计算依赖顺序。运行中逐个 `attach` 时先安装依赖。`moduleIds` 是当前登记清单的只读快照。
- 新模块启动期间，现有服务仍可访问，新服务先留在临时表中。启动失败会清理新模块，旧服务继续工作。注册 ID、依赖版本、核心版本、服务类型冲突和未声明依赖都会被检查。
- 卸载时先关闭使用该能力的界面。仍有依赖方时不能卸下提供方。例如先卸载 `engine_resources`，再替换 `engine_cache`，然后重新装配资源加载模块。每次等待操作完成，不并发改装配清单。已取出的旧服务引用需要丢弃。
- 卸载失败会报告清理错误，失效服务不会重新公开。顺序替换期间该能力暂时不可用。重启同一主模块只保留当前登记清单。
- 运行时接入的是已经编译进宿主的模块。新增 Android 原生插件仍需重新编译宿主。没有下载可执行代码或远程热更新逻辑。

## 验收与接入边界

接入 JIMI 前请核对[可靠性复查](可靠性复查.md)，尤其是快速返回后的帧末回调、网络切换时不自动重放写请求、清理失败后的账号隔离。需要 Android 默认网络通知时可在网络模块之后接入 [AndroidNetworkModule](../packages/engine_network_android/README.md)。

打开独立源码版的「引擎手册」，点标题旁的速度表。切换「节省资源」可观察玻璃采样、内存上限和预取策略。选「运行本地自检」检查六次并发取图、SQLite 写入、游标分页和清理。数据库操作限定在该次检查专用集合。关闭界面后，模块仍由主模块管理。退出验收程序时逆序关停。

正式 JIMI 以后接入时，应为每次登录分配稳定、不可直接识别账号的作用域。切换账号先停止旧任务，再清资源缓存并调用 `releaseAccount` 撤销数据库句柄。这个操作保留记录，真正删除另用 `clearAccount`。涉及私密内容时使用相应的加密存储，不写进普通 SQLite 或文件缓存。

本次没有把 JIMI 首屏、后台收信、聊天、会员或第三方番剧进程迁移到新模块。网络模块已用真实本机回环服务器联测，默认验收程序仍然离线。实机吞吐量、功耗、真机数据库和 JIMI 页面性能仍需在后续接入时验证。
