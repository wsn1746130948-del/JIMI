# wired v0.13.0+24 公开 API 与迁移

## 未发布 · 可靠性修正

- 一个有状态的模块对象同一时刻只能由一个引擎启动。多个引擎可以各自创建同一模块类型的新实例。模块卸载完成后允许再次使用。
- `MotionHost.onTransitionEnd` 负责帧末收尾，`onSettled` 保留原先的目的地变更语义。多页转场默认限制内部动画，可用 `limitBackgroundTickers: false` 保留旧行为。空闲绑定缓存有界。详见[转场手册](../packages/engine_motion/doc/manual/motion.md)。
- 调度和资源加载新增可选的 `timeout`，扩展的枚举 `CancelReason.timeout` 需要加入调用方的穷尽匹配。网络可用 `networkChanged()` 通知实际换网。Android 也可使用[独立适配模块](../packages/engine_network_android/README.md)。
- 账号清理失败时需重试成功后再复用该作用域。更多行为和旧接口迁移见[可靠性复查](可靠性复查.md)。

## 未发布 · 独立配套模块与运行中装配

对现有包路径和启动接口保持兼容。主模块新增 `moduleIds`、`optional<T>()`、`attach`、`detach`。旧宿主无需改变，`register` 仍只在启动前使用。新增模块各自从 0.1.0 起独立版本化，完整列表、示例和替换流程见[模块装配与 JIMI 对照](模块装配与JIMI对照.md)。

本地源码包版本沿用旧版，使用新接口时应一起锁定本次源码快照。只替换到历史 v0.13.0+24 发布包无法获得运行中装配或数据库插件。数据库初始结构版本为 1，首次使用时创建，不导入现有 JIMI 的文件。历史版本记录中的启动限制仅描述对应版本。

## 未发布 · 媒体模块 0.1.0

新增可选的 [engine_media](../packages/engine_media/README.md) 和 [Android 插件](../packages/engine_media_android/README.md)。主模块接口不变。一个宿主创建一个媒体服务。现有 `PlayerMotionStage` 调用方省略 `transport` 时保留原动效预览。提供 `PlayerTransport` 后由宿主驱动实际播放，舞台停用内部模拟计时器。播放位置和当前行分别使用 `ValueListenable`，进度拖动在松手时提交。复用示例见 [MediaPanel](../example/lib/media_panel.dart)。

首轮迁移只覆盖本地文档。已有外部播放器、账号授权、网络匹配和持久化分别由应用管理。不要同时启动两个播放器。新增插件需要重新编译 Android 宿主，历史 v0.13.0+24 包不含此能力。

## v0.13.0 角色互动

沿用原主模块。静态查看器仍可独立注册。新增动态角色时引入 engine_performance 与 engine_character，将 engine_3d 更新至 0.10.0，注册 PhysicsModule、BehaviorModule、AvatarModule、CharacterModule。登记顺序不决定依赖关系，主模块负责排序。

参考[角色服务](../packages/engine_character/README.md)、[原生接入](gpu24.md)、[低模绑定](portrait_rig.md)。最短验证路径是底栏「3D」→「角色互动」→「挥手」，半途点「摇头」。旧项目若只升级静态查看器，无需上述四项登记，Android 层也无需改动。

## v0.12.0 界面和动效可分别接入

新增接口位于 `engine_motion 0.8.0` 的 `photos.dart`。照片查看器扩展了缩略图、全屏控件和展开转场。保留原来的 `PhotoViewerStage` 构造参数时行为不变。新功能板块可以参考[普通页面、照片和整应用示例](../packages/engine_motion/doc/manual/design.md)，按需要选择动效服务或自管时钟。

- 从 `PhotoCatalog.thumbnail` 的 `builder` 获得组件、照片与打开操作。自绘时不要同时指定内置的 `overlay`。旁边的标题用 `photoAt` 和 `open`。
- `controlsBuilder` 接收只读的 `PhotoControls`，可由开发者自己排版和处理返回、缩放及换图操作。只替换控件仍可使用原转场。
- `transitionBuilder` 接收 `PhotoTransition`。根据进度、实测缩略图位置及舞台尺寸返回自有组件树，`media` 提供照片内容。自写轨迹替换引擎提供的默认开合路径。原有翻页、缩放及主路由状态仍由同一个查看器持有。
- 原先验收应用通过切换根组件进入单独界面。本版把两个预览开关放到「相册」，不再重启应用。全自绘开发入口为 `example/lib/custom_main.dart`。

