# 手机端维护地图

### 加密群本地残留

`SecureGroupResidue` 在 Android 独立存储中登记账号摘要与登录期存储范围。登录主界面及退出时按当前账号检查真实存在的归档数据库和 SQLite 伴随文件，仅在确实失去对应密钥且有实际字节时弹窗。扫描会检查用户已解锁、独立 Keystore 探测密钥可访问、别名枚举和精确密钥查询，系统失联或临时取钥错误会中止。能读取别名时，只接受系统明确报告密钥永久失效。清理范围排除人脸模板、其他账号、可读记录及普通聊天，不发送网络请求。用户确认前再次检查文件大小、身份、时间戳和密钥状态；集合变化必须重新确认。日常退登仍先销毁所有加密群历史密钥，再主动清除文件。删除文件失败时保留所有权标记供下次重试，不为了展示弹窗而刻意保留文件。

本文按当前源码梳理 JIMI 手机端，供接手的 AI 或开发者定位修改点。入口是 `jimitalk_phone.py`；四种外观共用 `MobileUI`、账号、聊天、搜索和持久化。名称含 `desktop` 的 `run_desktop_ai` 也是手机端的实际调用路径，不能凭名称删除。

### Oxygen 主页面动效与安全区（2026-11-20）

`jimi_oxygen._Scenes` 管理五个固定页面槽，支持 `direct_primary_motion` 的客户端复用 `JimiPrimaryPages`，由 Flutter 原生轨道绘制完整的左右滑动。聊天、搜索和我的保留控件；首页媒体与生活天气在滑出完成后释放。账号、主题、能力或功能开关变化会使场景失效，旧完成事件不能修改新场景。进入 Oxygen 时清除 Hydrogen 三页宿主的引用，避免其预构建器填入错误的搜索页。旧客户端使用端点驱动的整页位移动画，连续目标合并为一个待处理项。

Oxygen 液态主题的内容卡片和「我的」菜单共用同一套折射和边缘高光。背景模糊半径为 0，饱和度为 1。切换模式或复用控件时，`jimi_liquid_ui.py` 按当前模式重新应用材质。标题渐变和导航栏各自管理背景采样。

Oxygen 原生液态导航会先提交底栏和页面轨道的目标，再挂载目的页的内容。首次进入搜索、生活或重新进入信息流都走这条路径。已挂载的页面直接复用；过期切页任务会检查场景和代次。搜索输入控件挂载后才激活，视频仍等切页落定再启动。无动画的业务跳转会立即准备好目标控件，供转发等后续操作使用。

原生液态切页时，`_Scenes.publish_slide` 先发送轨道、可见性和底栏的变化，再检查进出场两个页面的待提交内容。只有已挂载且根控件未替换的页面能跳过这次父级遍历。普通刷新、独立更新和新控件挂载照常处理。排查切页延迟时可运行 `tests/test_oxygen_shell.py` 的 Flet 补丁测试。

五页轨道按每页实际绘制的物理像素位置通知玻璃控件。底栏复用图标、文字和实时背景滤镜，镜片形变时可以单独重画选中色层和镜片。按压、拖动、升降或祖先移动仍须更新底板的采样坐标。修改后用 Impeller 运行 `oxygen_dock_test.dart` 和 `oxygen_primary_pages_test.dart`，分别核对跨标签点击和页面滑动的重绘次数。

Oxygen 的底栏外层保持 64px 宿主，内部以真实 50px 高度排布。`oxygen_dock.dart` 只在绘制阶段改变外框和垂直位置，不缩放文字；液态轨道始终保留。`NativeLiquidTabs.height/iconSize/expansion` 的默认值保留 Hydrogen 行为。联系人控件的 `edge_to_edge_pages` 默认关闭，Oxygen 开启后将左右内距放进各自页面，同时用 `srcOver` 合成高光，保留实时折射与弹性。

底栏点按使用独立的小脉冲退压，松手后按压程度随即回落，位置弹簧继续移动到所选按钮。持续按住和拖动仍使用完整镜片。顶部好友与群聊选择条保留稳定的材质与文字控件，`FlowDelegate` 在绘制阶段移动镜片和调整横向比例，裁剪区直接监听动画。该选择条同时订阅自身动画和主页面位移，实时材质使用当前全局坐标。按压弹簧在返回动画自然完成后精确归零，避免容差内残留值使静止镜片继续进行无效折射；运动中的材质参数不作截断。

`oxygen_search.dart` 保持两个完整标题的控件身份与字号，连续移动、换色和换层，移动途中没有按宽度裁字。生活页复用 `JimiHeaderViewport` 预留状态栏高度，旧能力路径使用 `SafeArea`。以上原生展示改动需要新客户端 APK，源码检查和离线 Flutter 测试不代表旧安装包已更新，也不等于真机帧率验收。

## 从入口读起

首页搜索从 `jimi_oxygen_feed.Feed.search` 进入。`jimi_feed_search.py` 维护独立于控件的数据，`jimi_feed_search_ui.py` 负责页面生命周期、列表和封面队列。普通聊天行与添加好友弹窗分别在 `jimi_chat_bubbles.py`、`jimi_contact_requests.py`。四个模块随手机端分发，入口和隔离用例见 [源码导航](SOURCE_GUIDE.md)。

液态玻璃导航的局部变换由 `liquid_tabs.dart` 管理。位移、尺寸或动画状态变化会让几何缓存失效。同一帧绘制、命中与坐标换算可以共用结果。`liquid_surface.dart` 复用本地轮廓和描边画笔，屏幕坐标和背景折射继续随移动更新。验证时分别检查长距离点按、拖动和尺寸变化，使用真机确认折射与文字位置。

### 安卓加密群

同机、同账号保持登录时，覆盖安装与热更新均沿用旧的 `secure_group_scope`。设备签名和各群的归档密钥仍在 Android Keystore，密文和 MLS 状态仍在应用私有存储。升级时沿用原包名和兼容签名。系统暂时读不到已登记的设备密钥时提示重试，保留原数据。早期版本在 UID 同步前写入的账号摘要仅可在原登录期内匹配。主动退出账号、群成员授权撤销或群解散时仍按各自范围清除密钥。卸载、清除应用数据或换机后无法靠账号密码还原旧密钥。

