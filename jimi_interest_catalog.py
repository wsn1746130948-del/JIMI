"""Public entertainment labels shared by local ranking and the portrait allowlist.

Only these literal IDs can leave a device as detailed labels. Arbitrary catalogue
titles, provider tags, search text and app identifiers never become wire keys.
"""
from __future__ import annotations

import re


BASE_LABELS = {
    "anime": "动漫", "games": "游戏", "music": "音乐", "video": "影视",
    "tech": "科技", "food": "美食", "sports": "运动", "travel": "旅行", "study": "学习",
}
# Device observations identify types of local apps. These extra display labels do
# not belong to the shared portrait allowlist and cannot be submitted to the server.
_APP_ACTIVITIES = {
    "app_ebook_reading": ("study", "电子书阅读"),
    "app_digital_drawing": ("tech", "数字绘画"),
    "app_music_creation": ("music", "音乐创作"),
    "app_video_editing": ("video", "视频剪辑"),
    "app_photo_editing": ("tech", "照片编辑"),
    "app_instrument_practice": ("music", "乐器练习"),
    "app_podcasts": ("music", "播客收听"),
    "app_stargazing": ("study", "天文观测"),
    "app_office_documents": ("tech", "文档排版"),
}
# Named apps have stronger evidence of identity than a category shared by several apps.
LOCAL_APP_NAMES = {
    "app_weread": ("study", "微信读书"),
    "app_ibispaint": ("tech", "ibis Paint X"),
    "app_bandlab": ("music", "BandLab"),
    "app_capcut": ("video", "CapCut"),
    "app_pydroid": ("tech", "Pydroid 3"),
    "app_duolingo": ("study", "多邻国"),
    "app_apple_classical": ("music", "Apple Music 古典乐"),
    "app_xiachufang": ("food", "下厨房"),
    "app_bilibili": ("video", "哔哩哔哩"),
    "app_qq_video": ("video", "腾讯视频"),
    "app_iqiyi": ("video", "爱奇艺"),
    "app_qq_music": ("music", "QQ音乐"),
    "app_netease_music": ("music", "网易云音乐"),
    "app_kugou": ("music", "酷狗音乐"),
}
LOCAL_APP_TOPICS = {**_APP_ACTIVITIES, **LOCAL_APP_NAMES}
APP_TIME_SLOTS = ("night", "morning", "afternoon", "evening")
# ID -> display name, unambiguous aliases. Short genre words are matched only
# in structured catalogue tags or alongside an explicit anime/game context.
_GENRES = {
    "anime_scifi": ("科幻番剧", ("科幻", "赛博朋克", "science fiction", "sci-fi")),
    "anime_fantasy": ("奇幻番剧", ("奇幻", "异世界", "fantasy")),
    "anime_slice_of_life": ("日常番剧", ("日常", "治愈", "slice of life")),
    "anime_mystery": ("悬疑番剧", ("悬疑", "推理", "mystery")),
    "anime_sports": ("体育番剧", ("体育", "运动", "竞技", "sports")),
    "anime_comedy": ("喜剧番剧", ("喜剧", "搞笑", "comedy")),
    "anime_romance": ("恋爱番剧", ("恋爱", "爱情", "romance")),
    "anime_action": ("动作番剧", ("动作", "战斗", "热血", "action")),
    "anime_mecha": ("机甲番剧", ("机甲", "机战", "mecha")),
    "game_open_world": ("开放世界游戏", ("开放世界", "open world")),
    "game_moba": ("团队竞技游戏", ("团队竞技", "moba")),
    "game_rpg": ("角色扮演游戏", ("角色扮演", "rpg")),
    "game_turn_based": ("回合制游戏", ("回合制", "turn-based")),
    "game_sandbox": ("沙盒游戏", ("沙盒", "sandbox")),
    "game_strategy": ("策略游戏", ("策略", "塔防", "strategy")),
    "game_shooter": ("射击游戏", ("射击", "fps", "shooter")),
    "game_simulation": ("模拟经营游戏", ("模拟经营", "种田", "simulation")),
    "game_rhythm": ("音乐节奏游戏", ("音游", "节奏游戏", "rhythm")),
}
_TOPICS = {
    "tech_programming": ("tech", "编程开发", ("编程", "写代码", "软件开发", "python开发", "开源开发")),
    "tech_hardware": ("tech", "电脑硬件", ("电脑硬件", "显卡", "装机", "主板", "机械键盘")),
    "music_classical": ("music", "古典音乐", ("古典音乐", "交响乐", "室内乐", "古典乐")),
    "music_rock": ("music", "摇滚乐", ("摇滚", "摇滚乐队")),
    "food_baking": ("food", "烘焙", ("烘焙", "烤面包", "做蛋糕", "面包配方")),
    "food_home": ("food", "家常菜", ("家常菜", "下饭菜", "家常做法")),
    "sports_football": ("sports", "足球", ("足球", "五人制足球")),
    "sports_basketball": ("sports", "篮球", ("篮球", "投篮训练")),
    "travel_photography": ("travel", "旅行摄影", ("旅行摄影", "旅拍", "风光摄影")),
    "travel_hiking": ("travel", "徒步旅行", ("徒步旅行", "徒步路线", "徒步穿越")),
    "video_documentary": ("video", "纪录片", ("纪录片", "紀錄片")),
    "study_languages": ("study", "外语学习", ("外语学习", "学英语", "学日语", "外语听力")),
}
_GAMES = {
    "game_genshin": ("原神", ("原神", "genshin impact"), ("game_open_world", "game_rpg")),
    "game_honor_of_kings": ("王者荣耀", ("王者荣耀", "王者榮耀", "honor of kings"), ("game_moba",)),
    "game_star_rail": ("崩坏：星穹铁道", ("星穹铁道", "星穹鐵道", "honkai: star rail"), ("game_turn_based", "game_rpg")),
    "game_minecraft": ("我的世界", ("minecraft", "《我的世界》", "我的世界游戏", "我的世界生存", "我的世界模组"), ("game_sandbox",)),
    "game_arknights": ("明日方舟", ("明日方舟", "arknights"), ("game_strategy",)),
    "game_peacekeeper": ("和平精英", ("和平精英",), ("game_shooter",)),
    "game_stardew": ("星露谷物语", ("星露谷", "stardew valley"), ("game_simulation",)),
    "game_zelda": ("塞尔达传说", ("塞尔达传说", "塞爾達傳說", "the legend of zelda"), ("game_open_world",)),
    "game_civilization": ("文明系列", ("文明6", "文明六", "文明7", "文明七", "sid meier's civilization"), ("game_strategy", "game_turn_based")),
}
# IDs are Bangumi subjects used by JIMI's shipped catalogue, not search terms.
_ANIME = {
    "anime_ghost_in_shell": ("攻壳机动队", (237, 238, 324, 326), ("anime_scifi", "anime_action")),
    "anime_steins_gate": ("命运石之门", (10380,), ("anime_scifi", "anime_mystery")),
    "anime_clannad": ("CLANNAD", (876,), ("anime_slice_of_life", "anime_romance")),
    "anime_gintama": ("银魂", (247, 11834), ("anime_comedy", "anime_action")),
    "anime_evangelion": ("新世纪福音战士", (265, 6049), ("anime_scifi", "anime_mecha")),
    "anime_mushishi": ("虫师", (340,), ("anime_fantasy", "anime_slice_of_life")),
    "anime_spirited_away": ("千与千寻", (311,), ("anime_fantasy",)),
    "anime_slam_dunk": ("灌篮高手", (1608,), ("anime_sports",)),
    "anime_ping_pong": ("乒乓", (93739,), ("anime_sports",)),
    "anime_shirobako": ("白箱", (110467,), ("anime_slice_of_life",)),
    "anime_fma": ("钢之炼金术师", (1428,), ("anime_fantasy", "anime_action")),
    "anime_doraemon": ("哆啦A梦", (37460,), ("anime_scifi", "anime_comedy")),
    "anime_lotgh": ("银河英雄传说", (2907,), ("anime_scifi",)),
    "anime_march_lion": ("3月的狮子", (211567,), ("anime_slice_of_life",)),
    "anime_gundam_0080": ("机动战士高达0080", (1015,), ("anime_mecha", "anime_scifi")),
    "anime_cowboy_bebop": ("星际牛仔", (253,), ("anime_scifi", "anime_action")),
    "anime_demon_slayer": ("鬼灭之刃", (), ("anime_fantasy", "anime_action")),
    "anime_frieren": ("葬送的芙莉莲", (), ("anime_fantasy",)),
    "anime_bocchi": ("孤独摇滚", (), ("anime_comedy", "anime_slice_of_life")),
    "anime_rezero": ("Re：从零开始的异世界生活", (633836,), ("anime_fantasy",)),
    "anime_madoka": ("魔法少女小圆", (334105,), ("anime_fantasy",)),
    "anime_jojo": ("JOJO的奇妙冒险", (639938,), ("anime_fantasy", "anime_action")),
    "anime_apothecary": ("药屋少女的呢喃", (568244,), ("anime_mystery",)),
    "anime_blue_box": ("青之箱", (548156,), ("anime_sports", "anime_romance")),
    "anime_ranma": ("乱马1/2", (637802,), ("anime_comedy", "anime_action")),
    "anime_edgerunners": ("赛博朋克：边缘行者", (513878,), ("anime_scifi", "anime_action")),
}
DETAIL_LABELS = {key: entry[0] for group in (_GENRES, _GAMES, _ANIME) for key, entry in group.items()}
DETAIL_PARENTS = {key: ("anime" if key.startswith("anime_") else "games") for key in DETAIL_LABELS}
DETAIL_LABELS.update({key: name for key, (_, name, _) in _TOPICS.items()})
DETAIL_PARENTS.update({key: parent for key, (parent, _, _) in _TOPICS.items()})
GENRE_LABELS = frozenset(DETAIL_LABELS[key] for key in (*_GENRES, *_TOPICS))


