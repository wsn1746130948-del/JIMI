# 服务端与远程管理交接

本文对应当前源码，面向维护者定位调用链与变更边界。操作说明见 [REMOTE_CONTROL.md](../REMOTE_CONTROL.md)，更新协议与历史兼容说明见 [HYBRID_UPDATES.md](../HYBRID_UPDATES.md)。下述 API 是源码导航，不是线上调用清单；本地验证只使用临时目录、合成账号和测试替身。

## 真实入口与启动顺序

服务端入口是 [`123.py`](../123.py)，不是 `jimi_server_runtime.py`。`server plus.spec` 的 `Analysis(['123.py'])` 也使用这一入口。`123.py` 没有 `if __name__ == '__main__'` 隔离：直接导入会初始化运行目录、数据服务、GUI 和监听线程，因此不要通过 `import` 检查路由或获取测试函数。

源码中启动顺序是：

1. 创建 Flask `app`，确定 `BASE_DIR`，安装安全日志/异常钩子和请求体上限。
2. 创建更新发布器，验证便携签名身份；注册手机更新、功能库与功能开关路由。签名配置异常被记录，聊天可继续启动，相关签名功能仍会拒绝执行。
3. 定义 JSON 存储与账号、封禁、协议、Plus、AI、聊天业务；安装申诉、反馈、私聊中继及后台收信服务。
4. `install_remote_admin(app, globals())` 注册管理蓝图及加密通道。后端参数是活动的全局字典，后面定义的 `perform_update_publication` 也由这份字典提供，不能随意换成过早复制的快照。
5. 创建 `customtkinter.CTk()`，安装 Tk 异常钩子，以守护线程调用 `run_flask()`；HTTP 监听 `0.0.0.0:5000`。主线程继续创建控制台页面，最终进入 `root.mainloop()`。

`build_console_navigation()` 一次创建各页，通过隐藏/显示切换；AI、Plus、远程管理、功能库与功能开关分别调用相应 `build_*_tab()`。定时刷新经 `schedule_server_refresh()` 的 Tk `after` 链运行，异常后继续调度，窗口消失后停止。UI 更新不能搬进 HTTP 工作线程。

## 线程、存储与退出边界

| 所在位置 | 当前机制 | 修改时需保留的边界 |
| --- | --- | --- |
| `123.py: DB_LOCK/load_db/save_db` | 进程内 `RLock`；JSON 写入同目录临时文件，flush/fsync 后 `os.replace` | 读—改—写要在调用层持锁；一次文件原子替换不等于跨文件事务，也不提供跨进程锁 |
| `jimi_server_runtime.py: BoundedThreadedWSGIServer` | 默认最多 16 个 HTTP 工作者，满载返回 503；socket 默认 30 秒超时 | 额度不覆盖 AI/发布/Tk 线程；socket 超时不等于业务执行期限，锁等待和 AI 请求需各自约束 |
| `123.py: run_group_assistant` | 群级条带锁串行处理；数据库锁内预留额度，锁外调用 AI，再核验当前状态提交结果 | 不把付费推理放在全局数据库锁内；保留任务过期、群配置代次、扣费结果的复核 |
| `123.py: background_inbox_snapshot/save_db` | 数据库锁内取快照；主数据成功提交后更新后台索引 | 索引失败不回滚已提交聊天；不要引入索引锁反向等待数据库锁 |
| `jimi_remote_actions.py: RemoteActions` | 动作锁→业务数据锁；耗时发布由后台任务执行 | 不在持有数据库锁时等待发布器锁；异步结果和审计使用提交时的操作者快照 |
| `jimi_remote_transport.py: ServerTransport.exchange` | 全局锁维护通道表，每通道锁维护 TLS 顺序 | 慢业务不长期占通道表锁；忙碌通道不能被清理，同一通道不能并行收发 |

