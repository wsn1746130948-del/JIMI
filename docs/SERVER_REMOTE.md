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

聊天库在服务端初始化时创建。运行中 `load_db(CHAT_DB)` 遇到文件不可读、JSON 损坏或顶层类型错误时会中止读写。普通聊天 API 返回 HTTP 503 和 `CHAT_HISTORY_UNAVAILABLE`，修复文件后可重试。其他通用 JSON 读取仍可能回退默认值，关键权限数据各自严格读取。远程服务的 `_read()` 用哨兵区分缺失与损坏。

后台收信重建索引时会核对取快照期间是否有主数据提交。遇到并发写入会重新取快照，连续三次冲突会短暂返回 503。索引更新失败会回滚 SQLite 写入，下一次注册或收信时从主数据恢复。

正常退出时已登记的 `atexit` 包括私聊中继、后台收信，以及惰性创建的群助手引擎（`wait=False`）。HTTP 和更新发布线程是守护线程。当前 `123.py` 没有绑定统一的窗口关闭流程去执行 `server.shutdown()`、等待发布完成或排空请求；`serve()` 的上下文只有在自身退出时才关闭监听资源。因此迁移前应停止提交新操作、确认后台发布已结束，再关闭服务端并确认进程退出。不能把此版本描述为已经实现完整的优雅停机。

`logs/server.log` 由 `configure_runtime_logging()` 轮转，单文件 2 MiB、三个备份；只输出固定事件、允许的数字指标、异常类型和栈位置，不输出异常值、请求参数和局部变量。这项保证只覆盖该日志处理器，不能据此宣称所有历史 `print()`、GUI 导出或其他文件都已经脱敏。

## 数据目录与迁移

`BASE_DIR` 的规则固定：源码运行取 `123.py` 所在目录，冻结 EXE 取 `sys.executable` 所在目录。不使用命令行工作目录或 PyInstaller 临时解压目录。

| 数据类别 | 位置与维护入口 |
| --- | --- |
| 账号/标识 | `users_db.json`、`uids_db.json`、`profiles_db.json`、`avatars_db.json`；UID 与历史账号登记有独立规则 |
| 好友/群/聊天 | `friends_db.json`、`friend_requests_db.json`、`groups_db.json`、`group_numbers_db.json`、`group_requests_db.json`、`chat_db.json`、`read_state_db.json` |
| 规则与运营 | `bans_db.json`（包括申诉相关记录）、`moderation_rules.json`、`policies_db.json`、`plus_db.json`、`plus_payment_code.bin`、`ai_services_db.json`、`announcement.txt`、`video_db.json`、`mobile_features.json` |
| 独立 SQLite | `feedback.sqlite3`、`background_messages.sqlite3`、`remote_admin_accounts.sqlite3`、`portrait.sqlite3`；各模块负责结构与事务 |
| 媒体 | `uploads/media`、`uploads/chat_attachments`、`uploads/compliance`；只凭数据库文件不能恢复附件 |
| 发布状态 | `version.json`、`updates/`（包括 `hybrid/state.json` 与历史发布内容）、`functions/` |
| 管理身份 | `remote_admin_settings.json`、`remote-admin-tls.pem`、`remote_admin_accounts.sqlite3` |
| 更新信任 | `jimi_update_trust.json` 是固定公钥；`update-signing-private.pem` 是服务端私钥，须在 `updates/` 下载根之外 |

这是一张定位表，迁移时仍复制停止后的完整服务端目录，避免遗漏新增数据或 SQLite 伴随文件。备份只放 `D:\JIMI备份` 或用户批准的非 C 盘位置；不要把运行数据库、账号、私钥或发布产物加入 Git。`HYBRID_UPDATES.md` 中旧版本号、历史包大小和“本次”描述是历史记录，不应当成当前构建参数。

