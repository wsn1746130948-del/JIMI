"""Private, owner-scoped feedback store shared by the desktop and remote consoles."""
import base64
from contextlib import contextmanager
import hashlib
import io
import json
import sqlite3
import threading
import time
import uuid

from flask import jsonify, request
from PIL import Image

from jimi_ban_appeals_server import AccountProof


class FeedbackError(ValueError):
    def __init__(self, message, code="INVALID_FEEDBACK", status=400):
        super().__init__(message)
        self.code, self.status = code, status


# 限制字数、空字符及 UTF-8 编码，保证可安全存库并在跨端显示。
def _text(value, maximum, label):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= maximum or "\x00" in value:
        raise FeedbackError(f"{label}请填写 1 至 {maximum} 个字。")
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise FeedbackError(f"{label}含无效文字。") from exc
    return value.strip()


# 统一 UUID 表示形式，用参数化查询定位记录，避免不同格式产生多个逻辑标识。
def _id(value):
    try:
        if not isinstance(value, str) or len(value) not in (32, 36):
            raise ValueError
        return uuid.UUID(value).hex
    except ValueError as exc:
        raise FeedbackError("反馈编号无效。") from exc


# 最多三张有大小和像素边界的静态图片；验证后完整解码再接收入库。
def _images(items):
    if not isinstance(items, list) or len(items) > 3:
        raise FeedbackError("最多可附三张照片。")
    images = []
    for value in items:
        try:
            if not isinstance(value, str) or not 0 < len(value) <= 2796204:
                raise ValueError
            raw = base64.b64decode(value, validate=True)
            if not 0 < len(raw) <= 2 * 1024 * 1024:
                raise ValueError
            with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as picture:
                if picture.width * picture.height > 16_000_000 or getattr(picture, "is_animated", False):
                    raise ValueError
                picture.verify()
            with Image.open(io.BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as picture:
                picture.load()
        except (ValueError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
            raise FeedbackError("请上传有效的 PNG、JPEG 或 WebP 图片，每张不超过 2 MB。") from exc
        images.append(raw)
    return images


class FeedbackService:
    summary_columns = ("id, phone, category, status, created_at, "
                       "substr(content,1,64) as preview")

    def __init__(self, path, *, lock, users, uids, account_ban, policy):
        self.path = str(path)
        self.proof = AccountProof(lock, users, uids, scope="feedback",
                                  error_code="FEEDBACK_AUTH_REQUIRED", error_type=FeedbackError)
        self.account_ban, self.policy = account_ban, policy
        self._schema_lock = threading.Lock()
        self._schema_ready = False

    @contextmanager
    # 每次操作独立连接，首次建表由 schema 锁串行；事务退出后始终关闭连接。
    def _connection(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with self._schema_lock:
                if not self._schema_ready:
                    self._create_schema(db)
                    self._schema_ready = True
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    # 所有者由 UID 与账号共同标识；请求 ID 的唯一约束用于网络重试幂等。
    def _create_schema(db):
        db.executescript("""
                CREATE TABLE IF NOT EXISTS feedback (
                    id TEXT PRIMARY KEY, uid TEXT NOT NULL, phone TEXT NOT NULL,
                    request_id TEXT NOT NULL, digest TEXT NOT NULL, category TEXT NOT NULL,
                    content TEXT NOT NULL, status TEXT NOT NULL, created_at REAL NOT NULL,
                    diagnostics TEXT NOT NULL, resolution TEXT NOT NULL DEFAULT '',
                    UNIQUE(uid,phone,request_id));
                CREATE INDEX IF NOT EXISTS by_owner ON feedback(uid,phone,created_at DESC,id DESC);
                CREATE INDEX IF NOT EXISTS by_status ON feedback(status,created_at DESC,id DESC);
                CREATE TABLE IF NOT EXISTS photos (
                    feedback_id TEXT NOT NULL, position INTEGER NOT NULL, bytes BLOB NOT NULL,
                    PRIMARY KEY(feedback_id,position));
            """)
    # 窄作用域凭据校验后，再检查完全封禁和协议；管理员访问走独立管理入口。
    def _owner(self, data):
        with self.proof.lock:
            phone, uid, token = self.proof.authenticate(data)
            ban = self.account_ban(phone)
            if ban and ban.get("mode") == "full":
                raise FeedbackError("账号已被完全封禁。", "ACCOUNT_FULL_BANNED", 403)
            if self.policy(phone).get("policy_required"):
                raise FeedbackError("请先同意最新协议。", "POLICY_REQUIRED", 403)
            return phone, uid, token

    @staticmethod
    # 普通用户查询带 owner 条件；管理端才允许读取诊断内容或诊断存在标记。
    def _detail(db, identifier, *, owner=None, private=False, photos=True):
        query = """SELECT id,phone,request_id,category,content,status,created_at,resolution,
                   (SELECT count(*) FROM photos WHERE feedback_id=feedback.id) AS image_count"""
        # private 与 photos 是两个独立维度。远控详情可只取图片数量和诊断存在标记，
        # 需要时另取单图或日志。普通用户即使查看本人反馈，也不应顺带返回诊断内容。
        if private:
            query += ",diagnostics" if photos else ",(length(diagnostics)>0) AS has_diagnostics"
        query += " FROM feedback WHERE id=?"
        args = [_id(identifier)]
        if owner is not None:
            query += " AND uid=? AND phone=?"
            args.extend(owner)
        row = db.execute(query, args).fetchone()
        if row is None:
            raise FeedbackError("找不到这条反馈。", "FEEDBACK_NOT_FOUND", 404)
        result = dict(row)
        if photos:
            result["images"] = [base64.b64encode(raw[0]).decode("ascii") for raw in
                                db.execute("SELECT bytes FROM photos WHERE feedback_id=? ORDER BY position", (result["id"],))]
        return result

    @staticmethod
    # 在账号锁外解码照片并计算内容摘要，减少大图片处理阻塞其他账号请求。
    def _prepare_submission(data):
        request_id = _id(data.get("request_id"))
        category = data.get("category")
        if category not in ("ui", "performance", "bug"):
            raise FeedbackError("请选择问题类型。")
        content = _text(data.get("content"), 5000, "反馈内容")
        diagnostics = data.get("diagnostics", "")
        if not isinstance(diagnostics, str) or (diagnostics and category != "bug"):
            raise FeedbackError("只有软件 bug 反馈可以附带诊断日志。")
        try:
            size = len(diagnostics.encode("utf-8"))
        except UnicodeError as exc:
            raise FeedbackError("诊断日志含无效文字。") from exc
        if size > 65536:
            raise FeedbackError("诊断日志过长。")
        images = _images(data.get("images", []))
        # 重试时分类、正文、诊断和图片顺序都要与首次提交一致。客户端若重新采集诊断内容，
        # 即使用户没改文字也会得到不同摘要，服务端会按同编号、不同内容报告冲突。
        parts = [category, content, diagnostics, [hashlib.sha256(raw).hexdigest() for raw in images]]
        digest = hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()
        return request_id, digest, category, content, images, diagnostics

    # BEGIN IMMEDIATE 串行判重与插入；同一请求 ID 内容不同返回冲突而非覆盖旧反馈。
    def _submit(self, db, phone, uid, prepared):
        request_id, digest, category, content, images, diagnostics = prepared
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute("SELECT id,digest FROM feedback WHERE uid=? AND phone=? AND request_id=?",
                              (uid, phone, request_id)).fetchone()
        if previous:
            if previous["digest"] != digest:
                raise FeedbackError("本次提交编号已用于其他内容。", "FEEDBACK_RETRY_CONFLICT", 409)
            return previous["id"]
        identifier = uuid.uuid4().hex
        db.execute("""INSERT INTO feedback (id,uid,phone,request_id,digest,category,content,status,created_at,diagnostics)
                      VALUES (?,?,?,?,?,?,?,'new',?,?)""",
                   (identifier, uid, phone, request_id, digest, category, content, time.time(), diagnostics))
        db.executemany("INSERT INTO photos(feedback_id,position,bytes) VALUES(?,?,?)",
                       ((identifier, index, raw) for index, raw in enumerate(images)))
        return identifier

    # 提交前再次检查当前 UID 和账号限制，避免图片解码期间注销或封禁产生过期写入。
    def _handle(self, operation, data):
        if not isinstance(data, dict):
            raise FeedbackError("请求格式无效。")
        phone, uid, token = self._owner(data)
        result = {"status": "success", "feedback_token": token}
        with self._connection() as db:
            if operation == "submit":
                # Decode photos outside the server account lock, then recheck the
                # registration/ban before committing this user's new record.
                prepared = self._prepare_submission(data)
                with self.proof.lock:
                    current_phone, current_uid, token = self._owner(data)
                    if (current_phone, current_uid) != (phone, uid):
                        raise FeedbackError("账号状态已变化，请重新验证。", "FEEDBACK_AUTH_REQUIRED", 401)
                    identifier = self._submit(db, phone, uid, prepared)
                    db.commit()
                result["feedback"] = self._detail(db, identifier, owner=(uid, phone))
            elif operation == "detail":
                result["feedback"] = self._detail(db, data.get("id"), owner=(uid, phone))
            else:
                offset = data.get("offset", 0)
                if type(offset) is not int or not 0 <= offset <= 2**31-1:
                    raise FeedbackError("分页位置无效。")
                rows = db.execute(f"SELECT {self.summary_columns} FROM feedback WHERE uid=? AND phone=? "
                                  "ORDER BY created_at DESC,id DESC LIMIT 11 OFFSET ?", (uid, phone, offset)).fetchall()
                result.update(items=[dict(row) for row in rows[:10]], has_more=len(rows) > 10)
        return result

    # 列表只查询摘要字段并分页，图片与长诊断记录在详情中按需加载。
    def admin_list(self, status, offset=0, limit=50, *, query=""):
        if status not in ("new", "pending", "resolved") or not 1 <= limit <= 100 or offset < 0:
            raise FeedbackError("反馈列表选项无效。")
        with self._connection() as db:
            rows = db.execute("SELECT id,phone,category,status,created_at FROM feedback WHERE status=? "
                              "AND (instr(lower(phone),lower(?)) OR instr(lower(content),lower(?))) "
                              "ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?", (status, query, query, limit, offset))
            return [dict(row) for row in rows]

    # 仅聚合新反馈与待处理数量，不读取附件 BLOB。
    def admin_counts(self):
        with self._connection() as db:
            counts = dict(db.execute("SELECT status,COUNT(*) FROM feedback "
                                     "WHERE status IN ('new','pending') GROUP BY status"))
        return {key: counts.get(key, 0) for key in ("new", "pending")}

    def admin_target(self, identifier):
        with self._connection() as db:
            row = db.execute("SELECT phone,category FROM feedback WHERE id=?", (identifier,)).fetchone()
        return dict(row) if row else {}

    # 管理视图可选择不携带照片，降低远程列表或详情加载的传输量。
    def admin_detail(self, identifier, *, photos=True):
        with self._connection() as db:
            return self._detail(db, identifier, private=True, photos=photos)

    # 通过反馈 ID 与位置取单张附件；调用者必须先完成管理权限检查。
    def admin_image(self, identifier, position):
        with self._connection() as db:
            row = db.execute("SELECT bytes FROM photos WHERE feedback_id=? AND position=?",
                             (_id(identifier), position)).fetchone()
            if row is None:
                raise FeedbackError("图片不存在。", "FEEDBACK_NOT_FOUND", 404)
            return base64.b64encode(row[0]).decode("ascii")

    # 只允许 bug 分类获取诊断日志，普通反馈不会因该入口额外暴露内容。
    def admin_log(self, identifier):
        with self._connection() as db:
            row = db.execute("SELECT diagnostics FROM feedback WHERE id=? AND category='bug'",
                             (_id(identifier),)).fetchone()
            if row is None:
                raise FeedbackError("没有此诊断记录。", "FEEDBACK_NOT_FOUND", 404)
            return row[0]

    # 用 SQL 的预期状态条件做并发比较更新；旧窗口不能覆盖另一管理员的新决定。
    def _transition(self, identifier, expected, target, resolution=""):
        with self._connection() as db:
            changed = db.execute("UPDATE feedback SET status=?,resolution=? WHERE id=? AND status=?",
                                 (target, resolution, _id(identifier), expected)).rowcount
            if changed != 1:
                raise FeedbackError("反馈状态已变化，请刷新。", "FEEDBACK_STATE_CHANGED", 409)

    # 状态流转由本服务统一约束，本机窗口与远控分别调 accept 和 resolve。
    # 新增状态还要更新两端列表过滤、未处理计数和用户详情，不能只换按钮文案。
    def accept(self, identifier):
        self._transition(identifier, "new", "pending")

    def resolve(self, identifier, resolution):
        self._transition(identifier, "pending", "resolved", _text(resolution, 5000, "处理说明"))

    # 用户路由按所有者授权并禁止缓存；异常只返回稳定提示，不泄露数据库细节。
    def install(self, app):
        def handler(operation):
            def respond():
                try:
                    response = jsonify(self._handle(operation, request.get_json(silent=True)))
                    response.headers["Cache-Control"] = "private, no-store"
                    return response
                except FeedbackError as error:
                    return jsonify(status="error", msg=str(error), code=error.code), error.status
                except (sqlite3.Error, OSError, UnicodeError, KeyError, TypeError, ValueError):
                    app.logger.exception("feedback_unavailable")
                    return jsonify(status="error", msg="反馈暂时不可用，请稍后重试。"), 503
            return respond

        for operation in ("list", "detail", "submit"):
            app.add_url_rule("/api/feedback/" + operation, "feedback_" + operation,
                             handler(operation), methods=["POST"])
        self.proof.install(app)