`load_db()` 读取异常会回退默认值，因此关键权限数据有自己的严格读取逻辑。远程服务的 `_read()` 用哨兵区分缺失与损坏：缺失可视为首次运行，已存在但损坏应失败，不能作为空库覆盖。

正常退出时已登记的 `atexit` 包括私聊中继、后台收信，以及惰性创建的群助手引擎（`wait=False`）。HTTP 和更新发布线程是守护线程。当前 `123.py` 没有绑定统一的窗口关闭流程去执行 `server.shutdown()`、等待发布完成或排空请求；`serve()` 的上下文只有在自身退出时才关闭监听资源。因此迁移前应停止提交新操作、确认后台发布已结束，再关闭服务端并确认进程退出。不能把此版本描述为已经实现完整的优雅停机。

`logs/server.log` 由 `configure_runtime_logging()` 轮转，单文件 2 MiB、三个备份；只输出固定事件、允许的数字指标、异常类型和栈位置，不输出异常值、请求参数和局部变量。这项保证只覆盖该日志处理器，不能据此宣称所有历史 `print()`、GUI 导出或其他文件都已经脱敏。

## 数据目录与迁移

`BASE_DIR` 的规则固定：源码运行取 `123.py` 所在目录，冻结 EXE 取 `sys.executable` 所在目录。不使用命令行工作目录或 PyInstaller 临时解压目录。

| 数据类别 | 位置与维护入口 |
| --- | --- |
| 账号/标识 | `users_db.json`、`uids_db.json`、`profiles_db.json`、`avatars_db.json`；UID 与历史账号登记有独立规则 |
| 好友/群/聊天 | `friends_db.json`、`friend_requests_db.json`、`groups_db.json`、`group_numbers_db.json`、`group_requests_db.json`、`chat_db.json`、`read_state_db.json` |
| 规则与运营 | `bans_db.json`（包括申诉相关记录）、`moderation_rules.json`、`policies_db.json`、`plus_db.json`、`plus_payment_code.bin`、`ai_services_db.json`、`announcement.txt`、`video_db.json`、`mobile_features.json` |
| 独立 SQLite | `feedback.sqlite3`、`background_messages.sqlite3`、`remote_admin_accounts.sqlite3`；各模块负责结构与事务 |
| 媒体 | `uploads/media`、`uploads/chat_attachments`、`uploads/compliance`；只凭数据库文件不能恢复附件 |
| 发布状态 | `version.json`、`updates/`（包括 `hybrid/state.json` 与历史发布内容）、`functions/` |
| 管理身份 | `remote_admin_settings.json`、`remote-admin-tls.pem`、`remote_admin_accounts.sqlite3` |
| 更新信任 | `jimi_update_trust.json` 是固定公钥；`update-signing-private.pem` 是服务端私钥，须在 `updates/` 下载根之外 |

这是一张定位表，迁移时仍复制停止后的完整服务端目录，避免遗漏新增数据或 SQLite 伴随文件。备份只放 `D:\JIMI备份` 或用户批准的非 C 盘位置；不要把运行数据库、账号、私钥或发布产物加入 Git。`HYBRID_UPDATES.md` 中旧版本号、历史包大小和“本次”描述是历史记录，不应当成当前构建参数。

`HybridPublisher(..., portable=True)` 优先使用服务端同级的原私钥。仅当本地私钥不存在时，才从 `JIMI_UPDATE_SIGNING_KEY` 配置路径加载，验证与既有公钥匹配后独占、原子地保留到本地；已有本地私钥不会被配置路径覆盖。它不会生成新的更新密钥。私钥在 `updates/` 内、损坏、不匹配或本地为符号链接时拒绝签名。

更新签名私钥还用于功能包签名及管理 TLS 证书的短期授权。管理 TLS 密钥独立保存于 `remote-admin-tls.pem`；证书首次缺失时可创建，但已有文件损坏时不会悄悄换新。迁移需同时保留这两种身份；不能只复制 EXE，也不能以“重新生成密钥”修复固定公钥不匹配。本文不读取或展示任何密钥内容。

