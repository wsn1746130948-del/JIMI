"""Public rules mirrored from AppUsagePreferences.java, never user inventory.

Only the optional offline rollup uses package IDs. For JIMI use the existing
native bridge, which returns just public topics and scores.
"""
# 为离线回放提供包名到主题的对照。要扩大正式客户端的识别范围，还要同步原生映射
# 和 jimi_interest_catalog 中允许展示的主题，单改此表只影响使用 Python 汇总的调用方。
PACKAGES = {
    "com.miHoYo.Yuanshen": ("games", "game_genshin", "game_open_world", "game_rpg",),
    "com.miHoYo.GenshinImpact": ("games", "game_genshin", "game_open_world", "game_rpg",),
    "com.tencent.tmgp.sgame": ("games", "game_honor_of_kings", "game_moba",),
    "com.miHoYo.hkrpg": ("games", "game_star_rail", "game_turn_based", "game_rpg",),
    "com.HoYoverse.hkrpgoversea": ("games", "game_star_rail", "game_turn_based", "game_rpg",),
    "com.mojang.minecraftpe": ("games", "game_minecraft", "game_sandbox",),
    "com.netease.x19": ("games", "game_minecraft", "game_sandbox",),
    "com.hypergryph.arknights": ("games", "game_arknights", "game_strategy",),
    "com.YoStarEN.Arknights": ("games", "game_arknights", "game_strategy",),
    "com.tencent.tmgp.pubgmhd": ("games", "game_peacekeeper", "game_shooter",),
    "com.chucklefish.stardewvalley": ("games", "game_stardew", "game_simulation",),
    "com.tencent.weread": ("app_ebook_reading", "app_weread",),
    "jp.ne.ibis.ibispaintx.app": ("app_digital_drawing", "app_ibispaint",),
    "com.bandlab.bandlab": ("app_music_creation", "app_bandlab",),
    "com.lemon.lvoverseas": ("app_video_editing", "app_capcut",),
    "ru.iiec.pydroid3": ("tech_programming", "app_pydroid",),
    "com.duolingo": ("study_languages", "app_duolingo",),
    "com.apple.android.music.classical": ("music_classical", "app_apple_classical",),
    "com.xiachufang": ("food_home", "app_xiachufang",),
    "tv.danmaku.bili": ("video", "app_bilibili",),
    "com.tencent.qqlive": ("video", "app_qq_video",),
    "com.qiyi.video": ("video", "app_iqiyi",),
    "com.tencent.qqmusic": ("music", "app_qq_music",),
    "com.netease.cloudmusic": ("music", "app_netease_music",),
    "com.kugou.android": ("music", "app_kugou",),
}

ACTIVITIES = {
    "app_photo_editing": ("照片编辑", "图片编辑", "修图", "snapseed", "lightroom", "photo editor",),
    "app_video_editing": ("视频剪辑", "视频编辑", "剪映", "video editor",),
    "app_digital_drawing": ("数字绘画", "绘画板", "板绘", "指绘", "像素画", "krita", "sketchbook",),
    "app_music_creation": ("编曲", "作曲", "midi sequencer",),
    "app_instrument_practice": ("乐器调音", "吉他调音", "节拍器", "吉他谱", "钢琴谱", "metronome",),
    "app_podcasts": ("播客", "podcast",),
    "app_ebook_reading": ("电子书", "微信读书", "掌阅", "小说阅读", "ebook reader",),
    "study_languages": ("背单词", "百词斩", "英语词典", "英语听力", "外语学习", "欧路词典", "language learning",),
    "tech_programming": ("编程学习", "代码编辑", "python ide", "code editor",),
    "app_office_documents": ("文档编辑", "腾讯文档", "石墨文档", "金山文档", "电子表格", "wps office", "microsoft word", "google docs", "libreoffice",),
    "app_stargazing": ("观星", "天文星图", "stellarium", "star walk",),
    "food_home": ("家常菜", "菜谱", "下厨房", "recipe book",),
    "food_baking": ("烘焙", "面包配方",),
    "sports_football": ("足球比分", "足球直播", "足球战术",),
    "sports_basketball": ("篮球比分", "篮球直播", "篮球战术",),
    "travel_hiking": ("徒步路线", "徒步地图", "hiking trail",),
}
