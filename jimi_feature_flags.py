# 手机功能开关的共享数据字典，服务器与客户端使用同一组稳定标识。
# 默认值兼容旧服务端；父开关关闭只影响生效结果，不改写子开关保存的选择。
# 接手导航：本表是协议键；server 管发布，feature_flags_ui 管手机快照/动作守卫，控制端管编辑。
# 新开关要同时检查入口布局和旧回调，固定导航项不能简单删除，隐藏输入器也须满足宿主可见性约束。

"""Small shared catalog for the server-controlled mobile feature switches."""
from __future__ import annotations

import mimetypes

CHAT_UPLOAD_FLAGS = {"file": "chat_files", "image": "chat_images", "audio": "chat_audio",
                     "voice": "chat_audio", "video": "chat_video"}


def chat_upload_flags(kind, filename="", mime=""):
    # 返回值中的开关需要全部满足。以“文件”发送一张照片仍需通过 chat_images，
    # 语音气泡与音频附件共用 chat_audio。修改分类时同时检查发送按钮和服务器上传校验。
    flag = CHAT_UPLOAD_FLAGS.get(kind) if isinstance(kind, str) else None
    if kind != "file":
        return (flag,) if flag else ()
    keys = [flag]
    # The generic file picker also accepts media. Apply both choices even
    # when the picker only supplies application/octet-stream.
    guessed, _ = mimetypes.guess_type(str(filename).rsplit("/", 1)[-1])
    for value in (guessed, mime):
        category = str(value or "").partition("/")[0].lower()
        if category in ("image", "audio", "video") and CHAT_UPLOAD_FLAGS[category] not in keys:
            keys.append(CHAT_UPLOAD_FLAGS[category])
    return tuple(keys)
