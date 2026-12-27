# wired 自定义宿主示例

这个 Flutter 示例只依赖 wired 的主模块 `engine_core`。应用自己选择界面、动画、导航和生命周期处理方式。这里没有引入 `engine_motion`、玻璃控件或其他配套界面库。

## 在本目录验证

```sh
flutter pub get
dart analyze
flutter test --no-pub
```

本目录按独立 Flutter 组件工程提供，包含可测试的 `main()` 入口，未附带 Android 平台外壳。可在已有 Flutter 应用的 `pubspec.yaml` 中引入 `engine_core`，按项目位置调整相对路径，然后复用 [lib/main.dart](lib/main.dart) 中的装配代码。保留自己的根组件即可。

## 如何替换成自己的功能

1. 查看 `RecipeModule`。它注册一个只做计算的服务。每杯用 15 克粉，按 1∶16 计算水量，结果来自应用内的公式。
2. 在 `WiredHost<Widget>.custom` 的 `modules` 中列出需要的配套模块。用 `build` 参数构造自己的根组件，通过 `engine.service<Recipe>()` 取得服务并传给它。可以把 `CoffeeApp` 换成自己的应用。
3. 启动后调用 `runApp(session.root)`。点「改为两杯」时，水量从 240 克变为 480 克。按钮、缩放和减少动效处理均由应用用 Flutter 实现。可以独立替换其中任一项。
4. 本例在根组件卸载时触发 `session.stop()`，短暂切到后台会保留会话。若宿主有异步退出流程，先卸载使用服务的组件，再等待 `await session.stop()` 完成。系统强制终止进程时不能依赖 Flutter 回调。

[test/custom_host_test.dart](test/custom_host_test.dart) 同时检查解析后的依赖清单、服务查询、动画中间状态、实际应用入口和关闭流程。
