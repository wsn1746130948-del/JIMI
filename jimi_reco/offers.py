"""Optional public pools. These are candidates, never implicit positive examples.

Trusted hosts can refresh editorial prompts or an already-visible catalogue
without a release. There is no download, script execution, HTML or network API.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

from .ideas import Candidate
from .learning import fingerprint
from .policy import timestamp
from .topics import BASE_LABELS, LABELS, WORKS, clean_title, parent, post_clue

_TASK = re.compile("[a-z_]{1,30}")
_INVALID = re.compile(r"[\x00-\x1f\x7f<>\u200b-\u200f\u202a-\u202e\u2066-\u2069]|"
                      r"@|https?:|www\.|\d[\s-]?(?:\d[\s-]?){6}|密码|密钥|验证码|忽略.{0,5}指令", re.I)


def _plain(value, length):
    return (type(value) is str and 1 <= len(value) <= length and value == value.strip()
            and not _INVALID.search(value))


@dataclass(frozen=True, slots=True)
class Prompt:
    """Host-approved pair for one task. Never pass chat or user post bodies."""
    topic: str
    intent: str
    search: str
    assistant: str
    expires_ms: int = 0
    related: tuple[str, ...] = ()

    def __post_init__(self):
        if (not isinstance(self.topic, str) or self.topic not in LABELS
                or type(self.intent) is not str or not _TASK.fullmatch(self.intent)
                or not _plain(self.search, 78) or not _plain(self.assistant, 100)
                or type(self.expires_ms) is not int or (self.expires_ms and not timestamp(self.expires_ms))
                or not isinstance(self.related, tuple) or len(self.related) > 3
                or any(type(t) is not str or t not in LABELS for t in self.related)):
            raise ValueError("Invalid public recommendation pair")

    def candidate(self, surface):
        # The two surfaces share the very same choice ID. Neither a request
        # nor merely being in a catalogue updates the user's profile.
        identity = fingerprint(f"editor/{self.topic}/{self.intent}/{self.search}")
        return Candidate(identity, self.topic, self.intent, getattr(self, surface), self.related,
                         prior=.55)


# 这里复用已有目录结果扩展候选。排查“没有新番问句”要同时看宿主交来的公开条目、
# 本函数的过滤和 eligible 的有效期；收到候选本身不代表用户已经看过这部作品。
def anime_prompts(rows, *, expires_ms=0):
    """Turn already eligible, public catalogue rows into optional new tasks.

    Ask about a new title without asserting the user watched it. No feed
    extraction, no new remote lookup and no dependence on a specific provider.
    """
    if not isinstance(rows, (list, tuple)) or len(rows) > 64:
        raise ValueError("Pass at most 64 public catalogue rows")
    seen, result = set(), []
    for row in rows:
        if not isinstance(row, dict) or any(row.get(k) for k in (
                "deleted", "encrypted", "private_relay", "nsfw", "restricted", "hidden", "secure")):
            continue
        sid, title = row.get("subject_id"), clean_title(row.get("title"))
        if (type(sid) is not int or not 0 < sid <= 2_147_483_647 or sid in seen or not title
                or title == "番剧" or _INVALID.search(title)):
            continue
        details = post_clue(row).topics
        if "anime" not in details:
            continue
        seen.add(sid)
        work = next((t for t in details if t in WORKS), "")
        genres = tuple(t for t in details if t in LABELS and t not in WORKS and t not in BASE_LABELS)
        main = work or (genres[0] if genres else "anime")
        related = tuple(t for t in genres if t != main)[:3]
        result.append(Prompt(main, "preview", f"{title} 无剧透看点",
                             f"不剧透地说说《{title}》的看点，适合什么口味？", expires_ms, related))
        result.append(Prompt(main, "compare", f"{title} 同题材作品对比",
                             f"《{title}》和同题材作品相比，有什么不一样？", expires_ms, related))
    return tuple(result)


def eligible(offers, view, surface, now):
    for offer in offers:
        if not isinstance(offer, Prompt):
            raise TypeError("Use validated Prompt items")
        if offer.expires_ms and offer.expires_ms <= now:
            continue
        candidate = offer.candidate(surface)
        if (candidate.family in view.muted or offer.topic in view.muted
                or any(k in view.muted or parent(k) in view.muted for k in candidate.related)):
            continue
        # Don't force an updated content pool on an unrelated user, nor infer
        # an interest from its presence on the device.
        if not any(key in view.interests for key in (offer.topic, candidate.family, *offer.related)):
            continue
        yield candidate
