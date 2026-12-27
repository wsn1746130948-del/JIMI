# JIMI 和 wired 的 Flutter 开发接入

这个开发包把 Wired 的页面转场进度传给 JIMI 的玻璃材质刷新接口。它通过仓库内的相对路径引用 [engine_core](../../wired/engine/packages/engine_core)、[engine_motion](../../wired/engine/packages/engine_motion) 和 [jimi-liquid-glass](../jimi-liquid-glass)。克隆 JIMI 一次即可运行示例。依赖声明见 [pubspec.yaml](pubspec.yaml)。

## 运行

在本目录用 Flutter 3.44.8 和 Dart 3.12.2 执行。首次使用且本机缓存不全时，去掉 `--offline` 获取依赖。

```powershell
flutter pub get --offline
dart analyze
flutter test --no-pub --enable-impeller --reporter expanded
```

查看网页预览时执行以下命令，用 Chrome 打开 [本机预览](http://127.0.0.1:18763/)。关闭预览服务可按 Ctrl+C。已运行相同端口的服务时，只需重新编译并刷新页面。

```powershell
flutter build web --no-pub --no-web-resources-cdn --no-wasm-dry-run --target example/main.dart
python -m http.server 18763 --bind 127.0.0.1 --directory build/web
```

宽屏显示转场进度、打开或返回按钮和减少动效开关。窄屏直接展示手机页面。点开消息，在会话内向右短拖后放手检查取消，长拖检查返回。中途点击左侧按钮可以反向。系统已要求减少动效时，预览不会强行动画。

## 在开发页面中使用

1. 由宿主在唯一的 `EngineCore` 启动前注册一次 `CardMotionModule()`。启动完成后从 `engine.service<MotionTransitions>()` 获取服务，传给 [JimiWiredHost](lib/jimi_wired.dart)。现有宿主已启动引擎时，直接复用其服务。示例中的 `WiredHost.custom` 仅供独立预览启动。
2. 功能页面声明 `initial`、`parentOf` 和 `builder`。后者通过 `flow.to`、`flow.back` 发出意图，用 `MotionPageLayer` 或 `flow.bind` 消费实时进度。外层仅在目标、已到达页面或运动阶段变化时刷新。业务提交用 `onSettled`，避免在中断时误报到达。用法见 [消息与会话示例](example/main.dart)。
3. 当前帧由 `MotionFlow` 经 `LiquidMotionScope` 和 `NativePrimaryMotionScope` 传给 JIMI 材质。保持叶节点的 `trackTransform` 为默认值，避免再开一个时钟。JIMI 扩展的这两个作用域位于内部 `lib/src`，升级扩展时应跑[联测](test/jimi_wired_test.dart)。卸载组件树后由引擎所有者调用 `stop()`。

## 接入范围

示例用虚构消息，网页只验证转场与交互。浏览器不具备对应着色器能力时使用 JIMI 的材质回退，不能据此判断 Android 的折射效果和帧率。当前包没有加入 Flet 正式依赖或手机启动路径，四套主题、账号、AI、网络和聊天存储继续沿用现有实现。正式接入前需在目标原生页面确定导航事件与生命周期，单独验证 Flet 打包路径、真机手势、无障碍、主题及登录状态。
