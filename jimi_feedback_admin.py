"""Local feedback inbox for the server console."""
import base64
import io
import sqlite3
import time
from tkinter import messagebox

import customtkinter as ctk
from PIL import Image


TYPES = {"ui": "软件UI相关", "performance": "软件流畅度相关", "bug": "软件bug相关"}
PAGE_SIZE = 20


def _stamp(value):
    return time.strftime("%m-%d %H:%M", time.localtime(value)) if value else ""


# 两列分别展示新反馈和待处理反馈；分页和刷新复用同一服务，不复制数据库。
def open_window(root, service):
    top = ctk.CTkToplevel(root)
    top.title("意见与反馈")
    top.geometry("880x560")
    top.minsize(660, 420)
    top.transient(root)
    lanes = {}
    timer = None
    status = ctk.CTkLabel(top, text="", anchor="w")
    status.pack(side="bottom", fill="x", padx=18, pady=6)
    columns = ctk.CTkFrame(top, fg_color="transparent")
    columns.pack(fill="both", expand=True, padx=12, pady=12)
    columns.grid_columnconfigure((0, 1), weight=1, uniform="lane")
    columns.grid_rowconfigure(0, weight=1)

    # 仅当摘要列表改变时重建按钮，周期刷新不反复解码照片。
    def refresh():
        for state, lane in lanes.items():
            try:
                # 两列独立分页，每列多读一条用于判断下一页是否可点。受理、解决或远控操作可能让
                # 当前页变空，此时只将这一列退回第一页，保留另一列的位置。
                batch = service.admin_list(state, offset=lane["offset"], limit=PAGE_SIZE + 1)
                if lane["offset"] and not batch:
                    lane["offset"] = 0
                    batch = service.admin_list(state, offset=0, limit=PAGE_SIZE + 1)
            except (OSError, ValueError, sqlite3.Error) as exc:
                status.configure(text=f"反馈列表暂未同步：{exc}")
                return
            rows = batch[:PAGE_SIZE]
            lane["prev"].configure(state="normal" if lane["offset"] else "disabled")
            lane["next"].configure(state="normal" if len(batch) > PAGE_SIZE else "disabled")
            lane["page"].configure(text=f"第 {lane['offset'] // PAGE_SIZE + 1} 页")
            # 列表刷新发生在主线程。先比较摘要行再重建对应列，避免定时刷新反复销毁同样的按钮。
            # 新增展示字段时需保证 admin_list 返回相应值，否则变化无法反映在比较结果中。
            if lane["rows"] == rows:
                continue
            lane["rows"] = rows
            body = lane["body"]
            for control in body.winfo_children():
                control.destroy()
            for item in rows:
                label = (f"{TYPES.get(item['category'], '意见与反馈')}\n"
                         f"{item['phone']}  ·  {_stamp(item.get('created_at'))}")
                ctk.CTkButton(body, text=label, height=54, anchor="w",
                              command=lambda key=item["id"]: open_detail(key)).pack(fill="x", pady=3)
            if not rows:
                ctk.CTkLabel(body, text="暂无反馈").pack(pady=24)
        status.configure(text="点击一条反馈查看完整内容")

    def turn(state, step):
        lanes[state]["offset"] = max(0, lanes[state]["offset"] + PAGE_SIZE * step)
        refresh()

    # 点击后才取完整详情；界面处理结果通过服务状态迁移提交。
    def open_detail(identifier):
        try:
            item = service.admin_detail(identifier)
        except (OSError, ValueError, sqlite3.Error) as exc:
            messagebox.showerror("无法读取反馈", str(exc), parent=top)
            return
        detail = ctk.CTkToplevel(top)
        detail.title("反馈详情")
        detail.geometry("600x570")
        detail.transient(top)
        head = ctk.CTkFrame(detail, fg_color="transparent")
        head.pack(fill="x", padx=16, pady=12)
        ctk.CTkLabel(head, text=TYPES.get(item["category"], "意见与反馈"),
                     font=("Microsoft YaHei", 19, "bold")).pack(side="left")
        ctk.CTkButton(head, text="关闭", width=66, command=detail.destroy).pack(side="right")
        ctk.CTkLabel(detail, text=f"{item['phone']}  ·  {_stamp(item.get('created_at'))}",
                     anchor="w").pack(fill="x", padx=16)
        body = ctk.CTkTextbox(detail, height=130, wrap="word")
        body.pack(fill="both", expand=True, padx=16, pady=6)
        body.insert("end", item["content"])
        body.configure(state="disabled")
        media = ctk.CTkFrame(detail, fg_color="transparent")
        media.pack(fill="x", padx=16, pady=6)
        for index, image in enumerate(item.get("images", [])):
            ctk.CTkButton(media, text=f"查看图片 {index + 1}", width=86,
                          command=lambda data=image: _picture(detail, data)).pack(side="left", padx=2)
        if item["category"] == "bug":
            def copy_log():
                text = item.get("diagnostics") or ""
                if text:
                    detail.clipboard_clear()
                    detail.clipboard_append(text)
                    copy_button.configure(text="已复制日志")
            copy_button = ctk.CTkButton(media, text="复制日志", width=100, command=copy_log,
                                       state="normal" if item.get("diagnostics") else "disabled")
            copy_button.pack(side="right")

        editor = None
        if item["status"] == "pending":
            ctk.CTkLabel(detail, text="处理说明（用户可见）", anchor="w").pack(fill="x", padx=16)
            editor = ctk.CTkTextbox(detail, height=75, wrap="word")
            editor.pack(fill="x", padx=16, pady=(0, 8))

        # 受理与解决依赖后端预期状态检查；旧窗口提交冲突时刷新列表。
        def apply():
            try:
                if item["status"] == "new":
                    service.accept(identifier)
                else:
                    reply = editor.get("1.0", "end").strip()
                    if not reply:
                        messagebox.showwarning("请填写处理说明", "请向用户说明处理结果。", parent=detail)
                        editor.focus_set()
                        return
                    service.resolve(identifier, reply)
            except (OSError, ValueError, sqlite3.Error) as exc:
                messagebox.showerror("操作未完成", str(exc), parent=detail)
                refresh()
                return
            detail.destroy()
            refresh()

        if item["status"] in {"new", "pending"}:
            ctk.CTkButton(detail, text="受理" if item["status"] == "new" else "已解决",
                          command=apply).pack(padx=16, pady=(2, 12), anchor="e")
        elif item.get("resolution"):
            ctk.CTkLabel(detail, text=item["resolution"], wraplength=540).pack(padx=16, pady=8)

    for col, (state, title) in enumerate((("new", "新反馈"), ("pending", "待处理反馈"))):
        box = ctk.CTkFrame(columns)
        box.grid(row=0, column=col, sticky="nsew", padx=4)
        ctk.CTkLabel(box, text=title, font=("Microsoft YaHei", 20, "bold")).pack(pady=8)
        footer = ctk.CTkFrame(box, fg_color="transparent")
        footer.pack(fill="x", side="bottom", padx=6, pady=4)
        prev = ctk.CTkButton(footer, text="上一页", width=62, command=lambda s=state: turn(s, -1))
        prev.pack(side="left")
        nxt = ctk.CTkButton(footer, text="下一页", width=62, command=lambda s=state: turn(s, 1))
        nxt.pack(side="right")
        page = ctk.CTkLabel(footer, text="")
        page.pack()
        cards = ctk.CTkScrollableFrame(box, fg_color="transparent")
        cards.pack(fill="both", expand=True, padx=6)
        lanes[state] = dict(offset=0, body=cards, rows=None, prev=prev, next=nxt, page=page)

    # 由 Tk after 驱动单条刷新链，避免为每个列表行创建定时线程。
    def tick():
        nonlocal timer
        refresh()
        timer = top.after(2500, tick)

    # 关闭窗口前取消下一次刷新，防止销毁控件后继续访问。
    def close():
        if timer is not None:
            top.after_cancel(timer)
        top.destroy()

    top.protocol("WM_DELETE_WINDOW", close)
    tick()


# 图片解码和缩略图只在本地详情窗口进行，显示尺寸受屏幕范围限制。
def _picture(parent, data):
    try:
        with Image.open(io.BytesIO(base64.b64decode(data, validate=True))) as image:
            image.thumbnail((min(920, parent.winfo_screenwidth() - 60),
                             min(700, parent.winfo_screenheight() - 120)))
            display = image.convert("RGBA")
    except (OSError, ValueError, Image.DecompressionBombError):
        messagebox.showerror("图片无法显示", "该附件不是受支持的照片。", parent=parent)
        return
    viewer = ctk.CTkToplevel(parent)
    viewer.title("反馈图片")
    viewer.transient(parent)
    native = ctk.CTkImage(light_image=display, dark_image=display, size=display.size)
    ctk.CTkLabel(viewer, text="", image=native).pack(padx=6, pady=6)