启动时 `LocalStore` 会区分首次安装和尚未成功读取原设置。读取失败时停在“重新读取”，保留设置文件中的登录期标识。用户主动退出时先持久化退出意图，写盘成功后才要求原生组件销毁密钥。

普通群聊列表末尾仅展示统一入口。Flet 与 Compose 均进入同一个 Android 受保护窗口。该窗口要求 Android 8 或以上、硬件保护的设备密钥、HTTPS 和前置摄像头。Flet 负责登录状态与入口，群会话、MLS 密钥、解密后的历史和照片只在原生组件里处理。群成员首次批准新设备之前，应与对方通过可信渠道核对设备指纹。

进入加密群时将当前 JIMI 调色板传给受保护窗口。群列表、标题栏、消息气泡与输入栏据此渲染。原生按钮直接使用 APK 随 Flutter 打包的 Material Icons 字体，字形不可用时显示文字。

进入时先在后台线程准备本机模型，再启动前摄。用户正对镜头，客户端自动从不同时间的清晰正脸帧采样。CameraX 可能在请求 RGBA 时交付原始三平面 YUV，两种格式均转换至同一全幅检测流程。绿框表示正在采集有效正脸。打开群列表前会等待一秒内的正常观察结果，等待时保留核验页。模型冷启动单独计时。核验画面不写入日志或磁盘。

核验页用已转正的输入帧显示低分辨率镜像，便于本人对齐。进入群列表或退出核验时立即清除预览并丢弃待显示的帧。YuNet 在两种尺寸上检查完整视野，暗光时额外检测提亮后的画面。同一帧里不同尺寸的人脸框会按位置、重叠区域和五官位置合并。只有位置足以区分才报告多人，有歧义则等下一帧。活体检查、首次录入和身份比对使用相机实际拍到的像素。全画面连续三帧接近纯黑时提示检查镜头和系统相机开关。

前摄刚打开时，CameraX 在支持的机型上对取景框中心短暂测光、对焦，三秒后恢复相机默认控制。JIMI 先测取景框内圈，有可靠人脸后改测脸部中央。面部持续偏暗会让 Android 受保护窗口的四边渐亮，给前摄提供实际照明。首次身份采样会等待屏幕补光与相机曝光稳定，已经开始的安全监测继续逐帧运行。启用后的补光会维持到退出保护窗口，并在退出时恢复原窗口亮度。

自拍预览中的椭圆引导框用来帮助用户对正镜头。下方提示反映当前采集状态，前摄仍检查整个视野。

受保护窗口因核验失败、授权失效、环境异常或群列表加载失败而关闭时，通过 Android Activity 结果返回简短原因。宿主恢复到前台后弹出提示，用户可以确认并关闭。返回值不含人脸特征、群标识或聊天内容。设备心跳遇到暂时的网络中断时，在服务端上次确认的本地授权期限内重试；撤权或到期立即锁定。

按当前账号读取本机加密的人脸模板。首次录入时，在多帧正脸都通过静默活体检测、面部特征相符后才保存特征。同一次采集差异过大时，清除临时样本并提示重新采集。已有模板时，每次进入受保护区域都会比对当次正脸和已存模板，沿用 SFace 特征格式及 0.45 的余弦相似度门槛。无法读取已有模板时终止核验。

活体分数至少 0.80 的帧才可用于录入或身份比对。判断不确定时自动重采，持续采不到合格正脸时在锁定页面提供重试。重试清除本轮采集进度，继续使用当前账号的授权和模板。

通过后，群列表、群内容和照片预览在后台监测可见人脸数量与疑似其他手机。短暂波动在后台复核，群内容保持可见。确认异常后直接关闭受保护窗口。同一异常需至少三帧，采样跨度至少 350 毫秒。连续四秒缺少正常观察也会关闭并提示原因。前摄判断视野中是否出现疑似手机。

退出受保护窗口时锁定，主动退出账号时先持久化待销毁标记，再清除本次登录的设备密钥、归档与各群独立密钥。清理未完成时，下次启动继续处理。人脸模板单独按账号加密保存。无恢复码；原设备离线可以稍后批准入群，所有可信成员都失去密钥时需创建独立新群。

加密群窗口在展示前和查看期间核对成员资格，普通主界面在服务器连通时使用仅能处理清理回执的设备签名请求。网络错误不能解释成踢人。客户端收到有效撤销或解散回执后，按群删除本地密钥、密文、索引与暂存附件，然后确认回执。未联网或未运行的设备须在再次联网后执行删除。

附件分块使用独立随机 AES-GCM 密钥，密钥、文件名和 MIME 放入 MLS 消息。离开保护窗口使用系统文件选择器会触发重新核验，临时附件仅在进程内保存五分钟。图片预览位于同一受保护窗口，可双击铺满宽度查看长图。摄像头检测只覆盖可视范围，准确率与退出延迟需要在目标设备实测。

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

### Oxygen 小基米朗读

管理员在「AI 服务 → 语音模型」启用云端服务。手机启动和打开 Oxygen「我的 → 搜索偏好」时通过现有 AI 配置同步展示名及音色列表。语音密钥不下发。首个音色是默认选项，管理员更换模型后，旧音色不再支持时使用新模型的首项。阿里百炼的「小野杏」使用 `Ono Anna`，能识别旧手机设置中的 `Ono_Anna`。

每条回复下方可以点按朗读、暂停或继续。标题旁扬声器控制新回答的自动朗读。旧版本机的自动朗读开关不会自动开启云端传输。新开关 `cloud_auto` 和音色仍在 `assistant_read_aloud` 中按账号和服务端隔离。未启用模型时不提交文字。用户开启朗读后，当前回答的可读文本经 JIMI 服务端交给选定的云端服务，需联网。聊天语音、语音转文字、MiniMind 推荐独立运行。

`jimi_assistant_speech.py` 使用 Oxygen 账号凭据经 HTTPS 调用 `POST /api/oxygen/assistant/speech/clip`，关闭自动重试和 HTTP 回退。短回答整段合成，长回答优先按自然停顿分段，每次最多 300 字符，最多预取下一段。服务端校验后续分段的配置版本，变更供应商时停止并提示重播。停播会丢弃迟到结果，已经送达供应商的片段可能仍计费。

