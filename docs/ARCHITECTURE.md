# 项目结构与修改地图

先读 [根目录说明](../README.md) 和 [仓库约束](../CONTRIBUTING.md)。需要沿一个操作从界面追到存储或原生实现时，使用[按任务读源码](SOURCE_GUIDE.md)。以下描述仓库中可定位的实现，实际部署情况另行确认。

## Wired 源码位置

[Wired 引擎](../wired/engine/)和 [Wired Ultra](../wired/ultra/)归属 JIMI，分别有独立的依赖清单、示例和检查方法。引擎包含可组合的 Dart 与 Flutter 包。[开发适配器](../extensions/jimi-wired/)和 Ultra 都通过相对路径引用核心与动效包。发布普通手机版不会启动 Ultra 或改变系统桌面。

## 1. 系统关系

```mermaid
flowchart TD
    Phone[JIMI 安卓客户端 / jimitalk_phone.py] --> API[Windows 服务端 / 123.py / Flask]
    Desktop[JIMI Refresh / PySide6] --> API
    Desktop --> Companion[Windows Animeko 配套进程]
    Phone --> Reco[端侧推荐 / jimi_reco_mobile + jimi_reco]
    API --> Speech[管理员启用的云端朗读服务]
    Phone --> Provider[管理员配置的 AI 服务商]
    Phone --> Native[本地 Dart / Android 原生扩展]
    Remote[安卓远程控制 / jimi_remote_control.py] --> Secure[加密管理通道 / jimi_remote_transport.py]
    Secure --> Admin[管理接口与动作 / jimi_remote_admin.py + jimi_remote_actions.py]
    Admin --> API
    API --> Data[服务端本地数据库与文件]
    API --> Release[签名更新 / 功能包目录]
    Release --> Phone
    Native --> Relay[临时密聊中继 / jimi_private_relay.py]
    Relay --> Peer[另一台手机的原生密聊窗口]
```

- 普通聊天、联系人、账号等业务通过服务端；手机 AI 推理可以按已同步配置直连 AI 服务商。群助手还有独立的服务端调度，不能把所有 AI 调用都当成同一路径。
- 手机主控制器不承担逐帧原生手势。Python 更新业务状态，Dart/Android 负责原生控件、键盘、浏览器、语音、密聊窗口等。
- 管理端与普通用户端共用部分地址/协议模块，但身份、动作入口和权限边界不同。
- 普通聊天历史与临时密聊是两条独立路径。密聊正文、图片、临时密钥不能进入普通缓存、搜索、反馈日志或扩展 SDK。
- 安卓「加密群」另外使用 `jimi_secure_groups_ui.py`、`SecureGroupActivity` 和 `jimi_secure_groups_server.py`。长期群历史的密文归档、设备授权和群成员变更均与普通聊天、双人临时密聊隔离。管理端不提供这些记录的浏览或导出入口。

## 2. 目录所有权

| 位置 | 内容与修改原则 |
| --- | --- |
| 根目录 `jimi_*.py` | 可复用业务、协议、UI 桥；不是重复安装的完整程序 |
| `jimitalk_phone.py` | `LocalStore`、`ApiClient`、`MobileUI` 及手机启动与共享状态 |
| `123.py` | 服务端应用组装、主要 REST 路由、管理 GUI 和业务数据操作 |
| `extensions/jimi-liquid-glass` | Python 控件声明、Flutter 实现、Android/Compose 展示和测试；包括导航、页面、浏览器、功能运行器等，不只玻璃着色器 |
| `extensions/jimi-update-native` | Python 服务桥、Flutter 输入栏/语音桥、Android 更新/图标/后台收信/密聊/附件等原生实现 |
| `extensions/jimi-device-key` | 设备密钥与原生能力桥；是否装进某个端以该端构建配置为准 |
| `build_templates/flet-0.86.5/template` | 受版本控制的 Flet 壳模板、Android 启动入口/资源；原生启动改动应改模板，不只改生成目录 |
| `assets/` | 背景、字体、开屏视频、皮肤及品牌资源；普通快照资源通过 `jimi_update_boot.asset_path()` 定位 |
| `tests/` | Python 离线业务与 UI 契约测试；不是生产用户数据 |
| `extensions/**/test/` | Dart、Java、Kotlin/Robolectric 等原生测试，运行方式见构建文档 |
| `previews/` | 演示、截图和检查产物；`jimi-ios-ui/dist` 是单独的静态网页演示源码 |
| `build/`、根目录 `dist/` | 本地生成物；不能作为业务修改的唯一来源，也不能提交到 Git |
| `jimitalk(refresh).py` / `jimitalk(refresh).spec` | Windows 聊天客户端的 PySide6 入口和打包配置。 `.before-*.py` 是旧副本 |
| `docs/` | 本套接手技术文档；从手机发布内容中排除 |

