# 维护说明（职责与约束）
# 此模块定义原生扩展的 Python 公共入口和导出对象，供应用及打包器发现本地插件。
# 保持公开类名与 Dart／Android 注册名称一致；导入模块不应自动创建业务连接或读取用户数据。

"""JIMI native liquid glass. Requires a client containing the Dart extension."""

from .controls import LiquidCapability, LiquidContacts, LiquidGlass, LiquidTabChangeEvent, LiquidTabs, LiquidPageFrame, PrimaryMotionScope, PrimaryPages, SceneStack
from .dialog import LiquidDialog
from .controls import ComposePrimary, ComposeActionEvent
from .controls import EmbeddedBrowser, BrowserStateEvent, FeedVideo, LifeMusic, MusicHost
from .controls import FloatingChat
from .controls import KeyboardFixedViewport
from .controls import HeaderViewport
from .controls import ChatAvatarAnchor
from .controls import CenterTip
from .controls import FloatingBall, FloatingBallActionEvent

__all__ = ["LiquidCapability", "LiquidContacts", "LiquidDialog", "LiquidGlass", "LiquidTabChangeEvent", "LiquidTabs", "LiquidPageFrame", "PrimaryMotionScope", "PrimaryPages", "SceneStack", "ComposePrimary", "ComposeActionEvent", "EmbeddedBrowser", "BrowserStateEvent", "FloatingChat", "KeyboardFixedViewport", "HeaderViewport", "ChatAvatarAnchor", "CenterTip", "FloatingBall", "FloatingBallActionEvent"]
__all__.append("FeedVideo")
__all__.append("LifeMusic")
__all__.append("MusicHost")
