"""Browsing with keyboard and mouse: Enter, selection, drag & drop, Explorer multi-select, nested archives."""
import os
import subprocess
import sys
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import QItemSelectionModel, QMimeData, QPointF, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QMessageBox  # noqa: E402

from openrar.core import operations as ops  # noqa: E402
from openrar.core.formats import open_archive  # noqa: E402
from openrar.core.model import CreateOptions, ExtractOptions  # noqa: E402


def same(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


@pytest.fixture
def win(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "cfg"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    from openrar.gui import app as appmod
    from openrar.gui import main_window
    appmod._settings = None
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    problems = []
    for f in ("warning", "information"):
        monkeypatch.setattr(QMessageBox, f, staticmethod(lambda *a, **k: problems.append(a[2]) or QMessageBox.Yes))
    monkeypatch.setattr(main_window, "show_error", lambda parent, title, exc, tb="": problems.append(str(exc)))
    opened = []
    monkeypatch.setattr(main_window, "open_with_system", opened.append)
    appmod._app()
    d = tmp_path / "data"
    (d / "folder" / "inner").mkdir(parents=True)
    for i, n in enumerate(("a.txt", "b.txt", "c.txt", "d.txt")):
        (d / n).write_text(n * (9 - 2 * i))
    ops.create(str(d / "arc.zip"), [str(d / "a.txt"), str(d / "folder")], CreateOptions())
    w = main_window.MainWindow(appmod.settings(), start_path=str(d))
    w.resize(1000, 700)
    w.show()
    QApplication.processEvents()
    w.t_dir, w.t_opened, w.t_problems = d, opened, problems
    yield w
    w.parents.clear()
    w.close()


def index(w, name):
    return next(w.model.index(i, 0) for i, r in enumerate(w.model.rows) if (r.name or "..") == name)


def select(w, *names):
    w.view.clearSelection()
    for n in names:
        w.view.selectionModel().select(index(w, n), QItemSelectionModel.Select | QItemSelectionModel.Rows)
    w.view.selectionModel().setCurrentIndex(index(w, names[0]), QItemSelectionModel.NoUpdate)


def selected(w):
    return sorted(r.name for r in w._selected_rows())


def names(archive):
    h = open_archive(str(archive))
    try:
        return sorted(e.name for e in h.entries() if not e.is_dir)
    finally:
        h.close()


def enter(w, name, key=Qt.Key_Return):
    w.view.setCurrentIndex(index(w, name))
    QTest.keyClick(w.view, key)


# --------------------------------------------------------------------------- keyboard
@pytest.mark.parametrize("key", [Qt.Key_Return, Qt.Key_Enter])
def test_enter_opens(win, key):
    enter(win, "b.txt", key)
    assert [os.path.basename(p) for p in win.t_opened] == ["b.txt"]
    enter(win, "folder", key)
    assert same(win.fs_path, win.t_dir / "folder")
    enter(win, "..", key)
    assert same(win.fs_path, win.t_dir) and selected(win) == ["folder"]
    enter(win, "arc.zip", key)
    assert win.mode == "archive"
    enter(win, "folder", key)
    assert win.prefix == "folder"
    enter(win, "..", key)
    enter(win, "a.txt", key)                      # a file in the archive is unpacked, then opened
    assert open(win.t_opened[-1]).read() == "a.txt" * 9


def test_enter_in_folder_tree_and_find_results(win):
    win.toggle_tree(True)
    idx = win.fs_tree_model.index(str(win.t_dir / "folder"))
    win.tree.activated.emit(idx)
    assert same(win.fs_path, win.t_dir / "folder")
    from openrar.gui.tool_dialogs import FindDialog
    d = FindDialog(win, str(win.t_dir))
    got = []
    d.open_location.connect(lambda *a: got.append(a))
    d._add(str(win.t_dir), "a.txt", 1, "file")
    d.results.setCurrentItem(d.results.topLevelItem(0))
    d.show()
    QTest.keyClick(d.results, Qt.Key_Return)
    assert [g[1] for g in got] == ["a.txt"] and d.worker is None
    d.reject()


# --------------------------------------------------------------------------- selection
def test_only_clicked_files_are_selected(win):
    assert selected(win) == []
    for n in ("b.txt", "d.txt", "a.txt"):
        QTest.mouseClick(win.view.viewport(), Qt.LeftButton, Qt.ControlModifier, win.view.visualRect(index(win, n)).center())
    assert selected(win) == ["a.txt", "b.txt", "d.txt"]
    QTest.mouseClick(win.view.viewport(), Qt.RightButton, Qt.NoModifier, win.view.visualRect(index(win, "b.txt")).center())
    assert selected(win) == ["a.txt", "b.txt", "d.txt"]


def test_selection_survives_sorting_and_refresh(win):
    select(win, "a.txt", "b.txt", "folder")
    for col in range(4):
        for order in (Qt.DescendingOrder, Qt.AscendingOrder):
            win.view.sortByColumn(col, order)
            assert selected(win) == ["a.txt", "b.txt", "folder"]
    win.refresh()
    assert selected(win) == ["a.txt", "b.txt", "folder"]


def test_add_packs_every_selected_file(win, monkeypatch):
    from openrar.gui import main_window
    monkeypatch.setattr(main_window.AddDialog, "exec", lambda d: d._ok() or QDialog.Accepted)
    select(win, "a.txt", "b.txt", "c.txt", "folder")
    win.a_add.trigger()
    made = win.t_dir / "data.zip"
    assert names(made) == ["a.txt", "b.txt", "c.txt"] and win.t_problems == []

    def delete_too(d):
        assert d.count_label.text().startswith("2 item(s)")
        d.opt_delete.setChecked(True)
        d.name.setCurrentText("packed.7z")        # typed name decides the format, stored next to the files
        d._ok()
        return QDialog.Accepted
    monkeypatch.setattr(main_window.AddDialog, "exec", delete_too)
    select(win, "c.txt", "d.txt")
    win.a_add.trigger()
    assert names(win.t_dir / "packed.7z") == ["c.txt", "d.txt"]
    assert open(win.t_dir / "packed.7z", "rb").read(2) == b"7z"
    assert not (win.t_dir / "c.txt").exists() and not (win.t_dir / "d.txt").exists() and (win.t_dir / "a.txt").exists()
    assert "c.txt" not in [r.name for r in win.model.rows] and selected(win) == ["packed.7z"]


def test_packing_and_deleting_the_open_folder(win, monkeypatch):
    from openrar.gui import main_window

    def go(d):
        d.opt_delete.setChecked(True)
        return QDialog.Accepted
    monkeypatch.setattr(main_window.AddDialog, "exec", go)
    (win.t_dir / "folder" / "x.txt").write_text("x")
    win.show_fs(str(win.t_dir / "folder"))
    win.cmd_add()                                 # nothing selected: the whole folder
    assert not (win.t_dir / "folder").exists() and same(win.fs_path, win.t_dir)


# --------------------------------------------------------------------------- drag & drop
def drop(target_widget, pos, paths, source=None, monkeypatch=None):
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
    for cls in (QDragEnterEvent, QDragMoveEvent):
        ev = cls(pos.toPoint(), Qt.CopyAction | Qt.MoveAction, md, Qt.LeftButton, Qt.NoModifier)
        monkeypatch.setattr(cls, "source", lambda self: source)
        getattr(target_widget, "dragEnterEvent" if cls is QDragEnterEvent else "dragMoveEvent")(ev)
    ev = QDropEvent(pos, Qt.CopyAction | Qt.MoveAction, md, Qt.LeftButton, Qt.NoModifier)
    monkeypatch.setattr(QDropEvent, "source", lambda self: source)
    target_widget.dropEvent(ev)
    accepted = ev.isAccepted()
    if accepted:
        assert ev.dropAction() == Qt.CopyAction   # "move" would make the other program delete its files
    QApplication.processEvents()
    return accepted


def press(monkeypatch, label):
    """Answer the Move / Copy question."""
    monkeypatch.setattr(QMessageBox, "exec", lambda box: next(
        b for b in box.buttons() if b.text().replace("&", "").startswith(label)).click())


def at(w, name):
    return QPointF(w.view.visualRect(index(w, name)).center())


@pytest.mark.parametrize("label", ["Move", "Copy", "Cancel"])
def test_drag_files_onto_a_folder(win, monkeypatch, label):
    press(monkeypatch, label)
    ok = drop(win.view, at(win, "folder"), [win.t_dir / "a.txt", win.t_dir / "b.txt"], win.view, monkeypatch)
    assert ok
    assert (win.t_dir / "folder" / "b.txt").exists() == (label != "Cancel")
    assert (win.t_dir / "a.txt").exists() == (label != "Move")


def test_drag_onto_parent_archive_and_tree(win, monkeypatch, tmp_path):
    press(monkeypatch, "Move")
    drop(win.view, at(win, ".."), [win.t_dir / "d.txt"], win.view, monkeypatch)
    assert (tmp_path / "d.txt").exists()
    assert not drop(win.view, at(win, "b.txt"), [win.t_dir / "a.txt"], win.view, monkeypatch)   # onto a file: no
    drop(win.view, at(win, "arc.zip"), [win.t_dir / "b.txt", win.t_dir / "c.txt"], win.view, monkeypatch)
    assert win.mode == "archive" and names(win.t_dir / "arc.zip") == ["a.txt", "b.txt", "c.txt"]
    drop(win.view, at(win, "folder"), [win.t_dir / "c.txt"], None, monkeypatch)                 # folder in archive
    assert "folder/c.txt" in names(win.t_dir / "arc.zip")
    win.go_up()
    win.toggle_tree(True)
    idx = win.fs_tree_model.index(str(win.t_dir / "folder"))
    monkeypatch.setattr(win.tree, "indexAt", lambda p: idx)
    drop(win.tree, QPointF(5, 5), [win.t_dir / "c.txt"], win.view, monkeypatch)
    assert (win.t_dir / "folder" / "c.txt").exists()


def test_files_from_explorer_open_the_add_dialog(win, monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(win, "add_dialog", lambda paths, **k: seen.append(paths))
    drop(win.view, QPointF(20, win.view.viewport().height() - 5), [win.t_dir / "a.txt", win.t_dir / "b.txt"], None,
         monkeypatch)
    assert [os.path.basename(p) for p in seen[0]] == ["a.txt", "b.txt"]


def test_drag_out_unpacks_only_when_dropped(win, monkeypatch):
    from openrar.gui import dragout
    win.open_archive_ui(str(win.t_dir / "arc.zip"))
    select(win, "a.txt", "folder")
    calls = []

    def fake_drag(view, paths, unpack=None):
        assert view.dragging_out
        assert sorted(os.path.basename(p) for p in paths) == ["a.txt", "folder"]
        assert not any(map(os.path.exists, paths))          # the drag starts before anything is unpacked
        calls.append((paths, unpack() if dropped else None))
        assert all(map(os.path.exists, paths)) == dropped
    monkeypatch.setattr(dragout, "drag", fake_drag)
    monkeypatch.setattr(dragout, "can_unpack_on_drop", lambda: True)
    for dropped in (False, True):
        win.view.startDrag(Qt.CopyAction)
        assert not win.view.dragging_out
    assert len(calls) == 2 and sorted(calls[1][0]) == sorted(calls[1][1])
    assert sorted(r.name for r in win._selected_rows()) == ["a.txt", "folder"]


def test_drag_out_where_the_release_is_not_reported(win, monkeypatch):
    """Wayland: unpacked first; when the button is up by then, the next drag starts at once. Never asks for a folder."""
    from openrar.gui import dragout, main_window
    win.open_archive_ui(str(win.t_dir / "arc.zip"))
    select(win, "a.txt")
    dragged = []
    monkeypatch.setattr(dragout, "drag", lambda view, paths, unpack=None: dragged.append(paths))
    monkeypatch.setattr(dragout, "can_unpack_on_drop", lambda: False)
    monkeypatch.setattr(main_window, "mouse_button_down", lambda: False)
    monkeypatch.setattr(main_window.QFileDialog, "getExistingDirectory", staticmethod(lambda *a: pytest.fail("asked")))
    win.view.startDrag(Qt.CopyAction)
    assert not dragged
    monkeypatch.setattr(win, "extract_selection_to_temp", lambda: pytest.fail("unpacked again"))
    win.view.startDrag(Qt.CopyAction)
    assert [os.path.basename(p) for p in dragged[0]] == ["a.txt"] and os.path.exists(dragged[0][0])


def test_archive_files_cannot_be_dropped_on_their_own_list(win, monkeypatch):
    win.open_archive_ui(str(win.t_dir / "arc.zip"))
    win.view.dragging_out = True                  # a native drag does not tell Qt where it came from
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile("x.txt")])
    ev = QDragEnterEvent(QPointF(20, 20).toPoint(), Qt.CopyAction, md, Qt.LeftButton, Qt.NoModifier)
    win.view.dragEnterEvent(ev)
    assert not ev.isAccepted()


# --------------------------------------------------------------------------- editing
def test_changes_in_a_nested_archive_are_saved(win):
    outer = win.t_dir / "outer.zip"
    ops.create(str(outer), [str(win.t_dir / "arc.zip")], CreateOptions())
    win.open_archive_ui(str(outer))
    enter(win, "arc.zip")
    assert len(win.parents) == 1
    win._add_into_archive([str(win.t_dir / "d.txt")])
    win.show_fs(str(win.t_dir))                   # leaving directly, not only with "up"
    ops.extract(str(outer), ExtractOptions(dest=str(win.t_dir / "o")))
    assert "d.txt" in names(win.t_dir / "o" / "arc.zip")


def test_adding_to_an_encrypted_archive_encrypts(win, monkeypatch):
    from openrar.gui import main_window
    enc = str(win.t_dir / "enc.zip")
    ops.create(enc, [str(win.t_dir / "a.txt")], CreateOptions(password="right"))
    win.open_archive_ui(enc)
    answers = ["wrong", "right"]
    monkeypatch.setattr(main_window.PasswordDialog, "ask", staticmethod(lambda *a: answers.pop(0)))
    win._add_into_archive([str(win.t_dir / "b.txt")])
    h = open_archive(enc, "right")
    assert all(e.encrypted for e in h.entries()) and h.read_bytes("b.txt") == b"b.txt" * 7
    h.close()


def test_rename_and_new_folder(win, monkeypatch):
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("b.txt", True)))
    select(win, "a.txt")
    win.cmd_rename()
    assert (win.t_dir / "b.txt").read_text() == "b.txt" * 7 and "already exists" in win.t_problems[-1]
    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *a, **k: ("made", True)))
    win.a_newfolder.trigger()
    assert (win.t_dir / "made").is_dir() and selected(win) == ["made"]


