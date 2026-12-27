# engine_scheduler 0.1.0 · 任务调度

只依赖主模块的纯 Dart 配套模块。适用于当前页面加载、后台预读、图片预取、CPU 解析和账号级取消。每次启动建立新的工作队列。启动时没有常驻 isolate、线程池或周期定时器。

## 独立接入

```dart
import 'package:engine_core/engine_core.dart';
import 'package:engine_scheduler/engine_scheduler.dart';

Future<EngineCore> startHost() async {
  final engine = EngineCore()..register(SchedulerModule());
  await engine.start();
  return engine;
}

Future<String> preview(EngineCore engine, String account,
    Future<String> Function() read) {
  final scheduler = engine.service<WorkScheduler>();
  return scheduler.run(account, (token) async {
    final text = await read();
    token.check();
    return text;
  }, key: 'preview', priority: WorkPriority.interactive);
}
```

在已有运行实例中也可调用 `await engine.attach(SchedulerModule())`。同一服务不要重复安装。功能板块应处理 `WorkCancelled`，界面失效后不用弹出错误提示。

## 调度与取消

`run` 和 `compute` 都可传入 `timeout: const Duration(seconds: 3)`。从进入队列开始计算，等待期间到期会直接移除，执行期间到期会通知取消并返回 `WorkCancelled(CancelReason.timeout)`。已经运行的操作在真正结束前仍占用并发容量。该时限依靠 Dart 事件循环调度，不能抢占阻塞 UI 的同步代码。未指定时保持原行为。

- `run<T>` 默认最多同时执行 4 项，等待 48 项。`interactive` 优先于 `normal` 和 `prefetch`，同级先进先出。等待队列已满时，高优先级可淘汰末尾的低优先级项，其他情况返回 `overflow`。它不会抢占正在运行的普通任务。
- 默认预取并发 2。并发大于 1 时至少保留一个非预取位置。`setLimits(concurrency: 2, prefetch: 0)` 停止预取并阻止新增预取。降低其他上限时等待已经执行的工作结束。
- 同一 `scope` 和非空 `key` 的新请求会替换旧请求。没有 key 时每次独立执行。`cancelScope` 使指定作用域中已排队和执行中的结果失效。作用域应包含站点和账号的非敏感标识。不要把凭证放进作用域。
- `setInteracting(true)` 暂停派发新的预取，交互结束后恢复。`setForeground(false)` 取消预取并暂缓派发其他新工作。此队列适合界面任务。系统常驻收信、闹钟和必须兑现的写入应走应用明确授权的独立路径。
- 使用 `token.onCancel(cancel)` 通知底层网络或文件操作，在提交结果前调用 `token.check()`。取消不会撤销已经提交的副作用。若底层仍在执行，该项继续占用容量直到真正返回。
- CPU 计算可调用 `compute<T>(scope, work)`，通过 `Isolate.run` 执行可跨 isolate 传递的函数。传入小型数据或顶层函数，避免捕获页面、数据库连接或引擎。取消只丢弃计算结果。
- `stop` 拒绝新任务并取消旧任务，默认最多等 5 秒让底层收尾，超时会上报主模块。外部操作需自行设置超时并响应取消。

在包内执行 `dart analyze` 和 `dart test`。测试包括优先级、排队上限、取消重入、实际 isolate、同键替换、退后台、等待清理和重启。