## 普通业务 API 导航

| 类别 | 路由或核心符号 | 边界及隔离测试 |
| --- | --- | --- |
| 引导/版本 | `123.py: ping/mobile_capabilities/check_update/download_update`；`jimi_update_server.py: install_update_routes` 的 `/api/mobile_update/manifest`、`artifact/<release_id>/<filename>` | 旧客户端必须能拿到恢复所需更新；签名快照/差分完整性见 `test_update_server.py`、`test_update_current_proof.py`、`test_update_client_security.py` |
| 账号/资料 | `/api/register`、`login`、`change_nickname`、`change_password`、`delete_account`、`profile`、`heartbeat` | 普通历史接口没有统一的会话认证层；不要把请求中的账号或 `X-Jimi-Account` 当作已验证登录身份。见 `test_account_access_server.py` |
| 好友/群/聊天 | `/api/add_friend`、`respond_friend_request`、`get_friends`；`search_group`、`request_group_join`、`respond_group_request`；`send_msg/get_msg/recall_message/mark_read` 及 `group_*` 路由 | 群成员与群主操作逐路由检查；增量消息与撤回需同时核对手机、桌面消费者 |
| 图片/附件 | `/api/upload_chat_image`、`upload_chat_attachment`、`chat_attachment/<token>`、`media/<path:filename>`；`jimi_chat_media_server.py` | 附件请求体上限在解析 multipart 前设置；附件授权与普通媒体下载不是同一机制 |
| 协议/封禁/申诉 | `enforce_account_ban/enforce_policy_acceptance`；`/api/policies`、`policies/accept`；`BanAppeals.install()` 的 `/api/ban_appeals/status/submit` | 封禁与协议钩子是业务门禁，不是登录证明；申诉使用 `AccountProof` 与当前封禁事件。见 `test_ban_reason_server.py`、`test_ban_appeals_server.py` |
| AI/Plus | `get_ai_config`、`mobile_ai_search`、`mobile_group_ai_ask`；`plus_sync`、`get_plus_offer`、`get_plus_payment_code`；`attach_plus_status` | AI 编辑与发布分离；Plus 配额、有效期、计费及收款码复用后端函数。见 `test_ai_provider_server.py`、`test_group_assistant_server.py`、`test_plus_server.py`、`test_plus_payment_server.py` |
| 功能包/开关 | `FunctionPublisher/install_function_routes` 的 `/api/functions/catalog/package/cover`；`FeatureFlagStore/install_feature_flag_routes` 的 `/api/mobile/features` | 功能包使用更新签名身份；开关既驱动客户端入口又按实际 endpoint 在服务端拦截。见 `test_functions_publication.py`、`test_feature_flags_server.py`、`test_feature_flags_mobile.py` |
| 反馈 | `FeedbackService.install()` 的 `/api/feedback/list/detail/submit` | 独立 SQLite、账号证明、附件与诊断数据按需读取；见 `test_feedback_server.py`、`test_feedback_mobile.py`、`test_feedback_console.py` |
| 后台收信 | `install_background_inbox()` 的 `/api/background/register/messages/revoke` | 独立凭据与有界长轮询；`save_db()` 提交后通知索引，见 `test_background_inbox.py` |
| 私聊中继 | `PrivateRelay.install()` 的 `/api/private_chat/<op>` | 自行校验双方身份、关系与权限；普通封禁/协议钩子不重复解析中继正文。见 `test_private_relay.py` |
| 历史核验 | `update_location/get_command/upload_photo` | 内存指令为一次取出清空；历史上传入口直接用声明账号组成路径，未形成安全文件名规则。此行为是现状限制，不是可复制的新接口范式 |