def test_delete_asks_before_deleting_permanently(win, monkeypatch):
    from openrar.gui import main_window
    monkeypatch.setattr(main_window, "_to_trash", lambda p: False)
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: QMessageBox.No))
    select(win, "a.txt", "b.txt")
    win.cmd_delete()
    assert (win.t_dir / "a.txt").exists()
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: QMessageBox.Yes))
    select(win, "a.txt", "b.txt")
    win.cmd_delete()
    assert not (win.t_dir / "a.txt").exists() and (win.t_dir / "c.txt").exists()


def test_add_to_existing_archive_keeps_name(tmp_path):
    from openrar.gui import app as appmod
    from openrar.gui.dialogs import AddDialog
    appmod._app()
    f = tmp_path / "f.txt"
    f.write_text("x")
    for n in ("book.cbz", "x.tgz", "setup.exe", "report.docx"):
        d = AddDialog(None, [str(f)], str(tmp_path / n), existing=True)
        assert same(d.archive_path(), tmp_path / n)
    d = AddDialog(None, [str(f)])
    d.name.setCurrentText(str(tmp_path / "backup 2026.12"))
    assert d.archive_path().endswith("backup 2026.12.zip")
    d._select_format("7z")
    assert d.archive_path().endswith("backup 2026.12.7z")