# 每行依次为持久化键、名称、管理页分组、父开关、是否保留固定位置。
# 分组只帮助管理员找开关，真正的依赖由 parent 指定。例如同组内两项可以各自开关。
# 改显示文案时保留 key，否则旧设备和已保存的开关会把它当成默认开启的新功能。
_ROWS = (
    ("chat", "聊天主界面", "主界面", "", True),
    ("search", "搜索主界面", "主界面", "", True),
    ("mine", "我的主界面", "主界面", "", True),
    ("friends", "好友列表与私聊", "聊天", "chat", True),
    ("groups", "群聊列表与群聊", "聊天", "chat", True),
    ("add_friend", "添加好友与入群申请", "聊天", "chat", False),
    ("create_group", "创建群聊", "聊天", "groups", False),
    ("private_chat", "临时加密聊天", "聊天", "friends", False),
    ("send_messages", "发送消息（总开关）", "聊天", "chat", False),
    ("chat_wallpaper", "聊天背景设置", "聊天", "chat", False),
    ("group_settings", "群聊设置", "聊天", "groups", False),
    ("group_assistant", "小基米群助手", "聊天", "groups", False),
    ("chat_images", "发送聊天图片", "聊天附件", "send_messages", False),
    ("chat_audio", "上传音频与语音消息", "聊天附件", "send_messages", False),
    ("chat_video", "上传视频", "聊天附件", "send_messages", False),
    ("chat_files", "上传文件", "聊天附件", "send_messages", False),
    ("local_search", "内容库搜索", "搜索", "search", False),
    ("ai_search", "基米思考", "搜索", "search", False),
    ("web_search", "联网搜索", "搜索", "search", False),
    ("announcement", "广播公告", "搜索", "search", False),
    ("functions", "下载功能与功能管理", "搜索", "search", False),
    ("account", "账号资料", "我的", "mine", False),
    ("appearance", "外观", "我的", "mine", False),
    ("search_preferences", "搜索偏好", "我的", "mine", False),
    ("history", "搜索记录", "我的", "mine", False),
    ("favorites", "收藏", "我的", "mine", False),
    ("storage_cleanup", "存储清理", "我的", "mine", False),
    ("updates", "软件更新入口", "我的", "mine", False),
    ("background_messages", "后台收信", "我的", "chat", False),
    ("plus", "JIMI Plus", "我的", "mine", False),
    ("feedback", "意见与反馈", "我的", "mine", False),
    ("policies", "用户协议与隐私政策入口", "我的", "mine", False),
    ("ui_style", "界面风格选择", "外观", "appearance", False),
    ("dark_mode", "深色模式", "外观", "appearance", False),
    ("app_icon", "应用图标选择", "外观", "appearance", False),
    ("navigation_style", "底部导航栏样式", "外观", "appearance", False),
    ("accent", "主题颜色", "外观", "appearance", False),
    ("wallpaper", "主界面背景设置", "外观", "appearance", False),
    ("ai_model", "AI 模型选择", "搜索偏好", "search_preferences", False),
    ("search_engine", "搜索引擎选择", "搜索偏好", "search_preferences", False),
    ("oxygen", "JIMI Oxygen", "JIMI Oxygen", "", False),
    ("edition_switch", "显示 Oxygen／Hydrogen 切换按钮", "JIMI Oxygen", "oxygen", False),
    ("oxygen_life", "生活", "JIMI Oxygen", "oxygen", True),
    ("oxygen_music", "音乐", "JIMI Oxygen", "oxygen_life", False),
    ("oxygen_feed", "首页信息流", "JIMI Oxygen", "oxygen", True),
    ("oxygen_feed_search", "搜索首页帖子", "JIMI Oxygen", "oxygen_feed", False),
    ("oxygen_publish", "发布帖子", "JIMI Oxygen", "oxygen_feed", False),
    ("oxygen_publish_video", "发布视频帖子", "JIMI Oxygen", "oxygen_publish", False),
    ("oxygen_likes", "帖子点赞", "JIMI Oxygen", "oxygen_feed", False),
    ("oxygen_favorites", "帖子收藏", "JIMI Oxygen", "oxygen_feed", False),
    ("oxygen_share", "转发首页内容", "JIMI Oxygen", "oxygen_feed", False),
    ("oxygen_anime", "番剧推荐与站内播放", "JIMI Oxygen", "oxygen_feed", False),
    ("oxygen_assistant", "小基米对话", "JIMI Oxygen", "oxygen", False),
    ("oxygen_voice", "小基米语音转文字", "JIMI Oxygen", "oxygen_assistant", False),
    ("oxygen_ai_forward", "转发给小基米", "JIMI Oxygen", "oxygen_assistant", False),
    ("oxygen_ai_history", "小基米最近对话", "JIMI Oxygen", "oxygen_assistant", False),
)
FEATURE_SPECS = tuple(dict(zip(("key", "label", "group", "parent", "fixed"), row)) for row in _ROWS)
DEFAULT_FLAGS = {item["key"]: True for item in FEATURE_SPECS}
PARENTS = {item["key"]: item["parent"] for item in FEATURE_SPECS}


def normalize_flags(value, *, strict=False):
    # 严格模式用于拒绝无效管理员输入；兼容模式跳过未知键和非布尔值，保留历史默认行为。
    """Missing keys retain historical behavior; only actual booleans are flags."""
    result = dict(DEFAULT_FLAGS)
    if not isinstance(value, dict):
        if strict:
            raise ValueError("功能开关必须是对象")
        return result
    for key, enabled in value.items():
        if key not in DEFAULT_FLAGS or type(enabled) is not bool:
            if strict:
                raise ValueError("功能名称或开关值无效")
            continue
        result[key] = enabled
    return result


def effective_enabled(flags, key):
    # 沿静态父级链检查有效值；查询未知功能时保持兼容默认，字典中的父链应保持无环。
    """Parent switches suppress children without losing each child's selection."""
    while key:
        if flags.get(key, True) is False:
            return False
        key = PARENTS.get(key, "")
    return True
