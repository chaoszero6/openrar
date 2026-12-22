"""Application start-up: main window, Explorer context-menu entry points, CLI with progress UI."""
from __future__ import annotations

import os
import sys
import time

from PySide6.QtCore import QByteArray, QDir, QLockFile, QObject, Signal
from PySide6.QtGui import QIcon
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from .. import APP_NAME
from . import theme
from .settings import Settings, resource

_settings: Settings | None = None


def settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def _app() -> QApplication:
    app = QApplication.instance()
    if app is None:
        from ..platform import current
        current().startup()
        app = QApplication(sys.argv[:1])
        app.setApplicationName(APP_NAME)
        app.setOrganizationName(APP_NAME)
        app.setWindowIcon(QIcon(resource("icon.ico")))
        theme.apply(app, settings()["theme"])
        from .launch import sanitize_process_environment
        sanitize_process_environment()     # programs we start must not inherit the bundled Qt
    return app


# --------------------------------------------------------------------------- Explorer multi-select collection
_ACK = b"OK"


class Collector(QObject):
    """Explorer starts one process per selected file. One of them becomes the collector; the others hand over
    their file and exit.

    A lock file decides who collects: "nobody is listening, so I will" is not atomic, and Windows lets
    several processes listen on the same pipe name. A process only exits once the collector has confirmed
    receipt; otherwise it tries again, becoming the next collector if the previous one has finished.

    Processes can start seconds apart on a slow or busy PC (virus scanners check each one), so no fixed waiting
    time is enough. The collector keeps listening while its window is open, until finish() is called."""

    arrived = Signal(list)

    def __init__(self, name: str, items: list[str], lock: QLockFile):
        super().__init__()
        self._items = dict.fromkeys(items)       # ordered, without duplicates
        self._lock = lock
        self._last = time.monotonic()
        self._server = QLocalServer(self)
        QLocalServer.removeServer(name)          # leftover socket of a crashed collector (Unix)
        self._server.newConnection.connect(self._receive)
        self._server.listen(name)

    @classmethod
    def start(cls, kind: str, items: list[str], quiet_ms: int = 1000, give_up_ms: int = 20000):
        """Returns the collector, or None when another process has taken over our files."""
        name = f"OpenRAR-{kind}-{os.environ.get('USERNAME') or os.environ.get('USER') or 'user'}"
        lock = QLockFile(os.path.join(QDir.tempPath(), name + ".lock"))
        lock.setStaleLockTime(0)          # only a dead owner makes the lock stale, not its age
        deadline = time.monotonic() + give_up_ms / 1000
        while not lock.tryLock(0):
            if _hand_over(name, items):
                return None
            if time.monotonic() > deadline:      # a second window is better than silently dropping files
                return cls(f"{name}-{os.getpid()}", items, None)
            time.sleep(0.05)
        c = cls(name, items, lock)
        c.wait_quiet(quiet_ms)
        return c

    @property
    def items(self) -> list[str]:
        return list(self._items)

    def wait_quiet(self, quiet_ms: int):
        """Collect until no file has arrived for `quiet_ms`."""
        while (left := self._last + quiet_ms / 1000 - time.monotonic()) > 0:
            if not self._server.isListening():
                return
            self._server.waitForNewConnection(max(1, int(left * 1000)))
            self._receive()

    def _receive(self):
        while self._server.hasPendingConnections():
            conn = self._server.nextPendingConnection()
            data = bytes(conn.readAll())
            while not data.endswith(b"\0") and conn.waitForReadyRead(2000):
                data += bytes(conn.readAll())
            if data.endswith(b"\0"):
                new = [x for x in data[:-1].decode("utf-8").split("\n") if x and x not in self._items]
                self._items.update(dict.fromkeys(new))
                conn.write(QByteArray(_ACK))
                conn.flush()
                conn.waitForDisconnected(1000)   # closing first could discard the reply on Windows
                self._last = time.monotonic()    # more may still be coming
                if new:
                    self.arrived.emit(new)
            conn.close()

    def finish(self, quiet_ms: int = 0):
        """Stop listening. A process that comes later becomes the next collector."""
        self.wait_quiet(quiet_ms)
        self._receive()
        self._server.close()
        if self._lock:
            self._lock.unlock()
            self._lock = None


def _collect(kind: str, items: list[str], quiet_ms: int = 1000, give_up_ms: int = 20000) -> list[str] | None:
    c = Collector.start(kind, items, quiet_ms, give_up_ms)
    if c is None:
        return None
    c.finish()
    return c.items


def _in_rounds(c: Collector, work) -> int:
    """Commands without a window: run `work` on the collected files, then again on those that arrived meanwhile."""
    done: set[str] = set()
    code = 0
    while todo := [i for i in c.items if i not in done]:
        done.update(todo)
        code = work(todo) or code
        c.wait_quiet(300)
        c._receive()
    c.finish()
    return code


