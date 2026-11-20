# 项目结构与修改地图

核对日期：2026-11-16。先读 [根目录说明](../README.md) 和 [仓库约束](../AGENTS.md)。以下描述当前仓库中可定位的实现，不等于已在用户手机或 VPS 部署。

## 1. 系统关系

```mermaid
flowchart TD
    Phone[JIMI 安卓客户端 / jimitalk_phone.py] --> API[Windows 服务端 / 123.py / Flask]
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
| `jimitalk(refresh).py`、历史 `.spec` / `.before-*.py` | 桌面端或旧版本上下文；不能误当成手机端修复入口 |
| `docs/` | 本套接手技术文档；从手机发布内容中排除 |

不要因为文件名有 `native`、`liquid`、`remote` 就推断执行端，先查导入与构建配置。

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
| `jimi_server_connection.py` | 普通客户端与控制端的共享默认连接配置/时间显示工具；不要抄固定公网 IP 到新模块 |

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
