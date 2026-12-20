"""Store the current account portrait and its bounded-stream checkpoints."""
from __future__ import annotations

from contextlib import closing, contextmanager
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import threading
import time

from flask import Blueprint, jsonify, request

from jimi_interest_catalog import BASE_LABELS, DETAIL_LABELS
from jimi_oxygen_server import OxygenError


PORTRAIT_LABELS = {**BASE_LABELS, **DETAIL_LABELS}
_BLUEPRINT = "jimi_profile"
_ID = re.compile(r"[0-9a-f]{32}\Z")
_STREAM = re.compile(r"[0-9a-f]{64}\Z")
_REQUIRED_LABEL_FIELDS = {"category", "label", "score", "state", "updated_at"}
_SYNC_LABEL_FIELDS = {"observations": 10**9, "days": 10**6, "last_day": 10**6}
_MAX_STREAMS = 4096
_MAX_BATCH_STREAMS = 32
_MAX_BODY = 16384
_MAX_STAMP = 4_102_444_800_000  # 2100-01-01 UTC, representable in all admin clients.


class PortraitError(ValueError):
    def __init__(self, message="画像同步数据格式无效。", code="INVALID_PORTRAIT", status=400, portrait=None):
        super().__init__(message)
        self.code, self.status, self.portrait = code, status, portrait


def _int(value, lower=0, upper=_MAX_STAMP):
    if type(value) is not int or not lower <= value <= upper:
        raise PortraitError()
    return value


def _match(pattern, value):
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise PortraitError()
    return value


def _label(value):
    if not isinstance(value, dict) or not _REQUIRED_LABEL_FIELDS <= value.keys() <= (
            _REQUIRED_LABEL_FIELDS | _SYNC_LABEL_FIELDS.keys()):
        raise PortraitError()
    category, label, state = value["category"], value["label"], value["state"]
    if category != "interest" or not isinstance(label, str) or label not in PORTRAIT_LABELS:
        raise PortraitError()
    score = _int(value["score"], upper=100)
    if state not in ("active", "zero", "learning") or (state == "zero") != (score == 0):
        raise PortraitError()
    entry = {"category": category, "label": label, "score": score, "state": state,
             "updated_at": _int(value["updated_at"], lower=1)}
    for key, maximum in _SYNC_LABEL_FIELDS.items():
        if key in value:
            entry[key] = _int(value[key], upper=maximum)
    return entry


def _point(value):
    if not isinstance(value, list) or len(value) != 2:
        raise PortraitError()
    return [_int(value[0], lower=1), _match(_ID, value[1])]


def _cursors(values):
    if not isinstance(values, list) or len(values) > _MAX_BATCH_STREAMS:
        raise PortraitError()
    cursors = {}
    for change in values:
        if not isinstance(change, dict) or change.keys() != {"stream", "after", "through"}:
            raise PortraitError()
        stream = _match(_STREAM, change["stream"])
        after = _point(change["after"]) if change["after"] is not None else None
        through = _point(change["through"])
        if stream in cursors or (after is not None and through <= after):
            raise PortraitError()
        cursors[stream] = [after, through]
    return cursors


