"""Bounded offline inference. The only cross-account cache holds public vectors.

Two separate tasks use the same pinned, local Model2Vec weights:
1. compare a public topic context against possible suggestions;
2. resolve an otherwise unknown, recent, first-person utterance to at most
   one short-lived activity. Never send private inputs to an injected scorer.
"""
from __future__ import annotations

from functools import lru_cache
import math
from pathlib import Path
import re
import struct

from .topics import _BREAK, _QUOTE, _QUOTED_SPAN, _REJECT


def _verified_path(local):
    try:
        return local._model_directory(None, verify=True)
    except ModuleNotFoundError as exc:
        if exc.name != "jimi_update_boot":
            raise
    # The portable kit includes the original reader, never the JIMI updater.
    folder = Path(local.__file__).resolve().parent / "assets" / local.MODEL_ASSET_DIR
    stats = [(folder / name).stat() for name in local.MODEL_FILES]
    stamps = tuple((s.st_ino, s.st_size, s.st_mtime_ns) for s in stats)
    return folder if local._verify_for_scoring(folder, stamps) else None


_READ_ERRORS = (ImportError, OSError, KeyError, TypeError, AttributeError, ValueError, struct.error)


def bundled_semantic(context: str, texts: tuple[str, ...]):
    """Public strings only. Validate the complete model before reading it."""
    # 按向量相似度给已有句子加分。模型缺失或词表不覆盖时返回空映射，
    # 其余排序依据仍可用。想让候选池新增一句话应改 ideas 或 offers。
    try:
        import jimi_personalization_model as local
        folder = _verified_path(local)
        if folder is None:
            return {}
        with local._embeddings(folder) as encode:
            anchor = encode(context)
            if not anchor:
                return {}
            return {t: local._cosine(anchor, encode(t)) for t in texts[:48]}
    except _READ_ERRORS:
        return {}


# Fixed, auditable reference activities. A user's words are never added here.
_REFERENCE = {
    "food_home": "家常菜 下厨 炒菜 厨房 炖肉 烧菜 煮面 菜谱 调味 酱料 食材 做法 拌饭 鸡蛋 番茄 牛肉 鱼汤 蒸菜",
    "food_baking": "烘焙 戚风 蛋糕 披萨 烤箱 饼干 甜品 面粉 酵母 奶油 面包 发酵 黄油 曲奇",
    "tech_hardware": "装机 内存 电脑 显示器 显卡 主板 机械键盘 硬盘 接口 CPU GPU 处理器 电源",
    "tech_programming": "写代码 编程 调试 编译 报错 异常 bug 脚本 软件开发 程序语言 算法 python java 数据库",
    "app_office_documents": "电子表格 文档 页码 排版 格式 目录 汇总 办公 PPT Excel Word 函数 公式",
    "app_photo_editing": "图片后期 照片 修图 调色 滤镜 降噪 噪点 抠图 亮度 锐化 美化 人像 相片",
    "travel_photography": "旅行摄影 相机 拍照 镜头 相机 摄影 取景 构图 快门 光圈 单反 胶片",
    "app_video_editing": "视频 后期 剪辑 剪映 分镜 转场 字幕 卡点 导出 配音 剪片 调色 短片 剪接",
    "app_digital_drawing": "画画 线稿 勾线 速写 插画 临摹 笔刷 画板 素描 透视 上色 画笔 数位板",
    "app_stargazing": "天文 星空 星星 星座 星系 月亮 月食 火星 流星雨 夜空 行星 银河 星图 望远镜",
    "app_ebook_reading": "阅读 看书 小说 图书 章节 书籍 书单 读书 划线 读后感 文学 名著 散文",
    "app_instrument_practice": "乐器 练琴 钢琴 吉他 小提琴 弹奏 伴奏 琴弦 和弦 指法 节拍器 音阶 曲谱",
    "app_music_creation": "编曲 音轨 作曲 录歌 混音 伴奏 乐曲 节拍 和声 旋律 鼓点",
    "music": "听歌 好听 歌曲 歌单 音乐 推荐 乐队 专辑 歌手 演唱会 单曲 节奏 轻音乐",
    "travel_hiking": "徒步 爬山 越野 登山 露营 背包 山顶 路线 山路 装备 步道",
    "travel": "旅行 旅游 景点 游玩 周边游 周末 逛逛 郊游 假期 景区 出游 打卡 城市漫步",
    "study_languages": "学英语 外语 单词 词汇 背词 语法 口语 发音 跟读 日语 听力 英文 法语 朗读",
    "study": "考试 备考 复习 知识点 学习方法 课程 错题 笔记 练习题 背书 记忆",
    "sports_basketball": "篮球 篮球场 打球 投篮 扣篮 三分 球场 罚球 运球 上篮 防守 篮板 篮筐",
    "sports_football": "足球 踢球 足球场 球队 联赛 欧冠 国足 门将 传球 进球 射门 点球 越位",
    "game_moba": "打野 对线 射手 中单 英雄 兵线 开团 上分 发育路 排位 游戏 开黑 连招 队友",
    "anime": "番剧 动漫 动画片 新番 补番 连载 日漫 漫画 动画 改编 声优 剧场版",
    "video": "电视剧 电影 编剧 导演 影片 纪录片 综艺 剧集 院线 票房"
}
# This fallback never guesses personal characteristics. Skip identifiers, links,
# dialogue fragments, private or ambiguous requests and refusals altogether.
_SKIP = re.compile(r"@|[/\\]|https?:|\d{5}|转发|引用|他说|她说|别人说|同学说|朋友说|"
                   r"身份证|手机号码|登录|口令|密码|验证码|密钥|账户|账号|"
                   r"医院|看病|诊断|症状|手术|治疗|血压|吃药|怀孕|过敏|不舒服|"
                   r"借款|还款|收入|工资|欠钱|余额|转账|银行卡|支付|"
                   r"不想|不需要|没有兴趣|不是我|别再|千万别|讨厌|别提|不要|停止推荐|取消推荐")
