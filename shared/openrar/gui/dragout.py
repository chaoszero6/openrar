"""Drag files out of an archive. The drag starts at once; the files are unpacked when they are dropped."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QMimeData, QObject, Qt, QTimer, QUrl
from PySide6.QtGui import QDrag, QGuiApplication, QWindow
from PySide6.QtWidgets import QAbstractButton, QApplication

from ..platform import current
from . import icons

_MOUSE = (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseButtonDblClick, QEvent.MouseMove)
_KEYS = (QEvent.KeyPress, QEvent.KeyRelease, QEvent.ShortcutOverride)


class _UnpackOnRelease(QObject):
    """X11: sees the button release before Qt does, and unpacks before Qt delivers the drop."""

    def __init__(self, drag: QDrag, unpack):
        super().__init__()
        self.unpack = unpack
        self.accepted = False
        self.busy = self.done = False
        drag.actionChanged.connect(self._action)

    def _action(self, action):
        self.accepted = action != Qt.IgnoreAction

    def eventFilter(self, obj, e):
        if self.busy:
            return self._while_unpacking(obj, e)
        if self.done or e.type() != QEvent.MouseButtonRelease or not isinstance(obj, QWindow) or not self.accepted:
            return False
        self.done = self.busy = True
        for w in QGuiApplication.topLevelWindows():
            w.setMouseGrabEnabled(False)         # Qt's drag holds the mouse, the progress window needs it
        try:
            ok = bool(self.unpack())
        finally:
            self.busy = False
        if not ok:
            QDrag.cancel()
        return not ok

    def _while_unpacking(self, obj, e):
        # Qt's drag is still running and would take these events; the progress window needs them
        if not isinstance(obj, QWindow) or e.type() not in _MOUSE + _KEYS:
            return False
        box = QApplication.activeModalWidget()
        if e.type() == QEvent.MouseButtonRelease:
            pos = e.globalPosition().toPoint()       # not widgetAt(): the drag's icon is above the window
            for b in box.findChildren(QAbstractButton) if box else ():
                if b.isVisible() and b.rect().contains(b.mapFromGlobal(pos)):
                    b.click()
                    break
        elif e.type() == QEvent.KeyPress and e.key() == Qt.Key_Escape and box:
            box.reject()
        return True


def can_unpack_on_drop() -> bool:
    """Wayland does not tell the program when the button is released, so there the files must exist before."""
    return current().native_drag or QGuiApplication.platformName() == "xcb"


def drag(view, paths: list[str], unpack=None) -> None:
    """Drag `paths` from `view`. With `unpack`, they do not exist yet: it creates them when they are dropped, and
    returns those that exist ([] = cancelled or failed)."""
    if unpack and current().native_drag:
        current().drag_files(view, paths, unpack)
        return
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(p) for p in paths])
    d = QDrag(view)
    d.setMimeData(md)
    d.setPixmap(icons.icon("folder" if len(paths) > 1 else "archive").pixmap(32, 32))
    if not unpack:
        d.exec(Qt.CopyAction)
        return
    hook = _UnpackOnRelease(d, unpack)
    # Qt's own filter is installed by exec(); the one installed last is asked first
    QTimer.singleShot(0, hook, lambda: QApplication.instance().installEventFilter(hook))
    try:
        d.exec(Qt.CopyAction)
    finally:
        QApplication.instance().removeEventFilter(hook)
