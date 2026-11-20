# 手机端维护地图

本文按当前源码梳理 JIMI 手机端，供接手的 AI 或开发者定位修改点。入口是 `jimitalk_phone.py`；四种外观共用 `MobileUI`、账号、聊天、搜索和持久化。名称含 `desktop` 的 `run_desktop_ai` 也是手机端的实际调用路径，不能凭名称删除。

### Oxygen 主页面动效与安全区（2026-11-20）

`jimi_oxygen._Scenes` 管理五个固定页面槽，支持 `direct_primary_motion` 的客户端复用 `JimiPrimaryPages`，由 Flutter 原生轨道绘制完整的左右滑动。聊天、搜索和我的保留控件；首页媒体与生活天气在滑出完成后释放。账号、主题、能力或功能开关变化会使场景失效，旧完成事件不能修改新场景。进入 Oxygen 时清除 Hydrogen 三页宿主的引用，避免其预构建器填入错误的搜索页。旧客户端使用端点驱动的整页位移动画，连续目标合并为一个待处理项。

Oxygen 的底栏外层保持 64px 宿主，内部以真实 50px 高度排布。`oxygen_dock.dart` 只在绘制阶段改变外框和垂直位置，不缩放文字；液态轨道始终保留。`NativeLiquidTabs.height/iconSize/expansion` 的默认值保留 Hydrogen 行为。联系人控件的 `edge_to_edge_pages` 默认关闭，Oxygen 开启后将左右内距放进各自页面，同时用 `srcOver` 合成高光，保留实时折射与弹性。

`oxygen_search.dart` 保持两个完整标题的控件身份与字号，连续移动、换色和换层，移动途中没有按宽度裁字。生活页复用 `JimiHeaderViewport` 预留状态栏高度，旧能力路径使用 `SafeArea`。以上原生展示改动需要新客户端 APK，源码检查和离线 Flutter 测试不代表旧安装包已更新，也不等于真机帧率验收。

## 从入口读起

| 阅读位置 | 负责什么 | 修改时必须保留 |
| --- | --- | --- |
| `jimitalk_phone.py` 顶部 `dispatch_if_active`、底部 `main` | 主入口先交给更新引导，再创建 UI、准备原生能力并挂载 | 更新引导必须在可替换 UI 模块导入前运行；不要在测试中直接启动生产入口 |
| `LocalStore` | 设置、按账号隔离的搜索历史、收藏、聊天 SQLite 缓存、媒体文件 | `FLET_APP_STORAGE_DATA` 为首选根目录；桌面回退目录是用户数据目录，不是仓库 |
| `ApiClient`、`MobileUI.call_api` | 同步 REST 接口与 UI 异步线程调度 | 协议/封禁门禁、请求身份快照、专用心跳通道 |
| `MobileUI.mount`、`mount_shell` | 登录页、启动账号检查、主界面及协议/公告/更新检查 | 挂载不是纯绘制，真实宿主会调度网络任务 |
| `show_primary`、`show_secondary`、`go_back`、`_after_secondary_pop` | 主页面保留、二级页面栈、返回和资源清理 | 保留草稿/列表位置，并在离开页面时停止属于该页面的原生操作 |
| `open_chat`、`load_chat_messages`、`send_chat_message` | 普通好友/群聊的缓存、增量同步和待发送状态 | `chat_epoch`、账号 scope、稳定 `client_message_id` 与失败重试 |
| `perform_normal_search`、`perform_ai_search`、`perform_ai_followup` | 目录搜索、AI 首问、AI 追问 | 各自请求代次、当前宿主、账号历史归属和额度约束 |

`MobileUI` 是业务协调器。主题模块提供布局与视觉适配，桥接模块将有限状态交给客户端；这些层不能创建第二份账号状态或绕过既有业务入口。

## 四种外观与兼容路径

ID 的定义在 `jimi_ui_picker.UI_VERSION_CHOICES`，不要将展示名称写回设置：

| 显示名 | 持久化 ID | 主要实现 |
| --- | --- | --- |
| 经典 | `legacy` | `jimitalk_phone.py` 的基础构造路径、`jimi_ui_components.py` |
| 简约 | `new` | `jimi_modern_ui.py`，当前无偏好/无效偏好的默认值 |
| 千禧年 | `millennium` | `jimi_millennium_ui.py`、`assets/backgrounds/` |
| 液态玻璃 | `liquid` | `jimi_liquid_ui.py`、原生玻璃扩展；有能力时主页面走 `jimi_compose_ui.py` |

共享调色板和皮肤加载从 `jimi_ui_tokens.py`、`jimi_ui_skins.py` 继续读。`modern_ui` 仅指 `new`，不是“所有非经典界面”。内部 `performance_mode` 与 `advanced_material_active` 也不同：后者同时要求液态主题及对应原生能力，不能仅凭保存的开关向旧客户端发送新控件。