`PUBLIC_BOOTSTRAP_ENDPOINTS`、`enforce_account_ban()`、`enforce_policy_acceptance()` 与 `enforce_mobile_feature_switch()` 都依赖 Flask **endpoint 名**及请求内容。新增路由必须同时核对这些门禁映射；不能只补 UI 按钮，也不能把“公开引导接口豁免”扩展成普通业务授权。

普通聊天 `incremental_message_payload()` 使用 `after_index/limit/tail`，默认 100 条、最大 500 条，返回 `next_index/has_more`；撤回用原位置墓碑，并另附 `recalled_messages`。没有增量参数的 `get_msg()` 仍可返回整个会话，撤回列表也不受消息切片条数限制。远程管理的每页 10 条是另一个协议，不能混用游标。

## 安卓远程管理完整链路

```text
jimi_remote_control.py: RemoteControlApp / AdminClient
  -> SecureAdminTransport.fetch_identity / request
  -> 外层 /api/admin/v1/secure/identity 与 secure/exchange
  -> ServerTransport: TLS 解密 + 内层路由限制 + 通道/会话绑定
  -> jimi_remote_admin.py: 蓝图 authenticate / RemoteAdminService.authorize
  -> 读取投影，或 jimi_remote_actions.py: RemoteActions.execute
  -> 123.py 注入的既有业务函数 / 独立存储服务
```

管理应用是独立入口，不是聊天客户端的一个页面；默认地址来自 `jimi_server_connection.py: DEFAULT_SERVER_URL`，本文不复制真实地址。客户端 `RequestContext` 隔离页面/会话切换后迟到的结果，`PageBuffer` 管理手动分页；维护前先确认本地工作树，保留已有未提交改动。

### 服务器身份与内外两层权限

`fetch_identity()` 用 APK 内的 `jimi_update_trust.json` 验证短期授权的签名、用途、证书摘要与有效期，然后固定该证书执行标准 TLS 1.2+ 握手，证明服务端持有对应 TLS 私钥。实际密码学由 OpenSSL 的 `ssl.MemoryBIO` 实现，外层 HTTP 只携带公开身份与 TLS 密文；可见的地址、时间、长度并没有被隐藏。

`ServerTransport._dispatch()` 限制方法、相对路径、参数和令牌格式，使用 Flask `test_request_context()` 设置私有 WSGI 标记 `jimi.secure_channel`，再调用 `full_dispatch_request()`。这里的 test request context 是进程内分派机制，仍会执行 Flask hooks 和实际业务；它不是“自动处于测试模式”。HTTP 头无法伪造该标记。管理蓝图拒绝明文业务请求，即使带有 Bearer 也不能绕过。

外层身份与交换接口也要求本机启用远程管理，默认关闭。内层只有设备 claim/status/cancel/challenge/login 可以在尚未登录时访问；其他读写经 `authorize()` 验证独立管理账号会话。令牌摘要绑定当前 TLS 通道，不能搬到另一通道重用。禁用管理、停用/删除管理员、解绑或注销会撤销相应会话。

当前上限由 `jimi_remote_transport.py` 常量定义：32 个通道，已登录通道闲置 15 分钟清理，认证前应用消息限 64 KiB、认证后 16 MiB，外层载荷上限 24 MiB。通道创建还有来源/总量限速。客户端一次只发送一条内层请求；传输失败会关闭连接，写操作结果不确定时提示先重新查看，不能自动重放。

### 管理员、绑定与登录状态机

`jimi_remote_admin.py: _RemoteDeviceConsole` 负责本机选择与确认；`jimi_remote_accounts.py: AdminAccounts` 负责 SQLite 账号/绑定/审计，独立于聊天用户数据库。