`HybridPublisher(..., portable=True)` 优先使用服务端同级的原私钥。仅当本地私钥不存在时，才从 `JIMI_UPDATE_SIGNING_KEY` 配置路径加载，验证与既有公钥匹配后独占、原子地保留到本地；已有本地私钥不会被配置路径覆盖。它不会生成新的更新密钥。私钥在 `updates/` 内、损坏、不匹配或本地为符号链接时拒绝签名。

更新签名私钥还用于功能包签名及管理 TLS 证书的短期授权。管理 TLS 密钥独立保存于 `remote-admin-tls.pem`；证书首次缺失时可创建，但已有文件损坏时不会悄悄换新。迁移需同时保留这两种身份；不能只复制 EXE，也不能以“重新生成密钥”修复固定公钥不匹配。本文不读取或展示任何密钥内容。

## 普通业务 API 导航

### 端侧用户画像同步

[`jimi_profile_server.py`](../jimi_profile_server.py) 复用登录响应签发并绑定账号 UID 的 `oxygen_token`，与 Oxygen 内容开关独立。`/api/portrait` 拉取和提交当前账户画像，`/api/portrait/reset` 清除或显式重建。首次请求自动创建同级 `portrait.sqlite3`，换机迁移可停服复制完整服务端目录。

服务端按账号仅保留一份当前画像。标签采用固定白名单，只有同步必要的请求回执、版本、代次和各会话最后一个不可逆标识所对应的水位一并保留。标签更新、游标更新和批次回执在同一事务中提交。普通清除提高代次并设定历史时间下限，显式重建才会取消时间下限。客户端遇到版本冲突时应从最新水位重算本机可用历史，游标走过以后更晚才加载的旧消息无法追加，避免相同消息从不同设备再次计入。

本机控制台和手机远控都从选中用户的「用户画像」入口读取同一份数据。`GET /api/admin/v1/users/<identifier>/portrait` 经过现有的加密管理员会话。查询审计只记录操作者、目标账号、时间和结果。返回里保留长期标签、分数、状态、标签更新时间、最近同步时间和版本。

两个管理端的「兴趣介绍」由服务端在读取时依据所选账户已授权同步的标签生成。普通账号同步接口不返回管理介绍。应用列表、应用使用时段和聊天记录不会被用于补齐后台详情。

画像同步响应的 `detail_version: 1` 表示服务端支持作品和类型标签。词表在 `jimi_interest_catalog.py`，服务端严格校验标签 ID。新版远控读取用户画像时附带 `detail_version=1`，旧远控继续收到大类。客户端升级前已有的授权保留原同步范围，用户可在推荐详情同意同步今后产生的作品和类型兴趣。用户的完整应用清单、使用时长、任意番名及推荐展示记录均不在该协议内。升级服务端沿用原画像数据库。

### 安卓加密群投递

修改操作时从 [SecureGroups.install](../jimi_secure_groups_server.py) 的路由白名单和授权分支开始。口令核对和设备清理使用各自的入口。其余操作通过 `dispatch` 共用一次 `BEGIN IMMEDIATE`。注册和换机走 `_register_device`，已绑定设备先检查账号、活跃状态和序号，再进入 `_device_operation`。群内权限由 `_room_operation` 检查，写入和成员变更分别看 `_write`、`_commit_membership`。子方法复用传入的连接，异常交回外层回滚，避免只推进设备序号。相关[离线用例](../tests/test_secure_groups_server.py)还会模拟成员变更后最后一步写入失败。

`jimi_secure_groups_server.py` 在独立蓝图 `/api/secure-groups/` 中实现账号核验、设备绑定、群成员投递权限及密文存储。数据按需保存在服务端同目录的 `secure-groups.sqlite3`，停服迁移时随目录复制。数据库记录设备及投递元数据、MLS 帧和附件密文分块。管理控制台、远程管理、明文聊天、搜索、通知与反馈都不读取这份库。群成员和投递时间等元数据对服务端可见。

