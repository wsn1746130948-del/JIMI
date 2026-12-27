# 按任务读 JIMI 源码

先在下面找到最接近的现象，再搜索函数名。函数名比行号更适合多人维护，新增注释、合并分支和改动布局后依然能定位。第一次接手还可以看[项目关系图](ARCHITECTURE.md)、[手机端](MOBILE.md)、[服务端与远控](SERVER_REMOTE.md)和[测试环境](BUILD_TEST.md)。

## 一、先确定改哪个程序

| 看到的界面 | 从这里开始 | 执行逻辑通常在哪里 |
| --- | --- | --- |
| 安卓 JIMI | [jimitalk_phone.py](../jimitalk_phone.py) 的 `main`、`MobileUI` | 根目录业务模块、[Flutter 控件](../extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass/lib/src)、[更新与设备服务](../extensions/jimi-update-native/src/flutter/jimi_update_native) |
| Windows 的聊天窗口 | [jimitalk(refresh).py](../jimitalk%28refresh%29.py) 的 `show_main_app` | PySide6、桌面专属的 `jimi_desktop_*.py`，部分协议与手机共用 |
| Windows 的用户管理窗口 | [123.py](../123.py) | 同进程装配 Flask、管理窗口和独立业务存储。定位代码优先用文本搜索，直接导入入口可能初始化真实数据 |
| 安卓管理工具 | [jimi_remote_control.py](../jimi_remote_control.py) 的 `RemoteControlApp` | 远控负责展示和提交。管理员身份、读取和写操作分别在服务器的 accounts、admin、actions 模块处理 |

**先区分功能模式和外观。** Hydrogen 与 Oxygen 由同一程序提供。四种主题 `legacy`、`new`、`millennium`、`liquid` 决定呈现。若只在 Oxygen 的液态玻璃下复现，先用同一账号分别更换模式和主题，确认问题跟随哪一项。定位主题时从 [UI 选择逻辑](../jimi_ui_picker.py) 和 `MobileUI._uses_native_primary` 继续往下查。

## 二、从一次点击追到最后一次写入

### 选择搜索框里轮播的推荐词

1. [SearchSuggestions](../jimi_search_suggestions.py) 用两张卡片轮播。动画中的 `query` 以过半时刻决定当前文字，`accept` 在输入状态变化前固定结果。排查“看到第二季却搜了第一季”时，分别对照动画前半段、后半段和刚结束时的提交值。
2. 在手机入口找 `queue_search`、`perform_normal_search`、`perform_ai_search`。检查本次请求保存的文字和登录会话。网络回包后再读取输入框，可能已经变成用户的下一次输入。
3. 若仅番剧条目错误，继续看 [目录搜索](../jimi_animeko.py) 的 `search_subjects` 与 [播放入口](../jimi_oxygen_anime.py) 的 `watch`。区分“词传错”“目录里没有”“点开了同名作品”。[聊天分享](../jimi_anime_card.py) 用作品编号和可选剧集编号定位。

回归用例在 [test_search_suggestions](../tests/test_search_suggestions.py)、[test_oxygen_feed_anime_search](../tests/test_oxygen_feed_anime_search.py)。

### 修改小基米推荐的问题

先在 [suggestions](../jimi_personalization.py) 认清当前分支。没有增强画像时检查基础收藏和默认候选。手机已有活跃的 [Session](../jimi_reco_mobile.py) 时优先读它的排序结果，冷启动期间可短暂使用默认词。只有继续进入后续候选路径时，才会走到 [local_questions](../jimi_local_questions.py)。所以只改生成提示词，未必能改变手机上实际看到的问题。

