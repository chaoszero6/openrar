"""Folder window stand-in for Linux: accepts dropped files and copies them into argv[1], like a file manager."""
import os, shutil, sys
from PySide6.QtWidgets import QApplication, QWidget
class T(QWidget):
    def __init__(self): super().__init__(); self.setAcceptDrops(True); self.setWindowTitle("target"); self.setGeometry(860, 60, 460, 560)
    def dragEnterEvent(self, e): print("enter", len(e.mimeData().urls()), flush=True); e.acceptProposedAction()
    def dropEvent(self, e):
        for u in e.mimeData().urls():
            try: shutil.copy(u.toLocalFile(), sys.argv[1]); print("copied", u.fileName(), flush=True)
            except OSError as exc: print("FAILED", exc, flush=True)
        e.acceptProposedAction()
app = QApplication(sys.argv); t = T(); t.show(); sys.exit(app.exec())