## 主模块与配套模块

主模块的公开 Dart 接口与包路径保持不变。主模块只缓存当前登记清单通过校验的依赖顺序，重新启动时重新建立服务。同步 start 返回后不能继续使用启动上下文。异步初始化和清理必须返回可等待的 Future。宿主先 await start 再取服务，先 await stop 再登记新配套模块。

本地加密区继续读写上一版的记录格式。一次只保留至多 16 项不透明目录摘要，淘汰或清除后按需重新计算。每次读取都重新取得密钥、校验索引及记录的认证标签，不缓存授权、密钥和解密明文。覆盖更新无需重新输入模拟口令。测试签名与正式应用仍需隔离。

## 自动保存与加密存储

见[加密区接入、数据分类与恢复边界](加密区接入.md)。验收版使用随机生成的本机模拟账号。模拟登录成功后加密保存口令，启动时自动验证，退出模拟账号后清除。独立自检使用另外两个测试账号。正式接入需由宿主提供认证回调和当前账号 ID。不要向验收应用输入真实密码。

本版有一个主模块 `EngineCore`。互联、动画、数据、加密区和 3D 是可在启动时替换的配套模块。照片、播放器、歌词和用量等功能板块负责业务与展示。新宿主选择所需能力后，在启动入口统一装配。

## 自定义界面与动画

完全自定义应用可只依赖 engine_core。通过 package:engine_core/host.dart 的 WiredHost<T>.custom 传入配套模块列表和根对象工厂。只登记指定服务。返回值 session.root 是工厂原样返回的根对象，启动器不挂载 UI 或安装手势、渲染和时钟。宿主卸载后调用 session.stop()。具体见[独立工程](../custom_host/README.md)。

局部定制时，engine_motion 0.8.0 通过已有的 engine_motion.dart 或 glass.dart 入口导出 WiredStyle、WiredControlState 与 WiredMotion。在 UI 子树中声明作用域即可。MotionPageLayer 可用 transitionBuilder 逐页替换转场外观，原有 MotionHost 与 MotionTransitions 仍管理路由、时长和中断。调用方无需在主模块登记新的服务，现有代码省略这些参数时沿用内置表现。详见[接入与可运行示例](../packages/engine_motion/doc/manual/design.md)。

## 从 v0.9.0、v0.10.0、v0.10.1、v0.10.2、v0.11.0 或 v0.11.1 升级

验收 App「wired」沿用原包名和测试签名。使用 `EngineCore`、`Interconnection` 和 `NearbyFriends` 的宿主可保留已有 Dart 导入路径与启动登记方式。主模块独立运行，无需蓝牙或 Flutter。

附近临时邀请使用能力位 1。另一个功能板块可按[第二通道示例](../packages/engine_motion/doc/manual/interop.md)约定 `LinkCapability(2)`。由宿主在用户确认后一次开启所选能力，各板块只订阅各自的信令。参见[共享会话与通道隔离测试](../packages/engine_interop/test/interconnection_test.dart)。

验收壳使用 targetSdk 37、minSdk 26。低于 API 31 时，互联 Android 桥在请求蓝牙授权前返回 `unsupported`，单机演练仍可用。API 31 和 32 使用旧 GATT 写入与广播接收接口，旧版应用查询也按 SDK 分流。移植时请保留这些版本分支。

## 从 v0.8.3 升级

验收壳 v0.9.0+16。已有主模块不变。新增能力可独立装配，其他板块无须引入蓝牙依赖。

1. 选用 [engine_interop](../packages/engine_interop/README.md) 与一个传输实现，详见[Android 桥](../packages/engine_interop_android/README.md)。启动前登记 InteropModule，在宿主一次性解析 Interconnection。调用方只订阅本功能对应的通道，宿主管理整个前台会话。
2. [手册示例](../packages/engine_motion/doc/manual/interop.md)演示新增一个功能位和专用信令。测试壳的关系查询对每个新代号按测试访客处理，不能用于正式关系判断。正式产品要提供经验证的关系来源与授权流程。
3. engine_motion 0.7.2 保留原有默认刷新方式。与本验收壳一样，只在页面目标、已到达位置与阶段发生变化时才需重建宿主的场合，可给 MotionHost 传 rebuildOnTick: false。需要逐帧权重时仍按默认方式订阅。浮动提示使用 MotionPrompt，按内容布局的小卡片可传 GlassScene(sizeToChild: true)。
4. [engine_3d](../packages/engine_3d/README.md) 0.9.0 新增可选预处理接口。ModelViewport 的 preparing 传入加载占位，按需预建大模型。原有 ModelRenderer 实现可继续使用。

