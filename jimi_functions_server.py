"""Portable signed feature publication and the local server-console editor."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import queue
import re
import shutil
import tempfile
import threading
import zipfile

from jimi_functions_protocol import CATALOG_TYPE, inspect_package, validate_catalog
from jimi_update_protocol import canonical_json, verify_envelope

MAX_COVER_SIZE = 8 * 1024 * 1024
MAX_COVER_PIXELS = 16_000_000


# 图片完整解码后缩为 512 像素并重建 PNG，丢弃原图 EXIF 等附加元数据。
def _normalize_cover(raw):
    """Decode bounded raster input and discard metadata before publishing it."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    if not 0 < len(raw) <= MAX_COVER_SIZE:
        raise ValueError("功能封面请使用不超过 8 MB 的图片")
    try:
        with Image.open(io.BytesIO(raw)) as source:
            if source.format not in {"PNG", "JPEG", "WEBP", "GIF"}:
                raise ValueError("功能封面仅支持 PNG、JPG、WebP 或 GIF")
            if min(source.size) < 1 or source.width * source.height > MAX_COVER_PIXELS:
                raise ValueError("功能封面的像素不能超过 1600 万")
            source.seek(0)
            with ImageOps.exif_transpose(source) as oriented:
                oriented.thumbnail((512, 512), Image.Resampling.LANCZOS)
                with oriented.convert("RGBA") as rgba:
                    # A new image does not retain EXIF, comments or ICC profiles.
                    with Image.new("RGBA", rgba.size) as clean:
                        clean.paste(rgba)
                        output = io.BytesIO()
                        clean.save(output, format="PNG")
                        return output.getvalue()
    except (OSError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise ValueError("功能封面无法读取，请选择完整的图片文件") from exc


# 本地选择的封面必须是普通文件且有大小上限，读取后仍由解码层再次验证。
def _cover_bytes(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("请选择有效的功能封面图片")
    if not 0 < path.stat().st_size <= MAX_COVER_SIZE:
        raise ValueError("功能封面请使用不超过 8 MB 的图片")
    with path.open("rb") as stream:
        return _normalize_cover(stream.read(MAX_COVER_SIZE + 1))


# 在临时 ZIP 中换清单图标引用，使用不冲突的新文件名保留原工具资源。
def _embed_cover(archive_path, raw):
    """Replace only the manifest's icon reference; never overwrite tool assets."""
    fd, replacement = tempfile.mkstemp(prefix=".cover-pack-", suffix=".zip", dir=Path(archive_path).parent)
    try:
        os.close(fd)
        with zipfile.ZipFile(archive_path) as original:
            occupied = {member.filename.rstrip("/").casefold() for member in original.infolist()}
            stem = "jimi-cover-" + hashlib.sha256(raw).hexdigest()[:16]
            name, index = stem + ".png", 1
            while name.casefold() in occupied:
                name = f"{stem}-{index}.png"
                index += 1
            manifest = json.loads(original.read("function.json").decode("utf-8"))
            manifest["icon"] = name
            with zipfile.ZipFile(replacement, "w", zipfile.ZIP_DEFLATED) as output:
                for member in original.infolist():
                    if member.filename == "function.json":
                        continue
                    with original.open(member) as source, output.open(member, "w") as destination:
                        shutil.copyfileobj(source, destination, 65536)
                for filename, data in (("function.json", canonical_json(manifest)), (name, raw)):
                    member = zipfile.ZipInfo(filename)
                    member.compress_type = zipfile.ZIP_DEFLATED
                    output.writestr(member, data)
        inspect_package(replacement)
        os.replace(replacement, archive_path)
    finally:
        if os.path.exists(replacement):
            os.remove(replacement)


# 生成离线网页示例并先自检，原子替换用户选定的目标 ZIP，不触发 APK 构建。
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
        self.covers = self.root / "covers"
        self.catalog_file = self.root / "catalog.json"
        self.signer = signer
        self.lock = threading.RLock()
        self._legacy_catalog = None

    # 只在显式使用发布器时准备目录；关键目录与清单不得是符号链接。
    def _prepare(self):
        if (self.root.is_symlink() or self.packages.is_symlink() or self.covers.is_symlink()
                or self.catalog_file.is_symlink()):
            raise ValueError("功能目录不能使用文件链接")
        self.packages.mkdir(parents=True, exist_ok=True)
        self.covers.mkdir(parents=True, exist_ok=True)

    # 已有目录先验签再验结构，规范化前后不一致也拒绝，防止隐式改写签名含义。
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

    # 规范目录并签名后才写入，签名失败不覆盖当前有效目录。
    def _save(self, items):
        value = validate_catalog({"schema": 1, "type": CATALOG_TYPE, "items": items})
        envelope = self.signer._sign(value, self.signer._signing_key())
        self._write_signed(envelope)
        return envelope

    # 缺失目录时创建签名空目录，因此首次获取目录可能有本地写入。
    def catalog(self):
        with self.lock:
            self._prepare()
            return self._read() or self._save([])

    # 这个参数表示客户端能否识别新的权限声明，不表示用户已经同意授权。旧端只收到兼容子集，
    # 过滤后必须重新签名。缓存与原目录签名绑定，避免每次旧端打开列表都重新签一次。
    def catalog_for_client(self, *, personalization):
        """An old client rejects the entire signed catalogue on one unknown permission."""
        with self.lock:
            envelope = self.catalog()
            if personalization:
                return envelope
            payload = envelope["payload"]
            compatible = [row for row in payload["items"] if "personalization.read" not in row["permissions"]]
            if len(compatible) == len(payload["items"]):
                return envelope
            if self._legacy_catalog is None or self._legacy_catalog[0] != envelope["signature"]:
                signed = self.signer._sign(dict(payload, items=compatible), self.signer._signing_key())
                self._legacy_catalog = envelope["signature"], signed
            return self._legacy_catalog[1]

    # 复制为私有临时包后校验、处理封面并签名；先保存产物再切换目录引用。
    # 失败仅清理本次未被旧目录引用的产物，成功后才回收被替代的旧包。
    def publish(self, archive, cover=None):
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
                cover_data = _cover_bytes(cover) if cover is not None else None
                # 外部封面会改写包里的资源，因此之前算出的大小和摘要均已失效。这里重新检查最终 ZIP
                # 并按最终字节计量，确保下发清单中的 sha256 与手机实际下载内容一致。
                if cover_data is not None:
                    _embed_cover(temporary, cover_data)
                    info = inspect_package(temporary)
                    total, digest = 0, hashlib.sha256()
                    with open(temporary, "rb") as stream:
                        while chunk := stream.read(65536):
                            total += len(chunk)
                            digest.update(chunk)
                elif info["icon"]:
                    # Legacy packages remain valid even if their optional icon is
                    # unreadable. A good bundled icon can still preview in the library.
                    try:
                        with zipfile.ZipFile(temporary) as package:
                            with package.open(info["icon"]) as stream:
                                cover_data = _normalize_cover(stream.read(MAX_COVER_SIZE + 1))
                    except (OSError, ValueError):
                        pass
                sha = digest.hexdigest()
                current = self._read()
                items = current["payload"]["items"] if current else []
                # 功能 ID 决定替换哪一条目录记录，摘要决定资源的下载地址。相同 ID 发布新版时，
                # 先让新包、封面和目录可用，再按新目录的全量引用清除旧文件。
                replacement = dict(info, sha256=sha, size=total, url=f"/api/functions/package/{sha}")
                updated = [replacement if item["id"] == info["id"] else item for item in items]
                if not any(item["id"] == info["id"] for item in items):
                    updated.append(replacement)
                # Signing failure leaves the current catalog and its artifacts usable.
                envelope = self.signer._sign(validate_catalog({"schema": 1, "type": CATALOG_TYPE, "items": updated}),
                                             self.signer._signing_key())
                destination = self.packages / (sha + ".zip")
                cover_destination = self.covers / (sha + ".png")
                if destination.is_symlink() or cover_destination.is_symlink():
                    raise ValueError("功能资源不能使用文件链接")
                try:
                    os.replace(temporary, destination)
                    if cover_data is not None:
                        self._write_cover(sha, cover_data)
                    self._write_signed(envelope)
                except Exception:
                    # Failed publication must not leave a second unreferenced
                    # package/cover on disk, nor delete the currently served one.
                    if not any(item["sha256"] == sha for item in items):
                        for candidate in (destination, cover_destination):
                            try:
                                if not candidate.is_symlink():
                                    candidate.unlink(missing_ok=True)
                            except OSError:
                                pass
                    raise
                self._discard_old(items, updated)
                return replacement
            finally:
                if os.path.exists(temporary):
                    os.remove(temporary)

    # 封面以同目录临时文件原子替换，下载时不会读到写了一半的图片。
    def _write_cover(self, digest, data):
        fd, temporary = tempfile.mkstemp(prefix=".cover-", suffix=".tmp", dir=self.covers)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.covers / (digest + ".png"))
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)

    # 规范 JSON 字节落盘并 fsync 后替换目录，签名与负载保持同一版本。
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

    # 只清理旧目录列出且新目录不再引用的摘要文件；下载占用导致的删除失败允许保留。
    def _discard_old(self, previous, current):
        keep = {item["sha256"] for item in current}
        for item in previous:
            if item["sha256"] not in keep:
                for directory, suffix in ((self.packages, ".zip"), (self.covers, ".png")):
                    candidate = directory / (item["sha256"] + suffix)
                    try:
                        if not candidate.is_symlink():
                            candidate.unlink(missing_ok=True)
                    except OSError:
                        pass  # Windows may still be serving an already-open download.

    # 先发布不含该功能的新目录，再尝试清理旧包；已下载到手机的离线副本不会被远程删除。
    def unpublish(self, identifier):
        with self.lock:
            self._prepare()
            old = self.catalog()["payload"]["items"]
            remaining = [item for item in old if item["id"] != identifier]
            if len(old) == len(remaining):
                raise ValueError("该功能已经下架")
            self._save(remaining)
            self._discard_old(old, remaining)

    # 摘要格式、当前目录成员和本地路径三重检查，不能按任意路径下载文件。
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

    # 封面必须属于当前可下载功能，且仍满足目录和体积边界。
    def cover(self, digest):
        with self.lock:
            if self.artifact(digest) is None:
                return None
            path = self.covers / (digest + ".png")
            if (path.is_symlink() or not path.is_file() or path.resolve().parent != self.covers.resolve()
                    or not 0 < path.stat().st_size <= MAX_COVER_SIZE):
                return None
            return path


