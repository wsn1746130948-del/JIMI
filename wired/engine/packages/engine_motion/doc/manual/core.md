# 主模块与装配

在启动时登记配套模块，通过公开接口取得能力。

## 引擎的边界

一个 EngineCore 是一个引擎实例的主模块。它负责登记、版本和依赖检查、启动与停止，以及按类型查找服务。互联、动画、数据与 3D 渲染各由配套模块提供。相册、播放器、用量和人物展示等功能板块执行具体业务并展示结果。

新 Flutter 宿主在 pubspec.yaml 声明各个直接使用的本地包，保持 packages 下各包的相对路径。只用主模块的 Dart 项目可以创建空的 EngineCore 并启动。下面演示动画与数据的装配。需要三维渲染时，在 start() 之前另行登记 ModelModule()，详见「3D 模型与交互」。

```dart
import 'package:engine_core/engine_core.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:engine_usage/engine_usage.dart';
import 'package:engine_usage_android/engine_usage_android.dart';

Future<EngineCore> startEngine() async {
  final core = EngineCore()
    ..register(CardMotionModule())
    ..register(EngineUsageModule(
      adapter: const AndroidUsageAdapter(),
    ));
  await core.start();
  return core;
}
```

## 取服务与释放

等待 start() 完成再调用 core.service<MotionTransitions>() 或 core.service<UsageInformation>()。将取得的接口交给需要它的功能板块。宿主结束时调用 await core.stop()，模块会按启动顺序的逆序释放。启动失败时，已启动的模块和部分启动的当前模块都会得到清理机会。

## 增加配套模块

实现 EngineModule，提供唯一 id、version 和 supportedCore。配套模块需要其他服务时在 dependencies 声明直接依赖，在自己的 start(context) 中调用 context.service<T>()。用 context.provide<T>(implementation) 公开接口。启动钩子返回后丢弃 context。

每个接口同一时刻只能有一个提供方。启动前用 register 登记。运行中可用 await engine.attach(module) 接入已编译的配套模块，依赖需先就绪。所有新服务在启动成功后一起可见。失败只回滚本次新增的模块。

卸载前先关闭使用该服务的页面，再调用 await engine.detach(id)。尚有已登记模块依赖它时，主模块会拒绝卸载。要换实现，先卸下使用它的模块，再卸下原提供方，依次接入新提供方和使用方。通过 engine.moduleIds 查看清单，engine.optional<T>() 在缺少此服务时返回空值。按顺序等待各次装配完成。

## 数据和性能

网络、SQLite 数据库、字节缓存、任务调度、性能自适应分别装配。可选的资源加载模块复用网络、缓存、调度与性能预算。验收程序保持离线，数据库只在主动自检时打开。在手册标题旁点速度表图标，选择「运行本地自检」，可核对多次取图的实际读取次数、数据库写入与分页结果。开启「节省资源」可降低采样比例与缓存容量，停止预取。

## 重启与异步工作

主模块按登记时的元数据校验依赖。首次校验后，同一实例在模块清单未变时复用启动顺序。停止后增加新的登记会让旧顺序失效，下次启动先校验整张依赖图。重新启动仍会调用各自的 start 并重新登记服务，宿主不能跨生命周期持有旧服务。

同步钩子返回后，启动上下文立即失效。需要等待初始化或清理时，必须返回对应的 Future。调用方仍然要等待 start 和 stop 完成，每个异步钩子完成后才会执行下一个。依赖检查使用显式栈，深层依赖与环路不会消耗等量的调用栈空间。