`change_ui_version -> _switch_ui_version` 是一次带序号的切换：预留事务、预热能力、保存偏好、重建表现，失败恢复原设置，并保留 AI 上下文。不要通过 `logout` 或新建 `MobileUI` 来实现主题切换。

启动时，`_requested_ui_version` 保留磁盘上的选择；液态能力确认之前，当前 `ui_version` 临时使用兼容主题。探测失败会保留已保存的液态偏好。`prepare_page_motion` 可单独检查页面动画，原三种主题无需因此加载玻璃着色器。

`LIQUID_GLASS.md` 包含早期 Flutter 实现说明与历史验证；当前代码还包含 Android Compose 主页面。分析当前行为时，优先看 `_ensure_liquid_renderer` 返回的能力字段和 `compose_design.enabled`，不能把历史文档中的实现边界当作完整现状。

## Python → Flet → Dart → Android 的真实边界

两个自定义扩展由根 `pyproject.toml` 的 `[tool.flet.dev_packages]` 接入。下面所有 `extensions/` 路径都是维护源文件；`build/`、`.flet/` 等生成副本不能作为修复入口。

```text
jimitalk_phone.MobileUI
  ├─ 普通 Flet 控件/主题适配 → Flet 客户端控件树
  ├─ jimi_compose_ui.Controller → ComposePrimary (JimiComposePrimary)
  │    → jimi_liquid_glass/lib/src/extension.dart
  │    → compose_primary.dart / ComposePrimaryControl
  │    → PlatformViewLink + jimi/compose_primary/<viewId>
  │    → ComposePrimaryView.kt → JimiComposePrimary.kt
  └─ ChatComposer / BackgroundMessages / PrivateChat
       → JimiChatComposer 或 UpdateNative (JimiUpdateNative)
       → jimi_update_native/lib/src/extension.dart
       → chat_composer.dart 或 update_native.dart
       → 语音引擎 / Android 系统服务、原生 Activity
```

路径前缀：

- 液态扩展 Python：`extensions/jimi-liquid-glass/src/jimi_liquid_glass/controls.py`。
- 液态扩展 Dart：`extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass/lib/src/`。
- 液态 Android Compose：`extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass/android/src/androidMain/kotlin/com/jimi/liquidglass/`。
- 液态 Android 插件：同扩展的 `android/src/main/java/com/jimi/liquidglass/JimiLiquidGlassPlugin.java`。
- 系统服务 Python：`extensions/jimi-update-native/src/jimi_update_native/service.py`。
- 系统/输入扩展 Dart：`extensions/jimi-update-native/src/flutter/jimi_update_native/lib/src/`。
- 系统扩展 Android：同扩展的 `android/src/main/java/com/jimi/updatenative/`。

`JimiLiquidGlassPlugin` 注册 `jimi/compose_primary` 平台视图；当前 Compose 能力要求 Android API 33+ 且 Activity 存在。Python 还检查 `compose_primary == True` 与 `compose_protocol == 1`。最终是否启用取决于完整能力探测，不能只判断 Android 版本。没有 Compose 能力而玻璃可用时，仍有 Flutter 液态路径；玻璃不可用时保持兼容外观。普通预编译 `flet run` 客户端不自动获得这些项目自定义 Dart/Android 扩展。

Compose 当前接管的是 `chat/search/mine` 三个主页面及其导航表现，不是整个应用改写成 Kotlin。Python 保留业务回调目标，`Controller.mount` 将原 Flet 主页面作为 `legacy_content` 留在树中；Dart 的 `RetainedPrimaryProjection` 管理这个隐藏投影。不要把这棵树当作废代码删除。聊天详情、AI 二级页等仍由现有 Python/Flet 路由进入；浏览器/功能查看器另有原生入口。

`Controller.model` 生成展示快照，`action` 校验动作并解析当前 Python 数据中的联系人/结果后调用业务入口。模型不携带完整业务对象；Compose 头像使用 Python 下载完成的本地缓存路径，不能在 Kotlin 中另建一套带账号凭据的下载逻辑。

`_publish` 的 `revision` 记录传输变化，`content_revision` 只记录内容变化。支持 `compose_shell_model` 的客户端可单独传输 tab、安全区、焦点及确认序号，避免键盘和导航重建列表；完整快照仍用于 Android View 重建。改字段、控件名、事件名时，应一起核对 Python 控件声明、Dart 注册/序列化、Kotlin `PrimaryModelGate` 和测试，并维持旧 APK 的能力门禁。