# --------------------------------------------------------------------------- Explorer multi-select
def test_files_that_arrive_late_are_added_to_the_open_window(win):
    """Explorer starts one process per file; on a slow PC some start long after the window is open."""
    from openrar.gui import app as appmod
    from openrar.gui.dialogs import AddDialog
    kind = f"late-{os.getpid()}"
    c = appmod.Collector.start(kind, [str(win.t_dir / "a.txt")], quiet_ms=50)
    d = AddDialog(None, c.items)
    assert d.archive_path().endswith("a.zip")
    c.arrived.connect(d.add_sources)
    code = ("import sys; sys.path.insert(0, sys.argv[1]); from PySide6.QtCore import QCoreApplication as Q; a = Q([]);"
            "from openrar.gui.app import Collector; sys.exit(Collector.start(sys.argv[2], sys.argv[3:]) is not None)")
    shared = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(appmod.__file__))))
    procs = [subprocess.Popen([sys.executable, "-c", code, shared, kind, str(win.t_dir / n)])
             for n in ("b.txt", "c.txt")]
    end = time.monotonic() + 40
    while any(p.poll() is None for p in procs) and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    c.finish()
    assert [p.returncode for p in procs] == [0, 0]
    assert sorted(os.path.basename(f) for f in d.source_files()) == ["a.txt", "b.txt", "c.txt"]
    assert d.archive_path().endswith("data.zip")        # the suggested name follows, like for a normal multi-select