| 想改的地方 | 对应实现 | 要同时考虑的条件 |
| --- | --- | --- |
| 允许哪些信号进入 | [policy.py](../jimi_reco/policy.py) 的 `Access.from_jimi`、[bridge.py](../jimi_reco/bridge.py) 的 `JimiPort` | 用户选择、系统实际权限、会话归属与采集起点分别核对。设备侧原生汇总在 `AppUsagePreferences.java` |
| 识别某个题材或作品 | [topics.py](../jimi_reco/topics.py)、[interest_catalog](../jimi_interest_catalog.py) | 先区分本人表达、引用和否定。私有线索不因能用于本机排序就自动成为可同步标签 |
| 停留多久算关注、多久后冷却 | [policy.py](../jimi_reco/policy.py) 的 `Policy`、[profile.py](../jimi_reco/profile.py) 的 `Evidence.add` 和 `Profile.view` | 记录时更新证据，读取时按时间计算衰减。用固定时钟检查同一时刻反复打开不会多扣分 |
| 新增搜索短语或完整问句 | [ideas.py](../jimi_reco/ideas.py) 的 `library`、`starters`，以及 [offers.py](../jimi_reco/offers.py) | 一行依次是主题、任务、搜索短语、问句。仅调整文案时保留原任务标识，避免丢失已积累的选择反馈 |
| 老是推荐同一类 | [ranking.py](../jimi_reco/ranking.py) 的 `_base`、`_prompt_order` 和 [engine.py](../jimi_reco/engine.py) 的 `shown`、`react` | 先看候选池里是否已有别的方向，然后查同屏去重与真实曝光。预取不计兴趣，没点击不等于明确不喜欢 |
| 提示刷新过慢 | [Session._run](../jimi_reco_mobile.py) → `Engine.prompt_batch` → [semantics.py](../jimi_reco/semantics.py) | 行为按序消费，一次刷新复用同一份画像。Model2Vec 计算候选相似度，候选生成与语义打分要分开定位 |

**例子**　新增一条同题材、不同意图的建议，先从 `library` 中找同类条目，确认主题键已登记。新增任务键后用同一组合成兴趣分别请求 `search` 和 `assistant`，检查短语和完整问题都能入选。只模拟展示时验证冷却，模拟明确选择才验证学习。若还要同步新的兴趣类别，另外检查服务端允许的标签与旧版本兼容，不能将新文案直接作为标签上传。

回归用例在 [test_jimi_reco_mobile](../tests/test_jimi_reco_mobile.py)、[test_reco_suggestion_ui](../tests/test_reco_suggestion_ui.py)、[test_personalization](../tests/test_personalization.py)。手机与演示共用根目录的 [jimi_reco](../jimi_reco)。运行演示用例时按[测试说明](BUILD_TEST.md)确认导入路径。

排查推荐刷新时，先看 [Session._drain_jobs 和 _refresh_prompts](../jimi_reco_mobile.py) 如何按顺序消费事件、刷新候选。小基米同屏完整展示一组推荐时批量记一次曝光，每条仍有自己的标识。搜索轮播、只显示部分选项和点击旧按钮时按实际可见条目处理。排查本地生成的问题时，区分 [suggestions](../jimi_personalization.py) 的候选选择和 [recommendation](../jimi_local_questions.py) 的异步生成。

### 排查同一条聊天被重复计分、清空后旧标签回来

三种身份各管一件事。

| 发生的事 | 追踪依据 | 阅读位置 |
| --- | --- | --- |
| 同一设备断网后重试 | 待确认的 `flight`、原 `request_id` 和回执摘要 | [Journal._operation / sync](../jimi_personalization_sync.py) 与 [PortraitStore.update](../jimi_profile_server.py) |
| 两台设备都分析了同一条普通消息 | 会话游标、时间与消息 ID，外加画像版本检查 | `Journal.add_chat` 过滤已处理范围。服务端核实起点，冲突后客户端基于最新快照重新合并 |
| 用户清空后旧设备才上线 | `epoch`、`history_floor`、尚未确认的本地重置 | `clear_profile` → `Journal.queue_reset` → `PortraitStore.reset` → `Session.snapshot_changed` |

服务端在同一事务里保存画像、游标和回执。先查回执再检查常规版本冲突，才能识别已经提交但响应丢失的请求。管理端通过 `admin_view` 读取标签投影，扩展通过 [FunctionSession](../jimi_function_access.py) 的授权和摘要接口读取允许公开的部分。不要把本机引擎缓存、风险提醒或原始内容拼到这些返回值里。参见 [test_profile_server](../tests/test_profile_server.py) 和 [test_function_permissions](../tests/test_function_permissions.py)。

### 首页滑动卡顿、切页后出现上一页的图或声音