应用外壳维护源在 `build_templates/flet-0.86.5/template/{{cookiecutter.out_dir}}/`。其中 `lib/native_runtime.dart` 用 `PythonBridge` 连接嵌入式 Python 与 Dart；进程复用时重连现有解释器。模板、扩展、shader 或 Android 权限改动需要新的原生客户端；Python 热更新不能补齐这些原生二进制能力。构建/发布必须另有用户授权。

全屏功能窗口的可信按钮与权限弹窗在 Android `FunctionChrome.kt`，颜色和弹窗参数由 `jimi_ui_tokens.dialog_tokens` 经 `Functions.open_function` 传入，和 `MobileUI.show_dialog` 使用同一组视觉参数。它不是 HTML 页面控件；不要为功能包增加模拟授权窗口，也不要让网页接管返回/分享/权限入口。修改 SDK 方法和功能运行规范后，同时更新根 `功能开发文档.txt`。这类原生修改需新版 APK，既有 SDK v1 功能包可继续使用。

功能窗口的生命周期只在返回、退出、分享、宿主撤销、账号切换或系统回收时结束。熄屏和切后台只让 `WebView` 暂停（`onStop` 调 `onPause`），不能再靠 `onStop -> closeSession()` 关会话，否则用户从锁屏回来会被退回搜索页；`_pump` 也要把桥接超时当作暂时无响应重试，而不是当成窗口已关闭。

功能入口图标框只有一个标准：**50×50、圆角 15，封面居中裁切铺满**。Compose（`FunctionsGrid.kt`）、Flutter（`functions_grid.dart`）、旧版 Python 网格和功能管理页缩略图必须使用同一组值；任何一处留 padding 或用 `Fit` 缩放，都会让不同功能的图标看起来大小不一。

## 生命周期、导航和异步结果归属

同一手机号重新登录、返回后重开同一房间、同一页面重建，都是不同生命周期；单看 ID 或 tab 会接受迟到结果。

| 标识/检查 | 保护范围 | 主要位置 |
| --- | --- | --- |
| `_cache_scope()` | 服务器地址与手机号派生的缓存命名空间 | 联系人、聊天缓存、媒体、历史、收藏 |
| `self.session is captured_session` | 同账号退出再登录后的会话对象 | `_ai_request_context`、`SearchAIComposer._current` |
| `chat_epoch` | 当前聊天页面/轮询生命周期 | `open_chat`、`chat_poll_loop`、返回收尾、`stop` |
| `_poll_generation` / `_heartbeat_generation` | 联系人轮询 / 心跳任务 | `contacts_poll_loop`、`heartbeat_loop` |
| `_normal_search_generation` / `ai_request_generation` | 普通搜索 / AI 请求 | 搜索结果回填、AI 取消与历史写入 |
| `_navigation_generation`、`_primary_request`、二级栈 entry 身份 | 导航目标与转场回调 | 主页面切换、二级页进入/返回 |
| `_ui_switch_serial` | 外观切换事务 | `_switch_ui_version` |
| Compose `generation` / `nav_ack` | 原生宿主实例 / 该宿主内的导航次序 | `Controller.current/action` |
| composer `session_key` | 原生输入器本次挂载或激活阶段 | `ChatComposer`、`SearchAIComposer` |
| 控件对象身份，如 `host is current_host` | 被替换控件不能继续接收结果 | 搜索、媒体、附件选择器和缓存加载 |

新增异步工作时，调用前快照业务身份，`await` 后核对该工作的 scope、代次及宿主；不能用其中任意一个检查替代全部。`call_api` 会给服务端调用建立独立请求客户端，冻结账号头，并把心跳与普通请求分到不同线程池；它不替调用方决定回填哪个控件。

`_handle_online_lifecycle` 的 HIDE/PAUSE 与连接断开的 `stop` 不同。前者停用输入器、调整可见性和后台收信、暂停相关展示能力；`stop` 额外推进任务代次、关闭线程池入口等。退出账号通过 `logout` 撤销密聊/后台授权并清空会话。不要用销毁所有状态代替暂停，也不要为了忽略过期 UI 回调而丢弃已排队的消息提交。

`show_primary` 保留各主页面的控件；`show_secondary` 维护 `_secondary_stack`，返回后由 `_after_secondary_pop` 清理该 kind 的输入器、浏览器、AI 状态等。新增二级页必须同时考虑进入、关闭、系统返回、重开、被覆盖、账号退出。Compose 导航的 `navigation_motion` 事件负责真正的动画结束交接，旧客户端还有超时兼容；不要添加 Python 逐帧循环。

## 聊天、后台收信、密聊、媒体与 AI

### 普通聊天