1. 电脑创建管理员昵称并进入该账号详情，再调用 `issue_device_code()`。已有绑定时拒绝发码，UI 先询问解绑；不能把再次点击绑定当作覆盖已有设备。
2. 六位码有效 300 秒，仅在内存保留摘要。手机由 `extensions/jimi-device-key` 获取 Android Keystore 设备公钥，`claim_device()` 验码后立即消费配对码，生成待审批申请及另一组六位核对数字。
3. 电脑展示管理员昵称、手机名称和核对数字；手机名是不可信标签，代码会限制/清理显示。核对后本机 `approve_device()` 在 SQLite 事务中复核账号代次与唯一约束，才绑定手机。远程没有批准自己申请的接口。
4. 一账号同时最多一手机，同一公钥也不能绑定第二账号。批准后旧密码验证材料失效。尚未完成的配对、挑战和会话不会跨服务端重启保留。
5. 已绑定手机走 `device_challenge()`→本机私钥签名→`device_login()`。挑战有效 60 秒，绑定当前 TLS 通道、设备公钥和账号代次；一次性消费后验证 ECDSA 签名。成功登录才发内存令牌，最长 8 小时，并记录一次登录审计。
6. `revoke_device()` 只删除绑定、推进账号代次并撤销会话，保留账号、昵称、历史和曾绑定标记。电脑显示“重新绑定手机”，下次点击才发新码；旧确认框通过 `expected_generation` 防止误解绑后来绑定的新手机。

模块中仍有旧密码/旧配对辅助代码及历史测试命名；现行 HTTP 路由不能以旧 root key、旧设备 key 或密码登录取代设备证明。判定入口以 `install_remote_admin()`、`ServerTransport._dispatch()` 与 `test_remote_pairing.py/test_remote_devices.py` 为准，不能只按方法名推断开放能力。

### 管理读取、隐私与动作协议

内层路径都相对于 `/api/admin/v1/`：

| 入口 | 消费规则 |
| --- | --- |
| `GET status` | 统计快照短暂缓存；聊天库只取文件大小，不因总览展开聊天正文 |
| `GET users`、`users/<id>` | 目录每页 10 项，选择后再取详情；响应字段明确投影，密码不返回 |
| `GET rooms`、`rooms/<id>/messages` | 目录无消息正文；最新 10 条开始，使用 `before/next_before` 向前翻页，返回顺序仍从旧到新 |
| `GET groups`、`groups/<id>` | 群摘要、选中群详情和成员分页；不整库下发 |
| `GET sections/<name>` | 公告、协议、AI、Plus、视频、更新、违规、功能包、开关、反馈与申诉等分类；详情按需读取 |
| `GET sections/policies/<kind>` | 点击后才读对应协议正文 |
| `GET sections/feedback/<id>/images/<position>`、`diagnostics` | 图片、诊断分别点开才请求，反馈列表/详情不隐含批量取图 |
| `GET review-counts`、`audit` | 审核数字与手动分页审计；读取不产生反复“查看了服务器”的审计噪声 |
| `GET manage/<section>?target_id=...` | 服务端返回允许操作的表单、字段与 `revision` |
| `POST actions/<action>` | 提交 `request_id/target_id/revision/confirmed/values`，只接受 `_SECTIONS` 中登记动作 |
| `POST uploads/begin`、`PUT uploads/<id>/chunks`、状态/取消、`GET manage/jobs/<id>` | 分块暂存与异步发布状态；任务/上传按操作者隔离，功能发布还有会话归属检查 |

管理响应设置 `no-store, private`；客户端不自动取聊天图片、不自动翻下一页、不建管理内容离线数据库。AI key、更新私钥和账号密码不出现在读取投影中。实际需要更新密码/API key 的表单通过加密通道提交，空 key 编辑保留原值，不能将未回传误解释为“服务端没有配置”。

远程“上传文件并发布更新”和开启自动优化的“通过下载地址发布更新”都走同一个 `HybridPublisher`。URL 发布先流式下载到服务端临时文件，限定 HTTP/HTTPS、文件大小和下载时长，成功或失败都清除临时文件，再按 APK 内容生成热快照和差分。关闭自动优化时可继续使用旧外链完整包流程。完成回执会显示实际生成的差分基包数、热更新和压缩下载大小。APK 上传表单默认开启自动优化；是否能给某台手机使用差分仍取决于服务器是否保留与该手机物理 APK 哈希匹配的旧发布包，迁移时应一起复制 `updates/hybrid`。