- [Feed](../jimi_oxygen_feed.py) 的 `_restore_or_load` 处理已有缓存和首批数据。`_rank_unread` 只重排新增行，排序不可用时保留原始顺序。分页游标由取数方掌管。不要返回丢行或复制行的新列表，曝光反馈按原对象关联。
- [TimelinePage](../jimi_feed_timeline.py) 决定何时替换刷新窗口、复用哪些番剧、在哪个位置插入。排查发帖重试时，先看同一模块的 `PublishDraft` 如何沿用请求编号，再查 [PublishDialog](../jimi_feed_timeline_ui.py) 的按钮和进度更新。`Feed._publish_post` 负责提交和回填。混排、卡片与重试均有[独立测试](../tests/test_feed_timeline.py)。
- `changed` 接到已经发生的翻页。普通相邻滑动用 `_paint_swipe` 更新进出窗口的卡片和变化的媒体，顺序或数量变化要回到 `paint` 对齐整页。新增媒体控件时把创建、退出窗口释放、旧异步结果失效一起检查。
- `MobileUI.navigate_primary` 和 `show_primary` 管目标页。`_advanced_primary_settled`、`_flush_primary_content` 关心动画结束后何时更新内容。跟手位置和导航栏形变看 [primary_pages.dart](../extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass/lib/src/primary_pages.dart) 与 [oxygen_dock.dart](../extensions/jimi-liquid-glass/src/flutter/jimi_liquid_glass/lib/src/oxygen_dock.dart)。导航栏动一下不应要求 Python 重排一整页。
- 流畅度要分开量。Python 测试能发现重复建控件或补丁过大，Flutter 帧耗时、纹理释放和键盘过渡需要真机验证。

回归用例在 [test_oxygen_feed_patches](../tests/test_oxygen_feed_patches.py)、[test_oxygen_shell](../tests/test_oxygen_shell.py)、[test_liquid_page_retention](../tests/test_liquid_page_retention.py)。

### 首页搜索、番剧推荐和聊天列表

- [Feed.search](../jimi_oxygen_feed.py) 管入口和播放器暂停。[SearchState](../jimi_feed_search.py) 管查询版本、游标、两路结果合并与临时展示权限，可用 [纯数据测试](../tests/test_feed_search_state.py) 单独验证。目录返回空数组时应当保留这个结果。只有原生目录不可用时才回退到公开目录。
- [FeedSearch](../jimi_feed_search_ui.py) 的 `alive` 允许被详情页暂时覆盖的搜索页接收结果，`attached` 要求页面处于栈顶才能刷新。返回时由 `resume_anime_covers` 回调补绘。封面任务最多同时运行三个，换词、换图、返回和取消的例子见 [搜索界面测试](../tests/test_oxygen_feed_anime_search.py)。
- [jimi_chat_bubbles](../jimi_chat_bubbles.py) 管普通聊天的头像、气泡、分享和重试。纯文字行使用浅拷贝快照，带嵌套数据的消息继续独立序列化。缓存仍由 `MobileUI.render_chat_messages` 持有。添加好友和入群申请弹窗的生命周期在 [jimi_contact_requests](../jimi_contact_requests.py)。

聊天缓存写入在快照排队时调用 `_next_cache_revision()` 分配版本。系统时间在短时间内可能不变，同一个进程的后续版本仍须严格递增。不要在后台写盘时重新取时间，否则执行顺序会取代消息确认顺序。见 [同一时钟刻度与乱序写入测试](../tests/test_chat_history_budget.py)。

### 小基米能回答，但没有声音

1. 查 [OxygenSearch.send](../jimi_oxygen_search.py)。`_Turn` 保留提问时的账号会话和对话序号。换账号丢弃迟到的回答，同一账号新建对话后旧回答只能回原历史。`_accept_answer` 在自动朗读前检查提问时、回答完成时的开关及页面是否仍可见。手动播放直接看 [AssistantSpeech.toggle](../jimi_assistant_speech.py)。音色选择在 [voice_prefs](../jimi_assistant_voice_prefs.py)。
2. 看 `speech_chunks`、`_synthesize`、`_play`，区分还没合成、收到无效音频、原生播放器未就绪和切页取消。只提前生成下一段，旧任务不能覆盖新回答的播放状态。
3. 服务端 [SpeechServices](../jimi_assistant_speech_server.py) 保存供应商配置，`install_assistant_speech` 注册路由。远控 [RemoteActions](../jimi_remote_actions.py) 的 `speech.save` 保存配置，`speech.select` 切换启用项。新增配置后还要确认当前启用项。模拟失败时不要重放真实付费请求。

