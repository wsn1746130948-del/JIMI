"""Derive bounded local follow-up suggestions from explicit actions and known topics."""
from __future__ import annotations

from dataclasses import dataclass
import re

from jimi_interest_catalog import DETAIL_LABELS, DETAIL_PARENTS, GENRE_LABELS, interest_text, text_details


@dataclass(frozen=True)
class IntentSignal:
    intent: str
    subject: str = ""
    related: str = ""
    facet: str = ""
    public_title: str = ""


# Text can identify only the catalogue or this small public vocabulary. Tool
# names and error markers are canonical literals, never extracted substrings.
_TOOLS = {
    "tool_venv": ("Python 虚拟环境", r"(?<![a-z0-9])venv(?![a-z0-9])|python\s*虚拟环境"),
    "tool_python": ("Python", r"(?<![a-z0-9])python(?![a-z0-9])"),
    "tool_flutter": ("Flutter", r"(?<![a-z0-9])flutter(?![a-z0-9])"),
    "tool_gradle": ("Gradle", r"(?<![a-z0-9])gradle(?![a-z0-9])"),
    "tool_git": ("Git", r"(?<![a-z0-9])git(?![a-z0-9])"),
    "tool_android": ("Android", r"(?<![a-z0-9])android(?![a-z0-9])|安卓"),
    "tool_docker": ("Docker", r"(?<![a-z0-9])docker(?![a-z0-9])"),
    "tool_node": ("Node.js", r"(?<![a-z0-9])node(?:\.js|js)(?![a-z0-9])"),
}
_ERRORS = {
    "module": ("依赖缺失", r"modulenotfounderror|no module named|找不到模块|缺少依赖"),
    "timeout": ("连接超时", r"timeouterror|timed out|(?:连接|请求|操作)超时"),
    "permission": ("权限错误", r"permissionerror|permission denied|权限不足|拒绝访问"),
    "parse": ("JSON 解析失败", r"jsondecodeerror|json.{0,8}(?:解析|格式).{0,5}(?:错误|失败)"),
    "conflict": ("依赖版本冲突", r"依赖.{0,4}冲突|version conflict|resolutionimpossible"),
}
_TASKS = (
    ("artifact", r"圣遗物|词条|遗器"),
    ("team", r"配队|组队阵容|阵容怎么配|(?:怎么|如何)(?:搭配|组合)阵容"),
    ("gear", r"配装|武器(?:推荐|怎么选|选什么|搭配)|装备(?:推荐|怎么选|怎么配)|build怎么配"),
    ("lore", r"世界观|剧情(?:线|解析|背景)|角色(?:设定|背景)|时间线"),
    ("watch_order", r"观看顺序|观看次序|先看(?:第|哪|正篇|剧场版)|从哪[部季集].{0,6}(?:看|开始)|怎么补番"),
    ("followup", r"续作|有(?:没有|无)后续|后续消息|第[二三四五六七八九2-9]季|新一季"),
    ("similar", r"相近|类似|同类型|同风格|同题材|差不多的(?:番|游戏)"),
    ("changes", r"更新了什么|新版本内容|更新公告|版本改动|补丁说明|版本差异"),
    ("learn", r"入门|自学|学习路线|怎么学|练习计划"),
)
_COMPARE = re.compile(r"对比|比较|区别|差别|怎么选|哪个好|选哪个")
_DEBUG = re.compile(r"报错|异常退出|(?:不能|无法)(?:运行|启动|连接|安装)|打不开|启动失败|崩溃|故障|编译失败|测试失败")
_INSTALL = re.compile(r"安装|配置环境|搭建环境|setup|怎么装")
_ANIME_ACTIONS = {"open", "watch", "favorite", "like", "share"}
_PUBLIC_TITLE = re.compile(r"[^\x00-\x1f\x7f<>\u202a-\u202e\u2066-\u2069]{1,80}\Z")


def _label(subject):
    if subject in _TOOLS:
        return _TOOLS[subject][0], "tech"
    if subject in DETAIL_LABELS:
        return DETAIL_LABELS[subject], DETAIL_PARENTS[subject]
    return "", ""