`assistant_audio` 在安卓端独立播放 MP3 或 WAV，文件临时保存在应用私有的 `chat_media/<scope>/assistant_speech`。播放或取消后清理，下次使用也会清理中断留下的旧片段。账号变化或离开对话会使旧任务失效。升级原生客户端后 `LegacySpeechFiles` 在后台清理旧朗读模型解包文件。测试见 `test_assistant_speech_playback.py`、`test_ai_model_preferences.py` 和 `LegacySpeechFilesTest`。

### 用户协议与隐私政策

手机设置阅读页、登录前的阅读弹窗和同意流程共用协议阅读组件。管理员导入 Word 并发布后，新客户端按页显示服务端排好的原文，点开页面即可放大表格、插图和图表。可切换到文字版以复制文字。Windows 客户端也支持排版页和文字版。页面元数据及同源资源地址由 `jimi_policy_pages.py` 解析；网络出错时仍可阅读已获取的文字。

直接输入的协议继续支持 Markdown，包括 `**重点**`、表格、图片和附件链接。要保留 Word 里的图形和单元格布局，请在发布端选择“导入 Word”。旧客户端使用随协议下发的文字版。

### 增强个性化推荐

「我的 → 搜索偏好」的推荐板块显示标题和蓝色的「更多」，点开可查看用途、协议和管理授权。Android 登录后的主界面为尚未选择的账号显示居中提示，可直接查看政策、同意或不同意。主界面在后台挂载时，回到前台会补上提示。原生欢迎片、账号门禁和其他已打开的弹窗优先。选择按服务端、账号及用户标识保存在本机。

首次确认增强个性化推荐时，默认启用普通聊天分析和天气页已获授权的城市定位。用户可单独关闭这两项，更新不会自动扩大已有账号的授权。天气页只使用用户主动查看时获得的城市，常用城市需不同日期多次定位才会更新。

应用列表与应用使用情况分两次确认。用户同意读取列表后，在提供系统级 `com.android.permission.GET_INSTALLED_APPS` 运行时权限的设备上，请求该权限。标准 Android 通过清单的 `<queries>` 查询可从桌面打开的应用。原生桥根据已知应用、系统分类和用途明确的启动器名称提取预定义标签。阅读、修图、编曲等用途可以参与两处推荐。无法确定用途的应用会跳过，原始应用列表和名称留在原生层。同一次使用返回的名称、类型和大类在近期上下文中合并，优先保留具体线索。