def _hand_over(name: str, items: list[str]) -> bool:
    """Send `items` to the collector. True only if it confirmed that it has them."""
    sock = QLocalSocket()
    sock.connectToServer(name)
    if not sock.waitForConnected(150):
        return False
    sock.write(QByteArray("\n".join(items).encode("utf-8") + b"\0"))
    sock.flush()
    reply = b""
    while len(reply) < len(_ACK) and sock.waitForReadyRead(3000):
        reply += bytes(sock.readAll())
    sock.disconnectFromServer()
    return reply == _ACK


# --------------------------------------------------------------------------- entry points
def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("--register-shell", "--unregister-shell"):
        from ..integration import DEFAULT_ASSOCIATIONS
        from ..platform import current
        s = settings()
        if argv[0] == "--register-shell":
            cfg = dict(s["shell"])
            if not cfg.get("associate"):
                cfg["associate"] = list(DEFAULT_ASSOCIATIONS)
            current().install_integration(cfg)
            s["shell"] = cfg
            s.save()
        else:
            current().uninstall_integration()
        return 0
    if argv and argv[0] in BATCH_COMMANDS:
        _app()
        c = Collector.start(argv[0].strip("-"), [os.path.abspath(a) for a in argv[1:]])
        if c is None:
            return 0
        cmd, sw = BATCH_COMMANDS[argv[0]]
        return _in_rounds(c, lambda items: run_batch_with_gui(cmd, sw, [i for i in items if os.path.isfile(i)]))
    app = _app()
    from .main_window import MainWindow

    if argv and argv[0] in ("--add-dialog", "--add-quick", "--extract-dialog"):
        mode, items = argv[0], [os.path.abspath(a) for a in argv[1:]]
        if not items:
            return 2
        c = Collector.start(mode.strip("-"), items)
        if c is None:
            return 0
        items = c.items
        win = MainWindow(settings(), start_path=os.path.dirname(items[0]))
        if mode == "--add-dialog":
            win.add_dialog(items, collector=c)
        elif mode == "--add-quick":
            from ..core import operations as ops
            from ..core.model import CreateOptions
            from ..core.util import default_archive_name
            from .tasks import run_task
            s = settings()
            fmt = s["default_format"] or "zip"
            dest = default_archive_name(items, fmt)
            opts = CreateOptions(format=fmt, level=s["default_level"])
            # files that arrive while it runs are added to the same archive
            _in_rounds(c, lambda todo: run_task(None, f"Creating {os.path.basename(dest)}",
                                                lambda r, ui: ops.create(dest, todo, opts, r, ui)) and None)
        else:
            win.extract_dialog([i for i in items if os.path.isfile(i)], collector=c)
        win.discard()
        settings().save()
        return 0

    start = None
    if argv:
        start = os.path.abspath(argv[0])
    win = MainWindow(settings(), start_path=start)
    win.show()
    return app.exec()


# file-manager menu commands that act on every selected archive in one window
BATCH_COMMANDS = {
    "--extract-here": ("x", {"here": True}),
    "--extract-subfolder": ("x", {"ad": True}),
    "--test-archives": ("t", {}),
}


def run_batch_with_gui(cmd: str, sw: dict, archives: list[str]) -> int:
    app = _app()
    from ..cli import run
    from .tasks import GuiInteraction, run_task

    if not archives:
        return 0
    ui = GuiInteraction(None, known_passwords=[p for _l, p in settings().passwords()])

    def job(rep, ui_):
        failed = []
        for a in archives:
            rep.begin(os.path.basename(a))
            if run(cmd, None, dict(sw, gui=True), [a], rep, ui_):
                failed.append(os.path.basename(a))
        return failed
    title = APP_NAME + (f" - {os.path.basename(archives[0])}" if len(archives) == 1 else f" - {len(archives)} archives")
    ok, failed, _err, msgs = run_task(None, title, job, ui)
    if ok and failed:
        QMessageBox.warning(None, APP_NAME, "Completed with errors in:\n" + "\n".join(failed) +
                            "\n\nUse Test in the main window for details.")
    elif ok and cmd == "t":
        QMessageBox.information(None, APP_NAME, "No errors found." if len(archives) == 1 else
                                f"No errors found in {len(archives)} archives.")
    for m in msgs:
        QMessageBox.information(None, APP_NAME, m)
    del app
    return 0 if ok and not failed else 2


def run_cli_with_gui(cmd, rr_pct, sw, args) -> int:
    """Run a CLI command (e.g. from the Explorer context menu) with a progress window."""
    app = _app()
    from ..cli import run
    from .tasks import GuiInteraction, run_task

    ui = GuiInteraction(None, known_passwords=[p for _l, p in settings().passwords()])
    ok, code, err, msgs = run_task(None, APP_NAME, lambda rep, ui_: run(cmd, rr_pct, sw, args, rep, ui_), ui)
    if ok and code and cmd in ("x", "e", "t"):
        QMessageBox.warning(None, APP_NAME, "The operation completed with errors. Use Test in the main window "
                            "for details.")
    elif ok and cmd == "t":
        QMessageBox.information(None, APP_NAME, "No errors found.")
    for m in msgs:
        QMessageBox.information(None, APP_NAME, m)
    del app
    return 0 if ok and not code else (code or 2)
