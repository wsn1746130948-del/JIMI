"""Standard TLS records carried by the existing HTTP management endpoint.

Only public certificates and TLS ciphertext cross the outer HTTP connection.
The phone pins a certificate authenticated by JIMI's bundled public key. TLS,
including key agreement, authentication, integrity and replay protection, is
implemented by OpenSSL through ssl.MemoryBIO, not an application cipher.
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import ssl
import struct
import tempfile
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit, unquote
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from jimi_server_connection import DIRECT_ROUTE_LOST, GATEWAY_ERRORS


# 外层 HTTP 只运输公开身份证明和 TLS 密文；内层认证成功前应用帧限制为 64 KiB。
# 内层 TLS 负责防篡改/重放，通道编号只是路由索引，不构成登录凭据。
PREFIX = "/api/admin/v1/"
MAX_MESSAGE = 16 * 1024 * 1024
MAX_WIRE = 24 * 1024 * 1024
IDLE_SECONDS = 15 * 60
CHANNEL_LIMIT = 32
PUBLIC_TRUST_FILE = Path(__file__).with_name("jimi_update_trust.json")


class TransportError(Exception):
    def __init__(self, message, *, status_code=None, code=None):
        super().__init__(message)
        self.status_code, self.code = status_code, code


def certificate_fingerprint(certificate):
    der = ssl.PEM_cert_to_DER_cert(certificate)
    digest = hashlib.sha256(der).hexdigest().upper()
    return " ".join(digest[i:i + 8] for i in range(0, len(digest), 8))


def _json_bytes(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def _decode(value):
    if not isinstance(value, str) or len(value) > MAX_WIRE:
        raise ValueError("Invalid TLS records")
    return base64.b64decode(value, validate=True)


class _TLS:
    # 阅读顺序是客户端 request → _exchange → 服务端 exchange → _dispatch。
    # 外层传输成功只说明收到了记录，内层还要检查业务状态。排查“能连接却无法操作”
    # 时可分别检查握手、会话和业务错误码，不应把令牌或解密后的请求体写入日志。
    # MemoryBIO 将 OpenSSL 握手与记录读写拆成可由多次 HTTP 往返驱动的状态机。
    def __init__(self, context, *, server=False):
        self.incoming, self.outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
        self.socket = context.wrap_bio(self.incoming, self.outgoing, server_side=server)
        self.ready = False
        self.buffer = bytearray()
        self.max_message = 65536 if server else MAX_MESSAGE

    def receive(self, records):
        self.incoming.write(records)
        if not self.ready:
            try:
                self.socket.do_handshake()
                self.ready = True
            except ssl.SSLWantReadError:
                return
        while True:
            try:
                part = self.socket.read(65536)
                if not part:
                    raise ValueError("TLS connection closed")
                self.buffer.extend(part)
                if len(self.buffer) > self.max_message + 4:
                    raise ValueError("TLS application message too large")
            except ssl.SSLWantReadError:
                break

    def message(self):
        # 长度前缀针对解密后的 JSON；允许分片等待，完整帧必须是对象且不能超过当前权限上限。
        if len(self.buffer) < 4:
            return None
        size = struct.unpack("!I", self.buffer[:4])[0]
        if size < 2 or size > self.max_message:
            raise ValueError("Invalid message size")
        if len(self.buffer) < size + 4:
            return None
        raw = bytes(self.buffer[4:size + 4])
        del self.buffer[:size + 4]
        result = json.loads(raw)
        if not isinstance(result, dict):
            raise ValueError("Invalid application message")
        return result

    def send(self, value):
        raw = _json_bytes(value)
        if len(raw) > MAX_MESSAGE:
            raise ValueError("Message too large")
        data = struct.pack("!I", len(raw)) + raw
        offset = 0
        while offset < len(data):
            offset += self.socket.write(data[offset:offset + 65536])


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _http(server_url, endpoint, value=None, timeout=15):
    # 禁用代理继承与重定向，响应先限量读取再解析；错误信息不回显服务端原始正文。
    parsed = urlsplit(server_url)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise TransportError("服务端地址无效。")
    data = None if value is None else _json_bytes(value)
    if data is not None and len(data) > MAX_WIRE:
        raise TransportError("管理数据过大，请分批提交。")
    req = Request(server_url.rstrip("/") + PREFIX + "secure/" + endpoint, data=data,
                  headers={"Content-Type": "application/json", "Accept": "application/json",
                           "User-Agent": "JIMI-Remote-Control/1.0"})
    try:
        with build_opener(ProxyHandler({}), _NoRedirect()).open(req, timeout=timeout) as response:
            limit = 32768 if endpoint == "identity" else MAX_WIRE
            raw = response.read(limit + 1)
            if len(raw) > limit:
                raise TransportError("服务端返回的数据过大。")
            result = json.loads(raw)
    except HTTPError as exc:
        code = exc.code
        exc.close()
        messages = {404: "请更新服务端并开启远程管理。", 429: "管理连接过于频繁，请稍后再试。",
                    410: "加密连接已过期，请重新登录。",
                    503: "服务端尚未准备好加密管理通道，请在服务端「远程管理」页查看原因。"}
        raise TransportError(messages.get(code, "加密管理通道无法连接，请检查服务端。"), status_code=code) from None
    except (URLError, OSError, http.client.HTTPException):
        raise TransportError("无法连接管理服务器，请确认网络正常后重试。", code="CONNECTION_ERROR") from None
    except ValueError:
        raise TransportError("服务端没有返回有效的加密管理通道。") from None
    if not isinstance(result, dict) or result.get("status") != "success":
        raise TransportError("服务端没有返回有效的加密管理通道。")
    return result


class SecureAdminTransport:
    # 此对象只负责已验证证书上的消息通道；账号、手机私钥及配对 UI 由调用端分别管理。
    # 必须先 fetch_identity 验证固定公钥授权，再把返回证书交给本构造函数。
    def __init__(self, server_url, certificate_pem, timeout=15, *, route=None):
        self.server_url, self.timeout = server_url, timeout
        self._route = route
        self.token = ""
        self._certificate = certificate_pem
        self._channel = ""
        self._tls = None
        self._closed = False
        self._lock = threading.RLock()

    @staticmethod
    def fetch_identity(server_url):
        # 固定更新公钥先核验短期证书授权，再由实际 TLS 握手证明私钥持有；指纹文字不是信任源。
        from jimi_update_protocol import verify_envelope
        result = _http(server_url, "identity")
        certificate = result.get("certificate")
        try:
            if not isinstance(certificate, str) or len(certificate) > 16384:
                raise ValueError("Invalid TLS certificate")
            fingerprint = certificate_fingerprint(certificate)
            trusted_key = json.loads(PUBLIC_TRUST_FILE.read_text(encoding="utf-8"))
            proof = verify_envelope(result.get("attestation"), trusted_key)
            now = time.time()
            if (set(proof) != {"schema", "purpose", "certificate_sha256", "issued_at", "expires_at"}
                    or proof["purpose"] != "jimi.remote-control.tls-identity.v1"
                    or proof["certificate_sha256"] != fingerprint.replace(" ", "").lower()
                    or type(proof["issued_at"]) is not int or type(proof["expires_at"]) is not int
                    or not 0 < proof["expires_at"] - proof["issued_at"] <= 86400
                    or not proof["issued_at"] - 300 <= now <= proof["expires_at"] + 300):
                raise ValueError("Invalid management certificate attestation")
        except (OSError, ValueError, TypeError, KeyError):
            raise TransportError("服务器身份验证失败。请检查服务端版本、更新签名配置和设备时间。") from None
        return {"certificate": certificate, "fingerprint": fingerprint}

    def _exchange(self):
        records = self._tls.outgoing.read()
        try:
            reply = _http(self.server_url, "exchange", {"channel": self._channel,
                          "records": base64.b64encode(records).decode("ascii")}, timeout=self.timeout)
        except TransportError as exc:
            if (self._route is not None
                    and (exc.code == "CONNECTION_ERROR" or exc.status_code in GATEWAY_ERRORS)
                    and self._route.fallback(self.server_url)):
                raise TransportError(str(exc), code=DIRECT_ROUTE_LOST) from None
            raise
        identifier = reply.get("channel")
        if (not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{64}", identifier)
                or (self._channel and self._channel != identifier)):
            raise TransportError("管理通道编号无效。")
        self._channel = identifier
        self._tls.receive(_decode(reply.get("records")))

    def _connect(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.check_hostname = False  # Exact trusted certificate, not a DNS trust anchor.
        context.load_verify_locations(cadata=self._certificate)
        self._tls = _TLS(context)
        for _ in range(6):
            self._tls.receive(b"")
            if self._tls.ready:
                if self._tls.outgoing.pending:
                    self._exchange()
                if self._tls.socket.getpeercert(binary_form=True) != ssl.PEM_cert_to_DER_cert(self._certificate):
                    raise TransportError("服务器身份发生变化，连接已停止。")
                return
            self._exchange()
        raise TransportError("加密连接建立失败。")

    def request(self, method, path, *, params=None, values=None, binary=None):
        # 同一传输实例串行收发，一次 HTTP 交换只允许一条回复；写请求断线不能自动重放。
        with self._lock:
            if self._closed:
                raise TransportError("管理连接已断开，请重新登录。")
            try:
                if self._tls is None:
                    self._connect()
                payload = {"method": method, "path": path, "params": params or {}, "token": self.token}
                if values is not None:
                    payload["values"] = values
                if binary is not None:
                    payload["binary"] = base64.b64encode(binary).decode("ascii")
                self._tls.send(payload)
                self._exchange()
                result = self._tls.message()
                if result is None or self._tls.buffer:
                    raise ValueError("Invalid TLS response frame")
            except (ssl.SSLError, ValueError, OSError, TransportError) as exc:
                self.close()
                if getattr(exc, "code", None) == DIRECT_ROUTE_LOST:
                    message = ("上次读取中断，请重新打开刚才的页面。" if method == "GET"
                               else "上次操作结果暂时无法确认，请先核对结果。")
                    raise TransportError(message, code=DIRECT_ROUTE_LOST) from None
                if method != "GET" and path != "auth/login":
                    raise TransportError("连接中断，操作结果暂时无法确认；重新登录后先查看结果，勿重复提交。") from None
                raise TransportError("加密连接失败或已过期，请确认服务器身份并重新登录。") from None
            code, body = result.get("status_code"), result.get("payload")
            if not isinstance(code, int) or not isinstance(body, dict):
                raise TransportError("管理接口返回的数据无效。")
            if not 200 <= code < 300 or body.get("status") != "success":
                raise TransportError(str(body.get("msg") or "管理请求未完成。")[:250],
                                     status_code=code, code=body.get("code"))
            return body

    def close(self):
        with self._lock:
            self.token, self._channel, self._tls, self._closed = "", "", None, True


def _server_certificate(base_dir):
    """One atomic portable PEM; never rotate an existing damaged identity silently."""
    # 这是管理 TLS 私钥+证书，不是更新签名私钥；后者只为证书摘要签发短期授权。
    # 两者都需随服务端迁移，但只能把公开证书及授权返回手机。
    from datetime import datetime, timedelta, timezone
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    path = Path(base_dir) / "remote-admin-tls.pem"
    if not path.exists():
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "JIMI Remote Server")])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
                .not_valid_after(now + timedelta(days=3650))
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .sign(key, hashes.SHA256()))
        data = cert.public_bytes(serialization.Encoding.PEM) + key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temp = tempfile.mkstemp(prefix=".remote-tls-", dir=path.parent)
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temp, path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
    raw = path.read_text(encoding="ascii")
    found = re.search(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", raw, re.S)
    if not found:
        raise ValueError("Stored TLS identity is damaged")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(path))
    return found.group(0) + "\n", context


class ServerTransport:
    def __init__(self, app, service):
        self.app, self.service = app, service
        self._lock = threading.RLock()
        self._identity_lock = threading.Lock()
        self._attestation = None
        self._sign_retry_at = 0.0
        self._channels, self._rates = {}, {}
        self._error = False
        try:
            self._certificate, self._context = _server_certificate(service.backend["BASE_DIR"])
        except Exception:
            self._certificate, self._context, self._error = "", None, True

    def identity(self):
        if self._error:
            raise ValueError("加密通道证书不可用，请检查服务端文件。")
        with self._identity_lock:
            # TLS proves live possession of the certificate key in every handshake.
            # Cache only its public, short-lived authorization, never the signing key.
            now = int(time.time())
            payload = self._attestation["payload"] if self._attestation else {}
            if not payload or not (payload["issued_at"] <= now < payload["expires_at"] - 3600):
                if time.monotonic() < self._sign_retry_at:
                    raise ValueError("远程身份签名暂不可用，请检查服务端更新签名配置。")
                try:
                    der = ssl.PEM_cert_to_DER_cert(self._certificate)
                    publisher = self.service.backend["mobile_update_publisher"]
                    self._attestation = publisher.attest_remote_tls_identity(der)
                except (KeyError, OSError, ValueError, AttributeError) as exc:
                    self._attestation = None
                    self._sign_retry_at = time.monotonic() + 10
                    raise ValueError("远程身份签名不可用，请恢复服务端原有的更新公钥和对应私钥。") from exc
            return {"certificate": self._certificate, "fingerprint": certificate_fingerprint(self._certificate),
                    "attestation": self._attestation}

    def _dispatch(self, message, address, channel_id, token_digest=None):
        # 解密后仍限制方法、路径与参数，并把会话摘要绑定到通道；不能借内部转发访问任意路由。
        method, path, params = message.get("method"), message.get("path"), message.get("params", {})
        decoded_path = unquote(path) if isinstance(path, str) else ""
        if (method not in {"GET", "POST", "PUT", "DELETE"} or not isinstance(path, str)
                or len(path) > 2048 or path.startswith("/") or ":" in path or "?" in path or "#" in path
                or ".." in decoded_path or "\\" in decoded_path or decoded_path.startswith(("secure/", "/"))
                or any(ord(char) < 32 for char in decoded_path) or not isinstance(params, dict) or len(params) > 20):
            raise ValueError("Invalid inner route")
        token = message.get("token", "")
        if not isinstance(token, str) or (token and not re.fullmatch(r"[0-9a-f]{64}", token)):
            raise ValueError("Invalid session token")
        if decoded_path.startswith("auth/") and decoded_path != path:
            raise ValueError("Invalid authentication route")
        if method == "POST" and path in {"auth/device/claim", "auth/device/status", "auth/device/cancel",
                                         "auth/device/challenge", "auth/device/login"}:
            if token_digest is not None:
                return {"status_code": 409, "payload": {"status": "error", "msg": "该连接已经登录。"}}
        elif not token_digest or not secrets.compare_digest(token_digest, hashlib.sha256(token.encode()).hexdigest()):
            return {"status_code": 401, "payload": {"status": "error", "code": "ADMIN_UNAUTHORIZED",
                                                  "msg": "请重新登录管理账号。"}}
        query = urlencode({key: value for key, value in params.items() if value is not None})
        if len(query) > 4096:
            raise ValueError("Query too long")
        headers = {"Authorization": "Bearer " + token}
        data = None
        if "binary" in message:
            data, headers["Content-Type"] = _decode(message["binary"]), "application/octet-stream"
        elif "values" in message:
            data, headers["Content-Type"] = _json_bytes(message["values"]), "application/json"
        # 这里借用 Flask 的请求上下文执行真实业务，full_dispatch_request 仍会经过
        # 蓝图的 before_request。新增需要匿名访问的设备认证步骤时，两层允许的路径
        # 必须一致，普通读写操作仍应要求已登录的会话。
        # This private WSGI environment flag cannot be supplied through an HTTP header.
        with self.app.test_request_context(PREFIX + path + ("?" + query if query else ""), method=method,
                 data=data, headers=headers, environ_overrides={"jimi.secure_channel": True,
                 "jimi.secure_channel_id": channel_id, "REMOTE_ADDR": address}):
            response = self.app.full_dispatch_request()
            body = response.get_json(silent=True)
            if not isinstance(body, dict):
                body = {"status": "error", "msg": "管理接口不可用。"}
            return {"status_code": response.status_code, "payload": body}

    def _drop_channel_locked(self, identifier):
        # 通道回收同步撤销其会话，避免已失去 TLS 上下文的令牌继续占用账号会话配额。
        entry = self._channels.pop(identifier, None)
        if entry is not None and entry["token_digest"] is not None:
            self.service.accounts.revoke_session_digest(entry["token_digest"])

    def exchange(self, value, address):
        # 全局锁只管理通道表，每通道锁保护 TLS 顺序；慢业务不占全局锁，繁忙通道不被清理。
        if self._error or not isinstance(value, dict):
            raise ValueError("TLS unavailable")
        now = time.monotonic()
        identifier = value.get("channel", "")
        records = _decode(value.get("records"))
        with self._lock:
            for key, entry in list(self._channels.items()):
                age = now - (entry["at"] if entry["token_digest"] else entry["created"])
                limit = IDLE_SECONDS if entry["token_digest"] else entry.get("pair_timeout", 30)
                if age > limit and not entry["lock"].locked():
                    self._drop_channel_locked(key)
            if not identifier:
                self._rates = {key: entry for key, entry in self._rates.items() if now - entry[0] < 60}
                at, count = self._rates.get(address, (now, 0))
                total = sum(entry[1] for entry in self._rates.values())
                if count >= 8 or total >= 60:
                    raise TransportError("Too many connections", status_code=429)
                if len(self._channels) >= CHANNEL_LIMIT:
                    anonymous = next((key for key, channel in self._channels.items()
                                      if not channel["token_digest"] and not channel["lock"].locked()), None)
                    if anonymous is None:
                        raise TransportError("Too many connections", status_code=429)
                    del self._channels[anonymous]
                self._rates[address] = (at, count + 1)
                identifier = secrets.token_hex(32)
                self._channels[identifier] = {"tls": _TLS(self._context, server=True), "at": now,
                                              "created": now, "token_digest": None,
                                              "lock": threading.Lock()}
            entry = self._channels.get(identifier) if isinstance(identifier, str) else None
            if entry is None:
                raise TransportError("Expired channel", status_code=410)
            if not entry["lock"].acquire(blocking=False):
                raise TransportError("Channel busy", status_code=409)
        try:
            tls = entry["tls"]
            tls.receive(records)
            message = tls.message()
            if message is not None:
                if tls.buffer:
                    raise ValueError("Only one message per request")
                reply = self._dispatch(message, address, identifier, entry["token_digest"])
                # 配对申请成功只延长等待电脑确认的时间。只有登录成功才提高消息上限，
                # 允许上传分块，并把此次会话的摘要绑定在当前通道上。
                if message.get("path") == "auth/device/login" and reply["status_code"] == 200:
                    tls.max_message = MAX_MESSAGE
                    entry["token_digest"] = hashlib.sha256(reply["payload"]["token"].encode()).hexdigest()
                elif message.get("path") == "auth/device/claim" and reply["status_code"] == 200:
                    from jimi_remote_accounts import PAIR_SECONDS
                    entry["pair_timeout"] = now - entry["created"] + PAIR_SECONDS
                tls.send(reply)
            entry["at"] = time.monotonic()
            result = {"channel": identifier, "records": base64.b64encode(tls.outgoing.read()).decode("ascii")}
            if message is not None and message.get("path") in {"auth/logout", "auth/device/unbind"} and reply["status_code"] == 200:
                with self._lock:
                    self._drop_channel_locked(identifier)
            return result
        except Exception:
            with self._lock:
                self._drop_channel_locked(identifier)
            raise
        finally:
            entry["lock"].release()


def install_secure_transport(blueprint, app, service):
    # 这两个外层入口仍由远程管理蓝图的 enabled 检查保护；其余管理路由只接收内层分派。
    from flask import jsonify, request
    transport = ServerTransport(app, service)

    @blueprint.get("/secure/identity", endpoint="secure_identity")
    def identity():
        try:
            return jsonify(status="success", **transport.identity())
        except Exception:
            return jsonify(status="error", msg="加密管理通道不可用。"), 503

    @blueprint.post("/secure/exchange", endpoint="secure_exchange")
    def exchange():
        try:
            if request.content_length is None or request.content_length > MAX_WIRE:
                return jsonify(status="error", msg="请求过大。"), 413
            return jsonify(status="success", **transport.exchange(request.get_json(silent=True), request.remote_addr or ""))
        except TransportError as error:
            return jsonify(status="error", msg="加密通道已过期或暂时繁忙。"), error.status_code or 400
        except Exception:
            return jsonify(status="error", msg="加密通道验证失败，请重新登录。"), 400

    return transport