加密群要求获得受信任证书的 HTTPS 入口。在 HTTPS WSGI 部署中检查实际连接协议。沿用现有 5000 端口并在 VPS 反向代理终止 TLS 时，需要显式配置专用代理身份；现有 HTTP/穿透端口不满足条件。以同机 Caddy 为例，将公网域名的 HTTPS 入口指向本机 JIMI，向代理和 JIMI 两个进程设置同一随机生成的至少 32 字符环境变量 `JIMI_VAULT_TLS_PROXY_TOKEN`，并只在该站点的反向代理中覆盖下列请求头。此凭据只配置在 VPS 上，不下发到手机。代理需验证 HTTPS 并覆盖所有三个头。真实 IP 缺失时按代理整体限速。

```caddy
@protected path /api/secure-groups/* /api/oxygen/assistant/speech/clip
reverse_proxy @protected 127.0.0.1:5000 {
    header_up X-Jimi-Tls-Proxy {env.JIMI_VAULT_TLS_PROXY_TOKEN}
    header_up X-Forwarded-Proto https
    header_up X-Real-IP {remote_host}
}
```

每次进入时 `verify-password` 接受当前密码。带有设备公钥时，返回有效期 15 分钟且绑定 UID、密码状态与公钥的短时凭据。后续请求均使用该设备的 P-256 私钥签名，并检查递增序号和实时撤销状态。普通登录令牌、账号头、远程管理员账号均不授予群访问资格。重启服务端会使现存短时凭据失效，重新核验不改变设备绑定及密文历史。设备首次绑定和确认换机都从零群权限开始。已退役的公钥禁止再次注册。换机后旧身份和群投递资格互不转移。

采用现有 Windows VPS 直连工具的部署可使用 `dist/JIMI-VPS-Direct-SecureGroups.zip`，将其解压到原服务端 EXE 同目录，以管理员身份运行「启用加密群直连.cmd」，随后用「启动服务端.cmd」启动新版 EXE。安装器复用原 Caddy 证书及服务账户，在 VPS 生成共享代理凭据并限制文件 ACL。凭据只进入 Caddy 和 JIMI 两个进程，与普通手机登录互相独立。配置已自定义时保留原部署，由管理员使用前述路由配置。安装脚本和构建入口在 `docs/deploy/vps-direct/`。生成命令为 `python docs/deploy/vps-direct/package.py`，复用 `build/vps-direct-kit/` 中原版固定哈希的 Caddy 二进制和基础安装器。

自主申请使用 `offer` 将一次性 MLS KeyPackage 和群 ID 投递到持久申请队列。当前成员通过 `requests` 查看并主动决定是否同意。批准必须同时提交设备签名请求、MLS Commit 与加密 Welcome，事务成功时才消耗 KeyPackage 并授予新纪元投递资格。已退役设备可由其他成员通过 MLS Remove 清除，清除前服务端停止接受该群的新消息。失去全部可信设备时原群不能恢复，可以独立创建新群。`rejoin-list` 提供重新申请的群标识，单靠账号密码无法读取旧消息或恢复旧群密钥。每群最多 128 台设备，每设备最多 256 个群。

手机负责检查 MLS 身份、签名、树、消息认证及申请绑定；服务端只能校验公开帧结构、设备签名、权限、纪元和投递顺序。正文只接受 MLS PrivateMessage，成员控制操作还可使用库生成的 MLS PublicMessage Commit。附件先用 `put-chunk` 上传独立加密的有界分块，使用带 `blob` 标识的 MLS 消息原子发布；只有同纪元有权成员才能读取已完成附件。每块至多 128 KiB，最多 256 块，密钥、名称、MIME 等信息只应放在加密消息中。临时分块独立限额并在后续上传时清理。隔离回归见 `tests/test_secure_groups_server.py`。

仅群主可以主动移除仍在使用的成员或解散群。解散事务会一起撤销投递权限、清除数据库中的群正文密文、附件分块、成员列表和申请，启用 SQLite secure_delete。仅保留不可复用的群 ID 摘要和按设备哈希的撤销通知。人工制作的历史备份必须由备份持有者处置。通知需要客户端本地清除成功后再确认。相同设备再次入群后被移除，会得到新的通知序号，旧的确认不能吞掉新通知。