def text_signal(text):
    """Read an eligible user query in memory and retain only recognised IDs."""
    query = interest_text(text)
    if not query.strip("， "):
        return None

    works, topics = [], []
    for key in text_details(text):
        (topics if DETAIL_LABELS[key] in GENRE_LABELS else works).append(key)
    tools = [key for key, (_, pattern) in _TOOLS.items() if re.search(pattern, query)]
    if "tool_venv" in tools and "tool_python" in tools:
        tools.remove("tool_python")
    error = next((key for key, (_, pattern) in _ERRORS.items() if re.search(pattern, query)), "")
    if error or (tools and _DEBUG.search(query)):
        return IntentSignal("debug", tools[0] if tools else "", facet=error)
    if tools and _INSTALL.search(query):
        return IntentSignal("install", tools[0])

    pair = works if len(works) > 1 else tools
    if _COMPARE.search(query) and len(pair) > 1:
        subject, related = pair[:2]
        if _label(subject)[1] == _label(related)[1]:
            return IntentSignal("compare", subject, related)

    for intent, pattern in _TASKS:
        if not re.search(pattern, query):
            continue
        if intent in {"artifact", "team", "gear"}:
            game = next((key for key in works if DETAIL_PARENTS[key] == "games"), "")
            return IntentSignal(intent, game)
        if intent in {"watch_order", "followup"}:
            anime = next((key for key in works if DETAIL_PARENTS[key] == "anime"), "")
            if anime:
                return IntentSignal(intent, anime)
            continue
        if intent in {"lore", "similar"} and works:
            return IntentSignal(intent, works[0])
        if intent in {"learn", "changes"} and (tools or works or topics):
            return IntentSignal(intent, (tools or works or topics)[0])

    if works:
        return IntentSignal("explore", works[0])
    return None


def anime_signal(post, action):
    """Retain metadata from the public anime catalogue on an explicit action."""
    if (action not in _ANIME_ACTIONS or not isinstance(post, dict)
            or post.get("recommendation_source") == "shared_card"):
        return None
    subject, title = post.get("subject_id"), post.get("title")
    if type(subject) is not int or not 0 < subject <= 2147483647 or not isinstance(title, str):
        return None
    title = title.strip()
    if title == "番剧" or not _PUBLIC_TITLE.fullmatch(title):
        return None
    return IntentSignal(action, f"subject:{subject}", public_title=title)


def public_interest_signal(text):
    """Recognise the subject of an explicitly selected public post, independent of its author's intent."""
    labels = text_details(text)
    for key in labels:
        if DETAIL_LABELS[key] not in GENRE_LABELS:
            return IntentSignal("explore", key)
    return IntentSignal("public_interest", labels[0]) if labels else None


def _anime_questions(work, intent):
    related = f"我想找和{work}风格接近的番剧，按题材和节奏挑三部。"
    order = f"{work}的正篇和番外该按什么顺序看？请避免剧透。"
    viewing = f"不剧透地说说{work}最值得留意的是配乐、画面，还是叙事？"
    if intent == "favorite":
        return ((related, "similar"), (order, "watch_order"), (viewing, "viewing"))
    if intent == "watch":
        return ((viewing, "viewing"), (related, "similar"), (order, "watch_order"))
    if intent == "share":
        return ((f"帮我用三句话向朋友介绍{work}，给出适合观看的人群，别剧透。", "introduce"),
                (related, "similar"), (order, "watch_order"))
    return ((f"不剧透地介绍{work}，说说开头几集的风格和节奏。", "overview"),
            (order, "watch_order"), (related, "similar"))