`open_chat` 固定房间/账号，先显示可用缓存，再由 `chat_poll_loop -> load_chat_messages` 拉取增量。`_load_chat_cache`、`_chat_cache_pending`、`_outgoing_records` 共同处理缓存读取与发送交叠；历史尾部刷新用于替换同 ID 的消息或 AI 占位，不应清空较早历史。`mark_chat_read_safely` 独立核对可见房间与消息游标。

`send_chat_message` 先生成稳定 `client_message_id`、显示待发消息，再调用服务端；确认和失败状态归原账号/原房间。`chat_epoch` 变更只意味着页面已换，不意味着网络请求撤销。重试要复用原消息 ID；媒体发送和分享也应沿用既有 outgoing 路径，避免重复消息或跨账号确认。

群 AI 有服务端托管与旧客户端兼容路径。普通消息先发送，响应中的托管状态决定后续处理，详见 `send_chat_message`、`_group_assistant_managed`；不能在改输入框时直接额外调用一次 AI。

### 输入框与附件

`jimi_chat_composer.NativeChatComposer` 的类型名是 `JimiChatComposer`，由 **jimi-update-native** 扩展注册，和 Compose 主界面扩展不同。原 Flet 文本框仍是草稿宿主。原生 `chat_composer.dart` 管手势、菜单、波形和输入生命周期，`voice_engine.dart` 管录音、本地识别及模型准备；Python 只接收完整动作，不接收音频流或动画帧。

`ChatComposer.prepare` 先探测能力，旧客户端继续兼容输入路径。每次 `build` 生成新的 `chat_epoch:serial`；`handle` 检查活动控件、session key、房间和功能开关。迟到语音事件只清理临时录音，不能投递给新房间。发送动作使用原生事件携带的最终文字，光标按 UTF-16 单元计算，不要换成 Python 字符个数。

输入框必须注册 `on_selection_change` 并记录选区，回调不主动 `update`。Flet 0.86.5 仅在注册此事件时跟踪客户端选区，否则父控件刷新会重新应用语音或 @ 插入留下的旧光标。原生识别写入控制器后还需调用原 `EditableText.onChanged`，让 Flet 同步文本缓存。带 `client_applied` 的 `text` 动作只作确认，Python 不再回写快照；旧客户端的文字动作仍可接收。用户移动光标、改变选区或中文输入法 composing 区间都会停止当前识别，迟到结果不能覆盖编辑。

聊天附件业务在 `jimi_chat_media.py`：选择、大小限制、本地待发副本、上传、下载、重试和打开；Android 的 `ChatAttachments.java` 负责文件/视频的只读打开。语音消息不再显示文件大小，也不再弹系统播放对话框：气泡内是播放/暂停、条形动画和可拖动的进度条，原生侧由 `ChatAudioPlayer.java` 播放、Python 每 300 毫秒轮询一次位置。长按语音消息的“转文字”复用同一个离线模型（`LocalVoiceTools`），结果写回该消息并随聊天缓存保存。成功发送与失败待发文件的清理规则不同，改清理逻辑同时核对 `jimi_storage_cleanup.py` 的保护机制。

离线语音模型在输入栏探测到原生能力后由 `ChatComposer.prepare` 在后台静默准备：构建时把 `model.int8.onnx` 与 `tokens.txt` 放进扩展的 `assets/voice_models/` 会直接安装，否则静默下载一次；两条路径都校验固定大小与 SHA-256，不再向用户弹下载确认框。

后台预热和输入栏可能创建指向同一模型目录的不同 `VoiceModelStore`。安装按目录排队，使用独立暂存目录，校验完成后再安装，SHA 校验复用独立 isolate；不要恢复成固定 `.bundled` 临时文件或仅实例内互斥，否则并发初始化会互相移走文件。

搜索与 AI 追问使用 `SearchAIComposer`，不自动获得普通聊天发送权限。照片/文档选择只登记本地描述，真正上传发生在 AI 请求链路；保留 Plus 与模型能力双重校验、当前输入框/登录对象检查。更多交互背景见 [CHAT_VOICE.md](../CHAT_VOICE.md)，以当前 `mode` 分支为准。

普通聊天的独立附件开关为 `chat_audio`（包括语音消息）、`chat_video` 和 `chat_files`。通用文件选择器选中视听文件时同时检查对应的两项权限。原生输入栏按照允许类型显示按钮，Python 在选择、上传、重试和提交时再次检查。语音转文字生成的是文字草稿，始终与发送录音的权限分开。