普通手机版界面可调用 `sweep` 执行受限清理。它需要 HTTPS、当前设备对请求体的独立签名、服务端时间 90 秒以内的时间戳及随机 nonce；禁止重复时间戳。它只返回设备撤销状态、设备专属群摘要、加入纪元和删除通知，不能读取消息、密钥、成员名册，也不能申请加群。手机应核对回复 nonce、完整状态并处理所有撤销通知后再展示本地记录。只有已登记且签名成功的设备会收到有效的退役决定，连接失败不能直接触发清空。

普通账号注销由 `POST /api/delete_account` 接收 JSON 字段 `phone` 和本人当前的 `password`。缺少密码或验证失败会返回 HTTP 403 与 `ACCOUNT_PASSWORD_REQUIRED`。账号或关联文件损坏会中止注销。服务端先清理群消息和已读位置，再修改群成员，最后删除账号凭据，文件写入中断后可凭当前密码重试。部署时应先更新服务端，旧版手机和 Windows 客户端需要升级后才能注销。

注册会先核对协议及现有账号、资料、头像和 UID 数据，再写入账号凭据。凭据落盘前的失败可以重试。如果 UID 已写入但凭据提交失败，重试可能跳过一个尚未交给用户的编号，已生效账号的编号仍保留。

管理员的 `user.delete` 在完成管理会话、操作确认和版本检查后复用同一清理函数。失败的管理请求仍按请求号记录一次。操作员刷新表单后可发起新的确认，继续清理；其结果单独记入审计。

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

独立管理应用与聊天客户端共用 `jimi_server_connection.ServerRoute`。手机先显示本地界面，在后台探测 VPS 的 HTTPS 入口。初次登录和注册会等待这次探测选定线路。直连探测的网络超时为 5 秒，同一时刻只发起一次。使用樱花期间，30 秒后有新的前台请求时可重新探测直连。直连接口的成功响应优先于先前探测的迟到结果。Android 后台收信单独按 60 秒间隔重试直连。两条预设线路共用账号缓存，自定义地址单独使用。远控在建立管理通道前选定线路，并用已绑定的手机密钥核验服务器身份。网络中断后，写请求不会自动重发。

`RequestContext` 隔离页面或会话切换后迟到的结果，`PageBuffer` 管理手动分页。维护前先确认本地工作树，保留已有未提交改动。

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

#### 导入和发布 Word 协议

在 Windows 服务端打开“用户协议与隐私政策 · 编辑与发布”，在对应栏目点“导入 Word”。安卓远程控制端进入“协议 → 管理操作”，选择用户协议或隐私政策，再从手机选择文件。两个入口都先保存单份草稿，管理员点击“发布新版”后用户才能看到新版本。支持单份不超过 16 MiB、60 页的 `.docx` 和 Word 97–2003 `.doc`。图表数据、图片应嵌入文件；旧式 DOC 的嵌入对象取决于文档保存的静态预览。

两个管理端均可在发布前逐页预览。远控在“保存协议草稿”或“发布新版协议”的对应栏目点击“预览草稿排版”，每次经加密管理通道获取一页，草稿被替换后旧预览随即失效。

新版服务端 EXE 内置 Word 文档转换组件和中文字体。管理员从本机或安卓远控上传时，服务端启动短时工作进程排版；旧式 DOC 先转换为 DOCX，再走同一套排版流程。输出仍为逐页 PNG 和可复制的正文。建议在“预览排版”中核对复杂表格、图表和分页再发布。发布和更新服务端均不要求管理员安装 Office。

