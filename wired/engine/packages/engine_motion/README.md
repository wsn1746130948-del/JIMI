# 动画配套模块

照片的目录、缩略图、全屏工具栏与转场可通过 [photos.dart](lib/photos.dart) 分别替换。见[应用侧的自绘实现](../../example/lib/album_design.dart)。需要局部定制时使用 [WiredStyle 与 WiredMotion](doc/manual/design.md)。完全自定义应用可以只保留主模块并移除整个动画包，见 [custom_host](../../custom_host/README.md)。

从 [安装场景](doc/manual/glass.md) 开始。用 `package:engine_motion/glass.dart` 调用普通玻璃控件或 [GlassFusionGroup](doc/manual/fusion.md)，只需 Flutter 背景、控件布局和业务回调。手势、形状、折射、高光和释放弹簧由引擎处理。分组支持 2 至 4 个动作。指定 compactActionId 可以收成一个主按钮，省略则保留各自的语义与命中区域。

- [运行程序](doc/manual/start.md) · [共享转场和返回](doc/manual/motion.md) · [主模块装配](doc/manual/core.md)
- [用量数据](doc/manual/usage.md) · [添加能力和读取手册](doc/manual/extend.md) · [排障](doc/manual/troubleshooting.md)

`package:engine_motion/engine_motion.dart` 是动画服务入口。`package:engine_motion/manual.dart` 的 `EngineManualLibrary.load()` 返回本包随附的手册章节。保留 pubspec.yaml、shaders 和 doc/manual 以便宿主打包。独立消费端见 [fusion.dart](../../consumer/lib/fusion.dart)。本目录运行 `flutter pub get` 和 `flutter test`。

## 开发时查接口

| 要做的事 | 功能板块提供 | 引擎负责 |
| --- | --- | --- |
| 使用实时背景 | `GlassScene(backdrop: …, child: …)`。保留图层单独重绘时传 `backdropChanges` | 统一采样、投影、更新和释放 |
| 点击、选择或自定义按钮 | `GlassButton`、`GlassIconButton`、`GlassChoice` 或 `GlassControl` 的内容与回调 | 按下、回弹、键盘、焦点、禁用和减少动效 |
| 多个操作合成一片玻璃 | `GlassFusionGroup` 的 actions、expanded 和 onExpansionChanged。给每个操作稳定的 id 和两种位置 | 协调 2–4 个外形的边界、折射、按压位置和分合。前景与触控身份独立 |
| 一枚手柄拖到锚点 | `GlassDock(docked: value, onChanged: update)` | 按速度和位置吸附，可点按切换 |
| 已有手势，仅需两个圆形的材质 | `GlassControlSurface(fusion: GlassFusionShape(a, b, r, blend), child: …)` | 将圆心和半径传入相同的融合渲染器 |
| 区分实时折射与回退 | `onRefractionChanged`，布尔状态变化时更新界面 | 无来源、着色器加载失败、显式关闭和高对比度时保留轻量外观 |
| 页面展开和返回 | 同一 `MotionHost` 的 flow.to、flow.back、flow.bind。用 parentOf 说明上下级 | 管理时钟和取消，发出 settled、superseded 或 detached |
| 详情返回保留下层状态 | 在下层 `MotionPageLayer` 填上包括所有相关子级的 retainedFor 集合 | 保持下层挂载，根据当前目标协调触摸、焦点与读屏 |

## 缩小每帧的构建范围

若宿主与 `MotionPageLayer` 的 builder 只读取 `target`、`settled` 和 `phase`，可以在 `MotionHost` 里传入 `rebuildOnTick: false`。宿主会在这些状态改变时更新。动画配套模块仍逐帧移动页面、共享元素和底栏，控件也能独立更新。自定义 builder 若要读取中间帧的 `weight`，请保留默认值 `true`，或用 `AnimatedBuilder(animation: flow, …)` 单独包住需要更新的部分。

`flow.bind(…)` 发出的通知仅对应本组姿态、目标、已到达位置、拖动和销毁状态的变化。观察所有页面动画时请直接监听 `flow`。运行 `flutter test test/motion_cost_test.dart` 可以检查静止控件的重采样次数、播放控件布局的复用和默认的逐帧构建行为。

## 进入代码和回归测试

底栏和手势示例见[滑动底栏与相册](doc/manual/tabs.md)。相册和玩具箱分别导入 [photos.dart](lib/photos.dart)、[gestures.dart](lib/gestures.dart)。

基础宿主导入 [glass.dart](lib/glass.dart)、[engine_motion.dart](lib/engine_motion.dart) 和按需使用的 [manual.dart](lib/manual.dart)。以下源码链接供查看实现和维护。

- [实时背景](lib/src/glass_scene.dart) → [普通控件](lib/src/glass_controls.dart) → [形变与着色器输入](lib/src/glass_renderer.dart)
- [融合手势与轮廓](lib/src/glass_fusion.dart) → [折射着色器](shaders/glass_fusion.frag) → [共享光照](shaders/glass_light.glsl)
- [双球吸附](lib/src/glass_dock.dart) · [输入、撤销和语义测试](test/glass_fusion_test.dart) · [按压和吸附测试](test/glass_composition_test.dart)
- [转场状态源](lib/src/motion_flow.dart) · [宿主装配](../../example/lib/main.dart) · [深层返回测试](../../example/test/glass_workbench_entry_test.dart)
- [移动背景实测](../../consumer/test/fusion_proof_test.dart) · [手册代码校验](../../example/tool/verify_manual.dart)

更新内置手册时，同步修改实现、章节与示例。在 `example/` 运行 `dart tool/verify_manual.dart` 会逐段提取手册中的 Dart 代码，在临时目录编译并运行。新增代码块时同时维护本脚本的检查清单和调用代码。双按钮示例还需同步 `consumer/lib/fusion.dart`，独立消费端会核对原文。