签名清单可附带 `apk_gzip`，字段包括压缩文件的 `url/sha256/size` 和还原目标的 `output_sha256/output_size`。服务端按块压缩，至少节省 5% 才登记；`apk` 原字段继续提供原始 APK。新版手机优先选择比压缩全包更小且匹配已安装 APK 的差分，否则使用压缩传输并按声明大小有界解压，核对还原 SHA-256 后原子提交安装文件。旧客户端继续读取原 `apk`。压缩传输保留原 APK 字节与签名，不能通过重新打 ZIP 改写已签名 APK。新客户端能力需要一次包含 `jimi_update_client.py` 更新的 APK 安装。

安卓控制端每份目录、成员或聊天缓冲最多保留 50 条，继续手动加载时释放远离当前读取方向的记录，同时保留服务端的下一页游标。目录和成员可从头查看，聊天可回到最新消息重新翻页。进入管理表单时释放反馈图片，只保存返回所需的文字和分页位置。文件选择器、剪贴板按需各创建一个并在当前页面会话内复用。分块上传进度最多每 200 毫秒调度一次，末次进度立即调度，已显示的进度条和文字局部更新。这些限制属于控制端的内存所有权，不改变服务端存储或每次 10 条的读取协议。

分页限制的是响应和客户端加载，不是所有服务端内存：JSON 查询仍解析对应整份文件。消息 `before` 是数组的排他末端位置，追加消息不改变旧历史游标；远程删单条消息保留墓碑。清空会话或改变存储格式仍需重新检查游标失效规则。

`RemoteActions.execute()` 按账号+`request_id` 去重，在数据库锁内核验 revision、破坏性操作确认及字段，然后复用业务函数，最后写回执与审计。回执只在内存，600 秒/最多 256 条；并非跨重启、跨文件事务意义上的永久恰好一次保证。异常可能发生在部分文件已更新之后，失败也缓存以避免立即重放；遇到连接断开或结果不确定，先刷新核对实际状态。

动作覆盖用户昵称/密码/封禁/Plus/删除，消息/群管理，公告和协议，AI 草稿/发布，Plus 额度/价格/收款码，违规规则和历史，视频，更新与功能包发布/撤回，功能开关，反馈处理与申诉裁决。没有任意系统命令、文件浏览或远程创建管理员入口。耗时任务完成时才记录结果，轮询不重复记审计；审计最多保留最近 10000 条，每次读取 10 条，保存操作人、对象、动作与结果，不保存提交正文。

## 跨端改动路径与验证

本文将服务端控制台、安卓聊天客户端和安卓远程管理应用放在同一链路中说明；涉及普通聊天协议还要核对 Windows 聊天入口 `jimitalk(refresh).py`。远程管理页面不能仅通过复制手机聊天页面实现：读写权限、身份、分页与生存期各自不同。

