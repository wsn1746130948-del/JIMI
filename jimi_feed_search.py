"""首页搜索的纯数据层。一次关键词对应一个版本，帖子与设备目录可任意先后返回。"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, TypedDict

from jimi_animeko import AnimeItem, favorite_payload

POST_ID = re.compile(r"[1-9][0-9]{0,18}\Z")


class PostPage(TypedDict, total=False):
    items: list[dict]
    next_cursor: str | int | None


@dataclass(slots=True, frozen=True)
class PostHit:
    """普通帖子按编号打开，番剧额外保留公开目录字段，不在状态里持有控件。"""

    id: str
    title: str
    author: str
    anime: AnimeItem | None = None


def native_matches(rows: list) -> list[AnimeItem]:
    """只有本次原生目录可以放行已标记的条目。空列表也是有效答复。"""
    matches = []
    for row in rows[:20]:
        if item := favorite_payload(row):
            if item.get("nsfw") and row.get("requires_reveal") is False:
                item["requires_reveal"] = False
            matches.append(item)
    return matches


@dataclass(slots=True)
class SearchState:
    query: str = ""
    version: int = 0
    cursor: str | int | None = None
    busy: bool = False
    post_error: str = ""
    catalog_running: bool = False
    catalog_failed: bool = False
    posts: dict[str, PostHit] = field(default_factory=dict)
    catalog: dict[int, AnimeItem] = field(default_factory=dict)
    anime_posts: set[int] = field(default_factory=set)
    revealed: set[int] = field(default_factory=set)

    def begin(self, keyword: str, *, automatic: bool = False) -> int | None:
        """键盘提交和防抖会同时到达。只重置本次查询，不重启仍在运行的目录任务。"""
        keyword = keyword.strip()
        if keyword == self.query and (automatic or self.busy or self.catalog_running):
            return None
        self.version += 1
        self.query = keyword
        self.cursor = None
        self.busy = self.catalog_failed = False
        self.post_error = ""
        self.posts.clear()
        self.catalog.clear()
        self.anime_posts.clear()
        self.revealed.clear()
        return self.version

    def start_page(self, serial: int) -> bool:
        if self.busy or not self.query or serial != self.version:
            return False
        self.busy = True
        self.post_error = ""
        return True

    def accept_page(self, serial: int, page: PostPage) -> None:
        if serial != self.version:
            return
        if not isinstance(page, dict) or not isinstance(page.get("items"), list):
            raise ValueError("帖子搜索结果暂时无法读取")
        for post in page["items"]:
            if not isinstance(post, dict):
                continue
            pid = str(post.get("id") or "")
            if not POST_ID.fullmatch(pid) or pid in self.posts:
                continue
            if post.get("kind") == "anime":
                item = favorite_payload(post)
                if not item or item["subject_id"] in self.anime_posts:
                    continue
                self.anime_posts.add(item["subject_id"])
                item.update(id=pid, kind="anime", episode_id=post.get("episode_id"))
                self.posts[pid] = PostHit(pid, item["title"], "", item)
            else:
                title = post.get("title") or post.get("text") or "帖子"
                self.posts[pid] = PostHit(pid, title, post.get("author_name") or "")
        self.cursor = page.get("next_cursor")

    def finish_page(self, serial: int, error: str = "") -> None:
        if serial == self.version:
            self.busy = False
            self.post_error = error

    def accept_catalog(self, serial: int, items: Iterable[AnimeItem]) -> None:
        if serial != self.version:
            return
        for item in items:
            sid = item["subject_id"]
            existing = self.catalog.get(sid)
            # 同一作品出现多次时，优先采用限制更严格的结果。
            if not existing or (item.get("nsfw") and
                                (not existing.get("nsfw") or item.get("requires_reveal") is not False)):
                self.catalog[sid] = item

    def merged_anime(self, post: AnimeItem) -> AnimeItem | None:
        """等待目录检查完成再合并同一作品。帖子和收藏都不能授予临时显示权限。"""
        if self.catalog_running:
            return None
        match = self.catalog.get(post["subject_id"])
        if not match:
            return None if post.get("nsfw") else post
        item: AnimeItem = {**match, **post}
        item["cover_url"] = post.get("cover_url") or match.get("cover_url", "")
        item["text"] = post.get("text") or match.get("text", "")
        if match.get("nsfw"):
            item["nsfw"] = True
        return item

    def masked(self, item: AnimeItem) -> bool:
        sid = item["subject_id"]
        return (item.get("nsfw") is True and sid not in self.revealed
                and self.catalog.get(sid, {}).get("requires_reveal") is not False)