_UNGROUNDED = {"study", "tech_programming", "app_office_documents", "game_moba"}


def _center(vector, background):
    shifted = [x - y for x, y in zip(vector, background)]
    norm = math.sqrt(sum(x * x for x in shifted))
    return tuple(x / norm for x in shifted) if norm else ()


@lru_cache(maxsize=1)
def _anchors(folder):
    """Remove the common direction of these Chinese activity descriptions."""
    import jimi_personalization_model as local
    with local._embeddings(folder) as encode:
        fixed = {k: encode(text) for k, text in _REFERENCE.items()}
    mean = tuple(sum(row) / len(fixed) for row in zip(*fixed.values()))
    return mean, tuple((k, _center(v, mean)) for k, v in fixed.items())


def hint(text: str):
    """Private text in, coarse topic or abstention out. No input/vector cache."""
    # 私人输入与上方公共候选隔离。先过滤不适合归因的内容；不确定时允许没有主题，
    # 不要为提高命中率把原句放进公共候选缓存、回退提示或错误日志。
    if (not isinstance(text, str) or not 4 <= len(text) <= 96 or _SKIP.search(text)
            or _QUOTE.search(text.strip()) or _QUOTED_SPAN.search(text)
            or _REJECT.search(text) or _BREAK.search(text)):
        return ""
    try:
        import jimi_personalization_model as local
        folder = _verified_path(local)
        if folder is None:
            return ""
        mean, references = _anchors(folder)
        with local._embeddings(folder) as encode:
            row = _center(encode(text), mean)
        if not row:
            return ""
        scores = sorted(((local._cosine(row, v), k) for k, v in references), reverse=True)
        best, topic = scores[0]
        margin = best - scores[1][0]
        # A raw similarity alone is unreliable on short sentences. Ask for
        # separation from the runner-up and require more when no word matches.
        cue = any(term in text.casefold() for term in _REFERENCE[topic].split())
        if cue and best >= .43 and margin >= .08:
            return topic
        if topic not in _UNGROUNDED and best >= .56 and margin >= .13:
            return topic
    except _READ_ERRORS:
        pass
    return ""