| 需求 | 需要同步检查的实现 | 优先隔离测试 |
| --- | --- | --- |
| 新增业务字段或约束 | `123.py`/独立业务存储 → 本机控制台 → `jimitalk_phone.py`/`jimitalk(refresh).py` 消费者 → 远程投影与动作表单 | 对应业务测试，加 `test_remote_admin.py/test_remote_actions.py`；确认秘密字段不会被直接序列化 |
| 管理页交互/新动作 | `jimi_remote_control.py: open_manage/execute_form` → `_forms/_validate/_SECTIONS` → 既有业务函数 | `test_remote_control_client.py`、`test_remote_controls_ui.py`、`test_remote_actions.py`；验证 revision/确认/重复请求/迟到结果 |
| 绑定、身份或传输 | 本机 `_RemoteDeviceConsole` → `AdminAccounts` → `ServerTransport` → 手机 `_authorize/_unbind` 与设备密钥扩展 | `test_remote_devices.py`、`test_remote_pairing.py`、`test_remote_accounts.py`、`test_remote_transport.py`；真实 Android Keystore 另需设备验收 |
| 新功能开关 | `jimi_feature_flags.py: FEATURE_SPECS` → `FeatureFlagStore`/endpoint 映射 → 聊天入口可见性 → 远程 `feature_flags.save` | `test_feature_flags_server.py/test_feature_flags_mobile.py`、`test_remote_actions.py` |
| 反馈/申诉 | 聊天提交/状态页 → `FeedbackService/BanAppeals` → 本机审核页与远程 review 详情/动作 | `test_feedback_*`、`test_ban_appeals_*`、`test_remote_transport.py` 的加密审核用例 |
| 更新/工具库 | 发布器/信任根 → 本机发布界面 → 远程上传/任务 → 手机验签/安装或加载 | `test_update_*`、`test_functions_publication.py`、`test_remote_transport.py`；不要为注释/界面预览创建 APK |
| GUI/HTTP 生命周期 | `123.py` 的调度与监控 → `jimi_server_runtime.py` | `test_server_monitor.py`、`test_server_runtime.py`；真实窗口退出与执行中发布的协调尚需专门设计 |

安全的阅读/验证方式：语法编译用 `compile(source, path, 'exec')` 而不执行入口；需要业务函数时参照 `tests/test_server_monitor.py` 和其他服务端测试，用 AST 提取指定定义并注入替身。运行时测试只启动 `127.0.0.1` 的临时端口；远程传输测试通过临时 Flask 应用/测试密钥验证加密分派，不能改为连接默认真实入口。

在已安装依赖的本地解释器里，可按改动范围运行以下现有用例（命令不会构建 APK）：

```powershell
python -m unittest discover -s tests -p 'test_server_runtime.py'
python -m unittest discover -s tests -p 'test_server_monitor.py'
python -m unittest discover -s tests -p 'test_remote_transport.py'
python -m unittest discover -s tests -p 'test_remote_devices.py'
python -m unittest discover -s tests -p 'test_remote_actions.py'
```

这些用例使用合成数据，不能替代真实安卓设备、生产部署容量、管理员操作流程和断电恢复验收。遇到当前工作树中已有失败，应保留失败证据并区分原有问题与此次改动；不要为交接文档顺手修业务、更新数据格式或改动绑定产品规则。

## Oxygen 首页与附件开关

普通首页和帖子详情读取允许缺少有效 Oxygen 凭据的已存在账号直接浏览，仍检查功能开关、完全封禁和协议状态。此时使用匿名 UID 返回公开帖子，点赞与收藏状态为空。收藏列表、发布、互动和转发继续校验账号凭据。该读取策略需更新 `jimi_oxygen_server.py`，旧服务端仍会要求首页验证。登录签发的 `oxygen_token` 可恢复个性化状态，凭据的作用域与保存方式见手机端文档。

服务端在程序目录的 `oxygen/` 保存帖子、点赞和收藏的 SQLite 库及用户上传的媒体。停服后将整个目录随现有服务端数据一起迁移。Windows 的「内容与发布 → Oxygen 帖子」和手机远控的「更多 → Oxygen 帖子」可以发布番剧卡、每页浏览十条帖子、打开详情、编辑番剧或下架。下架后，信息流、收藏、旧分享详情及原媒体地址会同时失效。

发布番剧时填写 Bangumi 条目 ID、片名和简介。可选的补充片源每行一条，格式为 `剧集 ID | 片源名称 | HTTPS 视频直链`。条目 ID 对应 Bangumi 的 `/subject/<id>`，剧集 ID 对应 `/ep/<id>`。同一集可以配置多条线路。请使用适合公开分享的来源，所有用户均能看到片源地址。服务端仅保存这些字段，手机直接从片源读取视频。