def public_interest_summary(ranked_keys):
    """Mini-functions only receive ordered, public catalogue labels."""
    # 函数只做输出裁剪，授权在调用方。保持传入的排名，过滤未知主题、重复键和
    # 无有效父类的细分标签。每项只下发类别与公开名称，不附带分数、时间或推断来源。
    interests = []
    seen = set()
    for key in ranked_keys:
        if not isinstance(key, str) or key in seen:
            continue
        if key in BASE_LABELS:
            category, label = key, BASE_LABELS[key]
        elif key in DETAIL_LABELS:
            category, label = DETAIL_PARENTS[key], DETAIL_LABELS[key]
        else:
            continue
        if category not in BASE_LABELS:
            continue
        interests.append({"category": category, "label": label})
        seen.add(key)
        if len(interests) == 8:
            break
    return {"interests": interests}


_SUBJECTS = {sid: key for key, (_, subjects, _) in _ANIME.items() for sid in subjects}
_TITLES = {name.casefold(): key for key, (name, _, _) in _ANIME.items()}
_ANIME_TAGS = {alias: key for key, (name, aliases) in _GENRES.items() if key.startswith("anime_")
               for alias in (key, name, *aliases)}
_QUOTED = (">", "「", "【转发", "[转发", "引用：")
_CLAUSES = re.compile(r"[，,。！？!?；;\n]|但是|不过|而是")
_REJECTION = re.compile(r"不(?:喜欢|愛看|爱看|感兴趣|想(?:再)?(?:看|玩|追|刷)|推荐给我)|"
                        r"(?:不|别|不要|别再)(?:再)?推荐|没(?:什么)?兴趣|毫无兴趣|讨厌|弃(?:番|游)")


