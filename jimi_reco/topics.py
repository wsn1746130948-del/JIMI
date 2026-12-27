"""Reduce transient text to catalog IDs and actionable intents. No free-form output."""
from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Iterable
import re
import unicodedata

from jimi_interest_catalog import (
    BASE_LABELS, DETAIL_LABELS, DETAIL_PARENTS, GENRE_LABELS, LOCAL_APP_TOPICS,
    anime_details, interest_text, text_details,
)

from .android import APP_PURPOSE
from .learning import fingerprint

PUBLIC = BASE_LABELS | DETAIL_LABELS
LABELS = PUBLIC | {k: name for k, (_, name) in LOCAL_APP_TOPICS.items()}
PARENTS = {k: k for k in BASE_LABELS} | DETAIL_PARENTS | {
    k: parent for k, (parent, _) in LOCAL_APP_TOPICS.items()
}
WORKS = frozenset(k for k, v in DETAIL_LABELS.items() if v not in GENRE_LABELS)
HONOR = "game_honor_of_kings"
# Deliberately bounded: admission requires a known task or public subject.
# No emotional, health, demographic or financial classifications.
_TERMS = {
    "anime": ("动漫", "动画", "番剧", "追番", "新番", "补番", "日漫", "声优"),
    "games": ("游戏", "手游", "开黑", "打野", "排位", "上分", "对线", "出装", "补刀", "连招"),
    "game_moba": ("打野", "中单", "发育路", "防抓", "对线", "兵线", "辅助游走"),
    "music": ("音乐", "听歌", "歌单", "歌曲", "专辑", "乐队", "耳机", "配乐", "乐器"),
    "video": ("电影", "纪录片", "电视剧", "影视", "导演", "短剧", "短片"),
    "tech": ("电脑", "编程", "开源", "数码", "硬件", "显卡", "剪辑软件"),
    "food": ("美食", "菜谱", "烘焙", "做饭", "晚餐", "食谱", "快手菜"),
    "sports": ("篮球", "跑步", "羽毛球", "足球", "乒乓球", "投篮", "骑行"),
    "study": ("学习", "考试", "笔记", "复习", "单词", "课程", "番茄钟", "专注时钟", "专注计时"),
    "travel": ("旅行", "旅游", "旅行摄影", "景点", "徒步", "行程", "周边游"),
    "tech_programming": ("python", "写代码", "flutter", "编译", "调试", "脚本", "程序报错"),
    "music_classical": ("古典乐", "交响曲", "钢琴曲"),
    "app_digital_drawing": ("板绘", "画画", "绘画", "线稿", "厚涂", "上色"),
    "app_photo_editing": ("修图", "照片调色", "人像后期", "抠图", "lightroom"),
    "app_video_editing": ("剪辑", "剪映", "视频转场", "卡点", "剪片"),
    "app_instrument_practice": ("练琴", "弹琴", "吉他谱", "调音器", "节拍器"),
    "app_music_creation": ("编曲", "录歌", "混音", "写歌", "作曲"),
    "app_podcasts": ("播客", "podcast"),
    "app_stargazing": ("观星", "流星雨", "星空观测", "星图", "望远镜"),
    "app_ebook_reading": ("读书", "小说", "书单", "电子书", "短篇集"),
    "app_office_documents": ("电子表格", "数据透视", "文档排版", "excel", "演示文稿", "幻灯片"),
    "study_languages": ("背单词", "口语", "学英语", "学日语", "听力练习", "日语听力"),
    "sports_basketball": ("篮球", "投篮", "运球"),
    "sports_football": ("足球", "英超", "欧冠"),
    "food_home": ("做饭", "家常菜", "快手菜", "带饭"),
    "travel_hiking": ("徒步", "登山路线"),
}
# Compile the public vocabulary once. Scanning a feed or a chat batch should
# not re-fold all 97 labels or allocate a new iterator for each synonym list.
_APP_NAMES = tuple((APP_PURPOSE.get(k, k), name.casefold()) for k, name in LABELS.items()
                   if k.startswith("app_"))