## 从 v0.8.2 升级

此前的 0.8.3+14 版本沿用 `engine_3d` 0.8.1 和 `engine_motion` 0.7.1。已有宿主沿用原有服务和启动登记即可。若只接入引擎，继续使用自己的素材。

参考[模型视口](../example/lib/model_panel.dart)和[机器人网格](../example/lib/robot.dart)切换表情。

1. 在 `robot.dart` 中为两种表情提供 `robotMesh` 和 `seriousRobotMesh`，确保网格拓扑一致。
2. 各构图使用相同的焦点和半径来对齐两个表情。两者共享一张解码后的纹理图集。若替换示例模型，请同时更换网格和匹配的图集。
3. 表情改变时更新 `ModelViewport.mesh`，沿用当前 `ModelController`、`wireframe` 和已装配的 `ModelRenderer`。近景和全身各存一个相机控制器。退出页面时依照视口生命周期释放贴图。
4. 在 `example/` 运行 `flutter test test/portrait_entry_test.dart`，检查旋转、缩放、切换表情和复位。

## 从 v0.8.1 升级

v0.8.2 起，引擎统一调整文字下的折射、边缘反光和底栏背景更新方式。已有局部 captureRegion 无需改动。自定义滚动页建议参照[滑动底栏](../packages/engine_motion/doc/manual/tabs.md)限定玻璃区域。

合并成单一操作时传入 GlassFusionGroup 的 compactActionId，收拢后只有这一项可以操作。其余项的 compactRect 以该按钮中心为中心，expandedRect 留出独立的操作区域。参照[融合示例](../example/lib/optics_lab.dart)。继续同时提供多个入口时省略这个参数。GlassDock 的两个圆在吸附终点完全重合，整个圆面均可点击。

## 从 v0.7 升级

当时沿用 `engine_3d` 0.8.1。原有纯色网格无需改动。若需要人像光照，在创建带贴图的 Mesh 时设置 `lighting: MeshLighting.portrait`。默认的 `MeshLighting.standard` 沿用原光照。模型可选传 `Mesh(texCoords: ..., texture: ...)`，每个顶点一个归一化 `Vec2`。左上为原点。贴图接缝处用相同位置的独立顶点，避免三角面内插跨越其他图案。混用纯色材质时，纯色面的三个点均用 `Vec2.untextured`。控制器可设置 `maxZoom`，缺省仍为 2.8。

宿主在图像资源就绪后用真实的 `ui.Image` 建网格，在视口全部卸载后释放持有的图片引用。参照 [ModelPanel](../example/lib/model_panel.dart) 的异步加载、重试和退出处理。配套模块不读取手机相册。若仅接入渲染器，直接使用 [engine_3d](../packages/engine_3d/README.md)，无需携带验收人物和照片纹理。

## 从 v0.6 升级

已有动画和信息调用可沿用。更新 `engine_motion` 后按需选择下面的公开接口。只用玻璃或图片的宿主无需引入 3D 包。

| 入口 | 接入方式 |
| --- | --- |
| `package:engine_motion/glass.dart` | 在 `GlassScene.child` 中加入 `GlassBottomTabs`，由宿主传入 `items`、`selectedIndex`、`onSelected`。给场景传入逻辑像素坐标下的 `captureRegion` 可缩小取样区域，需给折射和拖动留出边缘。 |
| `package:engine_motion/engine_motion.dart` | 用已有 `MotionHost` 的 `flow` 驱动 `MotionTabStage` 和 `MotionTabBarLayer`。在每个 `MotionTabPage.destinations` 中声明该板块及其详情。用 `visibleAt` 指定显示底栏的目标。 |
| `package:engine_motion/photos.dart` | 传入 `ViewerPhoto` 列表、`catalogBuilder` 和双目标绑定，使用 `PhotoViewerStage`。缩略图保留在相册里供返回定位。 |
| `package:engine_motion/gestures.dart` | 按需使用 `FlingDeck`、`GlassLoupe`、`FanMenu`。 |
| `package:engine_3d/engine_3d.dart` | 启动前登记 `ModelModule()`，启动后解析 `engine.service<ModelRenderer>()`，把它和静态 `Mesh` 传给有明确宽高的 `ModelViewport`。 |

