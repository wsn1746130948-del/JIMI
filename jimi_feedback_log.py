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


def capture_flet_errors(ui):
    logger = logging.getLogger("flet")
    for handler in tuple(logger.handlers):
        if isinstance(handler, _FletErrorLog):
            logger.removeHandler(handler)
            handler.close()
    logger.addHandler(_FletErrorLog(ui))