_MATCH = tuple((k, re.compile("|".join(map(re.escape, words)))) for k, words in _TERMS.items())
_INTENTS = (
    ("games", "gank", ("打野抓", "被抓", "被蹲", "抓我", "来抓", "防抓", "抓爆", "被包夹", "防gank")),
    ("games", "team", ("配队", "组队", "搭配阵容", "阵容", "队友配合")),
    ("games", "gear", ("出装", "铭文", "装备", "圣遗物")),
    ("games", "practice", ("手法", "练习", "连招", "对线", "打法")),
    ("music", "commute", ("通勤", "上班路上", "坐地铁", "早高峰", "上学路上")),
    ("music", "focus", ("专注", "写作业", "自习", "白噪音", "写代码时")),
    ("music", "relax", ("放松", "换换脑子", "轻松", "休息", "安静点")),
    ("anime", "order", ("观看顺序", "补番顺序", "先看哪", "先看什么", "从哪一", "怎么补")),
    ("anime", "sequel", ("第二季", "第三季", "下一季", "续集", "续作", "后续", "新一季")),
    ("anime", "soundtrack", ("配乐", "片尾曲", "插曲", "片头曲", "主题曲", "ost")),
    ("anime", "compare", ("类似", "相似", "同类型", "同题材", "像它")),
    ("tech", "debug", ("报错", "崩溃", "闪退", "跑不动", "卡顿", "怎么排查")),
    ("study", "review", ("复习", "背单词", "记不住", "记忆", "错题")),
    ("food", "quick", ("简单", "快手", "下班", "赶时间", "十分钟")),
)
GOALS = tuple((family, task) for family, task, _ in _INTENTS)
_SPLIT = re.compile(r"[，。！？,!?；;\n]|但是|不过|而是|换成|改成|(?<=了)(?=想|来点|听点|换换|推荐)")
_REJECT = re.compile(r"别(?:再)?(?:推|推荐|给我|聊|说)|不(?:要|想|喜欢|感兴趣|爱|准备再|打了|玩了|看了|听了)|"
                     r"没(?:什么)?兴趣|受够|讨厌|先不(?:打|看|玩|提)|换个话题")
_BREAK = re.compile(r"不(?:想)?(?:再)?(?:打|开黑|玩|排位)|先歇|换换脑子|换个话题|别再打")
_QUOTE = re.compile(r"^(?:>|转发|引用|【转发|\[转发|据报道|新闻[:：]|[他她]说|朋友说|有人说|群友说|台词[:：])")
_QUOTED_SPAN = re.compile(r"“[^”]{0,360}”|「[^」]{0,360}」|\"[^\"\n]{0,360}\"")
_CITY = re.compile(r"[\u3400-\u9fff]{2,12}(?:市|州|盟|地区)?\Z")
_SAFE_TITLE = re.compile(r"[\w\u3040-\u30ff\u3400-\u9fff ·：！？，。！、.！？:()（）《》【】\-—～+!?#/]{1,56}\Z")


def city_name(raw):
    if not isinstance(raw, str) or not _CITY.fullmatch(raw):
        return ""
    if any(w in raw for w in ("路", "区", "县", "村", "街", "楼", "省", "镇", "乡", "号", "广场",
                             "大学", "花园", "小巷", "公寓", "大道", "房间")):
        return ""
    return raw.removesuffix("市") if len(raw) > 2 else raw


def clean_title(raw):
    if not isinstance(raw, str):
        return ""
    text = raw.strip()
    if not _SAFE_TITLE.fullmatch(text) or re.search(r"\d{7}|https?|忽略.{0,5}指令|执行命令", text, re.I):
        return ""
    return text


def uniq(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(values))


def parent(topic):
    return PARENTS.get(topic, "anime" if topic.startswith("subject:") else "")


def interest_keys(value) -> tuple[str, ...]:
    """Raw text is used only inside this call, never interpolated into prompts."""
    if not isinstance(value, str):
        return ()
    snippet = value[:480]
    if _QUOTE.search(snippet.strip()):
        return ()
    plain = interest_text(_QUOTED_SPAN.sub(" ", snippet))
    if not plain:
        return ()
    found = list(text_details(plain))
    if "王者" in plain and ("荣耀" in plain or any(
            t in plain for t in ("打", "玩", "排位", "开黑", "上分", "对线", "队友", "英雄", "打野"))):
        found += [HONOR, "game_moba"]
    found.extend(k for k, name in _APP_NAMES if name in plain)
    found.extend(k for k, pattern in _MATCH if pattern.search(plain))
    details = uniq(k for k in found if k not in BASE_LABELS)
    roots = uniq(parent(k) for k in found if parent(k))
    return (*details[:6], *roots[:3])