手动授权入口在「我的 → 搜索偏好 → 增强个性化推荐 → 更多 → 打开系统应用列表权限设置」。同意使用应用列表后，用户随时可以点开检查。读取失败时的提示也提供「打开系统设置」。小米、Redmi 和 POCO 优先打开系统安全中心中 JIMI 的权限页。通用路径依次尝试 JIMI 应用详情和系统应用管理。返回前台时重新检查实际授权。[小米权限管理入口](https://dev.mi.com/docs/appsmarket/technical_docs/adaptation_FAQ/) · [Android 应用可见性](https://developer.android.com/training/package-visibility/declaring)

成功读取列表后再询问使用情况。同意后优先打开 JIMI 的「使用情况访问」系统页，不支持直达时打开系统的使用情况访问列表。应用内开关保存当前账号的选择，系统授权通过 Android AppOps 复核。进入推荐详情和回到前台时都会复核授权。系统撤权或账号清空画像后，丢弃已有的时段结果和正在进行的读取。重新授权及跨设备清空的时间均会限制下一次查询的起点。

原生层从系统尚可提供的最近七天记录中查询前台活动，依据手机当地时间分为四段。凌晨为 0–6 时，上午为 6–12 时，下午为 12–18 时，晚间为 18–24 时。同一时段在至少两个不同日期各累计五分钟，才形成时段线索。锁屏和未完成的活动不用于推定时段。如果系统只提供每日汇总，仍可参考重复使用，介绍中不会猜测打开时间。原始包名、逐次时间和时段摘要均不写入服务端画像。

手机使用 `jimi_local_portrait.py` 将已授权的应用线索、JIMI 内主动关注的公开作品、题材和已同步兴趣交给随包的中文 Model2Vec 编码器，按证据强度和语义相关度排序。推理按账号在后台线程合并执行，证据和时段相同可复用结果。搜索建议、小基米推荐问题及 Oxygen 首页新一批内容共用 `recommendation_interests`。手机设置提供授权、撤回、清除与重建操作。选中账号的画像详情仅在服务端控制台和手机远控的「用户管理 → 用户详情 → 用户画像」显示。

`jimi_personalization.py` 接收端侧信号并提供本机候选。普通帖子的短停留只影响本机会话，番剧点开后仅记短期上下文，点赞、收藏、分享或有效观看才进入长期学习。加密会话和小功能的 WebView 维持原有数据边界。风险提醒在本机触发，对用户状态和额度无影响。后台同步仅在通过校验的 HTTPS 上运行，旧版 HTTP 路线继续可用于已有功能。

`jimi_personalization_sync.py` 用现有服务端消息 ID 派生不透明的会话水位。在本机按顺序处理可用历史，用版本、代次与事务回执合并手机和电脑的信号。普通清除会同步重置并拦截清除时间之前的记录。「重建推荐画像」需单独确认并授权聊天，之后重扫本机已有的普通聊天。首次启动和聊天收到新记录复用现有缓存，画像任务不会请求补拉正文。

搜索框和小基米欢迎页会参考本账号尚待同步的普通聊天和 AI 提问类别。手机在后台从已有队列计算类别分数，跳过服务器已确认的消息，按最后观察时间衰减。候选排序取本机与已确认分数中的较高者。刷新页面不会把这些分数再次记入画像。撤回聊天分析会立即清空这部分推荐依据。

启用本地推荐模型时，最近一天本人谈到的篮球、具体作品等公开题材也能影响这两处候选。内存仅保留最多 16 个目录标签和各自最近出现的时间，重复扫描同一条消息不会增加权重。原生读取应用使用记录超时后，手机先复核系统授权。两项权限仍然有效时，近期有效的摘要可临时继续使用，应用在前台延后重试。权限失效或无法确认时立即停止使用该来源。

公开内容的收藏、分享和搜索可以贡献具体作品及类型，例如《命运石之门》、科幻番剧或开放世界游戏。番剧种类取自目录条目的已知编号和类型标签。未收录作品的番名仅用于本机推荐。后台心跳在应用可见且到达下次检查时间时刷新已授权的应用摘要，每次读取覆盖上次快照。普通聊天同步仍限于大类。旧授权升级后需主动同意同步具体作品和类型。

首页只调整每批尚未展示的候选，保留原分页和发现内容。搜索词与小基米问题分别记录实际显示过的内容。搜索框展示完一批就接着从尚未展示的候选中取下一批，普通轮播使用已算好的分数。小基米会优先展示尚未出现、且主题有区别的问题。增强推荐只在本机按账号保留最近 48 条展示指纹，基础模式的展示记忆仅在当前会话有效。调整候选问法见 `jimi_personalization.py`，扩充细分类和公开作品目录见 `jimi_interest_catalog.py`。

小基米在生成候选时先读取近期意图。主动搜索、成功发送的本人提问、公开番剧互动以及公开帖的主动互动，通过 `jimi_assistant_intents.py` 提取已知主题和目的。例如配队、世界观、观看顺序和排查故障分别召回不同的问题。本人提问需聊天分析授权。近期意图与点选偏好按账号暂存在内存中，搜索和提问线索最多保留 12 小时。打开番剧的短期线索为 45 分钟，显式互动为 4 小时。展示过的问题在本次运行期间进入 30 分钟冷却。待选项较少时可显示少于三项。建议发送成功只加强相应问法的偏好，对话历史仍保存该轮，画像回扫跳过推荐的首轮。

端侧画像按作品和细类提供近期、积累中和稳定三个阶段，以及证据强度、来源和可用的应用使用时段。未来功能可以用自己声明的公开主题标签调用 `LocalPortrait.matching_strength`。默认匹配有持续证据的稳定兴趣。画像详情的后台查看仍由现有已授权同步的长期标签提供。

Oxygen 的搜索占位词和小基米欢迎页共用 `jimi_local_questions.py`。基础推荐使用公共候选，每次进入时轮换，并结合本账号主动收藏的公开主题排序。开启增强推荐和本地模型后，Model2Vec 排序候选，MiniMind2 在当前可见的空白页面生成问题。小基米每轮最多串行生成三个问题，第一条通过校验就可展示，搜索框每轮生成一条。没有近期线索时从公开主题起步。有线索时优先考虑本人的近期操作，其余位置也可参考其他兴趣。生成失败的空位沿用已排序候选。短暂划过页面、切换账号、输入问题及撤回授权时会跳过任务或丢弃迟到的结果。同一轮候选重新排序会保留已生成的问句。

短期线索按账号暂存在内存。历史回扫仅从本账号最近三小时的普通消息保留少量已确认的本人发言，排除转发、引用和加密会话。应用使用情况授权允许读取近半小时内结束的已知应用活动。首次推理会在应用私有目录解出约 64 MB 的权重。Android 端按需运行 CPU 推理，限制为一个后台任务，每次生成后释放模型和会话。

「我的 → 搜索偏好 → 增强个性化推荐 → 更多」里的「基础个性化推荐」和「小基米回答参考我的兴趣」按账号默认开启，可分别关闭。基础推荐在当前账号收藏公开帖子或番剧时记下主题，用于首页排序、搜索建议和小基米推荐；取消收藏时移除对应线索。旧版本无法确认账号归属的收藏不参与计算。未同意增强推荐时，基础推荐在本机工作，不创建增强画像或启动画像同步。

小基米在每次提问发出前重新检查开关，有匹配的兴趣时才向所选 AI 提供最多三个公开标签，例如科幻番剧或古典音乐。增强推荐提供稳定的兴趣标签，基础推荐可提供多条不同公开收藏共同支持的标签。位置、应用名单、收藏正文和近期发言不进入这段系统提示。已手动关闭的设置在重启和切换账号后继续有效。

Oxygen 搜索框空闲时轮换建议。「搜索」和「基米思考」在点按时读取输入框，有手动输入就提交输入，否则提交当时显示的完整推荐词。含有季数的推荐也走所点按钮对应的入口。普通搜索保留输入框中的原文，内容库匹配时忽略汉字间的空格，完整匹配置前。

安卓返回会先关闭网页、详情或键盘，再从搜索结果回到公告和功能。恢复搜索首页时使本次请求失效，已经在读磁盘缓存或更新目录的旧任务不能再覆盖首页。液态玻璃的 Compose 搜索结果有独立的显示状态，返回时需与 Flet 结果面板同时处理。

小基米首屏的建议条落下并过渡为已发送消息，Flutter 用同一条动画连接来源条和真实气泡。横向拖动搜索与小基米页面时，标题在 Flutter 内跟随手势，分页落定后才向 Python 提交通知。固定版本的 Model2Vec 中文权重与分词器随 Android 客户端分发，首次使用可直接离线排序。详情页可关闭本地推荐模型，继续使用基础推荐。[模型出处](https://huggingface.co/Jarbas/m2v-256-bge-large-zh-v1.5)

小基米的「最近」抽屉会先准备前 10 条对话供侧滑预览，打开后补全本机保存的对话。收到回答时复用标题和记录均未变化的列表项，切换账号或拆除搜索页时释放这些控件。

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

Oxygen 的 Flutter 内容卡片和菜单通过 `_configure_surface` 标记 `oxygen_content_card`。原生端保留卡片的 Flet 内容和镜片控件，在绘制时读取手指位置和压力。交互卡同时订阅页面移动和自身按压，装饰卡直接随页面运动刷新折射。切换版本并复用控件时需重新设置该标记。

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

签名包声明 `personalization.read` 后，可调用 `personalization.get`。每次打开该功能首次调用时由原生弹窗单独确认。宿主在回传前复核账号和本次授权，再从当前可用的推荐数据投影最多八个目录标签。声明该权限的包只出现在支持它的宿主目录中。权限详情、拒绝和撤销继续使用同一套功能窗口控件。

功能窗口的生命周期只在返回、退出、分享、宿主撤销、账号切换或系统回收时结束。熄屏和切后台只让 `WebView` 暂停（`onStop` 调 `onPause`），不能再靠 `onStop -> closeSession()` 关会话，否则用户从锁屏回来会被退回搜索页；`_pump` 也要把桥接超时当作暂时无响应重试，而不是当成窗口已关闭。

功能入口图标框只有一个标准：**50×50、圆角 15，封面居中裁切铺满**。Compose（`FunctionsGrid.kt`）、Flutter（`functions_grid.dart`）、旧版 Python 网格和功能管理页缩略图必须使用同一组值；任何一处留 padding 或用 `Fit` 缩放，都会让不同功能的图标看起来大小不一。

## 生命周期、导航和异步结果归属

同一手机号重新登录、返回后重开同一房间、同一页面重建，都是不同生命周期；单看 ID 或 tab 会接受迟到结果。

| 标识/检查 | 保护范围 | 主要位置 |
| --- | --- | --- |
| `_cache_scope()` | 服务端与手机号派生的缓存命名空间。公网 HTTPS 与樱花映射到旧地址的缓存 | 联系人、聊天缓存、媒体、历史、收藏 |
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

普通聊天的独立附件开关为 `chat_images`、`chat_audio`（包括语音消息）、`chat_video` 和 `chat_files`，均受发送消息总开关控制。通用文件选择器选中已知图片或音视频文件时也检查对应媒体开关。原生输入栏按照允许类型显示按钮，Python 在选择、上传、重试和提交时再次检查。语音转文字生成文字草稿，受文字发送权限控制。

Oxygen 的搜索页通过 `OxygenSearch.build(search_body)` 嵌入原主题的搜索内容。`JimiOxygenSearch` 在 Flutter 中联动分页位置和叠字标题。能力探测沿用 `chat_composer_capabilities` revision 1，并读取可选的 `oxygen` 字段。旧壳使用 Flet 分页入口。按住转文字复用 `ChatComposer` 的本地引擎，松开后用户可编辑、发送。最近对话复用当前账号的 AI 搜索记录。`begin_share` 检查权限，`open_shared` 只放置待提问内容，用户点击发送后由 `_run_ai` 统一处理模型、Plus 和额度。动漫只引用片名，视频引用帖子简介，图片经 Plus 与模型检查后临时读取，完成后删除临时副本。转发会话对支持联网的模型打开本次联网请求。

转发的图片帖在当前账号的对话记录中增加 `oxygen_photo_id`，值为原图的数字编号字符串。每次实际提问都重新校验转发权限、Plus 和模型能力，从当前服务端的公开媒体接口读取原图，并把它作为本轮附件发给模型。临时副本按请求清理，历史中只保留编号和对话文本。从「最近」恢复时按本账号记录取回引用，新对话会清空引用。图片下架或读取失败时保留问题草稿，模型调用和额度预约均未开始。超过模型的历史消息上限时，转发会话为原帖和首轮回答保留位置。旧记录缺少图片编号时只能恢复文字。

小基米对话复用 `JimiFloatingChat` 的全高视口。原生分页通过 `float_assistant_header` 将标题叠在内容上方，搜索和最近对话沿用原来的顶部间距。额度提示固定在最近对话页的标题与历史列表之间，心跳仍更新原来的额度控件，不随历史列表滚动。小基米的引用和输入栏悬浮在消息之上，运行时测量栏高，给首尾消息预留滚动距离；空标题占位仅传递原生标题与状态栏的滚动起点。输入框增高时，列表仍占用完整视口。`FloatingChat.header_fade_extent/header_fade_inset` 默认均为零；只有 Oxygen 原生小基米页启用 28/16，让回答在标题下方约 9px 开始向上渐隐，遮罩只处理消息，不影响标题、输入器或背景图片。旧客户端忽略新增展示字段，普通聊天不启用此渐隐；完整原生效果需要新版 APK。

语音气泡的播放按钮和波形进度位于同一个 32dp 高的内容行。波形条布局高度固定为 20dp，动画只改变 `scale`，不能恢复为每个采样周期修改 `height`，否则插值时会反复改变气泡高度。这里使用统一缩放数值，Flet 0.86.5 的单轴动画缩放会同时填写 Flutter 的 scale 与 scaleY，引发断言错误。滑动波形可以调整进度，媒体消息隐藏时间，文字消息保留时间。

### Android 端侧推荐

手机从 `MobileUI.mobile_recommendations` 启用适配。入口为 `jimi_personalization._profile → _load → jimi_reco_mobile.activate`。只有已有账号同意增强推荐且本机模型开启时，才建立一份绑定当前账号、服务器和登录会话的 `Session`。基础推荐和未授权路径保持原来的行为。桌面客户端没有开启这个适配器。

- `jimi_reco/` 是共享的 Python 引擎。手机通过串行任务处理本机历史、原生汇总、画像同步快照与反馈。界面同步读取已算好的结果。模型复用已有 Model2Vec 权重。具体问题来自候选库、公开作品和活动组合，排序器用真实点击、成功互动更新权重。只有显示过的问题才进入重复抑制。
- `jimi_search_suggestions.py` 在滑动过渡的中点切换当前词。提交时立即固定整行、记录 ID、发起时间和登录态。`jimi_oxygen_search.py` 只在欢迎界面实际挂载时登记问题。推荐词进入历史时带 `profile_suggested_first`，防止生成的问题变成本人新写的兴趣证据。
- `jimi_oxygen_feed.py` 分别对新帖子和新番剧批次排序，保持游标、当前位置和原有穿插比例。预读不算主动观看。视频使用播放器确认的观看事件。普通文字只在前台有效停留后计短期信号。收藏、分享、点赞等在操作成功后送入。番剧卡片可以补充新问题的候选，目录本身不算兴趣。
- 应用列表与使用统计复用原生授权和时间范围，只在内存接收经筛选的标签、分时段分数和近期使用摘要。聊天只接本人普通消息，按消息流去重。天气只接现有定位流程确认的城市。沿用现有 AI 偏好和小功能授权检查，推荐模块不直接对外发送数据。
- 缓存名为 `recommendations_v1:<uid>`，随现有账号缓存写入。内容包括有界权重、去重摘要和授权时间边界。不要上传此缓存。同步只读 `Journal.recommendation_snapshot()` 的当前代次、版本、重置时间和允许的标签，原始记录不会通过此接口补传。撤权、清除、重建或退出使对应在途结果失效。版本升级不需要手动迁移。

### Hydrogen 与 Oxygen

液态玻璃的底栏在本机响应点击。Oxygen 在空闲时准备聊天和“我的”，首次进入仍未准备好的页面时，先提交底栏和页面滑动目标，再填充目的页。联系人刷新在滑动结束后进行。Flutter 的底栏与页面通过 `PrimaryNavigationGate` 暂停触摸，仅当前目标的结束事件可以解锁；失去结束事件时由定时器恢复。Hydrogen 的 Compose 底栏先移动镜片，随后一帧驱动页面过渡，页面动画报告结束后恢复触摸。

小基米在同一个倒序 `ListView` 中显示待答问题和回复，零偏移对应输入框旁的最新消息。点击“查看更早的对话”只扩大当前窗口。模型接收的上下文可以截短，历史仍保存完整问答。

从播放器或首页转发番剧给好友、群聊时，优先复用当前登录或 Android 加密保存的转发凭据。需要重新验证时保留收件人、剧集和原消息编号。只有明确的授权拒绝会触发验证后重试。直接把番剧交给小基米时，手机将已经显示的片名放入提问框。

在“我的”的常规设置和 JIMI Plus 之间切换版本。设备偏好 `edition` 缺省为 Hydrogen，主题仍由 `ui_version` 单独控制。Oxygen 的五栏顺序固定为生活、搜索、首页、聊天、我的。服务端关闭固定栏目时，保留导航位置并清空栏目内容。关闭 Oxygen 总开关时回到 Hydrogen，收到新的开关快照后重新判断。

`edition_switch` 单独控制两种模式的切换按钮，默认开启。手机每次进入前台拉取一次功能配置，VPS 直连与樱花备用线路共用同一份配置缓存。Flet 菜单、Compose 投影和点击回调共用该开关。关闭时继续使用当前模式，保留设备偏好 `edition`。正在打开二级页面时，Flet 的「我的」会在返回后重绘。

`jimi_oxygen.py` 负责两种导航之间的切换和 Oxygen 收藏分类。Flutter 的 `OxygenDockView` 负责贴底与悬浮之间的动画，并在 220 毫秒的形变期间锁住底栏。三个 Hydrogen 导航索引不能用于此页面。普通聊天查看长图使用按宽度布局的纵向列表，密聊中的 `PrivatePhotoView` 只变换原生安全窗口中已有的图像。

`jimi_oxygen_feed.py` 维护当前账号的一页展示和有限的帖子缓存。离开首页时释放播放器和控件，切换账号或退出 Oxygen 时清理内存。图片、视频、番剧选集与帖子转发各有独立显示路径。点击模式按钮直接进入 Oxygen，公开首页、帖子搜索和详情读取支持匿名浏览。发布、互动、收藏和转发复用普通登录签发的凭据。发布时若授权失效，保留当前草稿并提示重新登录；转发使用本节的就地验证流程。Android 的 `oxygen_grant` 桥通过 Keystore 加密 Oxygen 凭证，按服务端、账号和本次登录隔离，设置文件仅存登录作用域的随机标识。服务端的发布、身份校验与分页接口见 [服务端和远控文档](SERVER_REMOTE.md)。

主壳切换页签时 `leave_home` 保留最多 60 张卡片与当前位置，释放视频和卡片控件。`dispose` 使原账号的在途请求失效。首页请求 `ranked=1&anime_mode=local`，下一页透传服务端游标。番剧开关开启时，手机从 Bangumi 动画目录分别分页读取近 120 天播出的新番和评分至少 8 分、至少 100 人评分的番剧，打乱后补入结果。普通帖子满一页时仍尝试插入两条自动推荐。首次加载先展示普通帖子，获得推荐后插入当前页之后的未读区域。主目录失败或返回空页时，集成版通过 `JimiAnimeCatalog` 使用 Animeko 趋势目录作为备用来源，两种目录分别记录分页位置。番剧从手机请求，推荐卡收藏复用账号本地的番剧收藏，转发使用条目编号。JIMI 服务端不保存这些推荐帖。

翻页复用仍挂载的分页容器，刷新后创建新的可变容器，避免 Flet 冻结有相同键的旧控件。普通首页转发引用帖子 ID，播放器转发引用番剧及可选的剧集 ID。发送时单独附加 Oxygen 凭据。图片帖转发沿用 Plus 限制。

首页快照使用账号和服务器共同确定的本地缓存范围，最多保留 60 张卡片和当前卡片编号，24 小时内再次打开先恢复这个位置。靠近末尾时补取下一页，服务端游标按本次会话重新取得。图片和视频预览图最多缓存 128 张、共 32 MiB，后台只处理当前页附近的预览。Media3 每次最多预取接下来两条视频各 1.5 MiB，所读视频分段共用上限 80 MiB 的磁盘缓存。

生活页通过 `jimi_weather.py` 显示地区、当前温度、今日温差、湿度和风速，沿用现有卡片与主题，界面不显示天气数据来源。入口受 `oxygen_life` 控制。首次点“开启定位天气”时说明位置用途，再请求 Android 的 `ACCESS_COARSE_LOCATION`。只在生活页获取一次位置，离开页面或应用进入后台时注销监听，用户拒绝后提供系统设置和重新获取入口。

定位链路为 Python `UpdateNative.weather_location` → Dart 同名方法 → `WeatherLocation.java`。有界前台定位最久 15 秒，系统权限确认等待最多 60 秒。系统地区名查询最多等待 1.8 秒，旧系统 Geocoder 最多占一条无排队线程。离页、宿主重建或引擎销毁都会取消本次请求并使迟到的结果失效。

天气直接使用开源项目 [wttr.in 的 JSON API](https://github.com/chubin/wttr.in)，主域名失败后只重试官方备用域名 `wttr.is`。请求仅携带四舍五入到两位小数的坐标，程序无须提供管理员联系方式或 API Key。网络读取有大小和超时限制，只保留一份 `weather_cache.json`，相同地区缓存 30 分钟，避免连续点击重复下载。服务是外部公共接口，部署后的中国移动网络可达性和真机定位需另行验证。缓存只包含粗略坐标和天气摘要，不保存定位轨迹或账号凭据。

Oxygen 首页在账号缓存中一起保存帖子、阅读位置和服务端分页游标。恢复页面时先显示缓存，接近末尾或未读区缺少自动推荐时补取下一批。服务端游标耗尽后仍可继续加载本地推荐，间隔最多每分钟重新查询一次帖子。游标过期时从当期推荐列表重新取一页，按帖子 ID 去重。帖子请求失败时保留已读帖子。番剧开关开启且刷新时两边目录都未提供新推荐，沿用已有的自动番剧卡片。

手机按账号和服务器独立缓存最多 64 个成功获取的自动推荐条目，首页快照失效后仍可读取。这份缓存只由在线结果更新。当在线目录无可用推荐时，优先复用缓存，再补入随安装包发布的 `assets/oxygen_anime_seed.json`。内置清单由 [Bangumi 公开 API](https://bangumi.github.io/api/) 生成，包含条目 ID、名称、日期、评分和封面链接。Android 普通版和 Animeko 集成版构建时都会验证该文件存在，热更新使用原有签名资源路径。封面缓存未命中且网络不可用时，卡片仍显示番名。番剧入口继续受 `oxygen_anime` 控制。

首页左上角的搜索按标题、正文或作者分批查询本站帖子，复用 `/api/oxygen/feed` 的 `q` 参数和游标。启用番剧时并行查询动画目录，按条目 ID 合并结果。外部目录超时仍可浏览站内结果。搜索开关为 `oxygen_feed_search`，底栏搜索继续打开原有综合搜索。切换查询、返回或切换账号时丢弃旧结果。

首页搜索停输 450 毫秒后自动提交当前关键词，键盘可立即提交。集成版通过私有 `JimiAnimeCatalog` 把关键词交给 Animeko 自身的 `AniSubjectSearchService`，在 JIMI 里绘制最多 20 个带封面、番名和简介的可点击结果。宿主缺失、搜索失败或超时时回退到 Bangumi 公共目录。原生搜索成功返回空列表时保留空结果。JIMI 的聊天凭据与播放器检索分别处理。

原生搜索在每次查询时读取 Animeko 的内容显示偏好。选择“隐藏”时排除标记条目，默认的“模糊”模式以 `requires_reveal` 指示 JIMI 搜索结果逐条点击显示，用户选择“显示”时可以直接查看。原生搜索遇到 401、403 或 451 时保留空结果。首页自动推荐继续只选公开可展示条目。

Oxygen 搜索和番剧库共用带 16:9 圆角封面的结果行。内嵌 Animeko 的搜索会同时返回片名、封面地址及可用的播出日期、评分，并暂存最近 128 个条目的原始封面地址。手机通过私有 `JimiAnimeCatalog.cover` 传递条目编号、可选的 Bangumi 封面地址及 `thumbnail` 标志。原生层优先使用 Animeko 搜索返回的地址或本机保存的条目信息，必要时再按编号读取 Animeko 详情。首页、搜索和 Animeko 详情复用 Sketch 下载缓存和图片加载器。原生层验证缓存文件后将路径交给 Flutter 直接解码，已有原图按原文件显示。无法共享缓存文件时，原生层从已解码的图片生成大小受限的 JPEG。

搜索页按视口预取，最多同时读取三张封面。站内帖子和目录命中同一条目时共用一行。缩略图缓存按条目编号索引，最多 64 张、共 1.5 MiB。首页单独保存最多 16 项大图，内存字节上限 4 MiB。引用 Sketch 的文件时由其磁盘缓存负责回收，已有缩略图可先显示预览。对于 Bangumi 封面，原生冷请求优先用 400 像素线路，快速失败后切到静态中图。没有原生结果时，Python 继续尝试图片 CDN 和按编号查询的公开图片接口。封面请求由手机直连图片服务。[Bangumi 图片接口](https://github.com/bangumi/api/blob/master/open-api/v0.yaml)

发图和视频时，上传线程按实际发送的文件字节上报进度。发帖面板以限频方式显示进度条、已上传大小和发布状态，等待响应时保留草稿与重试入口。首页先绘制视频帖和播放入口。主页面切换结束且当前视频卡保持选中约 320 毫秒后再启动自动播放，切页或退到后台时取消待启动任务。滑动和追加帖子时复用已有分页器。

图片帖先绘制加载背景，按当前项和下一项读取服务端图片预览。视频帖先展示服务端提供的截图，收到 Media3 首帧回调后再显示 Flutter 纹理。播放层根据设备纹理能力处理旋转，按画面的显示比例等比适应窗口。服务端已有较小的播放副本时，播放器使用独立的压缩地址。重试可回到原视频。缓冲时保留已显示的画面，切页释放播放线程中的解码会话。兼容客户端使用 `/api/oxygen/watch/<id>` 播放页。

番剧从 `jimi_oxygen_anime.py` 打开。推荐卡、搜索结果、收藏和收到的聊天卡片都可以直接进入播放器。单集卡传 `ani://episodes/<剧集编号>`。整部番剧传 `ani://subjects/<条目编号>?ep=1`，由上游定位第一集，找不到该集时可进入条目详情。原生入口不可用时展示 JIMI 兼容选集页。旧推荐缺少条目编号时从服务端读取现有帖子详情。

首页的小电视打开 JIMI 番剧页，空查询显示本地已收藏番剧，输入片名后复用首页的番剧检索、封面加载与点击观看。许可证及源码归属继续随包提供。

搜索结果和兼容详情页的星标复用 `MobileUI.favorite_button("anime", ...)`。记录保存到当前 JIMI 账号作用域的 `favorites.json`，按正整数 `subject_id` 去重，归入“我的收藏”。`favorite_payload` 保留编号、标题、简介和合法封面地址，同一作品共用收藏状态。收藏入口受 `favorites`、`oxygen_favorites` 和 `oxygen_anime` 联动控制。Hydrogen 隐藏该记录，返回 Oxygen 后可继续使用。

播放入口 `FullAnimeko` 优先启动同包私有别名 `com.jimi.oxygen.animeko.FullAnimekoActivity`，缺失或启动失败时可交给已安装的官方包 `me.him188.ani`。集成版在番剧详情顶部、播放页更多菜单及剧集分享菜单提供「转发到 JIMI」。自定义入口随集成 APK 发布。播放器自身的云收藏和账号功能由上游维护。[Animeko 源码](https://github.com/open-ani/animeko)

原生播放页把公开番名、番剧编号和可选的当前剧集编号交给主进程私有 `JimiAnimeShares`。主壳回到前台后按账号作用域领取一次，再打开 JIMI 转发列表。待转发内容仅在内存中保存两分钟。好友或群聊收到 `anime_subject` 卡片，点击「点击观看」复用同一播放入口。选择小基米时只附上番名，打开联网对话，等用户发送自己的问题再请求 AI。

集成版已配置的 HTTPS 直链使用私有 `AnimePlayerActivity`，由 `tools/animeko_full/runtime/AnimePlayerActivity.java` 复用 Animeko 随包提供的 Media3。手机直接流式读取地址，退出播放器释放会话。

内嵌版番剧详情顶部的齿轮直达数据源设置。内嵌版在 `:jimi_animeko` 进程初始化 Compose Multiplatform 字符串和图片资源，并拥有自己的数据目录。独立版使用其应用中已设置的订阅与进度。JIMI 服务端保存推荐卡，媒体由手机直接读取。

内嵌版通过 `tools/animeko_full/runtime_overlay.py` 调整 Sketch 图片请求，每次最多 15 秒，连接与读取各为 8 秒。保留 JIMI 明确指定的 Bangumi 200 像素和 800 像素地址，其他请求默认取 400 像素版。连接失败、HTTP 异常或返回 HTML 时尝试历史中图地址。原主题的重试按钮会清掉该图片的下载缓存再加载。

两个 Animeko 入口都不可用时，普通安卓壳走兼容选集页，由手机按 Bangumi 条目 ID 分页获取剧集。旧版路线会读取帖子所附的直连线路，与 Bangumi 剧集 ID 匹配。

选集后，`jimi_animeko.py` 根据 Animeko 订阅的声明式 `json-api` 规则查找播放地址。片源订阅按钮可更换公开 HTTPS 订阅，留空恢复默认。当直连查询无结果或失败，或用户点「查找网页线路」时，`jimi_animeko_web.py` 会解析支持的静态 `web-selector` 规则。线路列表标明使用 JIMI 内置播放器或片源网页播放器。打开某条线路需要用户点选。元数据和播放请求均由手机发出，JIMI 的账号凭证只发往自己的服务端。

安卓壳通过 `LiquidCapability.motion_capabilities()["anime_player"]` 声明原生播放能力，`open_anime_player(url, title, referer)` 启动应用内的 `AnimePlayerActivity`。该 Activity 使用 OpenAni MediaMP 的 Android ExoPlayer 后端处理直链，停止时释放解码器并保留当前播放位置。新增原生能力需要更新安卓安装包。此接入支持上述订阅格式与 HTTPS 流；Animeko 的 BT、弹幕及 Bangumi 账号进度同步不属于此播放模块。[Animeko](https://github.com/open-ani/animeko) · [MediaMP](https://github.com/open-ani/mediamp)

### APK 安装权限与恢复

`JimiUpdateNativePlugin` 在进入“允许安装未知应用”设置前，把已验证的私有 APK 路径、SHA-256、一次性请求标识与创建时间保存在 `InstallState` 的私有偏好中。主 Activity 恢复或重新附着时，确认已取得安装权限，再由后台队列重新核验同一文件的路径、摘要、包名和签名，并提交系统安装器。等待记录有效期为 24 小时，提交或失败会清除待续接路径。

拒绝权限时保留等待状态，系统设置由用户再次发起安装操作时打开。安装门闩在进程内共用，异步结果核对引擎代次和请求标识；引擎销毁可释放未提交的 claim，新的主宿主可继续恢复。安装状态查询返回 `permission_resume_supported: true`，Python 仅在具备此能力时显示自动继续提示。旧客户端沿用缓存包的手动重试提示。此原生恢复能力需重新打包进入 APK。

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

`jimi_floating_ball.FloatingShortcuts` 在 Oxygen 模式的四种主题中提供外观页的“悬浮球”入口，默认关闭。开关和最多六个快捷入口保存在原有设置中，默认使用五个主导航入口。进入 Hydrogen 时隐藏入口，向原生窗口同步禁用状态。返回 Oxygen 时恢复已保存的设置。原有“外观”远程总开关同时控制悬浮球，快捷页面仍通过各自业务入口的门禁。

`FloatingBall` 仅在原生能力 `floating_ball` 为真时挂入 `page.overlay`，根 `OverlayEntry` 独立于场景树。点按发送 `return_home`，回到 Oxygen 首页。长按展开四分之一圆，手指保持按住并拖到目标，松手时才发送快捷入口动作；拖到加号可打开管理页，松手在空处则收起。跳转前走现有二级页面清理。主球贴近右下角，主页面避开底栏，聊天、AI 和网页详情为底部操作预留空间，简单详情降低位置。Oxygen 首页的右侧按钮给主球留出纵向空位，输入法打开时暂时收起主球。登出、连接结束、完全封禁和协议确认期间移除悬浮球，主题刷新复用现有控件。

应用内另一个 Android Activity 的窗口由液态扩展的 `FloatingBallWindows` 添加装饰层，采用应用生命周期回调，沿用该 Activity 的退出清理。没有跨应用悬浮窗权限。Animeko 独立进程只共享无备份目录中的快捷入口设置和短期目标标识，动作回到主 Activity 后重新检查登录、开关和目标。每个窗口卸载时取消手势计时和动画，Flutter 卸载时释放根 OverlayEntry 和监听器。这些原生能力需要重新生成客户端 APK。

Flutter 悬浮球在收到新的底部避让距离时，从当前位置滑向目标。位移仅作用于独立覆盖层，点击命中和长按菜单以当前球心为准。系统开启减少动态效果时直接更新位置。

番剧直连播放器和内置番剧库的剧集播放页在横屏时临时隐藏悬浮球。退出剧集页或转回竖屏时按原设置恢复。番剧库通过当前导航页通知原生装饰层，屏幕旋转只改变当前窗口中悬浮球的可见性。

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
