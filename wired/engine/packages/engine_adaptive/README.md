# engine_adaptive 0.1.0 · 自适应性能预算

本模块负责根据帧耗时、内存压力和前后台状态提供预算。和已有的角色动作及弹簧物理模块 `engine_performance` 分开。宿主决定哪些页面使用预算。模块不调整系统亮度、CPU 频率或温控。

## 接入

```dart
import 'package:engine_core/engine_core.dart';
import 'package:engine_adaptive/engine_adaptive.dart';
import 'package:engine_adaptive/flutter.dart';

void install(EngineCore core) {
  core.register(AdaptiveModule(createSource: FlutterBudgetSource.new));
}
```

在 Flutter 初始化后启用观察器。启动后读取 `core.service<AdaptiveBudget>().state`，订阅 `changes`。只在预算等级、前后台、内存警告或节能意图变化时通知。离开页面时取消订阅。卸载模块时会自动移除系统观察器和帧回调。

省略 `createSource` 可自行调用 `record(build: ..., raster: ...)`、`setRefreshRate`、`setForeground` 和 `memoryPressure`。默认 60 Hz。Flutter 适配器优先读取目标刷新率回调，其次使用默认视图显示刷新率。多窗口或主动限帧应用应传 `FlutterBudgetSource(targetHz: () => 60)` 等实际目标。

## 决策规则

帧预算上取整到整微秒，60 Hz 下 16,667 微秒处于预算内。与本轮参考刷新率相差不足 0.2% 的细微抖动只调整当前阈值，保留已采集的样本。实际换挡会重建统计窗口。Flutter 视图暂时失焦但仍可见时继续观察，进入隐藏、暂停或分离状态后停止观察。

同一帧的构建和光栅阶段分别与目标帧间隔比较，任一超时计一次。`lastWindow` 给出上一窗口的样本数、超预算帧数、目标频率及两个阶段的最大耗时，不能当作实际屏幕 FPS。

| 等级 | 玻璃采样比例 | 并发上限 | 预取上限 | 内存缓存比例 |
| --- | ---: | ---: | ---: | ---: |
| full | 100% | 4 | 2 | 100% |
| balanced | 78% | 3 | 1 | 50% |
| economy | 55% | 2 | 0 | 25% |

默认每 30 帧评估一次。一个窗口至少一半超预算，或连续两个窗口至少 20% 超预算，降低一档。连续四个窗口超预算比例均不超过 4% 时恢复一档。切换刷新率或前后台时清除旧窗口。系统内存警告直接进入精简档，每次都通知缓存持有方。`setLowPower(true)` 可主动锁定精简档，关闭后回到自动判断。退到后台取消采样，不主动请求渲染帧。

这些是初始工程参数。验收程序把比例应用于首页及底栏的玻璃，选择[资源加载模块](../engine_resources/README.md)时同时约束缓存与调度，不会突破宿主配置的最大容量。真机还要用代表性页面校准。

包内执行 `flutter test --no-pub` 和 `dart analyze`。模拟 60、90、120 Hz 的用例验证算法和恢复门槛。真实设备的帧率和能耗需单独测量。
