"""Oxygen public posts, scoped identities and per-account reactions."""
from contextlib import closing, contextmanager
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import random
import re
import secrets
import sqlite3
import subprocess
import tempfile
import threading
import time
import uuid
from urllib.parse import urlsplit

from flask import Blueprint, Response, jsonify, request, send_file, url_for
from PIL import Image, ImageOps

from jimi_anime_card import anime_card
from jimi_ban_appeals_server import AccountProof
from jimi_chat_media_server import MAX_ATTACHMENT_BYTES, _media_signature
from jimi_feature_flags import effective_enabled


SOURCE_HINT = "每行填写 Bangumi 剧集 ID | 片源名称 | HTTPS 视频地址"
MAX_SOURCE_TEXT = 32768
LOGIN_GRANT_MAX_AGE = 90 * 24 * 60 * 60
RANKED_FEED_LIFETIME = 60 * 60
RANKED_FEED_SESSIONS = 512
RANKED_FEED_POSTS = 360
RANKED_FEED_ANIME = 120
PREVIEW_EDGE = 1080
PREVIEW_CACHE_FILES = 256
VIDEO_MIN_COMPRESS_BYTES = 2 * 1024 * 1024
STARTER_ANIME = (
    (259, "夏目友人帐", "能看见妖怪的夏目继承了祖母的友人帐，开始把名字一个个还给它们。"),
    (400602, "葬送的芙莉莲", "战胜魔王之后，精灵魔法使踏上新的旅程，重新认识身边的人与时间。"),
    (311, "千与千寻", "误入异世界的千寻在神灵聚集的汤屋工作，寻找救出父母、回到家里的办法。"),
    (328609, "孤独摇滚！", "喜欢弹吉他的后藤一里加入乐队，和新伙伴一起排练、登台。"),
    (84171, "排球少年！！", "日向翔阳进入乌野高中，与曾经的对手成为队友，一起挑战全国赛。"),
)
OPEN_FILM_REQUEST = "oxygen-open-film-49696"
OPEN_FILM_TITLE = "大雄兔 · Big Buck Bunny"
OPEN_FILM_TEXT = ("一只温和的大兔子，决定给森林里的捣蛋鬼上一课。\n"
                  "© Blender Foundation · peach.blender.org · CC BY 3.0")
OPEN_FILM_SOURCES = json.dumps([{"episode_id": 912433, "name": "W3C · Blender Foundation",
                                 "url": "https://media.w3.org/2010/05/bunny/movie.mp4"}])


def _bangumi_id(value):
    if not re.fullmatch(r"[1-9][0-9]{0,9}", str(value)) or int(value) > 2147483647:
        raise ValueError("请输入有效的 Bangumi 数字 ID")
    return int(value)


@lru_cache(maxsize=1)
def _ffmpeg():
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
        return get_ffmpeg_exe()
    except (ImportError, OSError, RuntimeError):
        return None


def _video_scale(edge):
    # Normalize display aspect to square pixels after FFmpeg applies rotation.
    height = f"max(2,trunc(min(ih,min({edge},{edge}/dar))/2)*2)"
    return f"scale=w='max(2,trunc(oh*dar/2)*2)':h='{height}',setsar=1"


def _render_video_file(source, target, options, *, timeout, smaller=False):
    executable = _ffmpeg()
    if not executable:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=target.suffix, delete=False) as output:
        temporary = Path(output.name)
    try:
        command = [executable, "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                   "-protocol_whitelist", "file", "-threads", "1", "-filter_threads", "1",
                   "-i", str(source.resolve()), *options, str(temporary.resolve())]
        subprocess.run(command, check=True, timeout=timeout, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        size = temporary.stat().st_size
        if not size or (smaller and size >= source.stat().st_size):
            return False
        temporary.replace(target)
        return True
    except (OSError, subprocess.SubprocessError):
        return False
    finally:
        temporary.unlink(missing_ok=True)


def _anime_sources(text):
    if not isinstance(text, str) or len(text) > MAX_SOURCE_TEXT:
        raise ValueError("片源表过长")
    entries, seen = [], set()
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = [s.strip() for s in line.split("|", 2)]
        if len(parts) != 3:
            raise ValueError(SOURCE_HINT)
        episode_id, name, url = parts
        episode_id = _bangumi_id(episode_id)
        try:
            uri = urlsplit(url)
            valid = (uri.scheme == "https" and uri.hostname and uri.username is None and uri.password is None
                     and uri.port != 0 and not uri.fragment and uri.path not in ("", "/"))
        except ValueError:
            valid = False
        if (not valid or len(url) > 2048 or "\\" in url or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url)
                or not 1 <= len(name) <= 80 or not name.isprintable()):
            raise ValueError("请填写片源名称和有效的 HTTPS 视频直链")
        if (episode_id, url) in seen:
            raise ValueError("同一集的片源地址重复")
        seen.add((episode_id, url))
        entries.append(dict(episode_id=episode_id, name=name, url=url))
    return entries


def source_lines(entries):
    return "\n".join(f"{r['episode_id']} | {r['name']} | {r['url']}" for r in entries)


class OxygenError(ValueError):
    def __init__(self, message, code="INVALID_POST", status=400):
        super().__init__(message)
        self.code, self.status = code, status


