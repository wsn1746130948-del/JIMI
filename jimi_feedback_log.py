# 按账号隔离、数量和时间均有限制的本地诊断摘要。
# 日志只记录错误类别与源码位置；反馈提交成功后按游标确认删除，不把密码、请求参数或异常原文写入日志。

"""Small, account-scoped mobile diagnostic log for bug reports."""
from contextlib import contextmanager
import logging
import re
import sqlite3
import time
import weakref
from datetime import datetime, timezone
from pathlib import Path


class FeedbackLog:
    def __init__(self, root, scope, version):
        self.path = Path(root) / "feedback-diagnostics.sqlite3"
        self.scope = scope
        self.version = version

    @contextmanager
    def _connection(self):
        db = None
        try:
            db = sqlite3.connect(self.path, timeout=2)
            db.execute("PRAGMA secure_delete=ON")
            db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                       "scope TEXT NOT NULL, at REAL NOT NULL, info TEXT NOT NULL)")
            with db:
                yield db
        except sqlite3.Error as exc:
            raise OSError("本机诊断日志暂不可用") from exc
        finally:
            if db is not None:
                db.close()

    def _append(self, info):
        # 写入与裁剪在同一 SQLite 事务中完成；诊断失败不得打断正常使用。
        now = time.time()
        try:
            with self._connection() as db:
                db.execute("INSERT INTO events(scope,at,info) VALUES (?,?,?)",
                           (self.scope, now, info[:420]))
                db.execute("DELETE FROM events WHERE id IN (SELECT id FROM events WHERE scope=? "
                           "ORDER BY id DESC LIMIT -1 OFFSET 96)", (self.scope,))
                db.execute("DELETE FROM events WHERE at < ? OR id IN "
                           "(SELECT id FROM events ORDER BY id DESC LIMIT -1 OFFSET 400)",
                           (now - 48 * 3600,))
        except OSError:
            pass  # A diagnostic write cannot interrupt normal app use.

    def started(self, style):
        self._append(f"app_started version={self.version} theme={self._symbol(style)}")

    @staticmethod
    def _symbol(value):
        return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]{0,63}", value) else "unknown"

    def error(self, operation, exc):
        # Source locations and exception classes diagnose failures without
        # copying request arguments, error messages, source lines or locals.
        # 只遍历项目堆栈的文件名、函数名和行号；不读取局部变量、源码行或异常正文。
        frames = []
        trace = exc.__traceback__
        while trace:
            code = trace.tb_frame.f_code
            name = Path(code.co_filename).stem
            if name == "jimitalk_phone" or re.fullmatch(r"jimi_[a-z_]+", name):
                frames.append(f"{name}.{self._symbol(code.co_name)}:{trace.tb_lineno}")
            trace = trace.tb_next
        self._append(" ".join([self._symbol(operation), self._symbol(type(exc).__name__), *frames[-5:]]))

    def page_error(self, data):
        # Flutter may include arbitrary field contents in its error text.
        # Keep only known error categories for a renderer event.
        text = str(data or "")[:4096]
        kind = next((kind for kind in ("RenderFlex", "LayoutBuilder", "FlutterError",
                    "PlatformException", "StateError", "AssertionError") if kind in text), "render_error")
        self._append("page_error " + kind)

    def snapshot(self):
        # 界面提交成功之前不能删除日志。这里先按时间倒序截取有限条数，
        # 再按发生顺序拼成诊断文本，方便从第一次异常开始追踪后续连锁错误。
        # 导出最近摘要及最大 ID；提交期间出现的新日志应由 acknowledge 的游标边界保留。
        if not self.path.is_file():
            return 0, ""
        with self._connection() as db:
            rows = db.execute("SELECT id,at,info FROM events WHERE scope=? AND at>=? "
                              "ORDER BY id DESC LIMIT 96", (self.scope, time.time() - 48 * 3600)).fetchall()
        if not rows:
            return 0, ""
        return rows[0][0], "\n".join(
            datetime.fromtimestamp(at, timezone.utc).isoformat(timespec="seconds") + " " + info
            for _, at, info in reversed(rows))

    def acknowledge(self, cursor):
        # 仅删除当前账号中已被服务器确认的旧记录，避免跨账号清除或丢失新错误。
        if not cursor or not self.path.is_file():
            return
        with self._connection() as db:
            db.execute("DELETE FROM events WHERE scope=? AND id<=?", (self.scope, cursor))


class _FletErrorLog(logging.Handler):
    def __init__(self, ui):
        super().__init__(logging.ERROR)
        self.ui = weakref.ref(ui)

    def emit(self, record):
        ui = self.ui()
        if ui is not None and ui.phone and record.exc_info and record.exc_info[1]:
            ui._feedback_log.error("flet_callback", record.exc_info[1])


def _flet_debug_summary(record):
    """Flet's unformatted records can contain the full invoke, response, or UI patch."""
    if record.levelno != logging.DEBUG:
        return True
    if record.name == "flet_object_patch":
        # Per-field diffs include typed text. Keep counts, drop field-by-field dumps.
        return record.msg in ("\npatch removed_controls (%s):", "\npatch added_controls: (%s)")
    if record.name == "flet_transport":
        direction = "incoming" if record.msg == "_on_message: %s %s" else "outgoing"
        record.msg, record.args = "Flet %s frame [payload omitted]", (direction,)
    return True


def capture_flet_errors(ui):
    # 替换同类旧日志处理器，弱引用当前 UI，避免重建页面后重复记录并长期持有旧对象。
    logger = logging.getLogger("flet")
    for name in ("flet_transport", "flet_object_patch"):
        logging.getLogger(name).addFilter(_flet_debug_summary)
    for handler in tuple(logger.handlers):
        if isinstance(handler, _FletErrorLog):
            logger.removeHandler(handler)
            handler.close()
    logger.addHandler(_FletErrorLog(ui))