Oxygen 的搜索页通过 `OxygenSearch.build(search_body)` 嵌入原主题的搜索内容。`JimiOxygenSearch` 在 Flutter 中联动分页位置和叠字标题。能力探测沿用 `chat_composer_capabilities` revision 1，并读取可选的 `oxygen` 字段。旧壳使用 Flet 分页入口。按住转文字复用 `ChatComposer` 的本地引擎，松开后用户可编辑、发送。最近对话复用当前账号的 AI 搜索记录。`begin_share` 检查权限，`open_shared` 只放置待提问内容，用户点击发送后由 `_run_ai` 统一处理模型、Plus 和额度。动漫只引用片名，视频引用帖子简介，图片经 Plus 与模型检查后临时读取，完成后删除临时副本。转发会话对支持联网的模型打开本次联网请求。

小基米对话复用 `JimiFloatingChat` 的全高视口。原生分页通过 `float_assistant_header` 将标题叠在内容上方，搜索和最近对话沿用原来的顶部间距。额度提示、引用和输入栏悬浮在消息之上，运行时测量栏高，给首尾消息预留滚动距离。输入框增高时，列表仍占用完整视口。

语音气泡的播放按钮和波形进度位于同一个 32dp 高的内容行。波形条布局高度固定为 20dp，动画只改变 `scale`，不能恢复为每个采样周期修改 `height`，否则插值时会反复改变气泡高度。这里使用统一缩放数值，Flet 0.86.5 的单轴动画缩放会同时填写 Flutter 的 scale 与 scaleY，引发断言错误。滑动波形可以调整进度，媒体消息隐藏时间，文字消息保留时间。

### Hydrogen 与 Oxygen

在“我的”的常规设置和 JIMI Plus 之间切换版本。设备偏好 `edition` 缺省为 Hydrogen，主题仍由 `ui_version` 单独控制。Oxygen 的五栏顺序固定为生活、搜索、首页、聊天、我的。服务端关闭固定栏目时，保留导航位置并清空栏目内容。关闭 Oxygen 总开关时回到 Hydrogen，收到新的开关快照后重新判断。

`jimi_oxygen.py` 负责两种导航之间的切换和 Oxygen 收藏分类。Flutter 的 `OxygenDockView` 负责贴底与悬浮之间的动画，并在 220 毫秒的形变期间锁住底栏。三个 Hydrogen 导航索引不能用于此页面。普通聊天查看长图使用按宽度布局的纵向列表，密聊中的 `PrivatePhotoView` 只变换原生安全窗口中已有的图像。

`jimi_oxygen_feed.py` 维护当前账号的一页展示和有限的帖子缓存。离开首页时释放播放器和控件，切换账号或退出 Oxygen 时清理内存。图片、视频、番剧选集与帖子转发各有独立显示路径。点击模式按钮直接进入 Oxygen，公开首页、帖子搜索和详情读取支持匿名浏览。发布、互动、收藏和转发直接复用普通登录签发的凭据。凭据缺失或被拒绝时显示重新登录 JIMI 的提示，保留当前发布草稿。Android 的 `oxygen_grant` 桥通过 Keystore 加密 Oxygen 凭证，按服务端、账号和本次登录隔离，设置文件仅存登录作用域的随机标识。服务端的发布、身份校验与分页接口见 [服务端和远控文档](SERVER_REMOTE.md)。

主壳切换页签时 `leave_home` 保留最多 60 帖与当前页位置，`dispose` 失效账号内进行中的请求。发往聊天的卡片仅持有帖子 ID；Oxygen 凭证随请求单独发送，不进入待发送队列。仅 Plus 允许转发图片帖，发给小基米时使用受校验的相对媒体地址；番剧只传片名。

生活页通过 `jimi_weather.py` 显示地区、当前温度、今日温差、湿度和风速，沿用现有卡片与主题，界面不显示天气数据来源。入口受 `oxygen_life` 控制。首次点“开启定位天气”时说明位置用途，再请求 Android 的 `ACCESS_COARSE_LOCATION`。只在生活页获取一次位置，离开页面或应用进入后台时注销监听，用户拒绝后提供系统设置和重新获取入口。

定位链路为 Python `UpdateNative.weather_location` → Dart 同名方法 → `WeatherLocation.java`。有界前台定位最久 15 秒，系统权限确认等待最多 60 秒。系统地区名查询最多等待 1.8 秒，旧系统 Geocoder 最多占一条无排队线程。离页、宿主重建或引擎销毁都会取消本次请求并使迟到的结果失效。