class OxygenFeed:
    def __init__(self, root, *, lock, users, uids, nickname, ban, policy, plus, flags, moderate):
        self.root = Path(root) / "oxygen"
        self.proof = AccountProof(lock, users, uids, scope="oxygen",
                                  error_code="OXYGEN_AUTH_REQUIRED", error_type=OxygenError,
                                  load_secret=self._login_secret, max_age=LOGIN_GRANT_MAX_AGE)
        self.nickname, self.ban, self.policy = nickname, ban, policy
        self.flags, self.moderate, self.plus = flags, moderate, plus
        self._schema_lock = threading.Lock()
        self._preview_lock = threading.Lock()
        self._poster_lock = threading.Lock()
        self._encode_lock = threading.Lock()
        self._ready = False
        self._demo_ready = False

    def _login_secret(self):
        """Load the login signing key without initializing or migrating feed rows."""
        try:
            self.root.mkdir(exist_ok=True, parents=True)
            with closing(sqlite3.connect(self.root / "feed.sqlite3", timeout=5)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("CREATE TABLE IF NOT EXISTS oxygen_meta (name TEXT PRIMARY KEY, value BLOB NOT NULL)")
                db.execute("INSERT OR IGNORE INTO oxygen_meta VALUES ('login_secret', ?)", (secrets.token_bytes(32),))
                key, = db.execute("SELECT value FROM oxygen_meta WHERE name='login_secret'").fetchone()
                if not isinstance(key, bytes) or len(key) != 32:
                    raise ValueError("Invalid Oxygen signing key")
        except (OSError, ValueError, sqlite3.Error) as exc:
            raise OxygenError("暂时无法读取首页登录状态，请稍后重试", "STORAGE_UNAVAILABLE", 503) from exc
        return key

    @contextmanager
    def connection(self, *, seed_demo=True):
        self.root.mkdir(exist_ok=True, parents=True)
        db = sqlite3.connect(self.root / "feed.sqlite3", timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with self._schema_lock:
                if not self._ready:
                    db.executescript("""
                        CREATE TABLE IF NOT EXISTS posts (
                            id INTEGER PRIMARY KEY, uid TEXT NOT NULL, author TEXT NOT NULL,
                            author_name TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL DEFAULT '',
                            text TEXT NOT NULL, media TEXT NOT NULL DEFAULT '', mime TEXT NOT NULL DEFAULT '',
                            season_id INTEGER, created_at INTEGER NOT NULL, hidden INTEGER NOT NULL DEFAULT 0,
                            request_id TEXT NOT NULL, digest TEXT NOT NULL, UNIQUE(uid,request_id));
                        CREATE INDEX IF NOT EXISTS visible_posts ON posts(hidden,id);
                        CREATE TABLE IF NOT EXISTS reactions (
                            post_id INTEGER NOT NULL, uid TEXT NOT NULL, action TEXT NOT NULL,
                            PRIMARY KEY(post_id,action,uid));
                        CREATE INDEX IF NOT EXISTS saved_posts ON reactions(uid,action,post_id);
                        CREATE INDEX IF NOT EXISTS post_reaction_counts ON reactions(post_id,action);
                        CREATE TABLE IF NOT EXISTS anime_catalog (
                            post_id INTEGER PRIMARY KEY, subject_id INTEGER NOT NULL, sources TEXT NOT NULL DEFAULT '[]');
                        CREATE INDEX IF NOT EXISTS anime_subject ON anime_catalog(subject_id);
                        CREATE TABLE IF NOT EXISTS ranked_feed_sessions (
                            token TEXT PRIMARY KEY, viewer BLOB NOT NULL, expires_at INTEGER NOT NULL,
                            post_ids TEXT NOT NULL);
                        CREATE INDEX IF NOT EXISTS ranked_feed_expiry ON ranked_feed_sessions(expires_at);
                    """)
                    with db:
                        db.execute("BEGIN IMMEDIATE")
                        # Only the original built-in Bilibili card has a verified Bangumi mapping.
                        db.execute("""INSERT OR IGNORE INTO anime_catalog(post_id,subject_id)
                            SELECT id,13603 FROM posts WHERE kind='anime' AND season_id=1733 AND uid=''
                            AND request_id='oxygen-anime-1733' AND digest='seed' AND title='罗小黑战记'""")
                    self._ready = True
                    self._demo_ready = False
                if seed_demo and not self._demo_ready:
                    with db:
                        db.execute("BEGIN IMMEDIATE")
                        db.execute("""INSERT OR IGNORE INTO posts
                            (uid,author,author_name,kind,title,text,created_at,request_id,digest)
                            VALUES('','','JIMI','anime',?,?,CAST(strftime('%s','now') AS INTEGER),?,'seed')""",
                            (OPEN_FILM_TITLE, OPEN_FILM_TEXT, OPEN_FILM_REQUEST))
                        db.execute("""INSERT OR IGNORE INTO anime_catalog(post_id,subject_id,sources)
                            SELECT id,49696,? FROM posts WHERE uid='' AND request_id=?""",
                            (OPEN_FILM_SOURCES, OPEN_FILM_REQUEST))
                    self._demo_ready = True
            with db:
                yield db
        finally:
            db.close()

    # 这是 Oxygen 业务、画像与云端朗读等模块复用的账号检查入口。feature 决定检查哪项开关，
    # writing 会收紧封禁与匿名访问条件。仅展示公开帖时可能返回空 UID，不能据此查私人收藏。
    def owner(self, data, feature, *, writing=False, password=False, grant=None, public=False):
        flags = self.flags.snapshot()["flags"]
        if not effective_enabled(flags, feature):
            raise OxygenError("该功能已由管理员关闭", "FEATURE_DISABLED", 403)
        with self.proof.lock:
            claim = {"phone": data.get("phone") or data.get("sender"),
                     "oxygen_token": request.headers.get("X-JIMI-Oxygen-Token") or grant}
            if password:
                claim["password"] = data.get("password")
            try:
                phone, uid, token = self.proof.authenticate(claim)
            except OxygenError as exc:
                if not public or writing or password or exc.code != "OXYGEN_AUTH_REQUIRED":
                    raise
                phone = claim["phone"]
                if (not isinstance(phone, str) or not self.proof.users().get(phone)
                        or not self.proof.uids().get(phone)):
                    raise
                # Public posts need no second password prompt. Keep their
                # viewer anonymous until a login grant proves ownership so a
                # claimed account never reveals its likes or saved posts.
                uid, token = "", ""
            ban = self.ban(phone)
            if ban and (writing or ban["mode"] == "full"):
                raise OxygenError(ban["message"], "ACCOUNT_BANNED", 403)
            if self.policy(phone).get("policy_required"):
                raise OxygenError("请先确认用户协议", "POLICY_REQUIRED", 403)
        return phone, uid, token, flags

    def rows(self, uid, *, cursor=None, saved=False, post=None, anime=True, limit=10, query="", ids=None, seed_demo=True):
        conditions = ["p.hidden=0"]
        values = {"uid": uid, "limit": limit}
        if post is not None:
            conditions.append("p.id=:post")
            values["post"] = post
        if cursor is not None:
            conditions.append("p.id<:cursor")
            values["cursor"] = cursor
        if ids is not None:
            if not ids:
                return []
            slots = {f"rank{index}": post_id for index, post_id in enumerate(ids)}
            conditions.append("p.id IN (" + ",".join(f":{slot}" for slot in slots) + ")")
            values.update(slots)
        if saved:
            conditions.append("p.id IN (SELECT post_id FROM reactions WHERE uid=:uid AND action='favorite')")
        if not anime:
            conditions.append("p.kind!='anime'")
        if query:
            # instr treats %, _ and quotes literally. SQLite lower() folds ASCII;
            # Chinese search terms match their original spelling.
            conditions.append("""(instr(lower(p.title), lower(:q)) OR instr(lower(p.text), lower(:q))
                                  OR instr(lower(p.author_name), lower(:q)))""")
            values["q"] = query
        source_field = ",c.sources" if post is not None else ""
        sql = """SELECT p.id,p.uid AS author,p.author_name,p.kind,p.title,p.text,c.subject_id,p.created_at,p.media AS _asset,
            CASE WHEN p.media='' THEN '' ELSE '/api/oxygen/media/'||p.id END AS media_url,
            CASE WHEN p.kind IN ('image','video') AND p.media!='' THEN '/api/oxygen/media/'||p.id||'?preview=1'
                 ELSE '' END AS preview_url,
            EXISTS(SELECT 1 FROM reactions r WHERE r.post_id=p.id AND r.uid=:uid AND action='like') liked,
            EXISTS(SELECT 1 FROM reactions r WHERE r.post_id=p.id AND r.uid=:uid AND action='favorite') favorited,
            (SELECT count(*) FROM reactions r WHERE r.post_id=p.id AND action='like') like_count,
            (SELECT count(*) FROM reactions r WHERE r.post_id=p.id AND action='favorite') favorite_count
            """ + source_field + " FROM posts p LEFT JOIN anime_catalog c ON c.post_id=p.id WHERE " + \
            " AND ".join(conditions) + " ORDER BY p.id DESC LIMIT :limit"
        with self.connection(seed_demo=seed_demo) as db:
            items = [dict(r) | {"id": str(r["id"]), "liked": bool(r["liked"]),
                                "favorited": bool(r["favorited"])} for r in db.execute(sql, values)]
        for row in items:
            source = row.pop("_asset")
            if row["kind"] == "video" and source and self.video_asset(self.root / source, "mp4"):
                row["playback_url"] = row["media_url"] + "?stream=1"
        if post is not None:
            for item in items:
                sources = item.pop("sources")
                if item["kind"] == "anime":
                    item["anime_sources"] = json.loads(sources or "[]")
        return items

    @staticmethod
    def _seed_recommendations(db, now):
        # Keep starter metadata available for sparse feeds. Preserve administrator
        # edits and takedowns, including a prior post for the same Bangumi subject.
        for subject, title, description in STARTER_ANIME:
            if db.execute("SELECT 1 FROM anime_catalog WHERE subject_id=?", (subject,)).fetchone():
                continue
            request_id = f"oxygen-recommended-{subject}"
            db.execute("""INSERT OR IGNORE INTO posts
                (uid,author,author_name,kind,title,text,created_at,request_id,digest)
                VALUES('','','JIMI','anime',?,?,?,?,'catalog')""", (title, description, now, request_id))
            db.execute("""INSERT OR IGNORE INTO anime_catalog(post_id,subject_id)
                SELECT id,? FROM posts WHERE uid='' AND request_id=?""", (subject, request_id))

    @staticmethod
    def _automatic_anime_ids(db):
        """Identify untouched built-in posts without altering any existing post."""
        starters = {f"oxygen-recommended-{subject}": ("catalog", subject, title, text, "[]")
                    for subject, title, text in STARTER_ANIME}
        starters[OPEN_FILM_REQUEST] = ("seed", 49696, OPEN_FILM_TITLE, OPEN_FILM_TEXT, OPEN_FILM_SOURCES)
        requests = (*starters, "oxygen-anime-1733")
        placeholders = ",".join("?" for _ in requests)
        excluded = []
        for row in db.execute(f"""SELECT p.id,p.request_id,p.digest,p.title,p.text,p.season_id,c.subject_id,c.sources
            FROM posts p LEFT JOIN anime_catalog c ON c.post_id=p.id
            WHERE p.uid='' AND p.kind='anime' AND p.request_id IN ({placeholders})""", requests):
            signature = row["digest"], row["subject_id"], row["title"], row["text"], row["sources"]
            if (signature == starters.get(row["request_id"]) or
                    (row["request_id"] == "oxygen-anime-1733" and row["digest"] == "seed"
                     and row["season_id"] == 1733 and row["title"] == "罗小黑战记")):
                excluded.append(row["id"])
        return excluded

    @staticmethod
    # 这里先在服务端按时间、点赞与收藏混排有限数量的公共候选。手机端随后还可能插入番剧、
    # 按本地偏好排序。排查用户最终刷到的顺序时，需对照 jimi_oxygen_feed 的处理。
    def _ranked_ids(db, anime, now, *, local_anime=False):
        rng = random.Random(secrets.randbits(64))

        def candidates(kind, size, excluded=()):
            omit = " AND p.id NOT IN (" + ",".join("?" for _ in excluded) + ")" if excluded else ""
            rows = db.execute(f"""SELECT p.id,p.created_at,
                (SELECT count(*) FROM reactions r WHERE r.post_id=p.id AND r.action='like') likes,
                (SELECT count(*) FROM reactions r WHERE r.post_id=p.id AND r.action='favorite') favorites
                FROM posts p WHERE p.hidden=0 AND {kind}{omit} ORDER BY p.id DESC LIMIT ?""", (*excluded, size))

            def score(row):
                # Favorites are a stronger signal. Logarithmic weighting keeps
                # popular posts from monopolizing the top on every refresh.
                age_days = max(0, now - row["created_at"]) / 86400
                return math.log1p(row["likes"] + 2 * row["favorites"]) + .5 / (1 + age_days) + rng.random()

            return [row["id"] for row in sorted(rows, key=score, reverse=True)]

        posts = candidates("p.kind!='anime'", RANKED_FEED_POSTS)
        if not anime:
            return posts
        # 开启手机本地补番后，仅剔除仍与内置样例完全匹配的服务端番剧。人工编辑过的推荐仍可返回。
        # 若普通帖正常、自动番剧全无，先看 local_anime 分支及手机的取番结果。
        excluded = OxygenFeed._automatic_anime_ids(db) if local_anime else ()
        animation = candidates("p.kind='anime'", RANKED_FEED_ANIME, excluded)
        if not posts:
            return animation
        stride = 1 if len(posts) <= 4 else 4
        ranked, insert_at = [], 0
        for index in range(0, len(posts), stride):
            ranked.extend(posts[index:index + stride])
            amount = 2 if stride == 1 else 1
            ranked.extend(animation[insert_at:insert_at + amount])
            insert_at += amount
        ranked.extend(animation[insert_at:])
        return ranked

    def ranked_page(self, phone, uid, *, anime, cursor, limit, local_anime=False):
        # 第一页冻结本轮候选 ID 和顺序，翻页复用这份顺序，避免随机分数变化引起漏帖或重帖。
        # 游标只在同一观察者及同一种补番模式下有效，过期需从首页重取。帖子内容与可见性仍实时查询。
        viewer = hashlib.sha256((phone + "\0local" if local_anime else phone).encode()).digest()
        now = int(time.time())
        if cursor:
            parsed = re.fullmatch(r"([a-f0-9]{32})\.([1-9][0-9]{0,2})", cursor)
            if not parsed:
                raise OxygenError("分页位置无效")
            token, offset_text = parsed.groups()
            offset = int(offset_text)
            with self.connection(seed_demo=not local_anime) as db:
                session = db.execute("""SELECT post_ids FROM ranked_feed_sessions
                    WHERE token=? AND viewer=? AND expires_at>?""", (token, viewer, now)).fetchone()
            if session is None:
                raise OxygenError("推荐列表已过期，请刷新首页", "FEED_REFRESH_REQUIRED", 409)
            ids = json.loads(session["post_ids"])
            if offset >= len(ids):
                raise OxygenError("分页位置无效")
        else:
            token, offset = secrets.token_hex(16), 0
            with self.connection(seed_demo=not local_anime) as db:
                db.execute("BEGIN IMMEDIATE")
                if anime and not local_anime:
                    self._seed_recommendations(db, now)
                ids = self._ranked_ids(db, anime, now, local_anime=local_anime)
                db.execute("DELETE FROM ranked_feed_sessions WHERE expires_at<=?", (now,))
                if len(ids) > limit:
                    db.execute("INSERT INTO ranked_feed_sessions VALUES (?,?,?,?)",
                               (token, viewer, now + RANKED_FEED_LIFETIME, json.dumps(ids, separators=(",", ":"))))
                    db.execute("""DELETE FROM ranked_feed_sessions WHERE token IN (
                        SELECT token FROM ranked_feed_sessions
                        ORDER BY expires_at DESC,rowid DESC LIMIT -1 OFFSET ?)""", (RANKED_FEED_SESSIONS,))

        # Restore the frozen order; recheck each card's visibility and always
        # read current reaction counts. Hidden cards consume no page slots.
        items = []
        while offset < len(ids):
            batch = ids[offset:offset + 24]
            visible = {item["id"]: item for item in self.rows(uid, ids=batch, anime=anime,
                                                              limit=len(batch), seed_demo=not local_anime)}
            for index, post_id in enumerate(batch, offset):
                item = visible.get(str(post_id))
                if item is not None:
                    # 达到 limit 后遇到下一条可见帖子才返回游标。index 指向尚未交付的这一条，
                    # 不能按已显示条数推算位置，因为中间可能跳过了管理员刚下架的帖子。
                    if len(items) == limit:
                        return items, f"{token}.{index}"
                    items.append(item)
            offset += len(batch)
        return items, None

    def detail(self, uid, post, anime=True):
        rows = self.rows(uid, post=post, anime=anime)
        if not rows:
            raise OxygenError("帖子已下架或无法查看", "POST_UNAVAILABLE", 404)
        return rows[0]

    def forward(self, phone, post_id, *, grant=None, to_ai=False):
        """Only the canonical post decides visibility, title and Plus entitlement."""
        _, uid, _, flags = self.owner({"phone": phone}, "oxygen_share", writing=True, grant=grant)
        if to_ai and not all(effective_enabled(flags, key) for key in ("oxygen_ai_forward", "ai_search")):
            raise OxygenError("该功能已由管理员关闭", "FEATURE_DISABLED", 403)
        if not isinstance(post_id, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", post_id):
            raise OxygenError("帖子编号无效")
        post = self.detail(uid, post_id, effective_enabled(flags, "oxygen_anime"))
        if post["kind"] == "image" and not self.plus(phone):
            raise OxygenError("这个功能涉及到图片，仅限 Plus 用户使用", "PLUS_REQUIRED", 403)
        return post

    def share_card(self, phone, post_id, grant):
        post = self.forward(phone, post_id, grant=grant)
        title = post["title"] or post["text"] or "Oxygen 帖子"
        return {"kind": "oxygen_post", "post_id": post["id"], "title": title[:100],
                "query": "Oxygen 首页", "content": "点击查看帖子", "url": ""}

    def share_anime(self, phone, source, grant):
        _, _, _, flags = self.owner({"phone": phone}, "oxygen_share", writing=True, grant=grant)
        if not effective_enabled(flags, "oxygen_anime"):
            raise OxygenError("番剧功能已关闭", "FEATURE_DISABLED", 403)
        card = anime_card(source)
        if card is None:
            raise OxygenError("番剧分享内容无效")
        return card

    def stage_media(self, upload, kind, digest):
        """Stream into a unique staging file. Only committed posts make media reachable."""
        maximum = MAX_ATTACHMENT_BYTES if kind == "video" else 8 * 1024 * 1024
        self.root.mkdir(exist_ok=True, parents=True)
        with tempfile.NamedTemporaryFile(dir=self.root, delete=False, suffix=".upload") as out:
            path = Path(out.name)
            try:
                size = 0
                while chunk := upload.stream.read(128 * 1024):
                    size += len(chunk)
                    if size > maximum:
                        raise OxygenError("上传内容超过大小限制")
                    digest.update(chunk)
                    out.write(chunk)
                out.close()
                if kind == "video":
                    suffix = Path(upload.filename or "").suffix.lower()
                    formats = {".mp4": "video/mp4", ".webm": "video/webm",
                               ".mov": "video/quicktime", ".mkv": "video/x-matroska"}
                    with path.open("rb") as f:
                        if suffix not in formats or not _media_signature(suffix, f.read(64)):
                            raise OxygenError("不支持这种视频格式")
                    mime = formats[suffix]
                else:
                    try:
                        with Image.open(path, formats=("JPEG", "WEBP", "PNG", "GIF")) as image:
                            if image.width * image.height > 16_000_000:
                                raise OxygenError("图片像素过大")
                            mime = Image.MIME[image.format]
                            image.verify()
                    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
                        raise OxygenError("图片格式无效") from exc
                return path, mime
            except BaseException:
                out.close()
                path.unlink(missing_ok=True)
                raise

    def publish(self, data):
        kind, text = data.get("kind", "text"), data.get("text", "")
        gate = "oxygen_publish_video" if kind == "video" else "oxygen_publish"

        def publisher():
            phone, uid, _, flags = self.owner(data, gate, writing=True)
            if kind == "video" and not flags.get("chat_video", True):
                raise OxygenError("视频上传已关闭", "FEATURE_DISABLED", 403)
            return phone, uid

        phone, uid = publisher()
        upload = request.files.get("file")
        if kind not in ("text", "image", "video") or (kind == "text") != (upload is None):
            raise OxygenError("帖子类型与附件不一致")
        if not isinstance(text, str) or len(text) > 2000 or "\0" in text or (kind == "text" and not text.strip()):
            raise OxygenError("请输入有效正文，最多 2000 字")
        request_id = data.get("request_id", uuid.uuid4().hex)
        if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", request_id):
            raise OxygenError("帖子编号无效")
        text = text.strip()
        # 一次发布的身份是 UID 和 request_id。摘要覆盖类型、去空格后的正文和实际上传字节。
        # 重试要沿用原编号和相同内容，冲突时应让用户确认新内容，不能默默覆盖原帖。
        digest = hashlib.sha256((kind + "\0" + text + "\0").encode())
        staged, mime, filename = None, "", ""
        new_video = None
        try:
            if upload is not None:
                staged, mime = self.stage_media(upload, kind, digest)
                filename = staged.name
            # Keep the lock order identical to remote moderation (account data then SQLite).
            # 附件写入可能很慢，先在业务锁外完成暂存，随后重新验证发布资格。管理员在上传途中
            # 关闭相关功能时，这次检查会拦截提交。finally 负责回收所有未被新帖子接管的文件。
            with self.proof.lock, self.connection() as db:
                publisher()
                db.execute("BEGIN IMMEDIATE")
                previous = db.execute("SELECT id,digest,hidden FROM posts WHERE uid=? AND request_id=?",
                                      (uid, request_id)).fetchone()
                if previous:
                    if previous["hidden"] or previous["digest"] != digest.hexdigest():
                        raise OxygenError("同一发布编号对应的帖子已变更", "POST_CONFLICT", 409)
                    post_id = previous["id"]
                else:
                    rejected = self.moderate(phone, "oxygen:" + uid, request_id, {"msg": text})
                    if rejected:
                        raise OxygenError(rejected["msg"], rejected["code"], 403)
                    post_id = db.execute("""INSERT INTO posts
                        (uid,author,author_name,kind,text,media,mime,created_at,request_id,digest)
                        VALUES(?,?,?,?,?,?,?,?,?,?)""",
                        (uid, phone, self.nickname(phone), kind, text, filename, mime, int(time.time()),
                         request_id, digest.hexdigest())).lastrowid
                    db.commit()
                    if kind == "video":
                        new_video = staged
                    staged = None
        finally:
            if staged is not None:
                staged.unlink(missing_ok=True)
        if new_video is not None:
            self.queue_video(new_video)
        return self.detail(uid, post_id)

    # 封面、压缩副本和跳过转码的标记共用这一缓存键。转码参数改动若要求重新处理已有视频，
    # 需考虑更新版本前缀，否则同一文件会继续使用旧副本或 .skip 标记。
    def _video_key(self, source):
        stat = source.stat()
        key = hashlib.sha256(f"v1:{source.name}:{stat.st_size}:{stat.st_mtime_ns}".encode()).hexdigest()
        return self.root / "video-previews" / key

    def video_asset(self, source, extension):
        try:
            asset = self._video_key(source).with_suffix("." + extension)
        except OSError:
            return None
        return asset if asset.is_file() else None

    @staticmethod
    def _trim_media_cache(target, limit):
        try:
            files = sorted((path for path in target.parent.glob("*" + target.suffix)
                            if path != target and re.fullmatch(r"[0-9a-f]{64}", path.stem)),
                           key=lambda path: path.stat().st_mtime_ns, reverse=True)
            for expired in files[limit - 1:]:
                try:
                    expired.unlink(missing_ok=True)
                except OSError:
                    pass  # Windows may still be serving this derivative.
        except OSError:
            pass

    def video_poster(self, source):
        target = self._video_key(source).with_suffix(".jpg")
        if target.is_file():
            return target
        if not _ffmpeg() or not self._poster_lock.acquire(timeout=1):
            return None
        try:
            if target.is_file():
                return target
            options = ["-map", "0:V:0", "-an", "-sn", "-dn", "-frames:v", "1",
                       "-vf", _video_scale(720) + ",thumbnail=8", "-c:v", "mjpeg",
                       "-threads", "1", "-q:v", "4", "-update", "1"]
            if _render_video_file(source, target, options, timeout=5):
                self._trim_media_cache(target, PREVIEW_CACHE_FILES)
                return target
            return None
        finally:
            self._poster_lock.release()

    def queue_video(self, source):
        if not _ffmpeg():
            return
        try:
            key = self._video_key(source)
            completed = any(key.with_suffix(ext).is_file() for ext in (".mp4", ".skip"))
            if completed or (key.with_suffix(".jpg").is_file() and source.stat().st_size < VIDEO_MIN_COMPRESS_BYTES):
                return
        except OSError:
            return
        # 转码槽在创建线程前申请，避免同时刷到很多视频时堆积等待线程。启动失败在这里释放，
        # 启动成功后由 _prepare_video 的 finally 释放。原帖提交不依赖这个后台任务完成。
        # A busy server skips the background encode. The next visit can schedule it.
        if not self._encode_lock.acquire(blocking=False):
            return
        try:
            threading.Thread(target=self._prepare_video, args=(source, key), daemon=True).start()
        except RuntimeError:
            self._encode_lock.release()

    def _prepare_video(self, source, key):
        try:
            self.video_poster(source)
            if source.stat().st_size < VIDEO_MIN_COMPRESS_BYTES:
                return
            target = key.with_suffix(".mp4")
            options = ["-map", "0:V:0", "-map", "0:a:0?", "-sn", "-dn", "-vf", _video_scale(1280),
                       "-fpsmax", "30", "-c:v", "libx264", "-preset", "veryfast", "-crf", "25",
                       "-maxrate", "1800k", "-bufsize", "3600k", "-pix_fmt", "yuv420p", "-threads", "1",
                       "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart"]
            if _render_video_file(source, target, options, timeout=100, smaller=True):
                self._trim_media_cache(target, 12)
            else:
                skipped = key.with_suffix(".skip")
                skipped.touch()
                self._trim_media_cache(skipped, PREVIEW_CACHE_FILES)
        except OSError:
            pass
        finally:
            self._encode_lock.release()

    def image_preview(self, source):
        """Reuse a bounded on-disk derivative so feed cards avoid full camera images."""
        stat = source.stat()
        identity = f"v1:{PREVIEW_EDGE}:82:{source.name}:{stat.st_size}:{stat.st_mtime_ns}".encode()
        directory = self.root / "previews"
        target = directory / (hashlib.sha256(identity).hexdigest() + ".jpg")
        # Keep decoding serialized. Concurrent requests for a fresh photograph
        # otherwise each allocate its full-resolution pixel buffer.
        with self._preview_lock:
            if target.is_file():
                return target, "image/jpeg"
            with Image.open(source, formats=("JPEG", "WEBP", "PNG", "GIF")) as original:
                if original.width * original.height > 16_000_000:
                    raise OxygenError("图片像素过大")
                if max(original.size) <= PREVIEW_EDGE and stat.st_size <= 384 * 1024:
                    return source, Image.MIME[original.format]
                # JPEG draft reduces decoder memory before loading large photos.
                original.draft("RGB", (PREVIEW_EDGE, PREVIEW_EDGE))
                original.thumbnail((PREVIEW_EDGE, PREVIEW_EDGE), Image.Resampling.LANCZOS)
                # EXIF transposition copies pixels. Resize first so the copy is
                # bounded even for a large PNG whose decoder cannot draft.
                image = ImageOps.exif_transpose(original)
                try:
                    if image.mode in ("RGBA", "LA") or "transparency" in image.info:
                        rgba = image.convert("RGBA")
                        try:
                            rgb = Image.new("RGB", rgba.size, "white")
                            with rgba.getchannel("A") as alpha:
                                rgb.paste(rgba, mask=alpha)
                        finally:
                            rgba.close()
                    else:
                        rgb = image.convert("RGB")
                    directory.mkdir(exist_ok=True)
                    temporary = None
                    try:
                        with tempfile.NamedTemporaryFile(dir=directory, suffix=".tmp", delete=False) as output:
                            temporary = Path(output.name)
                            rgb.save(output, format="JPEG", quality=82, optimize=True)
                        temporary.replace(target)
                    finally:
                        rgb.close()
                        if temporary is not None:
                            temporary.unlink(missing_ok=True)
                finally:
                    image.close()
            # Only generated cache names are eligible. Originals and runtime
            # databases remain outside this disposable directory.
            self._trim_media_cache(target, PREVIEW_CACHE_FILES)
        return target, "image/jpeg"

    def admin_rows(self, offset=0, limit=10, query="", post=None):
        with self.connection() as db:
            items = [dict(r) | {"id": str(r["id"]), "hidden": bool(r["hidden"])} for r in db.execute("""
                SELECT p.id,author,author_name,title,kind,created_at,hidden,c.subject_id,
                       CASE WHEN ? IS NULL THEN substr(text,1,64) ELSE text END AS text,
                       CASE WHEN ? IS NOT NULL THEN c.sources END AS sources
                FROM posts p LEFT JOIN anime_catalog c ON c.post_id=p.id
                WHERE (? IS NULL OR p.id=?) AND (instr(text,?) OR instr(author_name,?) OR instr(title,?))
                ORDER BY p.id DESC LIMIT ? OFFSET ?""", (post, post, post, post, query, query, query, limit, offset))]
        for item in items:
            raw = item.pop("sources")
            if post is not None and item["kind"] == "anime":
                item["anime_sources"] = json.loads(raw or "[]")
        return items

    def unpublish(self, post):
        with self.connection() as db:
            if not db.execute("UPDATE posts SET hidden=1 WHERE id=? AND hidden=0", (post,)).rowcount:
                raise ValueError("该帖子已下架或不存在")

    def publish_anime(self, subject, title, description, sources="", *, post_id=None):
        subject = _bangumi_id(subject)
        entries = _anime_sources(sources)
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 120:
            raise ValueError("片名须为 1 至 120 字")
        if not isinstance(description, str) or not 1 <= len(description.strip()) <= 2000:
            raise ValueError("简介须为 1 至 2000 字")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("""SELECT p.id FROM posts p JOIN anime_catalog c ON c.post_id=p.id
                WHERE c.subject_id=? AND p.hidden=0 AND (? IS NULL OR p.id!=?) LIMIT 1""",
                (subject, post_id, post_id)).fetchone()
            if existing:
                raise ValueError("这部番剧已发布")
            if post_id is None:
                post_id = db.execute("""INSERT INTO posts
                    (uid,author,author_name,kind,title,text,created_at,request_id,digest)
                    VALUES('','','JIMI','anime',?,?,?,?,'catalog')""",
                    (title.strip(), description.strip(), int(time.time()), uuid.uuid4().hex)).lastrowid
            elif not db.execute("""UPDATE posts SET title=?,text=?,season_id=NULL,digest='catalog-edited'
                    WHERE id=? AND kind='anime' AND hidden=0""", (title.strip(), description.strip(), post_id)).rowcount:
                raise ValueError("这条番剧推荐已下架或不存在")
            db.execute("""INSERT INTO anime_catalog(post_id,subject_id,sources) VALUES(?,?,?)
                ON CONFLICT(post_id) DO UPDATE SET subject_id=excluded.subject_id,sources=excluded.sources""",
                (post_id, subject, json.dumps(entries, ensure_ascii=False)))
            return post_id

    def install(self, app):
        self.proof.install(app)
        bp = Blueprint("oxygen", __name__, url_prefix="/api/oxygen")

        @bp.before_request
        def bound_request():
            if request.endpoint == "oxygen.publish" and request.mimetype == "multipart/form-data":
                request.max_content_length = MAX_ATTACHMENT_BYTES + 1024 * 1024
                request.max_form_parts = 8
                self.owner({"phone": request.headers.get("X-JIMI-Account")}, "oxygen_publish", writing=True)
            else:
                request.max_content_length = 24 * 1024

        @bp.after_request
        def private_response(response):
            # Favorite/like state belongs to the authenticated viewer behind a shared ingress.
            if request.endpoint == "oxygen.media" and response.status_code in (200, 206, 304):
                # Browsers and native media clients may retain bytes, while every
                # reuse revalidates visibility so a takedown still takes effect.
                response.headers["Cache-Control"] = "private, max-age=0, must-revalidate"
                response.headers["Accept-Ranges"] = "bytes"
            else:
                response.headers["Cache-Control"] = "private, no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response

        @bp.errorhandler(OxygenError)
        def invalid(exc):
            return jsonify(status="error", msg=str(exc), code=exc.code), exc.status

        @bp.errorhandler(sqlite3.Error)
        @bp.errorhandler(OSError)
        def unavailable(exc):
            app.logger.warning("oxygen_storage_unavailable: %s", type(exc).__name__)
            return jsonify(status="error", msg="暂时无法读写帖子，请稍后重试", code="STORAGE_UNAVAILABLE"), 503

        def body():
            data = request.get_json(silent=True) if request.is_json else request.form
            if not hasattr(data, "get"):
                raise OxygenError("请求格式无效")
            return data

        @bp.post("/auth")
        def auth():
            _, _, token, _ = self.owner(body(), "oxygen", password=True)
            return jsonify(status="success", oxygen_token=token)

        @bp.get("/feed")
        def feed():
            saved = request.args.get("saved") == "1"
            phone, uid, _, flags = self.owner(request.args,
                "oxygen_favorites" if saved else "oxygen_feed", public=not saved)
            query = request.args.get("q", "").strip()
            if len(query) > 100 or "\x00" in query:
                raise OxygenError("搜索词最多 100 字且不能包含空字符")
            if query and not effective_enabled(flags, "oxygen_feed_search"):
                raise OxygenError("首页帖子搜索已关闭", "FEATURE_DISABLED", 403)
            cursor = request.args.get("cursor") or None
            limit = max(1, min(10, request.args.get("limit", 10, type=int)))
            anime = effective_enabled(flags, "oxygen_anime")
            legacy_cursor = cursor is not None and re.fullmatch(r"[0-9]{1,18}", cursor)
            if request.args.get("ranked") == "1" and not saved and not query and not legacy_cursor:
                page, next_cursor = self.ranked_page(phone, uid, anime=anime, cursor=cursor, limit=limit,
                                                     local_anime=request.args.get("anime_mode") == "local")
                return jsonify(status="success", items=page, next_cursor=next_cursor)
            if cursor and not legacy_cursor:
                raise OxygenError("分页位置无效")
            page = self.rows(uid, cursor=cursor, saved=saved, anime=anime, limit=limit + 1, query=query)
            next_cursor = page[limit - 1]["id"] if len(page) > limit else None
            return jsonify(status="success", items=page[:limit], next_cursor=next_cursor)

        @bp.get("/posts/<post>")
        def get_post(post):
            _, uid, _, flags = self.owner(request.args, "oxygen_feed", public=True)
            return jsonify(status="success", post=self.detail(uid, post, effective_enabled(flags, "oxygen_anime")))

        @bp.get("/posts/<post>/forward")
        def forward(post):
            return jsonify(status="success", post=self.forward(request.args.get("phone"), post, to_ai=True))

        @bp.post("/posts")
        def publish():
            return jsonify(status="success", post=self.publish(body()))

        @bp.post("/posts/<post>/reaction")
        def react(post):
            data = body()
            action, enabled = data.get("action"), data.get("enabled")
            if action not in ("like", "favorite") or type(enabled) is not bool:
                raise OxygenError("互动类型或状态无效")
            feature = "oxygen_likes" if action == "like" else "oxygen_favorites"
            _, uid, _, flags = self.owner(data, feature, writing=True)
            anime = effective_enabled(flags, "oxygen_anime")
            with self.connection() as db:
                db.execute("BEGIN IMMEDIATE")
                if not db.execute("SELECT 1 FROM posts WHERE id=? AND hidden=0 AND (kind!='anime' OR ?)",
                                  (post, anime)).fetchone():
                    raise OxygenError("帖子已下架或无法查看", "POST_UNAVAILABLE", 404)
                if enabled:
                    db.execute("INSERT OR IGNORE INTO reactions VALUES(?,?,?)", (post, uid, action))
                else:
                    db.execute("DELETE FROM reactions WHERE post_id=? AND uid=? AND action=?", (post, uid, action))
            return jsonify(status="success", post=self.detail(uid, post, anime))

        def visible_media(post):
            if not self.flags.enabled("oxygen_feed"):
                raise OxygenError("该功能已由管理员关闭", "FEATURE_DISABLED", 403)
            if post > 2**63 - 1:
                raise OxygenError("媒体不存在", "POST_UNAVAILABLE", 404)
            with self.connection() as db:
                row = db.execute("SELECT media,mime,kind FROM posts WHERE id=? AND hidden=0 AND media!=''",
                                 (post,)).fetchone()
            if not row:
                raise OxygenError("媒体已下架或不存在", "POST_UNAVAILABLE", 404)
            return row

        @bp.get("/media/<int:post>")
        def media(post):
            row = visible_media(post)
            try:
                path, mime = self.root / row["media"], row["mime"]
                if row["kind"] == "image" and request.args.get("preview") == "1":
                    try:
                        path, mime = self.image_preview(path)
                    except (OSError, SyntaxError, Image.DecompressionBombError):
                        # Legacy images remain readable if a decoder or cache
                        # directory cannot provide an optimized derivative.
                        path, mime = self.root / row["media"], row["mime"]
                if row["kind"] == "video":
                    if request.args.get("preview") == "1":
                        poster = self.video_poster(path)
                        if poster is None:
                            raise OxygenError("视频预览暂未生成", "PREVIEW_UNAVAILABLE", 404)
                        path, mime = poster, "image/jpeg"
                    elif request.args.get("stream") == "1":
                        variant = self.video_asset(path, "mp4")
                        if variant is None:
                            raise OxygenError("视频优化版本暂不可用", "STREAM_UNAVAILABLE", 404)
                        path, mime = variant, "video/mp4"
                    else:
                        self.queue_video(path)
                response = send_file(path, mimetype=mime, conditional=True)
            except FileNotFoundError as exc:
                raise OxygenError("媒体文件已移除", "POST_UNAVAILABLE", 404) from exc
            return response

        @bp.get("/watch/<int:post>")
        def watch(post):
            row = visible_media(post)
            if row["kind"] != "video":
                raise OxygenError("这不是视频帖子", "POST_UNAVAILABLE", 404)
            source = self.root / row["media"]
            self.queue_video(source)
            src = url_for("oxygen.media", post=post, stream=1) if self.video_asset(source, "mp4") else url_for("oxygen.media", post=post)
            poster = url_for("oxygen.media", post=post, preview=1)
            response = Response(
                '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>JIMI 视频</title>'
                '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
                '<style>html,body,video{margin:0;width:100%;height:100%;background:#202b3b}'
                'video{display:block;object-fit:contain}</style>'
                f'<video controls playsinline muted autoplay loop preload="metadata" poster="{poster}" src="{src}"></video></html>',
                mimetype="text/html")
            response.headers["Content-Security-Policy"] = (
                "default-src 'none'; media-src 'self'; img-src 'self'; style-src 'unsafe-inline'; base-uri 'none'")
            return response

        app.register_blueprint(bp)


def build_oxygen_admin(parent, feed):
    """Load ten summaries per page. A separate dialog reads one full post."""
    import customtkinter as ctk
    from tkinter import messagebox

    offset = 0
    bar = ctk.CTkFrame(parent)
    bar.pack(fill="x", padx=8, pady=8)
    listing = ctk.CTkScrollableFrame(parent)
    listing.pack(fill="both", expand=True, padx=8, pady=4)

    def compose(post=None):
        window = ctk.CTkToplevel(parent)
        window.title("编辑番剧推荐" if post else "发布番剧推荐")
        window.transient(parent.winfo_toplevel())
        subject = ctk.CTkEntry(window, placeholder_text="Bangumi 条目 ID（subject/ 后的数字）", width=340)
        title = ctk.CTkEntry(window, placeholder_text="番剧片名", width=340)
        for field in (subject, title):
            field.pack(padx=16, pady=6)
        ctk.CTkLabel(window, text="简介").pack(anchor="w", padx=16)
        description = ctk.CTkTextbox(window, width=340, height=140)
        description.pack(padx=16, pady=6)
        ctk.CTkLabel(window, text="补充片源（可选）\n" + SOURCE_HINT, justify="left").pack(anchor="w", padx=16)
        sources = ctk.CTkTextbox(window, width=340, height=85)
        sources.pack(padx=16, pady=6)
        if post:
            subject.insert(0, str(post["subject_id"] or ""))
            title.insert(0, post["title"])
            description.insert("1.0", post["text"])
            sources.insert("1.0", source_lines(post["anime_sources"]))

        def publish():
            nonlocal offset
            try:
                feed.publish_anime(subject.get(), title.get(), description.get("1.0", "end-1c"),
                                   sources.get("1.0", "end-1c"), post_id=post["id"] if post else None)
            except (ValueError, OSError, sqlite3.Error) as exc:
                messagebox.showerror("发布失败", str(exc), parent=window)
                return
            window.destroy()
            offset = 0
            refresh(0)

        ctk.CTkButton(window, text="保存" if post else "发布", command=publish).pack(pady=8)

    def show(post_id):
        try:
            rows = feed.admin_rows(post=post_id, limit=1)
        except (OSError, sqlite3.Error) as exc:
            messagebox.showerror("读取失败", str(exc), parent=parent)
            return
        if not rows:
            return
        post = rows[0]
        detail = ctk.CTkToplevel(parent)
        detail.title("Oxygen 帖子详情")
        detail.transient(parent.winfo_toplevel())
        ctk.CTkLabel(detail, text=post["author_name"] + " · " +
                     time.strftime("%Y-%m-%d %H:%M", time.localtime(post["created_at"]))).pack(padx=16, pady=8)
        body = ctk.CTkTextbox(detail, width=420, height=220, wrap="word")
        body.pack(padx=16, pady=8)
        body.insert("1.0", "\n".join(part for part in (post["title"], post["text"]) if part) or "媒体帖子")
        body.configure(state="disabled")

        def hide():
            if messagebox.askyesno("下架帖子", "确认将此帖子从首页、收藏和分享详情中下架？", parent=detail):
                try:
                    feed.unpublish(post_id)
                except (ValueError, OSError, sqlite3.Error) as exc:
                    messagebox.showinfo("帖子状态", str(exc), parent=detail)
                detail.destroy()
                refresh(0)

        if post["hidden"]:
            ctk.CTkLabel(detail, text="已下架").pack(pady=8)
        else:
            if post["kind"] == "anime":
                def edit():
                    detail.destroy()
                    compose(post)
                ctk.CTkButton(detail, text="编辑番剧和片源", command=edit).pack(pady=8)
            ctk.CTkButton(detail, text="下架帖子", command=hide).pack(pady=8)

    def refresh(delta):
        nonlocal offset
        offset = max(offset + delta, 0)
        for widget in listing.winfo_children():
            widget.destroy()
        try:
            rows = feed.admin_rows(offset=offset, limit=11)
        except (OSError, sqlite3.Error):
            ctk.CTkLabel(listing, text="暂时无法读取帖子，请检查数据目录后刷新。").pack(pady=8)
            previous.configure(state="disabled")
            following.configure(state="disabled")
            return
        for post in rows[:10]:
            label = post["title"] or post["text"][:42] or "媒体帖子"
            state = "已下架" if post["hidden"] else "已发布"
            ctk.CTkButton(listing, text=f"{state} · {post['author_name']} · {label}",
                          anchor="w", command=lambda key=post["id"]: show(key)).pack(fill="x", pady=3)
        previous.configure(state="normal" if offset else "disabled")
        following.configure(state="normal" if len(rows) > 10 else "disabled")

    previous = ctk.CTkButton(bar, text="上一页", command=lambda: refresh(-10))
    following = ctk.CTkButton(bar, text="下一页", command=lambda: refresh(10))
    previous.pack(side="left", padx=4)
    following.pack(side="left", padx=4)
    ctk.CTkButton(bar, text="刷新", command=lambda: refresh(0)).pack(side="left", padx=4)
    ctk.CTkButton(bar, text="发布番剧卡", command=compose).pack(side="left", padx=4)
    refresh(0)
