"""Portable signed feature publication and the local server-console editor."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import queue
import re
import tempfile
import threading
import zipfile

from jimi_functions_protocol import CATALOG_TYPE, inspect_package, validate_catalog
from jimi_update_protocol import canonical_json, verify_envelope


def create_example_package(destination):
    """An administrator-selected, ready-to-publish offline example, not an APK asset."""
    destination = Path(destination)
    manifest = {"id": "counter", "name": "计数器", "version": "1.0.0", "entry": "index.html",
                "description": "可离线使用的计数器，验证功能下载与打开。"}
    page = '''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>计数器</title>
<style>html{color-scheme:light dark}body{font:18px system-ui;text-align:center;padding:12vh 20px}
h1{font-size:26px}output{display:block;font-size:80px;margin:32px}button{font:inherit;border:0;
padding:16px 24px;border-radius:24px;margin:8px;background:#2563eb;color:white}</style>
<h1>计数器</h1><output id="value" aria-live="polite">0</output>
<button id="minus" aria-label="减一">−</button><button id="plus" aria-label="加一">＋</button>
<p><button id="reset">归零</button></p><script>
let count=0;const value=document.getElementById('value');
document.getElementById('minus').onclick=()=>value.textContent=--count;
document.getElementById('plus').onclick=()=>value.textContent=++count;
document.getElementById('reset').onclick=()=>{count=0;value.textContent=count};
</script></html>'''
    fd, temporary = tempfile.mkstemp(prefix=".example-", suffix=".zip", dir=destination.parent)
    try:
        os.close(fd)
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("function.json", json.dumps(manifest, ensure_ascii=False))
            archive.writestr("index.html", page)
        inspect_package(temporary)
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)


class FunctionPublisher:
    def __init__(self, root, signer):
        self.root = Path(root).absolute()
        self.packages = self.root / "packages"
        self.catalog_file = self.root / "catalog.json"
        self.signer = signer
        self.lock = threading.RLock()

    def _prepare(self):
        if self.root.is_symlink() or self.packages.is_symlink() or self.catalog_file.is_symlink():
            raise ValueError("功能目录不能使用文件链接")
        self.packages.mkdir(parents=True, exist_ok=True)

    def _read(self):
        if not self.catalog_file.exists():
            return None
        if self.catalog_file.stat().st_size > 256 * 1024:
            raise ValueError("功能目录文件过大")
        with self.catalog_file.open(encoding="utf-8") as stream:
            envelope = json.load(stream)
        payload = validate_catalog(verify_envelope(envelope, self.signer._trust()))
        # Do not silently normalize a signed manifest into a different publication.
        if payload != envelope["payload"]:
            raise ValueError("功能目录字段无效")
        return envelope

    def _save(self, items):
        value = validate_catalog({"schema": 1, "type": CATALOG_TYPE, "items": items})
        envelope = self.signer._sign(value, self.signer._signing_key())
        self._write_signed(envelope)
        return envelope

    def catalog(self):
        with self.lock:
            self._prepare()
            return self._read() or self._save([])

    def publish(self, archive):
        # Copy first, so a ZIP being modified by another application cannot be
        # validated as one set of bytes then published as another.
        from jimi_functions_protocol import MAX_PACKAGE_SIZE
        with self.lock:
            self._prepare()
            source = Path(archive)
            if source.is_symlink() or not 0 < source.stat().st_size <= MAX_PACKAGE_SIZE:
                raise ValueError("请选择不超过 16 MB 的功能 ZIP")
            fd, temporary = tempfile.mkstemp(prefix=".feature-", suffix=".zip", dir=self.packages)
            try:
                total, digest = 0, hashlib.sha256()
                with os.fdopen(fd, "wb") as output, source.open("rb") as input_stream:
                    while chunk := input_stream.read(65536):
                        total += len(chunk)
                        if total > MAX_PACKAGE_SIZE:
                            raise ValueError("功能包超过 16 MB")
                        output.write(chunk)
                        digest.update(chunk)
                    output.flush()
                    os.fsync(output.fileno())
                info = inspect_package(temporary)
                sha = digest.hexdigest()
                current = self._read()
                items = current["payload"]["items"] if current else []
                replacement = dict(info, sha256=sha, size=total, url=f"/api/functions/package/{sha}")
                updated = [replacement if item["id"] == info["id"] else item for item in items]
                if not any(item["id"] == info["id"] for item in items):
                    updated.append(replacement)
                # Signing failure leaves the current catalog and its artifacts usable.
                envelope = self.signer._sign(validate_catalog({"schema": 1, "type": CATALOG_TYPE, "items": updated}),
                                             self.signer._signing_key())
                destination = self.packages / (sha + ".zip")
                if destination.is_symlink():
                    raise ValueError("功能资源不能使用文件链接")
                os.replace(temporary, destination)
                self._write_signed(envelope)
                self._discard_old(items, updated)
                return replacement
            finally:
                if os.path.exists(temporary):
                    os.remove(temporary)

    def _write_signed(self, envelope):
        fd, temporary = tempfile.mkstemp(prefix=".catalog-", suffix=".tmp", dir=self.root)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(canonical_json(envelope))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.catalog_file)
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)

    def _discard_old(self, previous, current):
        keep = {item["sha256"] for item in current}
        for item in previous:
            if item["sha256"] not in keep:
                candidate = self.packages / (item["sha256"] + ".zip")
                try:
                    if not candidate.is_symlink():
                        candidate.unlink(missing_ok=True)
                except OSError:
                    pass  # Windows may still be serving an already-open download.

    def unpublish(self, identifier):
        with self.lock:
            self._prepare()
            old = self.catalog()["payload"]["items"]
            remaining = [item for item in old if item["id"] != identifier]
            if len(old) == len(remaining):
                raise ValueError("该功能已经下架")
            self._save(remaining)
            self._discard_old(old, remaining)

    def artifact(self, digest):
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            return None
        with self.lock:
            self._prepare()
            if not any(item["sha256"] == digest for item in self.catalog()["payload"]["items"]):
                return None
            path = self.packages / (digest + ".zip")
            if path.is_symlink() or not path.is_file() or path.resolve().parent != self.packages.resolve():
                return None
            return path


def install_function_routes(app, publisher):
    from flask import jsonify, send_file

    @app.get("/api/functions/catalog")
    def function_catalog():
        try:
            response = jsonify(status="success", catalog=publisher.catalog())
        except (ValueError, OSError, TypeError, KeyError):
            response = jsonify(status="error", msg="功能库暂时无法读取，请稍后再试")
            response.status_code = 503
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/functions/package/<digest>")
    def function_package(digest):
        try:
            path = publisher.artifact(digest)
            if path is None:
                return jsonify(status="error", msg="功能已更新或下架，请刷新功能列表"), 404
            response = send_file(path, mimetype="application/zip", as_attachment=True,
                                 download_name=digest + ".zip", conditional=True, max_age=86400)
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response
        except (ValueError, OSError, TypeError, KeyError):
            return jsonify(status="error", msg="功能包暂时无法下载"), 503


def build_functions_tab(parent, publisher):
    """All filesystem/signature work runs off Tk; widget updates stay on Tk."""
    import customtkinter as ctk
    from tkinter import filedialog, messagebox

    info = ctk.CTkLabel(parent, text="发布功能 ZIP，手机用户可在功能管理里选择下载。", wraplength=700)
    info.pack(padx=18, pady=(18, 8))
    status = ctk.CTkLabel(parent, text="")
    status.pack(pady=4)
    actions = ctk.CTkFrame(parent, fg_color="transparent")
    actions.pack(fill="x", padx=18, pady=8)
    listing = ctk.CTkScrollableFrame(parent)
    listing.pack(fill="both", expand=True, padx=18, pady=(4, 18))
    busy, closed = False, False
    completed = queue.SimpleQueue()

    def work(operation):
        nonlocal busy
        if busy or closed:
            return
        busy = True
        upload.configure(state="disabled")
        status.configure(text="正在处理…")

        def background():
            try:
                operation()
                completed.put((publisher.catalog()["payload"]["items"], None))
            except Exception as exc:
                completed.put((None, str(exc)))
        threading.Thread(target=background, name="jimi-function-publication", daemon=True).start()

    def remove(item):
        if not busy and messagebox.askyesno("下架功能", f"是否下架「{item['name']}」？已下载的功能仍可离线使用。", parent=parent):
            work(lambda: publisher.unpublish(item["id"]))

    def choose():
        if busy:
            return
        path = filedialog.askopenfilename(parent=parent, title="选择功能 ZIP", filetypes=[("功能包", "*.zip")])
        if path:
            work(lambda: publisher.publish(path))

    def example():
        if busy:
            return
        path = filedialog.asksaveasfilename(parent=parent, title="保存示例功能包",
            initialdir=str(publisher.root.parent), initialfile="counter.zip", defaultextension=".zip",
            filetypes=[("功能包", "*.zip")])
        if path:
            work(lambda: create_example_package(path))

    upload = ctk.CTkButton(actions, text="上传 / 更新功能", command=choose)
    upload.pack(side="left")
    ctk.CTkButton(actions, text="创建示例功能包", command=example).pack(side="left", padx=8)
    ctk.CTkButton(actions, text="刷新列表", command=lambda: work(lambda: None)).pack(side="right")

    def poll():
        nonlocal busy
        if closed:
            return
        try:
            rows, error = completed.get_nowait()
        except queue.Empty:
            pass
        else:
            busy = False
            upload.configure(state="normal")
            status.configure(text=error or "已完成")
            if error is None:
                for child in listing.winfo_children():
                    child.destroy()
                if not rows:
                    ctk.CTkLabel(listing, text="暂无已发布功能").pack(pady=20)
                for item in rows:
                    row = ctk.CTkFrame(listing)
                    row.pack(fill="x", pady=4)
                    ctk.CTkLabel(row, text=f"{item['name']}  ·  {item['version']}  ·  {item['size']/1024:.1f} KB").pack(side="left", padx=12, pady=10)
                    ctk.CTkButton(row, text="下架", width=70, command=lambda item=item: remove(item)).pack(side="right", padx=10)
        parent.after(100, poll)

    def dispose(event):
        nonlocal closed
        if event.widget is parent:
            closed = True
    parent.bind("<Destroy>", dispose, add="+")
    work(lambda: None)
    parent.after(100, poll)
