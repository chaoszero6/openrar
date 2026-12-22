# the real main window on a real (virtual) screen; prints where things are, then runs until closed
import os, sys, json
root = os.environ["ORAR_ROOT"]; sys.path[:0] = [root + "/shared", root + ("/windows" if sys.platform == "win32" else "/linux")]
from PySide6.QtCore import QTimer, QPoint
from PySide6.QtWidgets import QMessageBox
from openrar.gui import app as A
from openrar.gui.main_window import MainWindow
data, out = sys.argv[1], sys.argv[2]
app = A._app()
w = MainWindow(A.settings(), start_path=data); w.setGeometry(40, 60, 760, 560); w.show()
w2 = None
def dump():
    v = w.view; pos = {}
    for i, r in enumerate(w.model.rows):
        p = v.viewport().mapToGlobal(v.visualRect(w.model.index(i, 0)).topLeft() + QPoint(60, 8)); pos[r.name or ".."] = [p.x(), p.y()]
    box = app.activeModalWidget(); btn = {}
    if isinstance(box, QMessageBox):
        for b in box.buttons():
            p = b.mapToGlobal(b.rect().center()); btn[b.text().replace("&", "")] = [p.x(), p.y()]
    json.dump({"mode": w.mode, "path": w.fs_path, "prefix": w.prefix, "rows": pos, "buttons": btn,
               "selected": [r.name for r in w._selected_rows()], "box": box.text() if btn else ""}, open(out + ".tmp", "w"))
    os.replace(out + ".tmp", out)
t = QTimer(); t.timeout.connect(dump); t.start(150)
sys.exit(app.exec())