def test_quick_add_packs_late_files_too(win):
    from openrar.gui import app as appmod
    c = appmod.Collector.start(f"round-{os.getpid()}", ["1"], quiet_ms=20)
    rounds = []

    def work(todo):
        rounds.append(todo)
        if len(rounds) == 1:
            c._items["2"] = None
    appmod._in_rounds(c, work)
    assert rounds == [["1"], ["2"]]


# --------------------------------------------------------------------------- remembered passwords
class Asked:
    """Answers the real password window: (password, tick "remember")."""

    def __init__(self, monkeypatch, *answers):
        from openrar.gui import dialogs
        self.count, answers = 0, list(answers)

        def fake_exec(d):
            self.count += 1
            if not answers:
                return QDialog.Rejected
            pw, keep = answers.pop(0)
            d.edit.setEditText(pw)
            if keep is not None:
                d.remember.setChecked(keep)
            return QDialog.Accepted
        monkeypatch.setattr(dialogs.PasswordDialog, "keep", False)
        monkeypatch.setattr(dialogs.PasswordDialog, "exec", fake_exec)


@pytest.fixture
def locked(win):
    out = []
    for i, pw in enumerate(("one", "one", "two")):
        p = str(win.t_dir / f"locked{i}.7z")
        ops.create(p, [str(win.t_dir / "a.txt")], CreateOptions(format="7z", password=pw, encrypt_names=True))
        out.append(p)
    return out


