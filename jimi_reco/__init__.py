"""Standalone JIMI recommender. Nothing runs simply by importing it."""
# 独立使用从 Engine 和它的 port() 开始。正式手机端通过 jimi_reco_mobile.Session
# 管理它的寿命。页面不要各自创建引擎，否则会得到多份互不相通的曝光和授权状态。
from .engine import Engine
from .policy import Access, Policy
from .ranking import Recommendation, Slate, bundled_semantic
from .native import refresh_native
from .offers import Prompt, anime_prompts

__all__ = ["Access", "Engine", "Policy", "Prompt", "Recommendation", "Slate", "anime_prompts",
           "bundled_semantic", "refresh_native"]