迁移时把服务端目录中的 `policy-documents/` 与 `policies_db.json` 一并复制。前者保存已排版的页面，后者保存草稿、发布版本和同意记录。原上传文件只用于转换。公开的 `GET /api/policies` 继续返回两个文字字段，Word 栏目另附 `word_documents`。公开资源 `GET /api/policies/assets/<id>/<页码>.png` 只提供当前发布版本的页面。远控写入沿用分块上传、管理身份及草稿并发检查。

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

远控上传任务闲置超过一小时即失效，正在发布的任务继续运行。新建上传时，服务端回收过期任务和遗留文件。Windows 暂时锁定的文件仍占用暂存配额，后续清理会重试。控制端遇到回执丢失时保留提交编号。收到 `UPLOAD_NOT_FOUND` 后，下次手动提交会重传已确认失效的附件，并使用新的提交编号。多附件表单会保留仍有效的上传。

签名清单可附带 `apk_gzip`，字段包括压缩文件的 `url/sha256/size` 和还原目标的 `output_sha256/output_size`。服务端按块压缩，至少节省 5% 才登记；`apk` 原字段继续提供原始 APK。新版手机优先选择比压缩全包更小且匹配已安装 APK 的差分，否则使用压缩传输并按声明大小有界解压，核对还原 SHA-256 后原子提交安装文件。旧客户端继续读取原 `apk`。压缩传输保留原 APK 字节与签名，不能通过重新打 ZIP 改写已签名 APK。新客户端能力需要一次包含 `jimi_update_client.py` 更新的 APK 安装。

安卓控制端每份目录、成员或聊天缓冲最多保留 50 条，继续手动加载时释放远离当前读取方向的记录，同时保留服务端的下一页游标。目录和成员可从头查看，聊天可回到最新消息重新翻页。进入管理表单时释放反馈图片，只保存返回所需的文字和分页位置。文件选择器、剪贴板按需各创建一个并在当前页面会话内复用。分块上传进度最多每 200 毫秒调度一次，末次进度立即调度，已显示的进度条和文字局部更新。这些限制属于控制端的内存所有权，不改变服务端存储或每次 10 条的读取协议。

分页限制的是响应和客户端加载，不是所有服务端内存：JSON 查询仍解析对应整份文件。消息 `before` 是数组的排他末端位置，追加消息不改变旧历史游标；远程删单条消息保留墓碑。清空会话或改变存储格式仍需重新检查游标失效规则。

`RemoteActions.execute()` 按账号+`request_id` 去重，在数据库锁内核验 revision、破坏性操作确认及字段，然后复用业务函数，最后写回执与审计。回执只在内存，600 秒/最多 256 条；并非跨重启、跨文件事务意义上的永久恰好一次保证。异常可能发生在部分文件已更新之后，失败也缓存以避免立即重放；遇到连接断开或结果不确定，先刷新核对实际状态。

动作覆盖用户昵称/密码/封禁/Plus/删除，消息/群管理，公告和协议，AI 草稿/发布，Plus 额度/价格/收款码，违规规则和历史，视频，更新与功能包发布/撤回，功能开关，反馈处理与申诉裁决。没有任意系统命令、文件浏览或远程创建管理员入口。耗时任务完成时才记录结果，轮询不重复记审计；审计最多保留最近 10000 条，每次读取 10 条，保存操作人、对象、动作与结果，不保存提交正文。

远控的「功能开关」按服务端分组显示卡片，其中 Oxygen 项细分为「模式与导航」「首页与帖子」「小基米」「番剧与生活」。新字段可沿用服务端给出的分类，未分类的字段放入「其他功能」。整个页面使用一次「确认提交」，提交同一份表单的全部字段与版本号。「模式与导航 → 显示 Oxygen／Hydrogen 切换按钮」使用原有的 `edition_switch`，关闭后客户端隐藏按钮并保留当前模式。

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

### 生活页音乐开关

Windows 服务端在「功能开关 → JIMI Oxygen → 音乐」控制 `oxygen_music`，手机远控同一项在「功能开关 → 番剧与生活 → 音乐」。二者复用 `FEATURE_SPECS` 和带版本检查的 `feature_flags.save`，不新建音乐上传接口或管理权限。旧配置缺少该项时默认开启，沿用原有功能开关刷新时机，无须手工迁移数据库。

