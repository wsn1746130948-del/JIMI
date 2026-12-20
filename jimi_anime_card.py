"""Public reference carried by JIMI chat when someone shares an anime or episode."""


def anime_card(source):
    # 转发的是作品引用。接收端按 subject_id 打开作品，有 episode_id 才定位具体一集。
    # 标题只做展示，重名和续作不能靠标题区分。重新组装白名单字段也避免把发送方的
    # 本地文件、播放地址或临时参数带进普通聊天记录。
    if not isinstance(source, dict):
        return None
    subject, episode = source.get("subject_id"), source.get("episode_id")
    if type(subject) is not int or not 0 < subject <= 2_147_483_647:
        return None
    if episode is not None and (type(episode) is not int or not 0 < episode <= 2_147_483_647):
        return None
    title = source.get("title")
    if not isinstance(title, str):
        return None
    title = " ".join(title.split())[:200]
    if not title or not title.isprintable():
        return None
    card = {"kind": "anime_subject", "subject_id": subject, "title": title,
            "query": "番剧", "content": "点击观看", "url": ""}
    if episode is not None:
        card["episode_id"] = episode
    return card