普通聊天录音和语音转文字从 [输入器桥](../jimi_chat_composer.py) 与 [chat_composer.dart](../extensions/jimi-update-native/src/flutter/jimi_update_native/lib/src/chat_composer.dart) 查。朗读的离线回归见 [播放](../tests/test_assistant_speech_playback.py) 和 [服务端](../tests/test_assistant_speech_server.py)。

## 三、改动横跨几个模块时

### 消息、通知与加密会话

| 任务 | 阅读顺序 | 容易遗漏的情况 |
| --- | --- | --- |
| 首次打开会话慢或显示错人 | 手机的 `open_chat` → `build_chat_detail` → `_load_chat_cache` → `chat_poll_loop` / `load_chat_messages` | A 的读取慢，用户切到 B 再切回 A。仅核对联系人仍可能接纳第一次 A 的迟到结果，还要核对打开时的代次 |
| 消息已发出但未读数不对 | `send_chat_message`、`mark_chat_read_safely` 与 [服务端](../123.py) 的 `send_msg`、`get_msg`、`mark_read` | 入库、对方收到、实际已读是三个不同状态。联系人列表与会话详情都要检查 |
| 后台通知点开无反应 | [BackgroundMessages.sync / consume_click](../jimi_background_messages.py) → Android 的 `BackgroundMessageService` → [后台收信索引](../jimi_background_inbox.py) | 通知来自旧账号、服务器切换或联系人关系变化时不能直接按通知内容跳转 |
| 群助手没有响应或扣次异常 | [设置弹窗](../jimi_group_assistant_ui.py) → `queue_group_assistant` → [群助手调度](../jimi_group_assistant.py) → `run_group_assistant` | 单次提问与监听模式路径不同。核对触发事件、群主额度和 `finish_group_ai_usage`，不要把排队成功当成回答成功 |
| 临时加密私聊退出后仍显示占用 | [PrivateChat.invite](../jimi_private_chat_ui.py) → 原生 `PrivateChatHost` → [临时中继](../jimi_private_relay.py) | 旧窗口退出通知与下一场邀请可能交错。模拟一方退出后马上重开，确认清理只针对上一场 |
| 升级后加密群归档无法读取 | [SecureGroups.owner / legacy_owner_options](../jimi_secure_groups_ui.py) → 原生 `SecureGroupActivity`、`SecureGroupArchive` → [服务端密文归档](../jimi_secure_groups_server.py) | 升级、关闭群窗口、退出账号分别检查。正常升级应保留原密钥归属，不能把读取失败直接当作退登清理 |

普通聊天缓存、临时密聊和加密群归档有各自的生命周期。新增诊断或清理功能时分别检查 [反馈日志](../jimi_feedback_log.py)、[清理计划](../jimi_storage_cleanup.py) 和 [清理界面](../jimi_storage_ui.py)。不要为了排错记录消息正文、密钥、授权头或原始附件。

### 增加一个可由管理员控制的功能

以“新增一种聊天附件类型”为例，先判断能否沿用既有开关。仅需解释覆盖范围时，先看远控的 `FEATURE_SWITCH_COVERAGE`。确实需要独立控制时按下面顺序逐项核对。

1. [开关定义](../jimi_feature_flags.py) 的 `_ROWS` 生成 `FEATURE_SPECS` 和父子关系。`effective_enabled` 计算实际可用状态。附件还要看 `chat_upload_flags`，防止改了入口但另一种选取方式仍能发送。
2. [服务端开关](../jimi_feature_flags_server.py) 的 `FeatureFlagStore.update` 处理写入和版本冲突。检查路由拦截、[附件上传](../jimi_chat_media_server.py) 以及最终发送三个位置，分别测试上级关闭和仅子项关闭。
3. [手机开关](../jimi_feature_flags_ui.py) 的 `FeatureSwitches.receive` 处理结果。检查入口隐藏、固定入口占位和正在显示的页面。只读会话必须仍有合法的可见内容，不能因为停用输入器导致打开聊天报错。
4. [远控端](../jimi_remote_control.py) 搜索 `_feature_switch_screen` 与 `OXYGEN_SWITCH_GROUPS`。核实新项目所属分组、说明和保存结果，再对照服务端管理窗口。测试 [test_feature_flags_mobile](../tests/test_feature_flags_mobile.py)、[test_feature_flags_server](../tests/test_feature_flags_server.py) 和 [test_remote_controls_ui](../tests/test_remote_controls_ui.py)。

