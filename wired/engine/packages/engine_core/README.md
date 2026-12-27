# 主模块

## 在应用自己的界面中使用主模块

只添加 engine_core 路径依赖，导入 `package:engine_core/host.dart`。调用 `WiredHost<Widget>.custom(modules: [...], build: (engine) => MyApp(...)).start()` 获取会话。根对象原样返回，应用自己调用 `runApp(session.root)` 并在卸载后执行 `await session.stop()`。泛型也支持非 Flutter 根对象。主模块没有 Flutter 依赖。只启动显式加入的配套模块，构建根对象失败时按逆序停止。参见[可运行的宿主示例](../../custom_host/README.md)。

只依赖 Dart。用 `package:engine_core/engine_core.dart` 创建一个 EngineCore。启动前 register 各配套模块，等 start 完成后用 service<T>() 取接口，最后 await core.stop()。允许不注册任何配套模块。

[装配与依赖](../engine_motion/doc/manual/core.md) · [新增配套模块的完整示例](../engine_motion/doc/manual/extend.md)。本目录运行 `dart pub get` 和 `dart test`。手册链接仅供阅读，主模块运行无需动画和数据包。

## 启停与性能复测

每次登记会使本实例的启动顺序失效，下次先完整校验。没有新登记时，重新启动沿用通过校验的顺序。每轮启动仍重新建立服务、上下文和清理计数。模块元数据和版本约束应为稳定值。同步钩子返回后就会关闭上下文，异步初始化或清理必须返回表示该工作的 Future。

在本目录运行 `python3 tool/compare.py /path/to/older/packages/engine_core`，使用同一份基准文件、同一个 Dart SDK 和两版源码编译 AOT 试验程序。两版都已缓存 Pub 依赖时可加 `--offline`。工具在独立临时目录构建，不会写回旧工程。按旧、新、新、旧执行，每次先预热一轮，再计七轮。分别报告单次 64 个同步模块启停的微任务数，500 次新建并登记、启停引擎的整批耗时，同一引擎 2,000 次重启与 500,000 次类型查找的整批耗时。单位为微秒，取 14 轮中位数。宿主系统负载、Dart SDK 和 CPU 调度均会影响测量，不能由此计算界面帧率。