def _questions(signal, title, category):
    intent, facet = signal.intent, signal.facet
    name = f"《{title}》" if title and category in {"anime", "games"} else title
    if intent in _ANIME_ACTIONS:
        return _anime_questions(name, intent)
    if intent == "debug":
        issue = _ERRORS[facet][0] if facet in _ERRORS else "运行报错"
        context = f"使用{name}遇到{issue}" if name else f"遇到{issue}"
        return ((f"{context}时，我该先准备哪些信息，按什么顺序排查？", "diagnose"),
                (f"{context}后，怎样写出最小复现示例，排除配置或版本问题？", "reproduce"))
    if intent == "install":
        return ((f"帮我列一个{title}的安装与配置流程，每步给一个验证方法。", "setup"),
                (f"装好{title}后，怎样用最小示例确认环境可用？", "verify"))
    if intent == "compare":
        other, _ = _label(signal.related)
        if category == "anime":
            dimensions = "题材、叙事节奏和适合人群"
        elif category == "games":
            dimensions = "玩法、上手门槛和养成节奏"
        else:
            dimensions = "适用场景、学习成本和实际取舍"
        return ((f"按{dimensions}对比{name}和{other}，给出选择依据。", "compare"),
                (f"如果时间只够体验一个，{name}和{other}分别适合怎样的人？", "choose"))
    if intent == "artifact":
        item = {"game_genshin": "圣遗物", "game_star_rail": "遗器"}.get(signal.subject, "养成装备")
        context = f"{name}的{item}" if name else item
        return ((f"怎么判断{context}值不值得培养？按套装、主词条和副词条排个优先级。", "artifact"),
                (f"要比较{context}的两套方案，我需要准备哪些角色和词条信息？", "artifact_compare"))
    if intent == "team":
        context = f"{name}里" if name else "游戏里"
        return ((f"{context}怎么按已有角色配队？先告诉我需要提供哪些信息。", "team"),
                (f"帮我拆解{context}主输出、辅助和生存位的搭配思路，再说明缺角色时怎么替换。", "team_roles"))
    if intent == "gear":
        context = f"{name}的配装" if name else "游戏配装"
        return ((f"做{context}时，怎么比较武器或装备？给我一个可用的属性和成本表。", "gear"),
                (f"{context}里的毕业方案和平民过渡方案该怎么取舍？", "gear_budget"))
    if intent == "lore":
        return ((f"不剧透地梳理{name}的世界观、主要势力和故事背景。", "lore"),
                (f"把{name}的世界观整理成一张入门脉络图，标记先了解哪些设定。", "lore_map"))
    if intent == "watch_order":
        return ((f"给我一份{name}的无剧透观看顺序，区分必看、番外和可跳过内容。", "watch_order"),
                (f"如果先只看{name}的正篇，该从哪里开始？", "watch_start"))
    if intent == "followup":
        return ((f"查一下{name}是否有官宣续作，分清已确认消息和传闻。", "followup"),
                (f"梳理{name}已发布作品与番外，标清各自的时间和状态。", "timeline"))
    if intent == "similar":
        if category == "games":
            return ((f"推荐和{name}玩法相近的游戏，逐个说明相似在哪里。", "similar"),
                    (f"从{name}挑一个核心玩法，以它为线索推荐几款不同风格的游戏。", "discover"))
        return ((f"推荐和{name}气质相近的番剧，逐个说明相似在哪里。", "similar"),
                (f"从{name}的题材里挑一个特点，以它为线索推荐三部不同风格的番剧。", "discover"))
    if intent == "learn":
        return ((f"帮我按一周规划{name}入门，每天安排一个能检验进度的小练习。", "learn"),
                (f"给我一个适合初学者的{name}实战，让我知道遇到卡点怎么查。", "practice"))
    if intent == "changes":
        return ((f"整理{name}近期版本有哪些值得关注的改动，按实际影响分组。", "changes"),
                (f"我可以提供{name}的版本号。怎么判断哪些改动会影响我的使用？", "version_impact"))
    if intent == "public_interest":
        return ((f"围绕{title}推荐三个不同角度的入门内容，说明各自适合谁。", "discover"),
                (f"选一个{title}的代表例子，具体讲讲它为什么值得了解。", "example"))
    if category == "anime":
        return _anime_questions(name, "open")
    if category == "games":
        return ((f"按探索、剧情和养成介绍{name}的玩法，帮我判断适不适合长期玩。", "overview"),
                (f"哪些游戏有{name}的相近玩法？区分单机和联机体验。", "similar"))
    return ()


def intent_candidates(signal):
    """Return (question, topic, purpose, category) in order of relevance to the action."""
    # 只展开已识别的意图。下游按这四列分别展示、匹配兴趣、区分任务和按类去重。
    # 增加变体时保留同一目的的标识，才能避免一次给出多条措辞略有不同的同义问题。
    if not isinstance(signal, IntentSignal):
        return ()
    if signal.intent in _ANIME_ACTIONS:
        if not (re.fullmatch(r"subject:[1-9][0-9]{0,9}", signal.subject)
                and _PUBLIC_TITLE.fullmatch(signal.public_title)):
            return ()
        title, category = signal.public_title, "anime"
    else:
        title, category = _label(signal.subject)
    category = category or ("tech" if signal.intent == "debug" else "games")
    topic = title or (_ERRORS.get(signal.facet, ("排查报错",))[0] if category == "tech" else "游戏养成")
    return tuple((question, topic, purpose, category) for question, purpose in _questions(signal, title, category))