def _json(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"))


def _digest(value):
    return sha256(_json(value).encode("ascii")).digest()


# 端侧 Journal 计算标签并带上所依据的版本；服务端校验、合并和保存。
# epoch 区分两次重置之间的数据，version 区分同一代内的提交，
# request_id 区分逻辑请求。三者解决的问题不同，不能只按“最新时间”覆盖。
class PortraitStore:
    def __init__(self, path, *, now=time.time):
        self.path = Path(path)
        self.now = now
        self._schema_lock = threading.Lock()
        self._ready = False

    @contextmanager
    def _db(self, *, write=False):
        with closing(sqlite3.connect(self.path, timeout=5)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA secure_delete=ON")
            with self._schema_lock:
                if not self._ready:
                    db.executescript("""
                        CREATE TABLE IF NOT EXISTS portraits (
                            uid TEXT PRIMARY KEY, epoch INTEGER NOT NULL, version INTEGER NOT NULL,
                            synced_at INTEGER, history_floor INTEGER NOT NULL,
                            labels TEXT NOT NULL, cursors TEXT NOT NULL,
                            last_reset_id TEXT, last_reset_digest BLOB);
                        CREATE TABLE IF NOT EXISTS portrait_receipts (
                            uid TEXT NOT NULL REFERENCES portraits(uid) ON DELETE CASCADE,
                            request_id TEXT NOT NULL, digest BLOB NOT NULL, PRIMARY KEY(uid, request_id)
                        ) WITHOUT ROWID;
                    """)
                    self._ready = True
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db

    @staticmethod
    def _read(db, uid):
        stored = db.execute("SELECT epoch, version, synced_at, history_floor, labels, cursors, "
                            "last_reset_id, last_reset_digest FROM portraits WHERE uid=?", (uid,)).fetchone()
        if stored is None:
            return {"detail_version": 1, "epoch": 0, "version": 0, "synced_at": None, "history_floor": 0,
                    "labels": [], "cursors": {}}, (None, None)
        epoch, version, synced, floor, labels, cursors, reset_id, reset_digest = stored
        return {"detail_version": 1, "epoch": epoch, "version": version, "synced_at": synced, "history_floor": floor,
                "labels": json.loads(labels), "cursors": json.loads(cursors)}, (reset_id, reset_digest)

    @staticmethod
    def _write(db, uid, view, reset):
        db.execute("INSERT INTO portraits VALUES (?,?,?,?,?,?,?,?,?) "
                   "ON CONFLICT(uid) DO UPDATE SET epoch=excluded.epoch, version=excluded.version, "
                   "synced_at=excluded.synced_at, history_floor=excluded.history_floor, "
                   "labels=excluded.labels, cursors=excluded.cursors, "
                   "last_reset_id=excluded.last_reset_id, last_reset_digest=excluded.last_reset_digest",
                   (uid, view["epoch"], view["version"], view["synced_at"], view["history_floor"],
                    _json(view["labels"]), _json(view["cursors"]), *reset))

    def get(self, uid):
        with self._db() as db:
            return self._read(db, uid)[0]

    def admin_view(self, uid):
        # 桌面管理和远控读取同一投影。这里仅按查看时刻计算展示分，
        # 不推进画像版本，不返回会话游标或收据。调用入口负责权限与访问审计。
        from jimi_personalization import _decayed

        profile = self.get(uid)
        labels = [{k: row[k] for k in _REQUIRED_LABEL_FIELDS} for row in profile["labels"]]
        now = self.now()
        for label in labels:
            label["score"] = round(_decayed(label["score"], label["updated_at"] / 1000, now))
            if label["score"] == 0:
                label["state"] = "zero"
            elif label["state"] == "active" and label["score"] < 7:
                label["state"] = "learning"
        labels.sort(key=lambda row: (-row["score"], row["label"]))
        return {"version": profile["version"], "synced_at": profile["synced_at"], "labels": labels}

    def purge(self, uid):
        if uid and self.path.is_file():
            with self._db(write=True) as db:
                db.execute("DELETE FROM portraits WHERE uid=?", (uid,))

    @staticmethod
    def _conflict(view):
        return PortraitError("画像已在另一设备更新，请重新合并。", "PORTRAIT_CONFLICT", 409, view)

    @staticmethod
    def _reused():
        return PortraitError("此同步编号已用于其他内容。", "PORTRAIT_REQUEST_REUSED", 409)

    def update(self, uid, data):
        if data.keys() != {"phone", "epoch", "version", "request_id", "labels", "cursors"}:
            raise PortraitError()
        epoch, version, request_id = _int(data["epoch"]), _int(data["version"]), _match(_ID, data["request_id"])
        if not isinstance(data["labels"], list) or len(data["labels"]) > len(PORTRAIT_LABELS):
            raise PortraitError()
        labels = {}
        for entry in map(_label, data["labels"]):
            if entry["label"] in labels:
                raise PortraitError()
            labels[entry["label"]] = entry
        cursors = _cursors(data["cursors"])
        if not labels and not cursors:
            raise PortraitError()
        digest = _digest([epoch, version, labels, cursors])
        with self._db(write=True) as db:
            view, reset = self._read(db, uid)
            if epoch != view["epoch"]:
                raise self._conflict(view)
            if request_id == reset[0]:
                raise self._reused()
            receipt = db.execute("SELECT digest FROM portrait_receipts WHERE uid=? AND request_id=?",
                                 (uid, request_id)).fetchone()
            if receipt is not None:
                # 已提交但客户端未收到回包时，重试带的是旧 version，所以先核对回执，
                # 再给从未提交过的请求做版本检查。复用 ID 却改内容必须拒绝。
                if receipt[0] != digest:
                    raise self._reused()
                return view, True
            if version != view["version"]:
                raise self._conflict(view)
            for stream, (after, through) in cursors.items():
                # 两台设备可能从同一会话起点出发。第二台须用最新游标重算未消费范围，
                # 即使批次 ID 不同也不能把重叠消息再算一次。
                if view["cursors"].get(stream) != after or through[0] <= view["history_floor"]:
                    raise self._conflict(view)
            if len(view["cursors"].keys() | cursors.keys()) > _MAX_STREAMS:
                raise PortraitError("聊天画像的同步会话已达上限。", "PORTRAIT_STREAM_LIMIT", 409, view)
            view["cursors"].update({stream: through for stream, (_, through) in cursors.items()})
            merged = {entry["label"]: entry for entry in view["labels"]}
            merged.update(labels)
            # 每个值已经是该标签合并后的分数，无需再加一次。当前值、会话进度与
            # 请求回执必须在同一个写事务内提交，否则重启后无法区分漏记和重复。
            view.update(version=version + 1, synced_at=int(self.now() * 1000), labels=list(merged.values()))
            self._write(db, uid, view, reset)
            db.execute("INSERT INTO portrait_receipts VALUES (?,?,?)", (uid, request_id, digest))
            return view, False

    def reset(self, uid, data):
        # 普通清空要阻止离线设备把旧历史重新带回。只有明确请求 rebuild 时才放开
        # 历史下限。重置本身也要可重试，旧请求延迟送达不能再次清空新一代的结果。
        if not {"phone", "epoch", "request_id"} <= data.keys() <= {"phone", "epoch", "request_id", "rebuild"}:
            raise PortraitError()
        epoch, request_id = _int(data["epoch"]), _match(_ID, data["request_id"])
        rebuild = data.get("rebuild", False)
        if type(rebuild) is not bool:
            raise PortraitError()
        digest = _digest([epoch, rebuild])
        with self._db(write=True) as db:
            view, last_reset = self._read(db, uid)
            if request_id == last_reset[0]:
                if digest != last_reset[1]:
                    raise self._reused()
                return view, True
            if epoch != view["epoch"]:
                raise self._conflict(view)
            if db.execute("SELECT 1 FROM portrait_receipts WHERE uid=? AND request_id=?",
                          (uid, request_id)).fetchone():
                raise self._reused()
            view.update(epoch=epoch + 1, version=view["version"] + 1, synced_at=None,
                        history_floor=0 if rebuild else int(self.now() * 1000), labels=[], cursors={})
            self._write(db, uid, view, (request_id, digest))
            db.execute("DELETE FROM portrait_receipts WHERE uid=?", (uid,))
            return view, False


def install_portraits(app, store, oxygen):
    """Use the existing account login proof independently of Oxygen feed switches."""
    blueprint = Blueprint(_BLUEPRINT, __name__, url_prefix="/api")

    def owner(data, *, forgetting=False):
        claim = {"phone": data.get("phone"), "oxygen_token": request.headers.get("X-JIMI-Oxygen-Token")}
        phone, uid, _ = oxygen.proof.authenticate(claim)
        # The owner can erase a portrait after a ban or during policy renewal.
        if not forgetting:
            ban = oxygen.ban(phone)
            if ban and ban["mode"] == "full":
                raise PortraitError("账号已被封禁。", "ACCOUNT_BANNED", 403)
            if oxygen.policy(phone).get("policy_required"):
                raise PortraitError("请先确认用户协议。", "POLICY_REQUIRED", 403)
        return uid

    def body():
        if not request.is_json:
            raise PortraitError()
        if (request.content_length or 0) > _MAX_BODY:
            raise PortraitError("画像同步数据过大。", "PORTRAIT_BODY_LIMIT", 413)
        raw = request.stream.read(_MAX_BODY + 1)
        if len(raw) > _MAX_BODY:
            raise PortraitError("画像同步数据过大。", "PORTRAIT_BODY_LIMIT", 413)
        try:
            data = json.loads(raw)
        except (UnicodeError, ValueError, RecursionError) as exc:
            raise PortraitError() from exc
        if not isinstance(data, dict):
            raise PortraitError()
        return data

    @blueprint.after_request
    def no_store(response):
        response.headers["Cache-Control"] = "no-store"
        return response

    @blueprint.errorhandler(OxygenError)
    @blueprint.errorhandler(PortraitError)
    def invalid(error):
        payload = {"status": "error", "code": error.code, "msg": str(error)}
        portrait = getattr(error, "portrait", None)
        if portrait is not None:
            payload["portrait"] = client_view(portrait)
        return jsonify(payload), error.status

    @blueprint.errorhandler(OSError)
    @blueprint.errorhandler(sqlite3.Error)
    def unavailable(_error):
        return jsonify(status="error", code="PORTRAIT_UNAVAILABLE", msg="画像暂时无法读取，请稍后重试。"), 503

    def client_view(view):
        if request.headers.get("X-JIMI-Portrait-Version") == "1":
            return view
        return {**view, "labels": [row for row in view["labels"] if row["label"] in BASE_LABELS]}

    @blueprint.get("/portrait")
    def get_portrait():
        if set(request.args) != {"phone"} or len(request.args.getlist("phone")) != 1:
            raise PortraitError()
        with oxygen.proof.lock:
            view = store.get(owner(request.args))
        return jsonify(status="success", portrait=client_view(view))

    @blueprint.post("/portrait")
    def update_portrait():
        data = body()
        with oxygen.proof.lock:
            view, duplicate = store.update(owner(data), data)
        return jsonify(status="success", portrait=client_view(view), duplicate=duplicate)

    @blueprint.post("/portrait/reset")
    def reset_portrait():
        data = body()
        with oxygen.proof.lock:
            # A plain deletion is permitted even if the account cannot resume analysis.
            view, duplicate = store.reset(owner(data, forgetting=data.get("rebuild") is not True), data)
        return jsonify(status="success", portrait=client_view(view), duplicate=duplicate)

    app.register_blueprint(blueprint)