def interest_text(text):
    """Drop direct quotations and clear disinterest before counting positive evidence."""
    if not isinstance(text, str):
        return ""
    text = text[:360].strip().casefold()
    if text.startswith(_QUOTED):
        return ""
    return "，".join(clause for clause in _CLAUSES.split(text) if not _REJECTION.search(clause))


def catalog_genres(values):
    """Return bounded, allowlisted anime genres for provider tag lists."""
    if not isinstance(values, (list, tuple)):
        return ()
    result = []
    for value in values[:32]:
        if isinstance(value, dict):
            value = value.get("name")
        if isinstance(value, str) and (slug := _ANIME_TAGS.get(value[:40].strip().casefold())):
            if slug not in result:
                result.append(slug)
    return tuple(result[:4])


def anime_details(post):
    """Use catalogue identity and explicit genre tags, never infer from a synopsis."""
    if not isinstance(post, dict):
        return ()
    sid = post.get("subject_id")
    if type(sid) is not int or not 0 < sid <= 2147483647:
        return ()
    work = _SUBJECTS.get(sid)
    if not work and isinstance(post.get("title"), str):
        work = _TITLES.get(post["title"][:80].strip().casefold())
    tags = catalog_genres(post.get("genres") or post.get("tags"))
    known = (work, *_ANIME[work][2]) if work else ()
    return tuple(dict.fromkeys((*known, *tags)))


def text_details(text):
    """Recognise a few attributable public subjects without retaining the text."""
    text = interest_text(text)
    if not text:
        return ()
    matches = []
    for key, (_, aliases, genres) in _GAMES.items():
        if any(alias in text for alias in aliases) or (key == "game_minecraft" and text == "我的世界"):
            matches.extend((key, *genres))
    for key, (name, _, genres) in _ANIME.items():
        # Everyday words such as 乒乓 and 白箱 alone aren't references to a show.
        name = name.casefold()
        if (len(name) > 2 and name in text) or f"《{name}》" in text:
            matches.extend((key, *genres))
    anime = any(word in text for word in ("番剧", "动漫", "动画", "新番", "追番"))
    games = any(word in text for word in ("游戏", "手游", "端游", "主机", "通关"))
    for key, (name, aliases) in _GENRES.items():
        if name in text or ((anime if key.startswith("anime_") else games)
                            and any(alias in text for alias in aliases)):
            matches.append(key)
    for key, (_, _, aliases) in _TOPICS.items():
        if any(alias in text for alias in aliases):
            matches.append(key)
    return tuple(dict.fromkeys(matches))[:8]