def test_password_is_remembered_until_the_window_closes(win, locked, monkeypatch):
    from openrar.gui.tasks import session_passwords
    asked = Asked(monkeypatch, ("one", True), ("two", None))
    assert win.open_archive_ui(locked[0]) and asked.count == 1
    win.go_up()
    assert win.open_archive_ui(locked[0]) and win.open_archive_ui(locked[1])      # the same and another archive
    assert asked.count == 1
    assert win.open_archive_ui(locked[2]) and asked.count == 2                    # another password: asks once
    assert list(session_passwords) == ["two", "one"]                             # the box was still ticked
    assert win.open_archive_ui(locked[0]) and asked.count == 2
    win.s.save()
    cfg = b"".join(open(os.path.join(r, f), "rb").read() for r, _, fs in os.walk(os.environ["XDG_CONFIG_HOME"]) for f in fs)
    assert b'"one"' not in cfg and not win.s.passwords()                          # never on disk
    win.close()
    assert not list(session_passwords)


def test_password_is_not_remembered_without_the_tick(win, locked, monkeypatch):
    asked = Asked(monkeypatch, ("one", False), ("one", False))
    assert win.open_archive_ui(locked[0]) and win.open_archive_ui(locked[1]) and asked.count == 2


def test_wrong_password_is_not_kept_and_forget_works(win, locked, monkeypatch):
    from openrar.gui.tasks import session_passwords
    asked = Asked(monkeypatch, ("typo", True), ("one", True))
    assert win.open_archive_ui(locked[0]) and asked.count == 2
    assert list(session_passwords) == ["one"]
    win.cmd_forget_passwords()
    assert not win.open_archive_ui(locked[1]) and asked.count == 3                # asked again, cancelled


def test_remembered_passwords_open_every_archive_in_one_go(win, locked, monkeypatch):
    """Each archive gets every known password; more than five of them do not end the search."""
    from openrar.gui.tasks import session_passwords
    asked = Asked(monkeypatch)
    for pw in ("one", "two", "3", "4", "5", "6", "7", "8"):
        session_passwords.add(pw)
    out = win.t_dir / "out"
    assert win._run_extract([(a, ExtractOptions(dest=str(out / str(i))), None) for i, a in enumerate(locked)])
    assert asked.count == 0 and all((out / str(i) / "a.txt").exists() for i in range(3))


def test_adding_uses_the_remembered_password(win, monkeypatch):
    from openrar.gui.tasks import session_passwords
    enc = str(win.t_dir / "enc.zip")
    ops.create(enc, [str(win.t_dir / "a.txt")], CreateOptions(password="right"))
    win.open_archive_ui(enc)
    asked = Asked(monkeypatch)
    session_passwords.add("right")
    session_passwords.add("other")
    win._add_into_archive([str(win.t_dir / "b.txt")])
    assert asked.count == 0 and names(win.t_dir / "enc.zip") == ["a.txt", "b.txt"]
