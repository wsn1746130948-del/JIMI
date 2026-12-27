"""Oxygen 时间线的数据契约和混排策略。这里不导入 Flet，不读账号、不发请求。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, TypedDict
import uuid

from jimi_animeko import AnimeItem


class FeedPost(AnimeItem, total=False):
    """列表已规范化的行。请求返回的原始记录须先经 _read_posts 等入口校验。"""
    author_name: str
    media_url: str
    preview_url: str
    playback_url: str
    liked: bool
    favorited: bool
    like_count: int
    favorite_count: int


# 服务端也能发布番剧帖，只有带本地编号的条目才使用本地收藏和转发流程。
def local_anime(post: AnimeItem) -> bool:
    return post.get("kind") == "anime" and str(post.get("id", "")).startswith("anime:")


@dataclass(slots=True)
class TimelinePage:
    """一次加载独享的状态，保留原始行对象，供曝光票据按对象身份关联。"""

    refresh: bool
    previous_anime: list[FeedPost]
    posts: list[FeedPost] = field(default_factory=list)
    error: Exception | None = None
    mounted: bool = False
    did_refresh: bool = False

    @classmethod
    def begin(cls, items: list[FeedPost], refresh: bool) -> TimelinePage:
        previous = [post for post in items if local_anime(post)] if refresh else []
        return cls(refresh, previous)

    # 刷新或首屏可以先显示真实帖子，后续插入番剧时不能再次追加这批帖子。
    def accept_posts(self, posts: list[FeedPost], items: list[FeedPost]) -> None:
        self.posts = posts
        self.mounted = bool(posts and (self.refresh or not items))

    @property
    def replace_window(self) -> bool:
        # 请求失败要保留当前窗口。成功刷新只在第一次提交数据时清空。
        return self.refresh and self.error is None and not self.did_refresh

    # 刷新候选先排除新一页已有的作品。请求失败时原窗口仍在，不额外复制旧卡片。
    def reusable_anime(self, count: int) -> list[FeedPost]:
        if self.error is not None or not self.previous_anime:
            return []
        topics = {post.get("subject_id") for post in self.posts}
        return [post for post in self.previous_anime if post.get("subject_id") not in topics][:count]

    def insertions(self, items: list[FeedPost], index: int, anime: list[FeedPost], *,
                   prefetch: int, before_recommendations: int) -> Iterator[tuple[list[FeedPost], int | None]]:
        """先保留当前卡片和接下来的滑动目标，再把剩余番剧穿插到后续帖子中。"""
        if anime and items and (self.mounted or (
                index + prefetch < len(items) and not any(local_anime(post) for post in items[index:]))):
            yield anime[:2], index + before_recommendations
            anime = anime[2:]
        if self.mounted:
            if anime:
                yield anime, None
            return
        merged = []
        offset = 0
        for post in self.posts:
            merged.append(post)
            merged.extend(anime[offset:offset + 2])
            offset += 2
        merged.extend(anime[offset:])
        if merged or (self.refresh and self.error is None):
            yield merged, None


# 选取文件和开始上传分别检查，文件在这段时间里可能已被替换或截断。
def attachment_size(file: Path, kind: str) -> int:
    limit = (8 if kind == "image" else 32) << 20
    total = file.stat().st_size
    if not 0 < total <= limit:
        raise ValueError(f"附件应小于等于 {limit >> 20} MB")
    return total


class PublishRequest(TypedDict):
    sender: str
    text: str
    kind: str
    request_id: str


class PublishResponse(TypedDict):
    post: FeedPost


@dataclass(slots=True)
class PublishDraft:
    """同一份正文和附件重试时沿用请求编号，换附件或改正文时重新生成。"""

    file: Path | None = None
    kind: str = "text"
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    previous_body: str | None = None
    busy: bool = False

    # 即使文件名相同也可能已换内容，重新选取或移除都要更换请求编号。
    def set_attachment(self, file: Path | None, kind: str) -> None:
        self.file, self.kind = file, kind
        self.request_id = uuid.uuid4().hex

    def begin(self, body: str) -> None:
        if self.previous_body is not None and self.previous_body != body:
            self.request_id = uuid.uuid4().hex
        self.previous_body = body

    def payload(self, sender: str, body: str) -> PublishRequest:
        return {"sender": sender, "text": body, "kind": self.kind, "request_id": self.request_id}


@dataclass(slots=True)
class UploadProgress:
    """上传线程只发布完整快照，主线程按原有间隔读取。每次提交独立持有。"""

    latest: tuple[int, int] | None = None

    def report(self, sent: int, total: int) -> None:
        self.latest = sent, total
