# JIMI · Wired 引擎

[返回 JIMI](../../README.md) · [20 个模块](packages/) · [查看历史](https://github.com/wsn1746130948-del/JIMI/commits/history/wired-engine)

Wired 是 JIMI 项目中的 Dart 和 Flutter 模块库。开发者可以用一个纯 Dart 核心管理模块的启动、依赖和卸载，也可以只选需要的功能。举例来说，JIMI 的[转场适配器](../../extensions/jimi-wired/)只引用核心与动效两个包，让页面移动和玻璃折射跟随同一段进度。

**A modular Dart and Flutter toolkit for JIMI.** Start with [the minimal host](custom_host/README.md), try the [glass controls](consumer/README.md), or explore the [Android example](example/). The core manages dependencies and lifecycle. Other packages add motion, media, storage, networking and 3D interaction as needed.

### 最小示例

在本目录下安装依赖并运行测试，无需账号或连接 JIMI 服务端。

```sh
cd custom_host
flutter pub get
flutter test --no-pub
```

### 引擎基线 v0.13.0+24 与后续改动

**源码可靠性复查**　已补齐折返后的帧末通知、并行动画限制、任务截止时间、媒体和存储故障处理以及可选的 Android 换网监听。详见[复查结果与宿主接入注意事项](docs/可靠性复查.md)。正式 JIMI 和旧 APK 均未迁移。

**源码新增 · 按需装配**　主模块可以在运行中接入和卸载已编译的配套模块。任务调度、网络、数据库、缓存、性能自适应各自独立。需要协同时可再装配资源加载模块。参见 [JIMI 需求与模块接入](docs/模块装配与JIMI对照.md)。独立验收程序在「引擎手册」的速度表入口提供本地检查。未更新旧安装包。

**源码新增 · 本地媒体**　[engine_media 接入与测试](packages/engine_media/README.md)提供音频队列、LRC/SRT、跨功能打断和视频延迟加载。Android 验收宿主已接入用户选取的本地音频。原 v0.13.0+24 安装包和历史证据未更新。

「wired」的名字灵感来自《玲音》（Serial Experiments Lain）中的 Wired。引擎名统一使用小写。

独立验收 App「wired」展示一个主模块怎样装配配套模块，让功能板块通过公开接口使用本地加密区、附近互联、动画、3D 与本机用量信息。启动时选定实现。正式 Jimi 尚未接入。玻璃由本引擎在 Flutter 场景内渲染，作用域限于宿主提供的背景和控件，不改变 Android 系统界面。源码包含独立 Flutter 验收宿主、玻璃控件消费端和只使用主模块的自定义宿主示例。

| 工程 | 职责 |
| --- | --- |
| `packages/engine_core/` | 唯一主模块，纯 Dart。登记配套模块、检查版本与依赖、管理生命周期、按类型查找服务。 |
| [engine_scheduler](packages/engine_scheduler/README.md) | 有界任务队列、优先级、同键替换、分组取消及独立 isolate 计算。 |
| [engine_network](packages/engine_network/README.md) | 许可来源上的 JSON、流式数据、SSE、附件、取消和备用线路。 |
| [engine_network_android](packages/engine_network_android/README.md) | 可选的默认网络切换通知，由联网宿主主动安装并提供所需权限。 |
| [engine_database](packages/engine_database/README.md) | Android SQLite 非敏感记录、事务、修订保护和游标分页。 |
| [engine_cache](packages/engine_cache/README.md) | 有上限的内存和可选文件缓存、作用域、过期和并发合并。 |
| [engine_adaptive](packages/engine_adaptive/README.md) | 动态帧预算、前后台和内存压力，按需启用 Flutter 观察器。 |
| [engine_resources](packages/engine_resources/README.md) | 可选的资源加载服务，协调调度、网络、缓存和性能预算。 |
| [engine_vault](packages/engine_vault/README.md) | 加密存储配套模块，按账号管理自动登录、私聊、群聊、会话和密钥记录。 |
| [engine_vault_android](packages/engine_vault_android/README.md) | Android 平台适配器及 Kotlin 原生存储代码，密钥来自 Android Keystore。 |
| `packages/engine_motion/` | 动画配套模块。管理转场意图、进度、取消、接管与完成通知，绘制共享元素和玻璃。 |
| [engine_media](packages/engine_media/README.md) | 纯 Dart 媒体配套模块。管理播放、可见性、音频打断、同步文字与稳定选中后的资源加载。 |
| [engine_media_android](packages/engine_media_android/README.md) | 使用系统文档选择器和 MediaPlayer 打开本地音频，处理焦点、耳机拔出和后台暂停。 |
| [engine_interop](packages/engine_interop/README.md) | 互联配套模块，纯 Dart。前台限时会话、发现、能力协商和按通道分发短信令。 |
| [engine_interop_android](packages/engine_interop_android/README.md) | Flutter 与 Android 低功耗蓝牙桥之间的适配器。 |
| [engine_performance](packages/engine_performance/README.md) | 两个独立配套模块，分别提供物理、行为服务。 |
| [engine_character](packages/engine_character/README.md) | 角色配套模块，提供视口、命令和生命周期。 |
| `packages/engine_3d/` | AvatarModule 负责动态角色蒙皮、触摸命中和 GPU 适配。ModelModule 处理静态网格、UV 贴图、透视、遮挡、光照、线框以及相机交互。 |
| `packages/engine_usage/` | 数据配套模块，纯 Dart。管理授权状态、手动采集、规范化、分类汇总及内存结果。 |
| `packages/engine_usage_android/` | 数据配套模块的 Flutter 平台适配器，连接 Android 本地用量桥。 |
| `example/` | 装配入口、照片／播放器／用量等功能板块，以及接通系统服务的 Android 宿主。 |
| [custom_host/](custom_host/README.md) | 只依赖主模块的独立消费端示例，界面、导航和动效完全由应用实现。 |
| `consumer/` | 只依赖玻璃公开入口的独立 Flutter 程序。 |
| `evidence/v0.13.0/` | 本次测试与安装包校验记录。阅读范围见[验证报告](docs/验证.md)。 |

## 先试角色互动

底栏「3D」→「角色互动」。点手臂让人物挥手，点头部让他歪头。单指拖动可让头跟着手指转，双指操作相机。先点「微笑」，再点「挥手」，中途点「摇头」检查动作接管。系统减少动效时切换为静态动作。

静态查看器和交互舞台共用海岸机器人的网格。机器人和灯光调色板在 [robot.dart](example/lib/robot.dart) 中生成。详见[渲染接口](docs/gpu24.md)和[关节绑定](docs/portrait_rig.md)。

## 自定义 UI 和动效

打开底栏「相册」。先点开「极光之夜」，返回后分别切换「自定义 UI」和「自定义动效」，再打开同一张照片。两项独立生效，来回切换无需重启引擎。照片随应用附带，不需要访问手机相册。

| 自定义 UI | 自定义动效 | 看到的内容 |
| --- | --- | --- |
| 关 | 关 | 原有拼图、玻璃按钮和从缩略图展开的转场 |
| 开 | 关 | 摄影目录、说明、上一张与下一张按钮，沿用原转场 |
| 关 | 开 | 原有拼图与玻璃控件，照片带透视翻起后铺满屏幕 |
| 开 | 开 | 摄影目录和全屏工具栏，照片翻起后展开，下拉可反向或取消 |

[历史验收记录](docs/验证.md)描述早期设备和私有示例的测试环境。公开示例使用独立的几何模型，原始人像、网格和设备记录均未包含。

## 先试自动登录和本地加密

首页点锁图标进入「本地加密区」。点「模拟登录」，成功后自动保存随机口令。结束应用进程再打开，回到锁图标查看是否自动登录。点「退出模拟账号」会清掉登录资料。另一项「运行本机自检」使用两个隔离测试账号，检查账号间与资料间的隔离，完成后自动清理自检数据。无需输入真实密码。使用前请阅读[加密区接入与恢复](docs/加密区接入.md)和[应用内的认证示例](packages/engine_motion/doc/manual/vault.md)。

主模块仍只管理登记和生命周期。加密区可在完全自定义宿主单独注册。正式 Jimi 仍需接通认证、聊天记录、密钥轮换和迁移路径。

## 开发者怎样编写自己的界面和动效

开关只放在验收壳内。开发者把自己的 Flutter 组件和动画函数传给公开接口即可。业务层保留数据和操作，应用可以选择以下任意接入范围。

- **整个应用**　只需要主模块和选定的服务时，使用 `WiredHost<Widget>.custom`。根组件、路由、手势与逐帧时钟全部交给应用。可运行 `cd example` 和 `flutter run -t lib/custom_main.dart` 启动[完整独立相册](example/lib/independent_app.dart)。它与默认入口共用[同一批照片](example/lib/gallery_data.dart)。[独立工程](custom_host/README.md)展示了如何从依赖树中完全移除动画包。
- **普通功能板块**　给 `MotionPageLayer.builder` 传入自写页面，给 `transitionBuilder` 传入自写转场。两者可以独立更换。用 `WiredStyle` 配置控件、局部动效和页面转场。也可以直接用自己的 Flutter 组件和动画，不挂载这些组件。
- **相册**　从 `package:engine_motion/photos.dart` 引入 `PhotoViewerStage`。更换 `catalogBuilder`、`PhotoCatalog.thumbnail` 的 `builder` 和 `controlsBuilder` 可以改目录、缩略图及全屏工具栏。提供 `transitionBuilder` 可以重写开合轨迹。省略相应参数即可保留内置实现。可对照[调用位置](example/lib/gallery.dart)、[应用实现](example/lib/album_design.dart)及[另一个独立调用方](packages/engine_motion/test/photo_presentation_test.dart)。

[引擎内置开发说明及三段可复验代码](packages/engine_motion/doc/manual/design.md)。这次更新保留了上版的主模块、加密区和互联模块。接入正式 Jimi 仍需在宿主中绑定服务与实际页面。

## 引擎内置手册

在验收 App 的底栏点「手册」或在首页点「文档」可离线搜索正文和代码，点章节展开，用复制键取出示例。手册来自 `packages/engine_motion/doc/manual/`，其他 Flutter 宿主通过 `package:engine_motion/manual.dart` 中的 `EngineManualLibrary.load()` 读取同一份资源。阅读无需用量权限。

| 快速上手 | 组件与转场 | 装配与维护 |
| --- | --- | --- |
| [开始使用](packages/engine_motion/doc/manual/start.md) | [按钮融合与分裂](packages/engine_motion/doc/manual/fusion.md) | [主模块与装配](packages/engine_motion/doc/manual/core.md) |
| [用量与授权](packages/engine_motion/doc/manual/usage.md) | [玻璃控件与背景](packages/engine_motion/doc/manual/glass.md) | [扩展与迁移](packages/engine_motion/doc/manual/extend.md) |
| [常见问题](packages/engine_motion/doc/manual/troubleshooting.md) | [转场与返回](packages/engine_motion/doc/manual/motion.md) | [安装与隐私](docs/安装与隐私.md) |
| [本地加密区](packages/engine_motion/doc/manual/vault.md) | [附近互联](packages/engine_motion/doc/manual/interop.md) | [加密区接入](docs/加密区接入.md) |
| [滑动底栏与相册](packages/engine_motion/doc/manual/tabs.md) | [3D 模型与交互](packages/engine_motion/doc/manual/model.md) | [3D 配套模块](packages/engine_3d/README.md) |

## Android 兼容性

引擎与独立验收应用统一使用小写名称「wired」。这版沿用测试壳原有的包名、测试签名和 Dart 导入路径。覆盖升级只更新测试壳，正式 Jimi 不受影响。

在「设置 → 关于手机」查看 Android 版本。MIX 2 等设备以本机实际系统和蓝牙硬件为准，无需 root。Android 8–11 可使用本地功能和单机演练。Android 12 及以上可试双机附近互联，需要两台设备都支持同时广播、扫描和 GATT 服务。应用无需联网或定位权限。

## 互联与性能

- 首页点「附近」可选择双机互联或明确标注的单机演练。双机都点「开启 10 分钟」，允许附近设备。双方连续发现后会出现卡片。核对代号，手动发申请，另一端点同意。回到应用内其他页面仍可提示。退到后台或点「停止并清空」即结束。单机演练不使用蓝牙，模拟对方接受。
- [互联与附近发现](packages/engine_motion/doc/manual/interop.md)包含第二通道接入示例。测试版只建立本次临时关系，不读取 Jimi 的好友列表。无定位或联网权限。广播内容可被观察、模仿，不应传递私密数据。
- 动画仅在宿主需要的阶段更新页面，保留局部逐帧动效。三维空间树预处理移至工作 isolate，旋转时减少重复计算。测试范围见[验证报告](docs/验证.md)。

## 手机上体验

在支持 arm64 的 Android 8.0 或更高版本手机安装本版测试 APK。已安装同包名、同签名的旧版（含 v0.9.0、v0.10.0、v0.10.1、v0.10.2、v0.11.0、v0.11.1 和 v0.12.0）时可直接更新。包名 `dev.example.engine_acceptance`，版本 `0.13.0`，版本码 `24`。详细步骤见[安装、授权与清除](docs/安装与隐私.md)。

并行试验版 v0.5 的包名为 `dev.example.engine_acceptance.glasslab`，该版本使用独立测试证书。v0.13.0 沿用 v0.7、v0.8 的包名和签名，能够与该并行版共存。两份应用的 Android 授权彼此独立。

- **底栏**　按住已选项左右拖，松手吸附，点按可直接切换。导航和详情共享一个转场状态源。进入沉浸详情时收起底栏。
- **相册**　10 张内置照片可从缩略图展开，左右划、胶片换图、双击或双指缩放。原倍率下短暂下拉后松开可取消返回。
- **3D**　「海岸机器人」默认显示笑脸近景。点「严肃」查看另一种表情，点「笑脸」切回。单指拖到侧面，双指放大后再切换，两种表情会沿用同一视角和倍率。双击复位当前镜头。五个工具键依次切换全身与近景、切换线框、缩小、放大、复位。复位键重置两个镜头并关闭线框，保留当前表情。
- **玩具箱**　甩出旅行票、拖动潮汐镜、展开扇形调色盘切换天色。
- **融合与分裂**　从首页「文档」或「本机用量」按钮向外拖，再向内合拢。首页的两个入口一直可以单独使用。打开「玻璃融合」，轻点或横拖「分开」，轻点箭头换背景，向内拖回或点「合并」即收成一个可点的胶囊按钮。
- **玻璃工作台**　从「玻璃融合」点右上角「工作台」。按住计数按钮，检查文字和玻璃一起下沉。向左拖星形手柄使它吸附，再向右分开。打开「材质细节」切换底纹，返回时工作台保留上一次计数和吸附状态。
- **等高线与照片**　轻点进入，展开过程中按返回，标题或原图会从当前位置收回。照片支持从左边缘拖动，短拖松手可以取消。
- **播放器与歌词**　源码版点迷你栏展开，按播放选择本地音频，点添加按钮连续选入文件。进入「歌词」导入带时间的 LRC 或 SRT，点行可跳转。未选曲时保留原动效示例。退出进程后需重新选择文件。
- **玻璃融合页的滑轨**　按住并拖动控件，观察局部高光、折射和回弹。照片、封面与正文保留清晰前景。
- **本机用量**　打开页面先看用途和授权状态。主动授权后还需手动读取。结果可以追溯到应用及前台用时，清空或撤权后结果移除。所有动画均可在未授权时体验。

## 从源码启动

进入 `wired/engine/`。开发环境使用 Flutter 3.44.8、Dart 3.12.2、JDK 21 和 Android SDK 37。请保持相邻模块的相对位置。

```sh
cd example
flutter pub get
flutter devices
flutter run --release -d <设备ID> -t lib/main.dart
```

只运行[双按钮示例](consumer/lib/fusion.dart)时，从根目录执行以下命令。它与内置手册中的 Dart 示例逐字比对，并独立验证按钮开合。另有[移动背景测试](consumer/README.md)。

```sh
cd consumer
flutter pub get
flutter run --release -t lib/fusion.dart
```

构建手机包请在 `example/` 执行以下命令。自行重建会使用本机测试证书，Android 原地更新要求同一签名。

```sh
flutter build apk --release --target-platform android-arm64
adb -s <设备ID> install -r build/app/outputs/flutter-apk/app-release.apk
```

根目录执行 `sh tool/verify.sh` 运行静态检查和测试，包含从十四章内置手册提取并运行十五段 Dart 示例。若只复验手册，可在 `example/` 中执行 `flutter pub get`、`dart tool/verify_manual.dart`。请先核对本地示例代码来源。要审计 arm64 安装包，将 Android SDK 的 `apksigner`、`apkanalyzer`、`zipalign` 加入 PATH，然后运行 `python3 tool/verify_apk.py --arm64-only <APK>`。

[公开 API 与版本迁移](docs/API与迁移.md) · [架构与生命周期](docs/架构.md) · [交给本地 Codex 的 Jimi/Flet 接入步骤](docs/接入指南.md) · [玻璃控件接入](docs/玻璃控件接入.md) · [自绘控件覆盖](docs/控件覆盖.md)

## 模型替换与导出

人像渲染可通过 `Mesh(lighting: MeshLighting.portrait, ...)` 启用。模型转动时，暖色主光、冷色环境光和轮廓亮度随可见表面的方向变化。几何遮蔽用于估算下巴、领口等部位的阴影。

[示例网格](example/lib/robot.dart)用 `robotMesh` 和 `seriousRobotMesh` 表示两个状态。二者共用相机参数与拓扑，控件可以切换表情并保留当前视角。

3D 包依赖 Flutter、vector_math 和主模块。新宿主可直接换用自有模型和素材，纯色三角面、UV 贴图可以共用一个模型。贴图由宿主加载和释放，参数与生命周期见 [3D 配套模块](packages/engine_3d/README.md)。

导出工具沿用早期的文件名，实际读取公开机器人的几何与内置 PNG 调色板，无需提供人像。

在 `example/` 执行 `flutter pub get` 后，回到根目录运行 `python3 tool/export_portrait.py --out exports`。脚本分别导出笑脸与严肃两份二进制 glTF 文件，并生成一个离线 HTML。浏览器需允许运行本地 JavaScript。打开 HTML 可切换表情、旋转、缩放、切换近景与全身及复位。手机首选 APK，Android 运行时直接使用 Dart 网格。

[相册图源与交互参考](docs/图片来源.md)中列出九张内置照片。第十张为 NASA / Bill Anders 的《Earthrise》，1968 年 12 月 24 日摄，随包离线提供。[NASA 资料](https://science.nasa.gov/resource/earthrise/) · [原图说明](https://commons.wikimedia.org/wiki/File:NASA-Apollo8-Dec24-Earthrise.jpg)

加密区的 JVM 加密、篡改与隔离测试在项目根目录执行 `bash example/tool/verify_vault_jvm.sh`，使用 JDK 17 以上和 Kotlin 2.2 以上。