### 修改远控表单或新增写操作

- **读取**　`show_category` → `load_directory` → `load_detail`。列表用 `PageBuffer` 管理分页与保留条数。普通翻页只更新等待状态，换账号、分类或查询条件时要换缓冲区。用户画像沿 [管理接口](../jimi_remote_admin.py) 的 `read_portrait` / `portrait` 核对目标账号。
- **写入**　`open_manage` 读取 [RemoteActions.manage](../jimi_remote_actions.py) 生成的表单，`choose_form` 绑定字段，`submit_form` / `execute_form` 提交。服务端 `execute` 再做校验。新字段若能沿用通用控件，先查服务端表单定义。新增动作还要检查权限、目标、版本、重复请求和审计，不能只给按钮绑定一个回调。
- **长任务**　上传块确认与任务最终完成有不同的进度。上传成功后看 `_start_publication`、`_queue_job` 和 `job`。任务处理期间不需要每次轮询都重新创建整个表单。对应 [远控性能用例](../tests/test_remote_efficiency.py)。
- **账号与设备**　[管理员账号](../jimi_remote_accounts.py)、[传输层](../jimi_remote_transport.py) 和管理接口分别处理绑定、请求封装和服务器校验。普通 JIMI 登录与远控设备登录不能混用。新增远控依赖要检查 [独立打包清单](../build_remote_control.py)。

### 修改 Windows 聊天客户端

[桌面入口](../jimitalk%28refresh%29.py) 中有多处同名的 `navigate_to` 和 `slide_transition`。先搜索所有定义，确认当前执行路径。正常启动后的导航使用后定义的实现。侧栏与页面宿主从 `show_main_app` 查，键盘与滚轮翻帖在 [DesktopOxygenFeed.eventFilter](../jimi_desktop_oxygen.py)。不要把手机的手势接管逻辑带到正在输入文字的桌面窗口。

账号弹窗请求由 `desktop_request_for` 关联登录会话。主线程回调看 `after_desktop_session`。保存登录信息使用 [DesktopLoginStore](../jimi_desktop_credentials.py)，本地收藏使用 [DesktopLibrary](../jimi_desktop_library.py)。如果修改了登录、切换账号或退登，要验证旧请求晚到、退出后重启、同账号重新登录三种情况。桌面离屏回归见 [导航布局](../tests/test_desktop_navigation_layout.py) 和 [首页输入](../tests/test_desktop_feed_stage.py)。

## 四、交付前核对

从 [BUILD_TEST](BUILD_TEST.md) 第一节配置本机解释器与扩展导入路径。按改动范围选择测试，以下命令均在仓库根目录运行。

```powershell
# 查看同名定义，确定真正执行的入口
rg -n '^def (navigate_to|slide_transition)\(' 'jimitalk(refresh).py'

# 用正式推荐模块和假数据验证点击、翻页及账号隔离
python -B -m unittest test_jimi_reco_mobile test_search_suggestions test_oxygen_feed_patches -q

# 区分客户端展示、服务端读取和远控实际执行
python -B -m unittest test_remote_controls_ui test_remote_actions test_remote_efficiency -q
```

**准备发版时再判断分发方式。** [更新协议](../jimi_update_protocol.py) 的 `is_hot_path` 和 `apk_inventory` 按路径与文件内容区分可热更新内容和原生指纹。根目录普通业务模块、`jimi_reco/` 子包、`jimi_update_*` 核心和原生扩展不能一概而论。仅改注释时 Python 语法树可以完全相同，但文件字节仍可能改变新包指纹。客户端是否支持热切换看 [can_hot_update](../jimi_update_client.py)，系统安装时能否少下载看 `_matching_apk_deltas`。两项分开判断。不要用修改信任文件、跳过签名检查或删除用户缓存来解决版本不匹配。

交接时写清楚改了哪些入口、哪些共享字段或数据格式受影响、跑了哪些隔离测试，以及哪些仍要实机确认。没有实际构建、安装或部署时分别注明。