[底栏、相册与玩具箱](../packages/engine_motion/doc/manual/tabs.md)和[3D 模型](../packages/engine_motion/doc/manual/model.md)均有可编译示例。模型与业务布局留在功能板块，网格渲染、相机输入、惯性与降级留在 3D 配套模块。替换 3D 实现时，在启动入口用自己的配套模块发布 `ModelRenderer`。现有验收壳的 `startAcceptanceEngine` 接受 `modelModule`。独立宿主若省略此能力，同时省略相应功能入口。

## 从并行 v0.5 迁移

并行试验版 v0.5 的包名为 `dev.example.engine_acceptance.glasslab`，该版本使用独立测试证书。v0.13.0 沿用 v0.7、v0.8 的包名和签名，能够与该并行版共存。两份应用的 Android 授权彼此独立。

保留并行版的 `GlassDock`、`GlassFusionShape`、`GlassControlSurface(fusion: ...)` 和 `MotionPageLayer(retainedFor: ...)`。单手柄吸附仍使用 GlassDock。两个至四个按钮都有业务操作时，用 GlassFusionGroup 为它们分别指定标签、回调和位置。两种模式共用融合着色器。旧的文字或图标放在 GlassControl.child 中，会随按钮下沉与回弹。相邻的媒体封面、标题、照片置于独立前景。

若你的父页面在查看详情时必须保留输入和滚动位置，将详情目标加入父页面的 retainedFor。子页仍需在 parentOf 中指向父页。系统返回交给 flow.back()，由同一个 MotionHost 管理。例如验收壳的工作台保留对应细节页，玻璃融合页保留工作台和细节页，见 `example/lib/main.dart`。

## 从 v0.4 采用玻璃组和离线手册

同一场景内，独立按钮可继续使用 `GlassButton` 和 `GlassIconButton`。要连接的一组操作声明为 `GlassFusionGroup`，每个 `GlassFusionAction` 提供唯一 id、标签、回调、前景与两种布局矩形。只保存用户选择的展开状态。引擎接管触点、拖动进度、松手弹簧、合并轮廓和折射采样。独立示例位于 `consumer/lib/fusion.dart`，和 [手册中的可运行代码](../packages/engine_motion/doc/manual/fusion.md) 一致。

通过下列入口读取与移动端内置的相同内容。宿主可以按需渲染 Markdown，或将结果用于自己的全文检索。

```dart
import 'package:engine_motion/manual.dart';

Future<List<ManualTopic>> findTopics(String query) async {
  final topics = await EngineManualLibrary.load();
  return topics.where((topic) => topic.matches(query)).toList();
}
```

手册资源与着色器已在 `engine_motion/pubspec.yaml` 登记。完整保留该包的 lib、shaders 和 doc/manual 目录。更换引擎包版本后请在宿主执行 `flutter pub get` 并完整重建，以便将新增资源一起打包。

## 启动时选择提供方

```dart
import 'package:engine_core/engine_core.dart';
import 'package:engine_motion/engine_motion.dart';
import 'package:engine_usage/engine_usage.dart';
import 'package:engine_usage_android/engine_usage_android.dart';

Future<EngineCore> startHost({bool immediate = false}) async {
  final core = EngineCore()
    ..register(immediate ? CardMotionModule.instant() : CardMotionModule())
    ..register(EngineUsageModule(adapter: const AndroidUsageAdapter()));
  await core.start();
  return core;
}
```

宿主从同一实例取 `core.service<MotionTransitions>()` 和 `core.service<UsageInformation>()`，创建界面，宿主销毁时调用 `await core.stop()`。只需要主模块时可直接启动空的 `EngineCore()`。如果使用自有动画提供方，让新的 `EngineModule` 在启动时 `context.provide<MotionTransitions>(provider)`。宿主在下一次启动选择这个模块即可。要加全新能力，可用同样的方法登记新的接口类型，每个接口只登记一个提供方。

## 从功能板块发起动画

宿主定义自己业务中的目标类型，例如 `enum PageId { home, photo, player, lyrics, usage }`。在这组页面外安装一个 `MotionHost<PageId>`，传入上面解析的 `transitions`、初始目标、`parentOf` 与 `builder`。示例中歌词的上一级是播放器，其他详情的上一级是首页。提供方拥有 Flutter 端的转场时钟。