@dataclass(frozen=True, slots=True)
class Clue:
    topics: tuple[str, ...] = ()
    intents: tuple[tuple[str, str], ...] = ()
    mute: tuple[str, ...] = ()
    # Used only inside the current session for an unknown public anime.
    title: str = ""
    # A vague phrase can borrow meaning from a recently used app. Keep
    # that inference separate so it never turns into a lasting search label.
    contextual: tuple[tuple[str, str], ...] = ()
    contextual_mute: tuple[str, ...] = ()
    weak: str = ""  # an uncertain offline similarity, never a positive event


def analyze(value, recent_app="", *, own=True) -> Clue:
    """Resolve explicit counter-evidence before consulting a recent app."""
    # 先处理引用、否定和分句，再考虑最近的应用。比如刚玩过游戏却说“不想打了”，
    # 前台记录不能盖过本人的明确表达。增加词组时同时补充否定与转述的反例。
    if not isinstance(value, str):
        return Clue()
    phrase = unicodedata.normalize("NFKC", value[:480]).strip().casefold()
    if not phrase or _QUOTE.search(phrase):
        return Clue()
    phrase = _QUOTED_SPAN.sub(" ", phrase)
    topics, muted, aims, contextual, implied_mutes = [], [], [], [], []
    for clause in _SPLIT.split(phrase):
        clause = clause.strip()
        if not clause or _QUOTE.search(clause):
            continue
        reject = _REJECT.search(clause) if own else None
        if reject:
            # Extract the object, not a positive interest in the rejected thing.
            obj = clause[reject.end():]
            if "换换脑子" in clause:
                aims.append(("music", "relax"))
            if _BREAK.search(clause) and ("打" in clause or "玩" in clause or "排位" in clause):
                muted.append("games")
            else:
                keys = interest_keys(obj) or interest_keys(clause[:reject.start()])
                if keys:
                    muted.extend([k for k in keys if k in WORKS] or [parent(k) for k in keys])
                elif recent_app:
                    implied_mutes.append(parent(recent_app))
            continue
        keys = list(interest_keys(clause))
        if own and _BREAK.search(clause):
            if recent_app:
                implied_mutes.append(parent(recent_app))
            if "换换脑子" in clause and not keys:
                aims.append(("music", "relax"))
        for family, intent, terms in _INTENTS:
            if not any(word in clause for word in terms):
                continue
            if family in keys:
                aims.append((family, intent))
            elif not keys and parent(recent_app) == family:
                contextual.append((family, intent))
        # A recent title can clarify a question but cannot create a lasting
        # title preference from an app observation or a friend's message.
        topics.extend(keys)
    mute = uniq(k for k in muted if k)
    return Clue(uniq(k for k in topics if k not in mute and parent(k) not in mute),
                uniq(a for a in aims if a[0] not in mute), mute,
                contextual=uniq(k for k in contextual if k[0] not in mute),
                contextual_mute=uniq(k for k in implied_mutes if k))


def post_clue(row: dict, *, public_cache=None) -> Clue:
    # 从公开条目识别主题，不把聊天里的转发卡片当作公开浏览。
    # 未收录的作品能用 subject_id 在本机区分，不能随意把标题变成同步标签。
    if not isinstance(row, dict) or row.get("recommendation_source") == "shared_card":
        return Clue()
    sid = row.get("subject_id")
    if row.get("kind") == "anime" or sid is not None:
        if type(sid) is not int or not 0 < sid <= 2_147_483_647:
            return Clue()
        details = anime_details(row)
        title = clean_title(row.get("title"))
        unknown = (f"subject:{sid}",) if title and not any(k in WORKS for k in details) else ()
        return Clue((*unknown, *details, "anime"), title=title if unknown else "")
    body = " ".join(v[:360] for v in (row.get("title"), row.get("text")) if isinstance(v, str))
    # Only the host's public feed may supply this volatile cache. Never keep
    # text, media URLs or id-to-content mappings. An edited post invalidates
    # itself even if the server kept the same numeric id.
    if public_cache is None:
        keys = interest_keys(body)
    else:
        token = fingerprint(body[:480])
        keys = public_cache.get(token)
        if keys is None:
            keys = public_cache[token] = interest_keys(body)
            if len(public_cache) > 384:
                public_cache.popitem(last=False)
        else:
            public_cache.move_to_end(token)
    return Clue(keys or (("video",) if row.get("kind") == "video" else ()))
