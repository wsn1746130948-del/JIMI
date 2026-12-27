"""Portable, bounded feature policy storage and desktop administration."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading

from jimi_feature_flags import FEATURE_SPECS, normalize_flags, effective_enabled, chat_upload_flags


class FeatureFlagStore:
    def __init__(self, path):
        self.path = Path(path)
        self.lock = threading.RLock()

    # 配置缺失使用默认策略；已存在但损坏时拒绝读取，不把坏配置当默认全开。
    def _read(self):
        try:
            with self.path.open("r", encoding="utf-8") as stream:
                raw = stream.read(32769)
        except FileNotFoundError:
            return normalize_flags({})
        if len(raw) > 32768:
            raise ValueError("功能开关配置过大")
        data = json.loads(raw)
        if not isinstance(data, dict) or data.get("schema") != 1:
            raise ValueError("功能开关配置无效")
        return normalize_flags(data.get("flags"), strict=True)

    @staticmethod
    # 对规范化 flags 计算内容摘要作为修订号，供多个管理界面检测覆盖冲突。
    def _snapshot(flags):
        encoded = json.dumps(flags, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return {"status": "success", "revision": hashlib.sha256(encoded).hexdigest(), "flags": flags}

    # 锁内读取后生成独立结果，调用者不会持有内部可变状态。
    def snapshot(self):
        with self.lock:
            return self._snapshot(self._read())

    # 计算父子功能依赖后的有效状态，而非只取单个开关布尔值。
    def enabled(self, key):
        return effective_enabled(self.snapshot()["flags"], key)

    # 先检查预期修订号，再在同目录写临时文件并原子替换；无变化不触盘。
    def update(self, patch, expected_revision=None):
        # 本机窗口和远控都可能提交修改。携带 expected_revision 的调用者必须基于当前版本编辑，
        # 遇到冲突先重新读取再应用用户选择，直接去掉版本检查重试会覆盖其他管理员的新设置。
        normalize_flags(patch, strict=True)
        with self.lock:
            flags = self._read()
            previous = self._snapshot(flags)
            if expected_revision is not None and expected_revision != previous["revision"]:
                raise ValueError("功能开关已被其他管理员修改，请刷新后重试")
            flags.update(patch)
            result = self._snapshot(flags)
            if result["revision"] == previous["revision"]:
                return result
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, temporary = tempfile.mkstemp(prefix=".feature-flags-", dir=self.path.parent)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    json.dump({"schema": 1, "flags": flags}, stream, ensure_ascii=False)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary, self.path)
            finally:
                if os.path.exists(temporary):
                    os.remove(temporary)
            return result


# Account access, policies, update recovery, admin and session cleanup remain
# reachable independently of whether their optional mobile entries are shown.
# 表中键是 Flask endpoint，通常是视图函数名。改函数名或改用蓝图时一并核对这里。
# 同一路由需要根据目标、消息类型等判断多个开关时，在下方请求钩子里补充动态条件。
_ENDPOINTS = {
    "get_friends": "chat", "add_friend": "add_friend", "respond_friend_request": "add_friend",
    "search_group": "add_friend", "request_group_join": "add_friend", "respond_group_request": "add_friend",
    "delete_friend": "friends", "create_group": "create_group", "group_info": "group_settings",
    "set_group_avatar": "group_settings", "group_invite": "group_settings", "group_kick": "group_settings",
    "group_disband": "group_settings", "rename_group": "group_settings",
    "set_group_ai_avatar": "group_assistant", "set_group_ai_enabled": "group_assistant",
    "set_group_ai_settings": "group_assistant", "group_ai_begin": "group_assistant",
    "mobile_group_ai_ask": "group_assistant", "mobile_ai_search": "ai_search",
    "upload_chat_image": "chat_images", "announcement": "announcement", "get_video_db": "local_search",
    "function_catalog": "functions", "function_package": "functions", "get_plus_offer": "plus",
    "get_plus_payment_code": "plus", "feedback_list": "feedback", "feedback_detail": "feedback",
    "feedback_submit": "feedback", "feedback_image": "feedback", "set_avatar": "account",
    "change_nickname": "account",
}


# 功能开关用于业务可用性，不替代账号权限；会话离开及更新恢复入口独立保留。
def install_feature_flag_routes(app, store):
    from flask import g, jsonify, request

    @app.get("/api/mobile/features")
    def mobile_features():
        try:
            response = jsonify(store.snapshot())
        except (OSError, ValueError, TypeError):
            response = jsonify(status="error", msg="功能配置暂时无法读取")
            response.status_code = 503
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.before_request
    # 根据实际 Flask endpoint 和内容类型确定开关；未知路由默认不在此层拦截。
    def enforce_mobile_feature_switch():
        if request.blueprint == "jimi_remote_admin":
            return None
        endpoint = request.endpoint
        keys = [_ENDPOINTS[endpoint]] if endpoint in _ENDPOINTS else []
        if endpoint in {"send_msg", "get_msg", "recall_message"}:
            data = request.get_json(silent=True) or {}
            data = data if isinstance(data, dict) else {}
            keys.append("groups" if data.get("target_type") == "group" else "friends")
            if endpoint == "send_msg":
                keys.append("send_messages")
                share = data.get("share_data")
                if data.get("content_type") == "share" and isinstance(share, dict):
                    if share.get("kind") in ("oxygen_post", "anime_subject"):
                        keys.append("oxygen_share")
                    if share.get("kind") == "anime_subject":
                        keys.append("oxygen_anime")
                keys.extend(chat_upload_flags(data.get("content_type")))
        if endpoint == "upload_chat_attachment":
            keys.extend(("groups" if request.form.get("target_type") == "group" else "friends",
                         "send_messages"))
            upload = request.files.get("file")
            keys.extend(chat_upload_flags(request.form.get("kind"), getattr(upload, "filename", ""),
                                          getattr(upload, "mimetype", "")))
            # 读完文件头必须归位，否则真正入库时会丢失文件起始字节。这里与发送已上传附件时
            # 使用同一套媒体分类规则，增加文件格式时同步查看 jimi_chat_media_server。
            if upload is not None and request.form.get("kind") == "file":
                from jimi_chat_media_server import detected_media_category
                category = detected_media_category(upload.stream.read(64))
                upload.stream.seek(0)
                keys.extend(chat_upload_flags(category))
        # 即使关闭新密聊也应允许现有双方发出 leave，以便清理中继房间。类似地，
        # 新加会话类开关要分别考虑禁止进入和允许退出两条路径。
        if endpoint == "private_chat_relay" and (request.view_args or {}).get("op") != "leave":
            keys.append("private_chat")
        if request.path in {"/api/background/messages", "/api/background/register"}:
            keys.append("background_messages")
        if not keys:
            return None
        try:
            snapshot = store.snapshot()
        except (OSError, ValueError, TypeError):
            return jsonify(status="error", msg="功能配置暂时无法读取"), 503
        g.mobile_feature_flags = snapshot["flags"]
        for key in keys:
            if not effective_enabled(snapshot["flags"], key):
                return jsonify(status="error", code="FEATURE_DISABLED", feature=key,
                               msg="该功能已由管理员关闭"), 403
        return None


# 管理端先加载修订号，再提交整组开关；冲突提示刷新以免覆盖他人刚保存的设置。
def build_feature_flags_tab(parent, store):
    import customtkinter as ctk
    from tkinter import messagebox

    ctk.CTkLabel(parent, text="功能开关", font=("Arial", 20, "bold")).pack(pady=(16, 8))
    ctk.CTkLabel(parent, text="关闭后手机隐藏对应板块；固定导航入口保留，页面内容显示为空白。",
                wraplength=680).pack(padx=18, pady=(0, 10))
    scroll = ctk.CTkScrollableFrame(parent)
    scroll.pack(fill="both", expand=True, padx=16)
    status = ctk.CTkLabel(parent, text="")
    status.pack(pady=6)
    controls, revision = {}, None
    last_group = ""
    for item in FEATURE_SPECS:
        if item["group"] != last_group:
            last_group = item["group"]
            ctk.CTkLabel(scroll, text=last_group, font=("Arial", 16, "bold")).pack(anchor="w", pady=(12, 6))
            if last_group == "聊天附件":
                ctk.CTkLabel(scroll, text="各类型可单独关闭。发送消息总开关关闭时，聊天只读。",
                             wraplength=480, justify="left").pack(anchor="w", padx=8, pady=(0, 5))
        control = ctk.CTkSwitch(scroll, text=item["label"])
        control.pack(anchor="w", padx=8, pady=5)
        controls[item["key"]] = control
        if item["key"] == "oxygen_music":
            ctk.CTkLabel(scroll, text="控制生活页的播放、搜歌、同步歌词和普通搜索中的音乐结果。关闭音乐不影响天气。",
                         wraplength=480, justify="left").pack(anchor="w", padx=8, pady=(0, 5))

    def refresh():
        nonlocal revision
        try:
            current = store.snapshot()
        except (OSError, ValueError, TypeError) as error:
            messagebox.showerror("读取失败", str(error), parent=parent)
            return
        revision = current["revision"]
        for key, control in controls.items():
            (control.select if current["flags"][key] else control.deselect)()
        status.configure(text="手机每次重新进入程序时同步一次，离线时沿用已同步的设置。")

    def publish():
        if revision is None:
            refresh()
            return
        try:
            store.update({key: bool(control.get()) for key, control in controls.items()}, revision)
        except (OSError, ValueError, TypeError) as error:
            messagebox.showerror("保存失败", str(error), parent=parent)
            return
        refresh()
        status.configure(text="已保存并发布，手机下次进入程序时同步。")

    actions = ctk.CTkFrame(parent, fg_color="transparent")
    actions.pack(pady=(0, 14))
    ctk.CTkButton(actions, text="刷新", command=refresh).pack(side="left", padx=6)
    ctk.CTkButton(actions, text="保存并发布", command=publish).pack(side="left", padx=6)
    refresh()
