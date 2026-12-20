"""Owner-authenticated ban appeals. Decisions are available only to the local console."""
import hashlib
import hmac
import secrets
import time
import uuid

from flask import jsonify, request
from itsdangerous import BadSignature, URLSafeTimedSerializer

ATTEMPT_LIMIT = 3


class AppealError(ValueError):
    def __init__(self, message, code="INVALID_APPEAL", status=400):
        super().__init__(message)
        self.code, self.status = code, status


# 申诉和审核理由共用长度校验，数据库只接收去掉首尾空白后的文字。
def _reason(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 1000:
        raise AppealError("理由请填写 1 至 1000 个字。")
    return value.strip()


class AccountProof:
    """Give each service its own narrowly scoped login grant."""
    def __init__(self, lock, users, uids, *, scope, error_code, error_type,
                 load_secret=None, max_age=24 * 60 * 60):
        self.lock, self.users, self.uids = lock, users, uids
        self.field = scope + "_token"
        self.error_code, self.error_type = error_code, error_type
        self._salt = "jimi-" + scope + "-session"
        self._max_age = max_age
        self._load_secret = load_secret
        self._secret = secrets.token_bytes(32) if load_secret is None else None
        self._tokens = (URLSafeTimedSerializer(self._secret, salt=self._salt)
                        if self._secret is not None else None)

    # 令牌绑定账号、UID 和当前密码摘要。使用进程密钥的服务在重启后需要重新授权。
    def authenticate(self, data):
        def invalid():
            supplied = data.get("password")
            message = "密码错误。" if isinstance(supplied, str) and supplied else "请验证当前账号密码。"
            return self.error_type(message, self.error_code, 401)
        phone = data.get("phone")
        if not isinstance(phone, str) or not 1 <= len(phone) <= 160:
            raise invalid()
        password = self.users().get(phone)
        uid = self.uids().get(phone)
        if not isinstance(password, str) or not password or not isinstance(uid, str) or not uid:
            raise invalid()
        supplied = data.get("password")
        valid_password = (isinstance(supplied, str)
                          and hmac.compare_digest(supplied.encode(), password.encode()))
        token = data.get(self.field)
        if not valid_password and not (isinstance(token, str) and 0 < len(token) <= 2048):
            raise invalid()
        if self._secret is None:
            # Callers hold the service's account lock while authenticating.
            key = self._load_secret()
            self._tokens = URLSafeTimedSerializer(key, salt=self._salt)
            self._secret = key
        stamp = hmac.digest(self._secret, password.encode(), "sha256").hex()
        claim = [phone, uid, stamp]
        if valid_password:
            return phone, uid, self._tokens.dumps(claim)
        try:
            signed = self._tokens.loads(token, max_age=self._max_age)
            if signed == claim:
                return phone, uid, token
        except BadSignature:
            pass
        raise invalid()

    def install(self, app):
        @app.after_request
        def attach_grant(response):
            if request.endpoint != "login" or not response.is_json or response.status_code != 200:
                return response
            payload = response.get_json()
            if isinstance(payload, dict) and payload.get("status") == "success":
                try:
                    with self.lock:
                        _, _, token = self.authenticate(request.get_json())
                    payload[self.field] = token
                    response.set_data(app.json.dumps(payload))
                    response.headers["Cache-Control"] = "no-store"
                except self.error_type:
                    pass
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    app.logger.exception("scoped_login_grant_unavailable")
            return response


class BanAppeals:
    def __init__(self, *, lock, users, uids, bans, save_bans, details, now=time.time):
        self.lock, self.users, self.uids = lock, users, uids
        self.bans, self.save_bans, self.details, self.now = bans, save_bans, details, now
        self.proof = AccountProof(lock, users, uids, scope="appeal",
                                  error_code="APPEAL_AUTH_REQUIRED", error_type=AppealError)

    @staticmethod
    # 封禁事件与账号 UID 联合生成申诉批次，避免旧账号申诉影响同号码的新注册账号。
    def _episode(record, uid):
        # Accounts registered again with the same number get a new UID. Even
        # if an old ban is retained, a pending appeal cannot cross that boundary.
        sanction = record.get("ban_id") or repr((
            record.get("started_at"), record.get("until"), record.get("mode", "chat")))
        return hashlib.sha256(f"{uid}\0{sanction}".encode()).hexdigest()

    # 以注入时钟判断当前限制是否有效，便于完全离线复现到期边界。
    def _active(self, record):
        return bool(record and not record.get("revoked_at")
                    and float(record.get("until", 0)) > self.now())

    # 对外隐藏归属 UID 和回执摘要；已经失效的待审记录只显示为过期。
    def _view(self, appeal, record, uid):
        result = {key: value for key, value in appeal.items() if key not in ("owner_uid", "receipt_hash")}
        if result["status"] == "pending" and (
            not uid or appeal["owner_uid"] != uid or not self._active(record)
            or self._episode(record, uid) != result["ban_id"]
        ):
            result["status"] = "expired"
        return result

    # 只汇总当前账号和当前封禁批次，待审时不允许重复占用一次申诉机会。
    def _state(self, phone, uid, record, token):
        ban = None
        if self._active(record):
            ban = {**self.details(record), "ban_id": self._episode(record, uid)}
        items = [item for item in record.get("appeals", [])
                 if item["owner_uid"] == uid and (not ban or item["ban_id"] == ban["ban_id"])]
        # 解封或自然到期后 ban 可能为空，客户端仍要看到最近一次处理结果。不要仅因没有
        # 当前封禁就清空 latest。展示旧决定和是否还可发起下一次申请是两个独立问题。
        latest = items[-1] if items else None
        used = sum(item["ban_id"] == latest["ban_id"] for item in items) if latest else 0
        return {"status": "success", "account_ban": ban, "appeal_token": token,
                "attempts_used": used, "attempt_limit": ATTEMPT_LIMIT,
                "can_submit": bool(ban and used < ATTEMPT_LIMIT and (not latest or latest["status"] == "rejected")),
                "appeal": self._view(latest, record, uid) if latest else None}

    @staticmethod
    # 回执限制为固定十六进制长度，存库只存摘要，防止直接泄露可查询凭据。
    def _receipt_hash(value):
        if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
            raise AppealError("申诉回执无效，请重新验证账号。", "APPEAL_RECEIPT_INVALID", 403)
        return hashlib.sha256(value.encode("ascii")).hexdigest()

    # 持久回执只能读取单条决定，不能提交申诉或换取账号会话令牌。
    def _receipt_status(self, data):
        # A receipt may be kept across restarts. It can read only this one
        # decision, never authenticate a submission or return an account grant.
        digest = self._receipt_hash(data["decision_receipt"])
        phone = data.get("phone")
        if isinstance(phone, str) and phone in self.users():
            uid = self.uids().get(phone)
            record = self.bans().get(phone) or {}
            for item in reversed(record.get("appeals", [])):
                if uid and item["owner_uid"] == uid and hmac.compare_digest(item.get("receipt_hash", ""), digest):
                    view = self._view(item, record, uid)
                    return {"status": "success", "decision": {k: view[k] for k in ("id", "status", "decision_reason")}}
        raise AppealError("申诉回执无效，请重新验证账号。", "APPEAL_RECEIPT_INVALID", 403)

    # 同一把锁内验证归属、批次和上次驳回 ID，防止并发重试耗尽申诉次数。
    def handle(self, data, *, submit):
        if not isinstance(data, dict):
            raise AppealError("请求格式无效。")
        with self.lock:
            if not submit and "decision_receipt" in data:
                return self._receipt_status(data)
            phone, uid, token = self.proof.authenticate(data)
            bans = self.bans()
            record = bans.get(phone) or {}
            state = self._state(phone, uid, record, token)
            if not submit:
                return state
            reason = _reason(data.get("reason"))
            requested = data.get("ban_id")
            if not isinstance(requested, str) or not requested:
                raise AppealError("请先刷新封禁状态。", "APPEAL_STALE_BAN", 409)
            # 第二次及以后的申诉需要指明所回应的驳回记录 after_appeal_id。超时重试沿用原值，
            # 这样第一次已经成功入库时，重试只拿到最新状态，不会再扣一次机会。
            latest = state["appeal"]
            if latest and latest["ban_id"] == requested:
                # Only an explicit follow-up to the latest rejection is another
                # attempt. Replayed submissions (including legacy clients) and
                # two simultaneous follow-ups must not spend two attempts.
                if (not state["can_submit"] or data.get("after_appeal_id") != latest["id"]):
                    return state
            ban = state["account_ban"]
            if not ban or ban["ban_id"] != requested:
                raise AppealError("封禁已结束或发生变化，请刷新。", "APPEAL_STALE_BAN", 409)
            appeal = {
                "id": uuid.uuid4().hex, "phone": phone, "owner_uid": uid, "ban_id": requested,
                "mode": ban["mode"], "ban_reason": ban["reason"], "until": ban["until"],
                "reason": reason, "submitted_at": self.now(), "status": "pending",
                "decision_reason": "", "reviewed_at": None,
            }
            if "receipt" in data:
                appeal["receipt_hash"] = self._receipt_hash(data["receipt"])
            record["appeals"] = [*record.get("appeals", [])[-99:], appeal]
            self.save_bans(bans)
            return self._state(phone, uid, record, token)

    # 统计时再次排除已经注销、重新注册或封禁失效的旧待审记录。
    def pending_count(self):
        with self.lock:
            users, uids = self.users(), self.uids()
            return sum(item.get("status") == "pending"
                       and self._view(item, record, uids.get(phone))["status"] == "pending"
                       for phone, record in self.bans().items() if phone in users
                       for item in record.get("appeals", []))

    # 管理端展示可保留历史记录，状态由当前账号与封禁状态动态投影。
    def list_appeals(self):
        with self.lock:
            users, uids = self.users(), self.uids()
            items = [self._view(item, record, uids.get(phone) if phone in users else None)
                     for phone, record in self.bans().items() for item in record.get("appeals", [])]
        return sorted(items, key=lambda item: item["submitted_at"], reverse=True)

    # 审核结果与解封一起写入同一封禁文件，避免出现已同意却未解除限制的中间状态。
    def review(self, appeal_id, decision, reason):
        if decision not in ("approved", "rejected"):
            raise AppealError("请选择同意或不同意。")
        reason = _reason(reason)
        with self.lock:
            bans = self.bans()
            for phone, record in bans.items():
                appeal = next((item for item in record.get("appeals", []) if item["id"] == appeal_id), None)
                if appeal is None:
                    continue
                # 桌面窗口和远控都可能长时间停在详情页。审批时重新按当前 UID、封禁批次和到期时间
                # 判断是否仍然待审，不能让上一次封禁的同意决定解除同一账号新受到的限制。
                uid = self.uids().get(phone) if phone in self.users() else None
                if self._view(appeal, record, uid)["status"] != "pending":
                    raise AppealError("这条申诉已处理或对应封禁已失效，请刷新。")
                now = self.now()
                appeal.update(status=decision, decision_reason=reason, reviewed_at=now)
                if decision == "approved":
                    record["revoked_at"] = now
                record.setdefault("history", []).append({
                    "at": now, "action": "解除封禁" if decision == "approved" else "申诉未通过",
                    "source": "管理员审核申诉", "reason": reason, "appeal_id": appeal_id,
                })
                # One atomic replacement for both the decision and any release.
                self.save_bans(bans)
                return self._view(appeal, record, uid)
        raise AppealError("申诉记录不存在，请刷新。")

    def install(self, app):
        def respond(submit=False):
            try:
                body = request.get_json(silent=True)
                result = jsonify(self.handle(body, submit=submit))
                result.headers["Cache-Control"] = "no-store"
                return result
            except AppealError as exc:
                return jsonify(status="error", code=exc.code, msg=str(exc)), exc.status
            except (OSError, ValueError, KeyError, TypeError):
                app.logger.exception("ban_appeal_unavailable")
                return jsonify(status="error", msg="申诉记录暂时无法读取或保存，请稍后重试。"), 503

        app.add_url_rule("/api/ban_appeals/status", "ban_appeal_status", respond, methods=["POST"])
        app.add_url_rule("/api/ban_appeals/submit", "ban_appeal_submit",
                         lambda: respond(submit=True), methods=["POST"])

        self.proof.install(app)
