"""Paired search queries and conversation starters. The same task has one identity
on both surfaces. Each topic has several genuinely different tasks, not a list of
synonyms. Public titles and combinations are filled at runtime.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from .topics import BASE_LABELS, HONOR, LABELS, WORKS, parent
from .learning import fingerprint

# topic | intent | short search text | first-person question for the assistant
_IDEAS = """
games|discover|双人合作游戏 短流程|两个人只有半小时，适合一起玩什么？
games|practice|游戏复盘方法|一局游戏打完，只复盘三个地方，最值得看哪三个？
games|compare|单人冒险与合作解谜|想找个不赶进度的游戏，探索类和解谜类怎么选？
games|design|游戏关卡设计 新手引导|有些游戏没写教程也能让人上手，它们是怎么做到的？
games|story|独立游戏 叙事设计|哪些游戏只靠场景就能把故事讲清楚？
music|discover|适合散步的专辑|想边走边听完一张专辑，有什么推荐？
music|commute|通勤歌单 轻快不吵|明早通勤想换几首歌，有什么推荐？
music|commute_alt|半小时地铁歌单|地铁上听半小时，能帮我从舒缓到轻快排个歌单吗？
music|relax|松弛感原声歌单|想换换脑子，有哪些听起来不费劲的歌？
music|focus|专注纯音乐 无人声|写东西时想听点没歌词的音乐，选什么合适？
music|compare|现场版与录音室版对比|同一首歌的现场版和录音室版，最值得对比哪里？
music|technique|如何听出贝斯声部|听歌的时候，怎么把贝斯的旋律单独听出来？
music|playlist|歌曲衔接 节奏和调性|两首风格很不一样的歌，怎么放在一起才顺耳？
anime|discover|一季完结的口碑动画|想找一部一季就能看完的动画，哪几部比较合适？
anime|style|动画分镜与节奏分析|怎么看一段动画的分镜有没有把节奏带起来？
anime|order|系列动画 补番顺序|碰到正篇、外传和剧场版，怎么判断先看哪个？
anime|compare|原创动画和漫画改编|有哪些改编动画做出了原作里看不到的效果？
anime|soundtrack|动画配乐与经典场景|哪些动画的配乐一响，就能让人想起某个场面？
anime|sequel|续作与原作进度|想查一部动画有没有续作，哪些消息比较可靠？
video|discover|90分钟以内的口碑电影|想用一个半小时看完一部电影，有什么好选择？
video|style|电影长镜头调度|一个长镜头里，导演怎么让人知道该看哪里？
video|compare|电影改编与原著差异|哪些电影换了原著的结尾，反而更有意思？
video|soundtrack|电影原声与场景|能举几个用声音代替对白讲故事的电影片段吗？
video|plan|短片拍摄 分镜计划|如果只用一部手机，怎么拍个有起承转合的一分钟短片？
tech|discover|离线实用开源工具|有哪些不联网也很好用的小工具？
tech|compare|旧电脑升级 内存还是硬盘|电脑用久了变慢，怎么判断应该先换内存还是硬盘？
tech|debug|应用卡顿排查|怎么分清是网络慢，还是应用本身卡？
tech|plan|手机照片整理 批量归档|想把几年拍的照片按时间和主题整理好，怎么做省事？
tech|design|交互动效 帧时间分析|为什么有些动画帧率很高，滑起来还是不跟手？
study|discover|从零入门 自学路线|学一个陌生领域，怎样用第一个周末判断它适不适合我？
study|review|间隔复习 一周计划|只有一周，怎么安排复习才不容易忘？
study|technique|笔记改成自测题|怎么把一页笔记改成五道真正能测出理解程度的问题？
study|plan|碎片时间 学习安排|每天只有零散的十分钟，学点什么能积累起来？
study|compare|阅读和练习怎样分配|想把学到的东西用起来，应该多看例子还是多动手？
food|discover|一锅完成的晚餐|只有一口锅，今晚能做点什么？
food|quick|十分钟快手菜|十分钟能做出哪几道有菜有主食的晚饭？
food|plan|三天不重样 一次备菜|想一次备菜吃三天，怎么换着做才不腻？
food|technique|家常菜 调味顺序|炒菜先放盐和最后放盐，味道会差多少？
sports|discover|新手入门 双人运动|两个人想找个周末能一起玩的运动，有什么推荐？
sports|practice|球感训练 基础动作|一个人练球，怎么让每次练习都有个小目标？
sports|compare|体育比赛 战术入门|看一场陌生的球赛，先看哪些细节比较容易看懂？
travel|discover|周末半日散步路线|周末想出去走半天，怎么挑一条人少又有意思的路线？
travel|plan|两天一夜 轻装清单|出门两天只背一个包，哪些东西值得带？
travel|technique|城市漫步 拍摄主题|在熟悉的街区散步，怎么找到以前没注意过的拍摄题材？
game_honor_of_kings|gank|王者荣耀 防打野抓人 看小地图|对面打野老来抓，我怎么提前看出来？
game_honor_of_kings|gank_route|王者荣耀 打野开局路线|从第一波兵线开始，怎么推算对面打野可能在哪边？
game_honor_of_kings|gear|王者荣耀 针对阵容出装|玩王者时，哪些出装需要看对面的阵容临时调整？
game_honor_of_kings|team|王者荣耀 双排英雄配合|和朋友双排王者，哪两个位置搭配起来比较好配合？
game_honor_of_kings|practice|王者荣耀 对线与兵线|王者里什么时候该清兵支援，什么时候该先守塔？
game_honor_of_kings|discover|王者荣耀 位置选择|想在王者里试个新位置，怎么判断哪一路适合自己？
game_moba|gank|对线 防抓与视野|对线时有哪些信号能提醒我对面可能来抓人？
game_moba|team|团战 站位和开团时机|怎么判断一波团战该先手还是等对面交技能？
game_genshin|team|原神 元素反应配队|原神配队时，元素反应和充能应该先考虑哪一个？
game_genshin|gear|原神 圣遗物取舍|原神的圣遗物怎么快速判断值不值得强化？
game_star_rail|team|星穹铁道 配速与队伍循环|星穹铁道里，怎么让辅助和主力的行动顺序配合起来？
game_minecraft|project|我的世界 生存建筑灵感|在我的世界里，怎么把第一间小屋慢慢扩成一个村子？
game_arknights|team|明日方舟 新手阵容|明日方舟遇到费用紧张的关卡，怎么调整开局阵容？
game_stardew|plan|星露谷物语 农场布局|星露谷的农场怎么布局能少走点路？
app_ebook_reading|discover|周末短篇书单|想用两三个晚上读完一本书，推荐哪几本？
app_ebook_reading|review|电子书 摘录整理|电子书里划过的句子，怎么整理才方便以后找到？
app_ebook_reading|compare|小说 叙述视角|同一件事换成不同人物来讲，阅读感受会变多少？
app_photo_editing|technique|照片调色 保留肤色|想让照片有胶片感，又不把肤色调得太黄，怎么做？
app_photo_editing|debug|夜景照片 降噪与锐化|夜景照片里，降噪和锐化怎么平衡才不会糊成一片？
app_photo_editing|style|照片统一色调|一组光线差很多的照片，怎么调成统一的色调？
app_video_editing|technique|视频剪辑 卡点技巧|剪视频时怎么卡音乐节拍，才不会每一下都切镜头？
app_video_editing|debug|手机视频导出 清晰度|手机剪完视频导出变糊，先检查哪些设置？
app_video_editing|style|剪辑 转场连贯|两个场景差别很大，怎么剪才能自然地接上？
app_digital_drawing|technique|板绘 线稿上色|给线稿上色时，怎么确定第一层明暗？
app_digital_drawing|practice|绘画 五分钟速写|每天只画五分钟，怎么练习抓住人物的动态？
app_digital_drawing|style|插画 限色配色|只用三种颜色，怎么让一张插画有层次？
app_music_creation|technique|编曲 旋律配和弦|有了一小段旋律，怎么试出几种不同感觉的和弦？
app_music_creation|debug|混音 乐器声部冲突|编曲里几件乐器挤在一起听不清，怎么把它们分开？
app_instrument_practice|practice|节拍器 分段练习|一段旋律总在同一个地方跟不上拍，怎么拆开练？
app_instrument_practice|technique|练琴 节奏稳定性|不用一直盯着节拍器，怎么知道自己在抢拍？
app_podcasts|discover|通勤播客 短节目|想在路上听一期就能听完的播客，有什么推荐？
app_podcasts|review|播客 笔记整理|听完一期有意思的播客，怎么用三句话记住要点？
app_stargazing|plan|观星入门 识别星座|没有望远镜，晚上怎么认出几个常见的星座？
app_stargazing|technique|手机星空摄影 参数|用手机拍星空，怎么让星点清楚一点？
app_office_documents|technique|电子表格 自动汇总|每周都要合并格式相同的表格，有什么省事的办法？
app_office_documents|design|文档排版 长表格分页|长表格跨好几页，怎么让标题行和图注一直清楚？
study_languages|review|外语单词 间隔复习|背过的单词过两天就忘，怎么调整复习间隔？
study_languages|practice|外语听力 影子跟读|想用十分钟练外语听力，怎么做跟读才有用？
study_languages|plan|口语练习 真实场景|能陪我练一轮在咖啡店点餐的英语对话吗？
tech_programming|debug|Python 报错定位|Python 报错信息很长，怎么从里面找到真正出问题的那一行？
tech_programming|project|Python 自动化小项目|想写个能解决日常小麻烦的 Python 脚本，从什么项目开始？
tech_programming|practice|编程 重构练习|一段能运行但很难读的代码，怎么一步步把它改清楚？
tech_hardware|compare|电脑硬件 性能瓶颈|玩游戏掉帧时，怎么看瓶颈在处理器还是显卡？
music_classical|discover|古典乐 入门室内乐|第一次听室内乐，选哪几首比较容易听出不同乐器？
music_classical|focus|适合阅读的古典乐|读书时想听古典乐，哪些曲子起伏比较小？
music_rock|discover|摇滚 经典现场|想从现场演出开始听摇滚，有哪些值得看的片段？
food_home|quick|家常快手菜 两菜一汤|下班想快点吃上饭，哪两道家常菜可以一起做？
food_home|plan|家常带饭 菜谱|哪些家常菜适合第二天带饭，热过之后口感也好？
food_baking|debug|烘焙 面包发酵判断|做面包时，怎么判断发酵刚刚好？
food_baking|project|家用烤箱 简单甜点|第一次用家用烤箱，做哪种甜点比较容易成功？
sports_football|compare|足球 高位逼抢|看足球比赛时，怎么区分高位逼抢和普通压上？
sports_basketball|practice|篮球 投篮稳定性|自己练投篮的时候，怎么找出每次出手不稳定的原因？
travel_photography|technique|旅行摄影 构图练习|旅行时不想只拍地标，怎么用三张照片讲一个小故事？
travel_hiking|plan|徒步路线 难度判断|挑徒步路线时，距离、爬升和路况哪个更值得先看？
video_documentary|discover|短篇纪录片 推荐|想看一部节奏快的短篇纪录片，哪几部适合今晚看？
"""


@dataclass(frozen=True, slots=True)
class Candidate:
    key: str
    topic: str
    intent: str
    display: str
    related: tuple[str, ...] = ()
    order: int = -1
    prior: float = 0.

    @property
    def family(self):
        return parent(self.topic)


@lru_cache(maxsize=1)
def library():
    # 每行依次是主题键、任务键、搜索短语、小基米问句。只润色展示文字应保留前两列，
    # 它们决定反馈和冷却的身份。增加不同意图时给新任务键，并检查 _prompt_order。
    # Only the immutable, bundled questions are reusable across accounts.
    # Never memoize titles, tools or combinations derived from a user's view.
    rows = {"search": {}, "assistant": {}}
    for line in _IDEAS.strip().splitlines():
        key, task, query, question = line.split("|")
        if key not in LABELS:
            raise ValueError(f"Unknown task topic: {key}")
        ref = fingerprint(f"prompt/{key}/{task}")
        for area, display in (("search", query), ("assistant", question)):
            rows[area].setdefault(key, []).append(Candidate(ref, key, task, display))
    return rows


def _series(title):
    yield "order", f"{title} 观看顺序", f"想补《{title}》，从哪里看起比较合适？"
    yield "compare", f"和{title}类似的动画", f"喜欢《{title}》的氛围，还能看哪些作品？"
    yield "style", f"{title} 画面风格", f"《{title}》是怎么用画面带出情绪的？能不剧透地讲讲吗？"
    yield "soundtrack", f"{title} 配乐", f"《{title}》里有哪些值得单独听的配乐？"
    yield "sequel", f"{title} 第二季 最新消息", f"《{title}》有后续动画的消息吗？帮我区分已确认和传闻。"
    yield "story", f"{title} 人物关系 无剧透", f"能用不剧透的方式梳理《{title}》里主要人物的关系吗？"
    yield "production", f"{title} 制作团队 其他作品", f"《{title}》的制作团队还参与过哪些风格接近的作品？"
    yield "design", f"{title} 片头细节", f"《{title}》的片头有哪些容易忽略的设计？"


def _specific(key, title):
    root = parent(key)
    if key in WORKS or key.startswith("subject:"):
        if root == "anime":
            yield from _series(title)
        elif key != HONOR:
            yield "practice", f"{title} 入门技巧", f"玩《{title}》刚入门时，哪些细节最容易忽略？"
            yield "compare", f"{title} 相似游戏", f"如果喜欢《{title}》的玩法，还有什么游戏值得试试？"
    elif root == "anime":
        yield "discover", f"{title} 高分完结", f"有哪些不拖沓、一季就能看完的{title}？"
        yield "compare", f"{title} 代表作", f"能挑两部风格差别很大的{title}，讲讲各自的看点吗？"
    elif root == "games":
        yield "discover", f"{title} 入门推荐", f"想试试{title}，哪几款比较容易上手？"
        yield "design", f"{title} 玩法设计", f"好的{title}通常靠什么让人愿意一直玩下去？"


def _cross(view, key, name):
    """Two evidenced interests can make a more useful question than either alone."""
    def has(k):
        return k in view.interests and view.interests[k].score >= 1.0

    if parent(key) == "anime" and (key in WORKS or key.startswith("subject:")):
        if has("app_digital_drawing"):
            yield "sketch", f"{name} 构图临摹练习", f"想用《{name}》练构图，挑什么样的镜头来画比较好？", "app_digital_drawing"
        if has("app_video_editing"):
            yield "cut", f"{name} 剪辑 节奏分析", f"想学《{name}》的剪辑节奏，可以怎么拆解一个镜头段落？", "app_video_editing"
        if has("study_languages"):
            yield "listen", f"{name} 日语听力练习", f"想用《{name}》练日语听力，怎么挑适合跟读的台词？", "study_languages"
        if has("music") or has("app_music_creation"):
            yield "motif", f"{name} 主题旋律赏析", f"《{name}》里的主题旋律是怎么跟剧情配合的？", "music" if has("music") else "app_music_creation"
    if key == "tech_programming":
        if has("app_office_documents"):
            yield "automation", "Python 自动整理表格", "能用 Python 帮我把每周的表格合成一张汇总表吗？", "app_office_documents"
        if has("travel_photography") or has("app_photo_editing"):
            yield "organize", "Python 照片按时间归档", "怎样用 Python 按拍摄日期给照片分文件夹，又不改动原图？", "travel_photography" if has("travel_photography") else "app_photo_editing"
    if key == "app_ebook_reading" and has("study_languages"):
        yield "bilingual", "双语阅读 短篇入门", "想读第一本外文短篇集，怎样选到词汇难度刚好的书？", "study_languages"
    if key == "app_video_editing" and has("music"):
        yield "beat", "音乐剪辑 节拍与情绪", "做短片时，怎么跟着音乐情绪剪，不用每个鼓点都切？", "music"
    if key == "app_stargazing" and has("app_photo_editing"):
        yield "nightsky", "星空照片 降噪 保留星点", "用手机拍的星空照片，怎么降噪又不把小星星一起抹掉？", "app_photo_editing"
    if key == "travel_hiking" and has("travel_photography"):
        yield "hike", "徒步风光摄影 轻装", "不想背太多器材，徒步途中怎么拍好一组风景照？", "travel_photography"


_TOOLS = {
    "app_ebook_reading": ("划线笔记", "怎么把{name}里零散的划线整理成一份能回顾的读书笔记？"),
    "app_digital_drawing": ("线稿上色", "在{name}里给线稿铺底色，有什么办法能少出白边？"),
    "app_music_creation": ("制作鼓点", "零基础用{name}做一段鼓点，可以从哪几拍开始？"),
    "app_video_editing": ("音画同步", "在{name}里剪口播，声音和画面对不齐该怎么调？"),
    "tech_programming": ("离线 Python 入门", "想在{name}上写个不用联网的小游戏，能带我分几步做吗？"),
    "study_languages": ("跟读练习", "上完一节{name}的课，怎么用课里的句子练五分钟口语？"),
    "music_classical": ("不同演奏版本", "想在{name}里比较同一首曲子的不同演奏，可以先听哪些细节？"),
    "food_home": ("一人食菜谱", "想在{name}找简单的一人食菜谱，怎么根据手边的食材挑？"),
    "music": ("歌单分类", "在{name}整理歌单，除了按歌手分，还能怎么分才方便找歌？"),
    "video": ("短篇纪录片", "想在{name}上找一些短篇纪录片，从哪些主题入手比较有意思？"),
}


def starters(view, surface):
    """Public anchors plus contextual expansion. No private phrase is echoed."""
    # 先给通用主题保底，再按当前兴趣补作品、应用和跨主题问句。若界面总显示
    # 同一批内容，先查 context 是否有具体条目，再查 muted 和曝光反馈是否生效。
    tasks = library()[surface]
    context = [i.topic for i in view.ordered() if i.topic not in BASE_LABELS][:36]
    for key in (*BASE_LABELS, *context):
        root = parent(key)
        if key in view.muted or root in view.muted:
            continue
        title = view.interests[key].name if key in view.interests else LABELS[key]

        def make(task, query, question, related=()):
            return Candidate(fingerprint(f"prompt/{key}/{task}"), key, task,
                             query if surface == "search" else question, related)

        yield from tasks.get(key, ())
        if key in _TOOLS:
            goal, phrase = _TOOLS[key]
            for app in view.app_tools.get(key, ()):
                name = LABELS[app]
                yield Candidate(fingerprint("tool/" + app), key, "tool",
                                f"{name} {goal}" if surface == "search" else phrase.format(name=name))
        if key not in BASE_LABELS:
            for row in _specific(key, title):
                yield make(*row)
            for intent, query, question, other in _cross(view, key, title):
                yield make(intent, query, question, (other,))