Windows 客户端的 `jimi_desktop_account.py` 负责协议和申诉，`jimi_desktop_tools.py` 负责会员与反馈，`jimi_desktop_media.py` 负责聊天附件，`jimi_desktop_library.py` 负责本地收藏和搜索偏好。协议、申诉、会员、反馈及附件沿用现有服务端接口。登录尝试和已登录账号各带一个本机状态标识。弹窗请求在切换账号后失效，收藏和搜索偏好保存在 Windows 用户目录，并按 JIMI 账号区分。联网搜索由系统浏览器打开。Windows 专用模块排除在 Android 应用包外。

Windows 自动登录由 `jimi_desktop_credentials.py` 使用当前 Windows 用户的 DPAPI 保护账号和密码，并原子替换用户目录中的 `jimitalk_config.json`。首次读取旧明文时先完成加密保存，再尽力清除旧文件。退出后写入无凭据的退出标记，防止安装目录中残留的旧配置恢复自动登录。解密失败会回到手动登录。

Windows 自主注销沿用账号页的确认卡片，使用本次手动输入的当前密码。客户端通过 HTTPS 向 `/api/delete_account` 提交 `phone` 和 `password`；使用内置旧线路的安装会通过配套的 HTTPS 直连地址完成注销。

Windows 客户端的登录、消息、附件、公告和更新共用 `DESKTOP_API_URL`，默认取自 `jimi_server_connection.DIRECT_SERVER_URL`。本地测试可通过 `JIMITALK_SERVER_URL` 指定测试服务。默认线路失败时，登录请求不会自动降级到 HTTP 或向重定向地址重发密码。心跳仅用于在线提示，手动与自动登录均直接尝试本次账号请求。原旧线路的后台服务与普通业务连接独立。

Windows 的 Hydrogen 与 Oxygen 共用 `jimitalk(refresh).py` 的登录、聊天和设置。模式及外观保存在原有外观文件。Oxygen 首页及生活天气由 `jimi_desktop_oxygen.py` 提供，首页与搜索只在打开时发请求。番剧卡与聊天分享使用 Bangumi 条目及剧集编号，由 `jimi_desktop_anime.py` 将编号交给随包交付的 Animeko Windows 进程。配套源码和构建入口见 [Windows Animeko](../tools/animeko_desktop/README.md)。

Windows 首页、生活天气和独立小基米仅在 Oxygen 可用，Hydrogen 搜索中的基米思考仍可继续提问。切回 Hydrogen 会使旧页面的导航和助手回复失效。Oxygen 首页用滚轮、方向键或翻页按钮逐帖浏览，顶部入口分别是首页、番剧和收藏；输入搜索词及浏览弹窗时不接管翻帖手势。

