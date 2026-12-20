"""Server-owned, portable page images for imported policy drafts."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time


class PolicyImportError(ValueError):
    """An actionable message safe to show to the administrator."""


_ID = re.compile(r"[0-9a-f]{64}")
_TOKEN = re.compile(r"\[\[jimi-word:([0-9a-f]{64})\]\]")
KINDS = ("agreement", "privacy")
MAX_INPUT = 16 * 1024 * 1024
MAX_PAGES = 60


def document_id(value):
    match = _TOKEN.fullmatch(value) if isinstance(value, str) else None
    return match.group(1) if match else None


def draft_values(store):
    if isinstance(store.get("draft"), dict):
        return {key: store["draft"].get(key, "") for key in KINDS}
    published = store.get("published") or {}
    documents = published.get("word_documents") or {}
    values = {key: published.get(key, "") for key in KINDS}
    for key in KINDS:
        descriptor = documents.get(key)
        identifier = descriptor.get("id") if isinstance(descriptor, dict) else None
        if isinstance(identifier, str) and _ID.fullmatch(identifier):
            values[key] = "[[jimi-word:" + identifier + "]]"
    return values


class PolicyDocuments:
    def __init__(self, folder, lock, load, save, *, renderer=None):
        self.folder = Path(folder)
        self.lock, self.load, self.save = lock, load, save
        self.renderer = renderer
        self._render_slot = threading.BoundedSemaphore(1)

    def _info(self, identifier):
        if not isinstance(identifier, str) or not _ID.fullmatch(identifier):
            raise PolicyImportError("Word 文档编号无效，请重新导入。")
        try:
            with (self.folder / identifier / "document.json").open(encoding="utf-8") as source:
                meta = json.load(source)
            if (not isinstance(meta, dict) or meta["id"] != identifier or
                    type(meta["pages"]) is not int or not 1 <= meta["pages"] <= MAX_PAGES or
                    not isinstance(meta["text"], str) or not isinstance(meta["name"], str)):
                raise ValueError
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise PolicyImportError("协议排版文件不完整，请重新导入 Word 文档。") from exc
        return meta

    def _complete(self, info):
        folder = self.folder / info["id"]
        return all((folder / f"{n}.png").is_file() for n in range(1, info["pages"] + 1))

    def label(self, value):
        identifier = document_id(value)
        if not identifier:
            return ""
        info = self._info(identifier)
        return f"{info['name']}（{info['pages']} 页）"

    def _check_draft(self, store, kind, expected_value):
        if draft_values(store)[kind] != expected_value:
            raise PolicyImportError("这份协议草稿已被修改，请重新打开编辑页再导入。")

    def import_word(self, kind, path, *, expected_value, filename=None):
        if kind not in KINDS:
            raise PolicyImportError("请选择用户协议或隐私政策。")
        source = Path(path)
        name = Path(str(filename or source.name)).name
        suffix = Path(name).suffix.lower()
        if (suffix not in {".doc", ".docx"} or len(name) > 160 or not name
                or any(ord(c) < 32 for c in name)):
            raise PolicyImportError("请选择 .docx 或 .doc 格式的 Word 文档。")
        # 本机管理窗口和远控可能同时编辑同一份协议。expected_value 是编辑者看到的草稿值。
        # 转换前先排除已知冲突，转换后再持锁核对一次，避免慢任务覆盖期间提交的新稿。
        with self.lock:
            self._check_draft(self.load(), kind, expected_value)
        if not self._render_slot.acquire(blocking=False):
            raise PolicyImportError("已有 Word 文档正在排版，请稍后重试。")
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=self.folder, prefix=".import-") as work:
                work = Path(work)
                with source.open("rb") as original:
                    data = original.read(MAX_INPUT + 1)
                if not 0 < len(data) <= MAX_INPUT:
                    raise PolicyImportError("Word 文档必须在 16 MB 以内，且不能为空。")
                # 按原文件字节生成目录名和引用标记，文件名只用于展示。完全相同的上传可复用成品。
                # 若修改了字体或排版算法，验证时注意命中旧缓存的文档并不会自动重排。
                identifier = hashlib.sha256(data).hexdigest()
                token = "[[jimi-word:" + identifier + "]]"
                target = self.folder / identifier
                with self.lock:
                    if target.is_dir():
                        try:
                            cached = self._info(identifier)
                        except PolicyImportError:
                            cached = None
                        if cached and self._complete(cached):
                            return self._attach(kind, expected_value, token, cached)
                # The converter sees only this snapshot; a local editor may save the original again.
                snapshot = work / ("policy" + suffix)
                snapshot.write_bytes(data)
                del data
                output = work / "pages"
                output.mkdir()
                if self.renderer is None:
                    from jimi_policy_render import render_word
                else:
                    render_word = self.renderer
                try:
                    text = render_word(snapshot, output)
                except ValueError as exc:
                    raise PolicyImportError(str(exc)) from exc
                # 文件数正确仍可能缺页。阅读器按 1.png 到 N.png 请求，必须验证连续编号，
                # 再把这一组页面与兼容旧版的纯文字一起交给草稿管理。
                page_files = list(output.glob("*.png"))
                count = len(page_files)
                if (not 1 <= count <= MAX_PAGES or any(not (output / f"{n}.png").is_file()
                                                     for n in range(1, count + 1))):
                    raise PolicyImportError("未能生成完整的协议页面，请核对原文档。")
                if not isinstance(text, str) or len(text) > 200000:
                    raise PolicyImportError("每份协议的正文请控制在 20 万字以内。")
                info = {"id": identifier, "name": name, "pages": count,
                        "text": text.strip() or "此协议包含图形页面，请使用支持 Word 排版的新版 JIMI 阅读。"}
                (output / "document.json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
                with self.lock:
                    self._check_draft(self.load(), kind, expected_value)
                    # Readers hold the same lock when opening an image. Never remove the
                    # last working copy before a complete replacement is ready.
                    previous = work / "previous"
                    if target.exists():
                        os.replace(target, previous)
                    try:
                        os.replace(output, target)
                    except OSError:
                        if previous.exists():
                            os.replace(previous, target)
                        raise
                    return self._attach(kind, expected_value, token, info)
        finally:
            self._render_slot.release()

    def _attach(self, kind, expected, token, info):
        store = self.load()
        self._check_draft(store, kind, expected)
        values = draft_values(store)
        if values[kind] != token:
            values[kind] = token
            store["draft"] = values
            self.save(store)
            self.prune(store)
        return {key: info[key] for key in ("id", "name", "pages")}

    # 发布接口同时需要两种表示。旧阅读器直接读 texts，支持排版的阅读器根据 documents
    # 中的标识和页数请求图片。损坏的文档引用必须报错，避免把内部标记当作协议正文展示。
    def materialize(self, values):
        texts, documents = dict(values), {}
        for key, value in values.items():
            identifier = document_id(value)
            if identifier:
                info = self._info(identifier)
                if not self._complete(info):
                    raise PolicyImportError("协议页面缺失，请重新导入 Word 文档后再发布。")
                texts[key] = info["text"]
                documents[key] = {name: info[name] for name in ("id", "name", "pages")}
            elif value.strip().startswith("[[jimi-word:"):
                raise PolicyImportError("Word 草稿标记无效，请重新导入文档或改用文字。")
        return texts, documents

    # 知道文档哈希不代表可以读取它。面向普通用户的图片路由只查当前发布记录，
    # 远控草稿预览经 open_draft_page 另行检查，不能把草稿列表合入此查询。
    def published_page(self, identifier, page):
        if not _ID.fullmatch(identifier) or not 1 <= page <= MAX_PAGES:
            return None
        published = self.load().get("published") or {}
        docs = published.get("word_documents") or {}
        if any(d["id"] == identifier and page <= d["pages"] for d in docs.values()):
            return self.folder / identifier / f"{page}.png"
        return None

    def open_draft_page(self, kind, identifier, page):
        """Pin an open file under the edit lock only if this is still the selected draft."""
        if kind not in KINDS or not _ID.fullmatch(identifier) or not 1 <= page <= MAX_PAGES:
            return None
        with self.lock:
            current = draft_values(self.load())[kind]
            if document_id(current) != identifier:
                return None
            total = self._info(identifier)["pages"]
            if page > total:
                return None
            return (self.folder / identifier / f"{page}.png").open("rb"), total

    def prune(self, store):
        """Called under the database lock after a successful draft or publication write."""
        # 仅编辑草稿时，用户仍在读旧的已发布版本。清理集合必须同时考虑两份引用，
        # 也要考虑用户协议与隐私政策恰好复用同一文档目录的情况。
        keep = {document_id(v) for v in draft_values(store).values()}
        published = store.get("published") or {}
        keep.update(doc["id"] for doc in (published.get("word_documents") or {}).values())
        try:
            for folder in self.folder.iterdir():
                if folder.is_symlink() or not folder.is_dir():
                    continue
                unused = _ID.fullmatch(folder.name) and folder.name not in keep
                abandoned = (folder.name.startswith(".import-")
                             and time.time() - folder.stat().st_mtime > 86400)
                if unused or abandoned:
                    shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            # The database transaction already succeeded. Retry cleanup after a future edit.
            pass