客户端按 `oxygen → oxygen_life → oxygen_music` 判断入口。单独关音乐会移除播放器、全屏听歌、同步歌词、音乐内搜索和普通搜索里的歌曲结果，保留天气与普通聊天音频。关闭生活时保留其底部导航位置。普通搜索还受原有搜索开关约束。音乐页默认配置公开来源和公开歌曲的歌词匹配。普通搜索联网授权、私人文件的在线歌词授权均保留在手机端，管理员无法代开。

升级建议先替换服务端，再更新远控和安卓主程序。旧客户端没有对应的安卓播放能力，单独打开服务端开关不会增加播放器。内置插件、导入歌单及其普通搜索入口同样受 `oxygen_music` 控制。管理员无法替用户安装脚本或授权普通搜索词。曲库、播放历史和歌词不进入两个管理端。

已有上述开关的服务端和远控无需为了 Open Lo-Fi、DURU、Audius、多音源换源或 MusicFree 歌单兼容更新协议。音频由手机读取本机资源或在用户选择在线歌曲后直接加载。VPS 不分发音乐，也不接收来源配置。使用公开曲库、向普通搜索提供结果、允许插件使用 POST 和临时访问额外播放站点的决定都由手机用户作出。

### 小基米回答朗读

1. 在 Windows「AI 与会员 → AI 服务 → 语音模型」新增配置。手机远程控制端进入「更多 → AI 服务 → 管理操作」也能新增和选用语音模型，点已有条目的「管理此项」可编辑或删除。两端共用同一配置，远控沿用已有动态表单。
2. 输入展示名称、HTTPS 接口地址、语音模型 ID、音色 ID 及 API Key。多个音色用英文逗号分隔，首个为默认。编辑时留空保留密钥，改地址必须重新填写。新建后点「启用所选」，或在远控选择当前朗读模型并确认。编辑已启用模型会立即生效，删除当前模型会停用朗读。一次只启用一个语音模型，与对话模型的勾选和群助手默认模型互相独立。
3. [阿里百炼 Qwen-TTS](https://help.aliyun.com/zh/model-studio/qwen-tts-api) 非实时接口填写完整地址。北京地域示例为 `https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation`，模型可填 `qwen3-tts-flash`，音色可填 `Cherry,Vivian,Ono Anna`，对应[芊悦、十三、小野杏](https://help.aliyun.com/zh/model-studio/qwen-tts-voice-list)。请使用与接口地域匹配的密钥。OpenAI 兼容服务可填含版本号的根地址或完整的 `/audio/speech` 地址，需支持 Bearer 认证、MP3 返回及所填音色。
4. 手机通过 HTTPS 调用 `POST /api/oxygen/assistant/speech/clip`。使用本仓库 VPS 直连工具的，需用新版套件重新执行一次「启用加密群直连.cmd」，再用「启动服务端.cmd」启动服务端。自建代理按上文同时配置两个受信任路由。原始 HTTP 穿透不用于朗读。旧接口 `POST /api/oxygen/assistant/speech` 保持 410，不转发旧客户端请求。

服务端程序目录下的 `speech_services_db.json` 保存语音密钥，按敏感配置保护和迁移。普通手机只接收展示名称、可选音色和请求生成的音频，远控编辑也不回显密钥。未配置时不启用。每次朗读检查 Oxygen 凭据、协议、账号状态与小基米和基米思考开关。每个服务进程同时最多转发 4 段，每账号每分钟最多 30 段。它们用于限制短时资源消耗，不是费用上限。建议在供应商后台另设预算。服务端不保存朗读文字和音频，供应商端按其服务条款处理。

普通首页和帖子详情读取允许缺少有效 Oxygen 凭据的已存在账号直接浏览，仍检查功能开关、完全封禁和协议状态。此时使用匿名 UID 返回公开帖子，点赞与收藏状态为空。收藏列表、发布、互动和转发继续校验账号凭据。该读取策略需更新 `jimi_oxygen_server.py`，旧服务端仍会要求首页验证。登录签发的 `oxygen_token` 可恢复个性化状态，凭据的作用域与保存方式见手机端文档。

服务端在程序目录的 `oxygen/` 保存帖子、点赞和收藏的 SQLite 库及用户上传的媒体。停服后将整个目录随现有服务端数据一起迁移。Windows 的「内容与发布 → Oxygen 帖子」和手机远控的「更多 → Oxygen 帖子」可以发布番剧卡、每页浏览十条帖子、打开详情、编辑番剧或下架。下架后，信息流、收藏、旧分享详情及原媒体地址会同时失效。

新版手机首页在排序请求附带 `anime_mode=local`。这条请求跳过服务端自动创建的番剧推荐，已有的未编辑自动推荐也从该模式的首页候选中过滤。管理员发布或编辑的番剧仍可排序展示。已有记录、收藏和分享继续按原 ID 读取。旧客户端请求沿用原有流程。新版手机自己取得的推荐不经过这套帖子存储接口。

发布番剧时填写 Bangumi 条目 ID、片名和简介。可选的补充片源每行一条，格式为 `剧集 ID | 片源名称 | HTTPS 视频直链`。条目 ID 对应 Bangumi 的 `/subject/<id>`，剧集 ID 对应 `/ep/<id>`。同一集可以配置多条线路。请使用适合公开分享的来源，所有用户均能看到片源地址。服务端仅保存这些字段，手机直接从片源读取视频。

首次升级会保留旧帖的编号、隐藏状态、点赞和收藏。只有原内置《罗小黑战记》的旧条目有明确对应关系，自动绑定到 Bangumi 13603。其他旧推荐由管理员在详情中用「编辑番剧和片源」补填对应条目。服务端自带 Blender Foundation 的《大雄兔》作为公开播放示例，条目 49696、剧集 912433，使用 W3C 托管的正片。[原作与 CC BY 3.0 许可](https://peach.blender.org/about/) · [Bangumi 条目](https://bangumi.tv/subject/49696) · [W3C 正片](https://media.w3.org/2010/05/bunny/movie.mp4)

普通 JIMI 登录成功时签发独立的 `oxygen_token`。凭据绑定账号、UID 和当前密码，有效期为 90 天。首页接口读取 `X-JIMI-Oxygen-Token`，聊天转发则在发送请求体顶层读取该凭据。签名密钥存放在 `oxygen/feed.sqlite3` 的 `oxygen_meta` 表，服务端重启或完整迁移时可继续使用。手机在转发时优先复用已登录会话和 Android 加密存储。缺少凭据或服务端明确返回 `OXYGEN_AUTH_REQUIRED` 时，手机通过现有的 `POST /api/oxygen/auth` 就地验证并继续转发。聊天记录只保存分享卡片。严禁将密码、令牌或签名密钥写入日志。实际传输安全取决于部署入口的 HTTPS 配置。

| 接口 | 用途 |
| --- | --- |
| `GET /api/oxygen/feed?phone=…` | 仅返回可见帖子，最多十条。首页加 `ranked=1` 启用按互动、新鲜度和随机性混排的推荐。下一页透传 `next_cursor`。加 `saved=1` 只返回本人收藏。可传 `q` 按片名、正文、作者昵称搜索，最多 100 字；搜索分页继续传同一搜索词。 |
| `GET /api/oxygen/posts/<id>?phone=…` | 分享卡或收藏按当前可见状态重新读取。番剧列表有 `subject_id`；番剧详情另返回 `anime_sources` 数组，每项为 `{episode_id,name,url}`。 |
| `GET /api/oxygen/posts/<id>/forward?phone=…` | 转发给 AI 时重新核对帖子类型、可见性、AI 转发开关和图片的 Plus 权限。普通聊天转发亦验证专属令牌，服务端按帖子生成分享卡。 |
| `POST /api/oxygen/posts` | 文字用 JSON，单图或单视频用 multipart。传 `sender,kind,text,request_id`，文件字段 `file`。multipart 额外带 `X-JIMI-Account`。重试使用同一编号；文字上限 2000 字，照片 8 MiB，视频 32 MiB。 |
| `POST /api/oxygen/posts/<id>/reaction` | 传 `phone,action,enabled`。动作是 `like` 或 `favorite`，状态须为布尔值，可安全重试。 |
| `GET /api/oxygen/media/<id>` | 可见的公开帖子原始媒体，支持 HEAD、Range 和 ETag。加 `preview=1` 读取缩图或视频截图。加 `stream=1` 读取已生成的压缩视频，列表通过 `playback_url` 提供该地址。 |
| `GET /api/oxygen/watch/<id>` | 可见视频帖的同源 HTML 播放页，供使用 WebView 的旧客户端兼容。 |

视频截图和播放副本储存在 `oxygen/video-previews/`。服务端每次最多运行一个后台压缩任务。超过 2 MiB 的视频按原方向和比例编码为长边最多 1280 像素的 H.264 MP4，只有更小的副本才会用于播放。缓存按数量回收，原地址始终服务原文件，分段下载期间可继续读取同一份媒体。旧帖在访问时按需补生成，帖子下架后其预览和播放地址也停止提供内容。

`POST /api/send_msg` 的 `content_type="share"` 支持播放器转发的 `share_data.kind="anime_subject"`。必填正整数 `subject_id` 与番名 `title`，分享某一集时带正整数 `episode_id`。独立于本站帖子编号，客户端随发送请求单独提交 `oxygen_token`。服务端核验身份、转发和番剧开关及好友或群成员关系，通过 `jimi_anime_card.anime_card` 生成持久化卡片。外部网址、凭据和片源不写入卡片。原有首页帖子的 `oxygen_post` 卡继续按帖子编号检查可见性。

上传以 128 KiB 分块写到磁盘。服务端按页查询元数据，媒体由文件响应传输。发布会检查封禁状态、协议和现有文字审核规则。远控下架沿用二次确认、版本校验和管理员审计。测试在独立目录运行 `python -m unittest discover -s tests -p test_oxygen_feed_server.py`。

首页图片可以请求 `media_url` 加 `?preview=1`，新版帖子投影也提供 `preview_url`。生成的 JPEG 预览最长边为 1080 像素，按 EXIF 旋转并将透明区域合成为白底，动画图片转码时取首帧。已经足够小的原图直接复用。原始媒体始终保留，预览失败回落到原图。派生文件保存在 `oxygen/previews`，最多保留 256 份，文件名包含来源状态和预览规格的摘要，重复请求复用结果，删除后可重建。图片解码串行执行以控制服务端瞬时内存。媒体响应允许客户端保存字节，并要求每次复用时验证 ETag；下架和功能开关仍在发送文件或返回 304 前检查。

推荐将点赞与加倍计入的收藏组合为权重，并混入新鲜度和随机性。普通内容少时提高番剧比例，新启用时加入五个经 Bangumi 条目校对的推荐，封面由手机客户端按需读取。服务端在 SQLite 保存至多 512 份、一小时有效的分页顺序，每次读取重新检查帖子可见性。游标过期返回 `FEED_REFRESH_REQUIRED`，客户端提示刷新。管理、收藏和普通搜索沿用原有分页。

服务端和远控的「功能开关 → 聊天附件」分别管理 `chat_images`、`chat_audio`（含录音）、`chat_video` 和 `chat_files`。这四项继承 `send_messages`。服务端在上传和最终发送时检查开关，通用文件入口也按文件名、MIME 和常见文件头识别图片或音视频，执行对应媒体开关。已发送的聊天附件仍可阅读。新发视频帖同时检查「发布视频帖子」与「上传视频」本身的值。