天气直接使用开源项目 [wttr.in 的 JSON API](https://github.com/chubin/wttr.in)，主域名失败后只重试官方备用域名 `wttr.is`。请求仅携带四舍五入到两位小数的坐标，程序无须提供管理员联系方式或 API Key。网络读取有大小和超时限制，只保留一份 `weather_cache.json`，相同地区缓存 30 分钟，避免连续点击重复下载。服务是外部公共接口，部署后的中国移动网络可达性和真机定位需另行验证。缓存只包含粗略坐标和天气摘要，不保存定位轨迹或账号凭据。

首页左上角的搜索按标题、正文或作者分批查询本站帖子，复用 `/api/oxygen/feed` 的 `q` 参数和游标。独立开关为 `oxygen_feed_search`，底栏搜索继续打开原有综合搜索。切换查询、返回或切换账号后，旧请求不会打开详情或覆盖新结果。

普通视频从当前 JIMI 服务端的 `/api/oxygen/watch/<id>` 同源播放页加载。原生控件 `EmbeddedBrowser.feed_gestures` 仅用于首页当前可见的视频，将纵向拖动交给外层分页。

番剧从 `jimi_oxygen_anime.py` 打开。手机先向 JIMI 读取当前账号有权访问的推荐卡，用服务端返回的 Bangumi 条目 ID 决定播放入口。旧推荐缺少条目 ID 时，管理员可在原卡上补录。

集成 Animeko 的安卓壳声明私有 Activity 别名 `com.jimi.oxygen.animeko.FullAnimekoActivity`。手机在用户点番剧卡时探测该入口，用显式 Intent 打开同一包内的原版番剧页，只传公开条目 ID。选集、订阅、在线源、BT 选源和播放由 Animeko 接管。返回后回到原信息流。账号、聊天记录、JIMI 服务端地址和登录凭证均不进入 Intent。独立进程和目录用于避免运行时互相干扰，两者仍共享 Android 包及 UID。

番剧详情顶部的齿轮直达原版数据源设置，可启用线路和管理订阅。首次打开使用 Animeko 的默认配置；用户在另行安装的 Animeko 中添加过的订阅，需在此处另行配置。JIMI 服务端保存推荐卡，视频和 BT 分片由手机直接读取。

普通安卓壳走兼容选集页，由手机按 Bangumi 条目 ID 分页获取剧集。服务端提供的直连线路按 Bangumi 剧集 ID 精确匹配。即使 Bangumi 暂时无法连接，已配置直链的剧集也能打开。

选集后，`jimi_animeko.py` 根据 Animeko 订阅的声明式 `json-api` 规则查找播放地址。片源订阅按钮可更换公开 HTTPS 订阅，留空恢复默认。当直连查询无结果或失败，或用户点「查找网页线路」时，`jimi_animeko_web.py` 会解析支持的静态 `web-selector` 规则。线路列表标明使用 JIMI 内置播放器或片源网页播放器。打开某条线路需要用户点选。元数据和播放请求均由手机发出，JIMI 的账号凭证只发往自己的服务端。

安卓壳通过 `LiquidCapability.motion_capabilities()["anime_player"]` 声明原生播放能力，`open_anime_player(url, title, referer)` 启动应用内的 `AnimePlayerActivity`。该 Activity 使用 OpenAni MediaMP 的 Android ExoPlayer 后端处理直链，停止时释放解码器并保留当前播放位置。新增原生能力需要更新安卓安装包。此接入支持上述订阅格式与 HTTPS 流；Animeko 的 BT、弹幕及 Bangumi 账号进度同步不属于此播放模块。[Animeko](https://github.com/open-ani/animeko) · [MediaMP](https://github.com/open-ani/mediamp)

### 开屏等待内容

Android 在 Python 就绪前由受控壳的 `lib/jimi_boot_screen.dart` 显示纯色底、JIMI 字样与加载状态，`main.dart::_BootOverlay` 沿用既有 ready 移除和错误回退。开屏不放宣传语、功能标签或另外设计的图标；无自建背景动画、定时器和状态监听，系统减少动态效果时用静态等待标记。Python 入口在日志与原生能力准备前挂载 `MobileUI.build_startup_screen()`，账号检查阶段也复用同一视觉。该画面没有网络请求、用户数据、额外延时或假进度，账号门禁、更新确认和首次欢迎视频的触发条件保持原有实现。

### 后台收信与临时密聊

`jimi_background_messages.BackgroundMessages` 将当前账号、授权、前后台可见性和当前会话交给 `UpdateNative`，原生实现从 `BackgroundMessages.java`、`BackgroundMessageService.java` 继续读。`schedule` 合并变更，revision/锁追到最新目标；通知点击由 `consume_click` 校验再进入房间。服务端 inbox 在 `jimi_background_inbox.py`，属于独立服务端边界，不能在 UI 修改中顺手改协议或通知权限策略。

`jimi_private_chat_ui.PrivateChat` 只同步已检查的账号、好友和授权，打开 Android 临时密聊。原生入口是 `PrivateChatHost.java` / `PrivateChatActivity.java`，中继端在 `jimi_private_relay.py`。密聊内容、会话密钥和验证信息不经普通 Python 聊天桥，也不写普通聊天历史；不要为了复用消息列表而合并两条通路。离线 UI 测试不能代替密聊协议或真机验证。

密聊缩略图在原 Activity 内打开 `PrivatePhotoView`，复用当条消息解码的内存位图；双击将图像宽度对齐到可视区域，单指拖动可阅读长图。查看层沿用活动的防截屏标志和水印，退出预览或会话时解除引用。

密聊打开时先显示共享弹窗的准备状态，允许在原生邀请交接前取消；取消只撤销本次意图，不清除登录授权。同步目标后直接等待同一配置任务，不再额外排队一次 `sync`。交接前关闭本请求的等待弹窗，之后退出由受 `FLAG_SECURE` 保护的原生窗口接管。原生首帧和等待阶段显示小加载环与真实连接步骤，轻量入场动画不会延后发送门禁；重复状态先完成安全校验，再决定是否需要重建画面。

`PrivateChatRelay.Session` 仅在用户发起或同意本次密聊时，通过现有线程池并行准备该会话的临时 TLS 身份和邀请请求；不得跨会话复用身份。退出取消准备任务，密码库若忽略中断、迟到返回，仍立即关闭该身份。密文发送完成可唤醒接收退避，空闲时仍有界等待；TLS、账号绑定、安全码核对和双方确认完成前禁止收发正文的规则保持。

### AI 请求

`perform_ai_search/perform_ai_followup -> call_api(_run_ai) -> _ai_request_context/_run_ai -> run_desktop_ai` 是当前入口链。配置验证/服务商适配在 `jimi_ai.py`，附件处理在 `jimi_ai_attachments.py`。服务端发布配置与手机直连服务商推理是不同链路；不要把画面上的模型选择当成另一份可绕过额度的请求入口。

请求提交前固定账号、模型和配置快照，线程开始执行时再检查登录及额度；限额调用先预约，取得非空有效回答后提交，最终释放预约。UI 结果和历史写入另受 `ai_request_generation` 与账号 scope 保护。附件在上传前还需再次校验 Plus 和模型能力；UI 隐藏附件按钮不能代替请求侧校验。

## 安全修改与验证入口

### 应用内悬浮球

`jimi_floating_ball.FloatingShortcuts` 在四种主题的外观页提供“悬浮球”入口，默认关闭。开关与最多六个快捷入口保存在原有设置中，Hydrogen 缺省使用聊天、搜索和我的，Oxygen 缺省使用五个主导航入口。切换模式时保存自选列表，只展示该模式可以使用的目标。原有“外观”远程总开关同时控制悬浮球，快捷页面仍通过各自业务入口的门禁。

`FloatingBall` 仅在原生能力 `floating_ball` 为真时挂入 `page.overlay`，根 `OverlayEntry` 独立于场景树。点按发送 `return_home`，回到 Oxygen 首页或 Hydrogen 默认的聊天页。长按展开四分之一圆，手指保持按住并拖到目标，松手时才发送快捷入口动作；拖到加号可打开管理页，松手在空处则收起。跳转前走现有二级页面清理。主球贴近右下角，主页面避开底栏，聊天、AI 和网页详情为底部操作预留空间，简单详情降低位置。Oxygen 首页的右侧按钮给主球留出纵向空位，输入法打开时暂时收起主球。登出、连接结束、完全封禁和协议确认期间移除悬浮球，主题刷新复用现有控件。

应用内另一个 Android Activity 的窗口由液态扩展的 `FloatingBallWindows` 添加装饰层，采用应用生命周期回调，沿用该 Activity 的退出清理。没有跨应用悬浮窗权限。Animeko 独立进程只共享无备份目录中的快捷入口设置和短期目标标识，动作回到主 Activity 后重新检查登录、开关和目标。每个窗口卸载时取消手势计时和动画，Flutter 卸载时释放根 OverlayEntry 和监听器。这些原生能力需要重新生成客户端 APK。

开始前读根 `AGENTS.md`，检查 `git status`，使用任务分支并保留用户改动。此文不授权构建 APK、安装客户端、访问生产账号/聊天服务器/付费 AI。备份只能放 `D:\JIMI备份` 或用户批准的非 C 盘位置；不要提交运行数据库、凭据、构建输出、模型或虚拟环境。

| 要修改什么 | 先看哪里 | 现有回归测试 |
| --- | --- | --- |
| 文案、卡片、颜色、主题选择 | `jimi_ui_components.py`、对应主题模块、`jimi_ui_picker.py` | `test_ui_versions.py`、`test_millennium_ui.py`、`test_ui_components.py`、`test_ui_skin_runtime.py`、`test_theme_edge_cleanup.py` |
| 主页面/二级页切换、键盘与焦点 | `show_primary/show_secondary/_after_secondary_pop`、Dart `scene_stack.dart` | `test_navigation_motion.py`、`test_native_scene_motion.py`、`test_detail_focus_refresh.py`、`test_primary_navigation_latency.py` |
| Compose 字段/动作/保留页面 | `jimi_compose_ui.py`、`controls.py`、Dart/Kotlin 上述链路 | `test_compose_primary.py`、`test_compose_build_config.py`、原生 `compose_primary_test.dart`、`PrimaryModelGateTest.kt`、`RetainedPrimaryPagesTest.kt` |
| 语音、草稿、附件 | `jimi_chat_composer.py`、`jimi_chat_media.py` | `test_chat_composer_bridge.py`、`test_chat_media.py`、`test_ai_search_composer.py`、原生 `chat_composer_test.dart`、`voice_engine_test.dart` |
| 消息缓存、头像、待发状态 | `LocalStore`、聊天缓存/发送函数、`jimi_performance.py` | `test_chat_preview.py`、`test_chat_history_budget.py`、`test_performance_mode.py`、`test_liquid_chat_mount.py` |
| 后台、密聊入口 | `jimi_background_messages.py`、`jimi_private_chat_ui.py` | `test_background_messages_ui.py`、`test_private_chat_ui.py`；服务端另有 `test_background_inbox.py`、`test_private_relay.py` |
| AI 展示或输入器 | AI 业务入口与 `SearchAIComposer` | `test_ai_provider_mobile.py`、`test_ai_model_preferences.py`、`test_ai_search_composer.py`、`test_ai_attachments.py` |
| 能力回退/高刷请求 | `_ensure_liquid_renderer`、`jimi_performance.py`、原生能力服务 | `test_liquid_capability_recovery.py`、`test_native_performance_mode.py`、`test_liquid_frame_metrics.py` |

测试路径均相对 `tests/`；Dart 测试在各扩展 `test/`，Compose Kotlin 测试在液态扩展 `android/src/androidUnitTest/kotlin/com/jimi/liquidglass/`。这是定位索引，不表示每次文档改动都要运行所有原生工具链。

常见改法：

1. **只改外观**：沿既有主题构造器修改颜色、尺寸或布局，复用原回调；同时检查四种 ID、主题持久化、切换前后账号及草稿。不要从显示层改变账号、AI、网络、审核、更新或服务端行为。
2. **增加原生展示字段**：从 `Controller.model` 起逐端核对 Python/Dart/Kotlin 协议；区分内容与 shell 字段，补充旧客户端能力未就绪、View 重建和迟到动作的回归场景。
3. **增加二级页面或输入动作**：先复用现有业务入口和功能门禁，再明确 kind、焦点与 `_after_secondary_pop` 的收尾；用返回、切房间、切账号以及后台后恢复的事件验证归属。
4. **处理异步故障**：先确认请求快照与回填条件，再检查缓存/待发状态；不要通过移除 scope、epoch、generation 检查来让旧回调“恢复工作”。

离线 UI 测试优先复用 `tests/test_ui_versions.py` 的 `FakePage` 和 `tests/test_liquid_contacts.py` 的夹具：使用真实 Flet 控件、惰性的 `run_task`、临时存储和被阻断的 HTTP/socket。不要直接运行 `main` 作为视觉测试，它会读真实设置并启动账号/更新等检查。可按改动运行：

```powershell
Set-Location 'D:\ai code'
python -X utf8 -m py_compile jimitalk_phone.py jimi_chat_composer.py jimi_compose_ui.py
python -X utf8 -W error::RuntimeWarning -m unittest discover -s tests -p 'test_ui_versions.py' -q
python -X utf8 -W error::RuntimeWarning -m unittest discover -s tests -p 'test_compose_primary.py' -q
python -X utf8 -W error::RuntimeWarning -m unittest discover -s tests -p 'test_chat_composer_bridge.py' -q
```

仅补注释时，可将修改前后 `ast.parse` 的 `ast.dump(..., include_attributes=False)` 比较，证明未改变可执行语法；仍需运行相关离线 UI 检查。注释之外不要顺手格式化业务代码、替换字符串或迁移设置。

原生扩展测试需项目匹配的 Flutter/Android 环境，普通 Python 测试无法证明着色器像素、实际麦克风、输入法、后台系统调度或 GPU 性能。`LiquidRefreshBudget` / `RefreshPreference.java` 只请求当前窗口支持的刷新偏好，系统仍可拒绝；离线以 120Hz 步长验证动画不等于真机稳定 120fps。当前交接文档不作真机 120Hz 已验收的声明。