Windows 天气由 `jimi_desktop_weather.py` 查询，内置省市目录及数据许可在 `jimi_desktop_weather_regions.py`。手选或输入的最近地点和天气缓存在 Windows 用户数据目录的 `desktop-oxygen/<账号哈希>/` 下。点击「使用当前位置」并同意后，通过 Qt Positioning 的 WinRT 后端请求一次位置。查询优先使用实况天气，已知坐标在实况源失效时可用 7Timer! CIVIL 分时预报，界面按预报时次显示。详见 [7Timer! 接口说明](https://www.7timer.info/doc.php?lang=en)。

Windows 的「我的 → 增强个性化推荐」由 `jimi_desktop_personalization.py` 管理。每次登录绑定独立的授权设置、有界后台队列和同步定时器，使用现有登录签发的令牌向 HTTPS 入口同步共用画像。普通好友及群消息仅扫描本账号已有缓存和已确认的新增消息，聊天分析独立授权。桌面的旧 AI 历史没有账号归属，只从新对话采集本人的提问。天气页只有手选城市，没有位置画像来源。外部播放器的观看时长在 Windows 无回传，番剧画像使用已确认的主动互动。

手机、桌面和两个管理入口共用 `jimi_interest_catalog.py` 中可同步的公开兴趣词表。经新版用途说明同意后，公开内容互动可以同步目录内的作品、类型等结论。同一文件的 `LOCAL_APP_TOPICS` 单独维护设备上可识别的应用及用途，仅供手机使用。

Android 原生桥把前台使用汇总成按标签及当地时段的权重。手机的 `jimi_personalization.py` 校验授权和账号、限制清空后的读取边界，并把本机证据快照交给后台任务。`jimi_local_portrait.py` 调用随包模型，手机搜索、小基米和首页用 `recommendation_interests` 获取排序依据。手机设置只管理推荐与授权。两端管理界面通过同一管理接口读取已同步的长期兴趣及其介绍。设备应用标签与使用时段仅用于手机内部排序。

端侧画像的 `LocalPortrait.interests` 提供阶段、强度及来源。小基米候选还使用 `jimi_assistant_intents.py` 提取的结构化近期任务，近因、显式选择和展示冷却参与本地重排。端侧行为输入受登录、来源授权与重置隔离。发现候选的标签匹配可复用 `LocalPortrait.matching_strength`，默认只考虑稳定兴趣。

Android 端的 `jimi_local_questions.py` 把屏幕上合适的搜索和欢迎页候选交给 MiniMind2。原生扩展通过同一份 GGUF 选择候选、生成问句，结果只在当前账号且对应页面仍可见时使用。应用、私聊和搜索的近期线索不会成为管理后台的新增字段。用户可以单独允许向所选 AI 提供长期兴趣标签，入口和数据范围见 [手机端交接](MOBILE.md)。

授权普通聊天分析后可单独选择「重建推荐画像」。重建获得服务端确认后，从当前账号本机已有的普通好友和群聊缓存再次分析。选择「清除画像」会保留清除时点，避免旧缓存重新计分。

Windows 的个人 AI 通过 `jimi_desktop_ai.py` 从 HTTPS 入口读取发布模型，并沿用普通体验及 Plus 分开的计数规则。密聊由 `jimi_desktop_private.py` 复用既有中继与手机双向 TLS 协议。签名功能由 `jimi_desktop_functions.py` 验证和打开。隔离的 WebEngine 页面按功能窗口逐项获取账号资料、外观、独立存储和推荐兴趣标签的授权。声明 `personalization.read` 的功能通过 `personalization.get` 读取当前账号本机已同步的有效兴趣，最多八项。用户可在窗口工具栏撤回本次授权。关闭窗口即清除授权，清空画像或关闭推荐会清空可读标签。

不要因为文件名有 `native`、`liquid`、`remote` 就推断执行端，先查导入与构建配置。

Windows 客户端在 `jimitalk(refresh).py` 的 `show_main_app` 中建立左侧导航。两个模式共用这条侧栏，宽窗显示图标和文字，窄窗只显示图标。鼠标悬停时，每个导航按钮复用自己的 Qt 属性动画，在绘制图标时上移、放大；移出时沿原进度返回，点击区域始终由侧栏布局决定。右侧 `DesktopPageHost` 在窗口缩放时调整活动页的尺寸。聊天页通过 Qt 的 `QSplitter` 调整通讯录和会话区宽度。鼠标、键盘导航及窗口缩放见 `tests/test_desktop_navigation_layout.py`。

## 3. 根目录模块索引

### 手机主界面与展示

| 模块 | 职责 / 重要边界 |
| --- | --- |
| `jimitalk_phone.py` | 手机共享控制器；导航、账号会话、消息缓存、搜索、设置入口的组装点 |
| `jimi_ui_tokens.py` | 调色板、颜色混合与透明度工具；修改可能影响多个主题 |
| `jimi_ui_components.py` | 共享组件语义和构造；优先复用，勿为每个主题复制业务回调 |
| `jimi_classic_ui.py` | 经典 UI 的局部展示支持 |
| `jimi_modern_ui.py` | 简约样式及部分原生控件声明（如功能网格），不只是静态颜色 |
| `jimi_millennium_ui.py` | 千禧年布局、材质和固定背景设计 |
| `jimi_liquid_ui.py` | 液态玻璃能力探测、Python 控件适配及原生渲染入口 |
| `jimi_compose_ui.py` | Android Compose 主界面投影与语义动作分发，不拥有另一套账号/聊天数据库 |
| `jimi_ui_picker.py` | 外观选项锚点弹出/收回的统一交互；不要在无关设置页复制一份不同动画 |
| `jimi_floating_ball.py` | 应用内悬浮球快捷入口、外观设置与导航调度；逐帧手势由原生扩展处理 |
| `jimi_weather.py` | Oxygen 生活天气卡片、单次定位授权及有界天气缓存，不参与账号或聊天定位上传 |
| `jimi_ui_skins.py` | 皮肤声明校验与既有组件绑定；不等于可以远程执行任意 Python |
| `jimi_performance.py` | 性能/动效配置及能力协作；隐藏开关不等于删除实现 |
| `jimi_browser.py` | 内嵌联网搜索页面、导航与浏览器状态协作 |
| `jimi_welcome.py` | 开屏介绍视频与首次进入引导桥 |

### 消息、AI、Plus 与用户操作

| 模块 | 职责 / 重要边界 |
| --- | --- |
| `jimi_chat_composer.py` | 聊天、搜索和 AI 输入器的 Python ↔ 原生事件桥；录音/动效不逐帧过 Python |
| `jimi_chat_media.py` | 手机附件选取、上传/发送和临时录音清理 |
| `jimi_chat_media_server.py` | 服务端普通聊天附件入口；密聊图片不走这里 |
| `jimi_ai.py` | AI 配置/模型协议、直连传输、额度计数与本地封装；不能记录 API Key |
| `jimi_ai_attachments.py` | AI 图片/文档附件处理；与模型能力和 Plus 检查联动 |
| `jimi_assistant_speech.py`、`jimi_assistant_voice_prefs.py`、`jimi_assistant_speech_server.py` | 手机分段请求与播放、账号音色偏好、服务端供应商配置与合成。聊天录音走输入器 |
| `jimi_personalization.py`、`jimi_reco_mobile.py`、`jimi_reco/` | 推荐授权及页面读取、会话任务队列、证据处理与排序。正式模块在仓库根目录 |
| `jimi_personalization_sync.py`、`jimi_profile_server.py` | 本机待同步状态、版本及回执、管理端读取的标签投影 |
| `jimi_secure_groups_ui.py`、`jimi_secure_groups_server.py` | 加密群的授权交接与密文归档。原生会话由 Android 扩展维护 |
| `jimi_group_assistant.py` | 服务端群助手调度/监听模式与退出逻辑 |
| `jimi_group_assistant_ui.py` | 手机群助手设置/模式入口 |
| `jimi_plus_ui.py` | Plus 标记、会员状态、订阅报价与收款码界面；不负责授予会员 |
| `jimi_background_messages.py` | 手机后台收信配置、前后台/会话状态同步 |
| `jimi_background_inbox.py` | 服务端后台收信队列/凭据与读取协作 |
| `jimi_private_chat_ui.py` | 普通好友详情到 Android 密聊的授权/邀请桥；不接收密聊正文 |
| `jimi_private_relay.py` | 有界内存密文中继、邀请/同意/退出状态；无普通聊天记录写入 |
| `jimi_storage_cleanup.py`、`jimi_storage_ui.py` | 安全候选扫描、在用路径保护、清理进度与交互；闲置图片仍需单独选择 |
| `jimi_ban_appeals_ui.py`、`jimi_ban_appeals_server.py` | 手机申诉入口及服务端提交/审批；与封禁状态联动 |
| `jimi_feedback_ui.py`、`jimi_feedback_server.py` | 手机反馈、附件和服务端存取/状态 |
| `jimi_feedback_admin.py` | 服务端反馈管理界面 |
| `jimi_feedback_log.py` | 有界诊断采集与反馈日志生命周期；不能成为密钥/私聊内容记录通道 |
| `jimi_server_connection.py` | 手机端与远控的公网 HTTPS 探测、樱花回退、共同缓存归属和时间显示。Android 后台收信独立执行同一对入口的回退 |

### 开关、可下载功能与更新

| 模块 | 职责 / 重要边界 |
| --- | --- |
| `jimi_feature_flags.py` | 共享开关键、父子关系、规范化与有效值计算 |
| `jimi_feature_flags_ui.py` | 手机启动/重新进入时拉取、离线快照、入口和动作守卫 |
| `jimi_feature_flags_server.py` | 服务端开关存储、发布与对应操作 |
| `jimi_functions_protocol.py` | 功能包 ZIP/清单/目录校验、SDK 方法与权限字典，两端共用 |
| `jimi_functions_server.py` | 功能封面/ZIP 处理、签名发布与目录服务 |
| `jimi_functions_client.py` | 手机目录、下载验签、安装与已下载包管理 |
| `jimi_functions_ui.py` | 功能管理、搜索页功能入口、排序/移除、分享与运行器协调 |
| `jimi_function_access.py` | 当前账号的数据投影、分页、不透明会话句柄和读取权限复核 |
| `jimi_function_effects.py` | 功能独立存储、临时外观/动效/装饰等白名单作用；退出/切账号时需撤销和释放 |
| `jimi_update_protocol.py` | 验签、公钥标识、APK 清单/兼容性指纹、差分生成/还原、路径/体积限制 |
| `jimi_update_client.py` | 下载计划、签名/哈希校验、快照与 APK 差分状态机 |
| `jimi_update_boot.py` | APK 内的固定启动信任链、选择热更新槽、启动确认与回滚 |
| `jimi_update_server.py` | 服务端分析/发布更新、差分与签名内容供给 |
| `jimi_update_setup.py` | 更新签名配置辅助工具；接手时不要为“修错误”直接生成替代密钥 |

### 服务端与管理员

| 模块 | 职责 / 重要边界 |
| --- | --- |
| `123.py` | 服务端进程入口、路由组装、业务存取及管理窗口 |
| `jimi_server_runtime.py` | 有界 HTTP 执行、日志轮转、资源统计与异常诊断；不拥有业务数据库 |
| `jimi_remote_control.py` | 独立安卓控制端的界面与客户端控制器 |
| `jimi_remote_transport.py` | 远程管理连接加密、请求封装与相关校验 |
| `jimi_remote_accounts.py` | 管理员账号/昵称、设备绑定、一次性配对与会话状态 |
| `jimi_remote_admin.py` | 服务端专用管理 API 和电脑管理页；不等于安卓控制端 |
| `jimi_remote_actions.py` | 服务端各类管理操作的业务适配和权限/审计协作 |
| `build_apk.py` | 手机构建参数、排除列表和产物更新适配检查 |
| `build_remote_control.py` | 按允许列表生成控制端独立构建源，再调用 Flet |

## 4. 关键链路与修改范围

### 普通聊天和页面

Hydrogen 和 Oxygen 共用账号、主题、聊天与搜索数据。Oxygen 的五栏及收藏切换在 `jimi_oxygen.py`，首页和普通视频在 `jimi_oxygen_feed.py`，番剧选集与播放入口在 `jimi_oxygen_anime.py`，小基米分页与语音入口在 `jimi_oxygen_search.py`。手机上的 `jimi_animeko.py` 和 `jimi_animeko_web.py` 负责读目录与找线路。直连视频交给 Android 的 `AnimePlayerActivity`。服务端入口与远控共用 `jimi_oxygen_server.py` 的帖子库和管理操作。导航形变和搜索标题的逐帧绘制分别在 `oxygen_dock.dart` 和 `oxygen_search.dart`。

`MobileUI.open_chat()` → 构造/挂载聊天页 → 本地缓存与消息加载 → `ApiClient` → 服务端路由。异步回填必须仍属于原账号、原会话、原控件。输入栏事件由 `ChatComposer` 与原生输入器协作。

四种主题的用户名称与内部值分别是：经典 `legacy`、简约 `new`、千禧年 `millennium`、液态玻璃 `liquid`。它们共享业务状态，不应切主题就退出账号。新增按钮既要核对 Python 控件，也要核对 Compose 投影是否另有语义事件入口。

### 功能关闭

修改共享开关表时，同时追踪服务端管理项、手机可见性和执行守卫。固定的底栏入口可以保留空页，独立功能卡按规则隐藏。**不能只隐藏按钮而保留可执行旧回调**。

只读聊天应保留历史，移除输入器；Flet `SafeArea.content` 必须可见。禁发时可见的零高度占位是合法布局，`SafeArea(content=visible_false_control)` 会在真实序列化时崩溃。

### 临时密聊

`PrivateChat` Python 桥 → `jimi-update-native` 服务桥 → Android `PrivateChatHost` → `PrivateChatActivity` / `PrivateChatRelay` / `PrivateChatWire`。独立传输经过 `jimi_private_relay.py`，服务端只转发有界不透明块。

退出既包含本机销毁，也包含对方和服务端会话结束。普通 HTTP 取消不能取消最终退出通知；旧邀请、旧退出、旧 Activity 票据和旧 UI 回调不能操作新会话。路由结束标记仅短期存在于服务端内存，有限数量且自动过期；不是密聊内容数据库。断网时不存在保证两台手机瞬时同步退出的条件，测试和说明应区分收到通知与网络超时。

### 可下载功能

详细规范唯一入口是 [功能开发文档.txt](../功能开发文档.txt)。发布包是经过检查和签名的 HTML/CSS/JS 资源，不是 Python 插件。运行器用原生全屏 WebView，权限必须清单声明且逐项征得用户同意，Python 还要再次检查账号范围和授权。

新增接口需同时核对 `FUNCTION_PERMISSIONS`、`SDK_METHOD_PERMISSIONS`、原生授权/桥、Python 投影或效果处理、退出清理、文档和回归测试。不得暴露账号密码、管理员凭据、AI Key、密聊数据或任意 SQL/文件操作。小功能源码约定放在 `D:\JIMI功能开发\<功能名>`，`src/`、封面和 `dist/` 分开；是否继续开发以用户当前指令为准。

`personalization.get` 复用本次功能窗口的逐项授权。手机与 Windows 共用 `jimi_interest_catalog.public_interest_summary` 的目录白名单与返回格式，仅提供按优先级排列的 `category` 和 `label`。管理员画像接口不参与该调用。支持该权限的宿主用 `FUNCTION_CATALOG_PATH` 拉取完整签名目录；旧宿主得到排除新权限包的独立签名目录，既有包继续可用。

### 更新

“只下载变化内容”与“需系统安装”是不同维度：Python/资源兼容快照可下次启动切换；Dart/Java/Kotlin、原生依赖或启动信任根变化需要新 APK，但仍可能下载 APK 差分。

热更新入口、验签、兼容性指纹、服务器当前发布证明不能靠删判断绕开。发布失败先找具体边界与包内容，不要统一放宽 ZIP 大小限制或重生成私钥。更换电脑/EXE 时要保留原数据目录和签名身份。

### AI 和额度

管理员配置的显示名称、API 模型 ID、接口基址是不同字段。更换提供商不能直接把展示名称当模型 ID。失败请求不能按成功回答扣费；普通额度与 Plus 额度独立，会员过期后才切回普通额度。

本地封装配置只能减少意外明文暴露，不能承诺控制手机的人无法提取客户端必须使用的 API Key。不要为调试打印配置、密钥、授权头或完整请求体。具体额度和服务端协调以 `jimi_ai.py`、`123.py` 及相关测试为准。

## 5. 按问题选最短路径

| 需求 / 故障 | 先看 | 然后验证 |
| --- | --- | --- |
| 点击事件报 `on_action` 解析错误 | 控件事件类型注解、`jimi_chat_composer.py` / `jimi_modern_ui.py` | `test_chat_composer_bridge`；使用真实 Flet 事件派发，不能只直接调回调 |
| 禁发消息后开聊天崩溃 | `build_chat_detail()`、输入器生命周期、SafeArea 可见内容约束 | `test_chat_capsules`、`test_feature_flags_mobile` |
| 页面闪烁、头像转场、玻璃卡顿 | [MOBILE](MOBILE.md) 的页面所有权/原生层地图 | 针对 Dart/Compose/页面测试；真机另采帧耗时 |
| 密聊退出后占用或新窗口被误关 | `PrivateChatHost/Activity/Relay`、服务端 `_drop/_invite/dispatch` | `test_private_relay`、`test_private_chat_ui`、原生 `PrivateChat*Test` |
| AI 失败、模型选择或扣费不对 | `jimi_ai.py`、手机调用处、`123.py` 的配置/Plus 路由 | `test_ai_*`、`test_plus_*` 对应模块，模拟提供商响应 |
| 管理端新操作或角标 | 控制端页面 → 管理请求 → actions → 业务存储 | `test_remote_*`，不要只改显示项 |
| 功能包发布/权限/分享 | 协议 → 服务端签名 → 客户端验签 → 原生运行器 → SDK | `test_function_*`、`test_functions_publication` |
| Oxygen 番剧推荐、原版在线及 BT 选源 | `jimi_oxygen_anime.py` → `FullAnimeko.java` → 同包 Animeko 番剧页；构建时的源码适配在 `tools/animeko_full` | `test_oxygen_feed_mobile`、Android 别名测试，并在集成版本上验证同条目同集选源 |
| 更新又下载整包 | `apk_inventory()`、native 指纹、发布基准、客户端计划和回退原因 | `test_update_*`、`test_apk_packaging`；不要从下载总量猜原因 |
| 缓存增长或清理误删 | `StorageCleaner` 的候选与保护路径、原生缓存分类 | `test_storage_cleanup*`、`test_update_cleanup` |

## 6. 接手时必须知道的限制

- 这里的窗口测试/FakePage 不等于 Android 真机；FakePage 可能绕过 Flet 校验，关键错误要补真实事件解析或实际校验路径。
- 声音识别、通知、WebView、启动图标、截图保护、原生液态玻璃有平台边界。Windows 预览不能证明安卓实现已经工作。
- 不用“测试通过”替代 120 Hz 稳定帧率结论。真机未连接时明确写未验证，不再凭目测承诺。
- 启动/导入服务端入口可能初始化数据、注册后台服务。使用现有隔离夹具，不能为看函数签名直接在真实数据目录启动它。
- 原生扩展能力采用探测与回退；Python 新控件不能直接下发给尚无该渲染器的旧 APK。
- 已有本地修改可能来自用户或另一项任务。只提交自己的明确路径；不要 `git add .`、批量格式化全仓库或覆盖未提交文件。

历史回归参考：语音事件解析 `ad50563`，只读聊天与 Plus 状态 `2b2e106` / `6cf6e23`，密聊退出竞争 `7de08eb`。这是定位旧补丁的索引，不是要求回退或重新应用它们。

## 7. 文档维护

变更入口、跨端字段、能力探测、存储归属或构建参数时，更新对应专题文档及相关测试。代码注释说明“为什么”和不可破坏的前提，完整流程写在文档；不要把每次对话逐字追加到架构文档，也不要在文档中复制真实用户数据、地址密码或私钥。