首次升级会保留旧帖的编号、隐藏状态、点赞和收藏。只有原内置《罗小黑战记》的旧条目有明确对应关系，自动绑定到 Bangumi 13603。其他旧推荐由管理员在详情中用「编辑番剧和片源」补填对应条目。服务端自带 Blender Foundation 的《大雄兔》作为公开播放示例，条目 49696、剧集 912433，使用 W3C 托管的正片。[原作与 CC BY 3.0 许可](https://peach.blender.org/about/) · [Bangumi 条目](https://bangumi.tv/subject/49696) · [W3C 正片](https://media.w3.org/2010/05/bunny/movie.mp4)

普通 JIMI 登录成功时签发独立的 `oxygen_token`。凭据绑定账号、UID 和当前密码，有效期为 90 天，请求用 `X-JIMI-Oxygen-Token` 发送。签名密钥存放在 `oxygen/feed.sqlite3` 的 `oxygen_meta` 表，服务端重启或完整迁移时可继续使用。升级前的临时凭据失效后，通过普通 JIMI 登录换取新凭据。`POST /api/oxygen/auth` 保留作旧客户端兼容入口。严禁将密码、令牌或签名密钥写入日志。实际传输安全取决于部署入口的 HTTPS 配置。

| 接口 | 用途 |
| --- | --- |
| `GET /api/oxygen/feed?phone=…` | 仅返回可见帖子，最多十条。下一页传上次的 `next_cursor`。加 `saved=1` 只返回本人收藏。可传 `q` 按片名、正文、作者昵称搜索，最多 100 字；搜索分页继续传同一搜索词。 |
| `GET /api/oxygen/posts/<id>?phone=…` | 分享卡或收藏按当前可见状态重新读取。番剧列表有 `subject_id`；番剧详情另返回 `anime_sources` 数组，每项为 `{episode_id,name,url}`。 |
| `GET /api/oxygen/posts/<id>/forward?phone=…` | 转发给 AI 时重新核对帖子类型、可见性、AI 转发开关和图片的 Plus 权限。普通聊天转发亦验证专属令牌，服务端按帖子生成分享卡。 |
| `POST /api/oxygen/posts` | 文字用 JSON，单图或单视频用 multipart。传 `sender,kind,text,request_id`，文件字段 `file`。multipart 额外带 `X-JIMI-Account`。重试使用同一编号；文字上限 2000 字，照片 8 MiB，视频 32 MiB。 |
| `POST /api/oxygen/posts/<id>/reaction` | 传 `phone,action,enabled`。动作是 `like` 或 `favorite`，状态须为布尔值，可安全重试。 |
| `GET /api/oxygen/media/<id>` | 可见的公开帖子媒体，允许无账号的播放器用 Range 分段读取。帖子正文和私人收藏仍需有效账号凭证。 |
| `GET /api/oxygen/watch/<id>` | 可见视频帖的同源 HTML 播放页，供 Android WebView 使用。 |

上传以 128 KiB 分块写到磁盘。服务端按页查询元数据，媒体由文件响应传输。发布会检查封禁状态、协议和现有文字审核规则。远控下架沿用二次确认、版本校验和管理员审计。测试在独立目录运行 `python -m unittest discover -s tests -p test_oxygen_feed_server.py`。

聊天上传由 `chat_audio`（含录音）、`chat_video`、`chat_files` 独立控制，并继承 `send_messages`。服务端在上传和最终发送时检查开关；通用文件选择器中的已知音视频类型同时受对应媒体开关控制。旧聊天附件仍可阅读。Oxygen 的帖子、点赞、收藏、番剧、发布、分享等子开关均归在「JIMI Oxygen」组；新发视频帖同时检查「发布视频帖子」与「上传视频」本身的值。