# 只暴露签名目录与产物下载；发布操作由本地或独立管理入口发起。
def install_function_routes(app, publisher):
    from flask import jsonify, request, send_file

    @app.get("/api/functions/catalog")
    def function_catalog():
        try:
            catalog = publisher.catalog_for_client(personalization=request.args.get("personalization") == "1")
            response = jsonify(status="success", catalog=catalog)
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

    @app.get("/api/functions/cover/<digest>")
    def function_cover(digest):
        try:
            path = publisher.cover(digest)
            if path is None:
                return jsonify(status="error", msg="功能封面不存在"), 404
            response = send_file(path, mimetype="image/png", conditional=True, max_age=86400)
            response.headers["X-Content-Type-Options"] = "nosniff"
            return response
        except (ValueError, OSError, TypeError, KeyError):
            return jsonify(status="error", msg="功能封面暂时无法读取"), 503


# 耗时文件和签名处理在线程里执行，队列结果由 Tk 主线程轮询后更新控件。
def build_functions_tab(parent, publisher):
    """All filesystem/signature work runs off Tk; widget updates stay on Tk."""
    import customtkinter as ctk
    from tkinter import filedialog, messagebox

    info = ctk.CTkLabel(parent, text="选择功能 ZIP 和封面图发布，手机用户可在功能管理里下载。", wraplength=700)
    info.pack(padx=18, pady=(18, 8))
    status = ctk.CTkLabel(parent, text="")
    status.pack(pady=4)
    actions = ctk.CTkFrame(parent, fg_color="transparent")
    actions.pack(fill="x", padx=18, pady=8)
    listing = ctk.CTkScrollableFrame(parent)
    listing.pack(fill="both", expand=True, padx=18, pady=(4, 18))
    busy, closed = False, False
    completed = queue.SimpleQueue()

    # busy 阻止重复提交；后台只传数据与错误文字，不直接修改 Tk 控件。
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
            cover = filedialog.askopenfilename(parent=parent, title="选择功能封面（不超过 8 MB）",
                filetypes=[("封面图片", "*.png *.jpg *.jpeg *.webp *.gif")])
            if cover:
                work(lambda: publisher.publish(path, cover=cover))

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

    # 取工作结果后才重建列表；窗口销毁标记阻止继续安排下一轮轮询。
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

    # 只响应本页自身的销毁事件，子控件重建不会误关闭整页轮询。
    def dispose(event):
        nonlocal closed
        if event.widget is parent:
            closed = True
    parent.bind("<Destroy>", dispose, add="+")
    work(lambda: None)
    parent.after(100, poll)