| 操作 | 公开接口和语义 |
| --- | --- |
| 去另一个目标 | `flow.to(PageId.photo)`，返回 `Future<MotionOutcome>`。 |
| 返回 | `flow.back()`。屏幕返回键、系统返回和手势提交都指向同一条转场。 |
| 观察变化 | `flow.value.target` 是当前意图，`settled` 是已提交目标，`phase` 表示过程，`weight(target)` 是该目标在当前画面中的权重。可用 `addListener`，离开时移除监听。 |
| 对齐外部路由 | 传 `onSettled`，在已提交目标改变时同步宿主路由。单次请求的 Future 可区分 `settled`、被后续意图接管的 `superseded`、宿主销毁的 `detached`。 |
| 提供连续元素 | 照片用 `EdgeReturnStage.controlled(binding: flow.bind([PageId.home, PageId.photo]), …)`；播放器用 `PlayerMotionStage(binding: flow.bind([PageId.home, PageId.player, PageId.lyrics]), …)`。 |
| 普通页面 | 用 `MotionPageLayer(flow: flow, destination: PageId.usage, builder: …)`。靠 `MotionGroup` 控制同一组来源何时可见和可操作。 |

从 A 展开到 B 的途中，`to(A)` 从当前元素的位置收回；若这时收到 `to(C)`，C 立即成为意图。B 的未完成请求以 `superseded` 结束。系统减少动效和立即完成提供方仍处理相同目标、返回层级与完成结果。`MotionBinding` 可把触摸距离交给引擎，已有照片与播放器舞台负责识别手势。布局、业务内容和去哪个目标由宿主决定。

## 用量板块只取信息

板块可仅导入 `package:engine_usage/usage_information.dart`。宿主传入已解析的 `UsageInformation`。每次查看打开一个会话，可阅读 `state`，订阅 `changes`。状态包含授权、读取中标记、只读报告、通知与用于清空旧画面的修订号。

```dart
final session = information.openSession();
final subscription = session.changes.listen(render);
render(session.state);
await session.setForeground(true); // 页面可见，检查授权
// “前往系统设置”按钮调用 session.openSettings()。
// 用户授权后，只有“读取最近 7 天”按钮调用 session.refresh()。
// “清空结果”按钮调用 session.clear()。
```

页面失去前台或转场离开时调用 `setForeground(false)`。销毁时取消订阅并 `session.close()`。这些调用会使此前未返回的读取失效。成功且零时长的报告、权限拒绝、服务不可用分别呈现。报告中的分类和每项贡献由数据模块生成，功能板块按提供的类别、应用名与时长排版。仅在前台展示结果期间，模块每三秒核查一次授权。核查不会读取用量。一处会话发现授权撤回时，模块移除所有可见会话的报告。

增加同类数据源时实现 `UsagePlatformAdapter.hasAccess / openSettings / readRecent`，交给 `EngineUsageModule(adapter: …)`。适配器把每个包在本次窗口的总前台毫秒数作为一条 `AppUsage` 放进 `UsageSnapshot`。若查询中发现权限撤回，抛出 `UsageAccessDenied`。数据配套模块调用它，核实授权、处理旧请求、解释统计并发布 `UsageReport`。模拟适配器只装在测试中。Android 验收包使用 `AndroidUsageAdapter` 连接宿主 Kotlin 桥，通道可以在适配器构造时指定。其他业务领域可登记自己的信息接口和配套模块。

## v0.3 调用者迁移到共享能力

| v0.3 调用位置 | 现行改法 |
| --- | --- |
| 照片、卡片与播放器各持有会话，某些页面另行 push 路由 | 启动时取一次 `MotionTransitions`，把同一 flow 的 binding 传到各个舞台，常规页面挂在 `MotionPageLayer`。v0.3 的独立舞台接口保留，迁移同一组页面时让它们共用一个 flow。 |
| 用量页面自己收平台回包，再把快照交给分析器 | 将 `AndroidUsageAdapter` 传给数据配套模块；板块只从 `UsageInformation` 取会话、订阅、发意图。 |
| 页面负责复查授权与保存报告 | 前后台、路由离开和销毁事件通知会话，复查、失效和结果清理由数据配套模块执行。 |
| 正式宿主 | 在目标宿主验证 Flet 扩展的窗口范围、系统返回与原生桥。Python 只传业务意图和必要结果。 |

可运行的装配在 `example/lib/main.dart`，用量消费端在 `example/lib/usage_screen.dart`。源码根目录执行 `sh tool/verify.sh` 可复验。此次交付仍是独立验收壳。
