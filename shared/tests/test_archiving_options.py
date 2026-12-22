"""Every archiving option, above all "delete files after archiving": nothing may disappear that is not in the archive."""
import os
import sys
import time

import pytest

from openrar.core import fsops, recovery
from openrar.core import operations as ops
from openrar.core.formats import open_archive
from openrar.core.model import ArchiveError, CreateOptions, ExtractOptions, Interaction, Reporter
from openrar.core.util import default_archive_name
from openrar.core.writers import FORMATS, METHODS


@pytest.fixture
def files(tmp_path):
    d = tmp_path / "src"
    (d / "folder" / "deep").mkdir(parents=True)
    (d / "folder" / "empty").mkdir()
    (d / "one.txt").write_text("one " * 4000)
    (d / "two ü.bin").write_bytes(os.urandom(70_000))
    (d / "three.txt").write_text("")
    (d / "folder" / "deep" / "four.txt").write_text("four " * 100)
    return d


def content(folder):
    return {os.path.relpath(os.path.join(r, f), folder).replace(os.sep, "/"): open(os.path.join(r, f), "rb").read()
            for r, _d, fs in os.walk(folder) for f in fs}


def selection(d):
    return [str(d / n) for n in ("one.txt", "two ü.bin", "three.txt", "folder")]


def unpack(archive, dest, password=""):
    _done, errors = ops.extract(archive, ExtractOptions(dest=str(dest), overwrite="always", password=password))
    assert errors == []
    return content(dest)


def names(archive, password=None):
    h = open_archive(str(archive), password)
    try:
        return sorted(e.name for e in h.entries() if not e.is_dir)
    finally:
        h.close()


CASES = [(f, {}) for f in FORMATS] + \
    [(f, {"method": m}) for f, ms in METHODS.items() for m in ms] + \
    [("zip", {"level": n}) for n in range(6)] + [("7z", {"level": n}) for n in range(6)] + \
    [("zip", {"password": "pw"}), ("7z", {"password": "pw"}), ("7z", {"password": "pw", "encrypt_names": True}),
     ("zip", {"volume_size": 20_000}), ("7z", {"volume_size": 20_000}), ("tar.gz", {"volume_size": 20_000}),
     ("zip", {"recovery_percent": 5}), ("zip", {"lock": True, "comment": "hello"}),
     ("zip", {"sfx": True, "sfx_target": "windows"}), ("tar.gz", {"sfx": True, "sfx_target": "linux"})]


@pytest.mark.parametrize("fmt,extra", CASES, ids=lambda v: v if isinstance(v, str) else
                         "+".join(f"{k}={x}" for k, x in v.items()) or "default")
def test_several_files_are_all_archived_then_deleted(tmp_path, files, fmt, extra):
    before = content(files)
    ext = {"windows": "exe", "linux": "run"}.get(extra.get("sfx_target"), fmt)
    out = ops.create(str(tmp_path / f"a.{ext}"), selection(files),
                     CreateOptions(format=fmt, delete_after=True, test_after=True, **extra))
    assert os.listdir(files) == []
    assert unpack(out[0], tmp_path / "x", extra.get("password", "")) == before
    assert (tmp_path / "x" / "folder" / "empty").is_dir()
    if "volume_size" in extra:
        assert len(out) > 2
    if "recovery_percent" in extra:
        assert recovery.verify(out[0])[0]


def test_delete_after_keeps_what_was_not_archived(tmp_path, files):
    archive = str(tmp_path / "a.zip")
    ops.create(archive, [str(files / "one.txt")], CreateOptions())
    notes = []
    rep = Reporter(on_message=notes.append)
    # "freshen" only replaces files that are already in the archive
    ops.create(archive, selection(files), CreateOptions(update_mode="freshen", delete_after=True), rep)
    assert not (files / "one.txt").exists()                      # identical copy in the archive
    assert (files / "two ü.bin").exists() and (files / "folder" / "deep" / "four.txt").exists()
    assert "not deleted" in notes[-1]
    # excluded files stay as well, with the folder that holds them
    ops.create(str(tmp_path / "b.zip"), selection(files)[1:], CreateOptions(exclude=["four*"], delete_after=True))
    assert content(files) == {"folder/deep/four.txt": b"four " * 100}


def test_delete_after_update_keeps_a_different_older_file(tmp_path, files):
    archive = str(tmp_path / "a.zip")
    f = files / "one.txt"
    ops.create(archive, [str(f)], CreateOptions())
    f.write_text("different, but older")
    os.utime(f, (time.time() - 9000,) * 2)
    ops.create(archive, [str(f)], CreateOptions(update_mode="update", delete_after=True))
    assert f.read_text() == "different, but older"


def test_delete_after_keeps_a_file_that_changed_meanwhile(tmp_path, files, monkeypatch):
    real = ops._write_new

    def write_then_edit(*a):
        out = real(*a)
        (files / "one.txt").write_text("edited while archiving")
        return out
    monkeypatch.setattr(ops, "_write_new", write_then_edit)
    notes = []
    ops.create(str(tmp_path / "a.zip"), selection(files), CreateOptions(delete_after=True),
               Reporter(on_message=notes.append))
    assert content(files) == {"one.txt": b"edited while archiving"}
    assert "changed" in notes[0]


def test_nothing_is_deleted_when_archiving_fails(tmp_path, files, monkeypatch):
    before = content(files)
    monkeypatch.setattr(ops.ZipHandler, "test", lambda self, rep=None: ["one.txt: CRC error"])
    with pytest.raises(ArchiveError, match="source files were kept"):
        ops.create(str(tmp_path / "a.zip"), selection(files), CreateOptions(delete_after=True, test_after=True))
    assert content(files) == before


def test_delete_after_read_only_file(tmp_path, files):
    os.chmod(files / "one.txt", 0o444)
    ops.create(str(tmp_path / "a.zip"), [str(files / "one.txt")], CreateOptions(delete_after=True))
    assert not (files / "one.txt").exists()


def test_files_with_the_same_name_are_all_kept(tmp_path):
    for d in "ab":
        (tmp_path / d).mkdir()
        (tmp_path / d / "photo.jpg").write_text(d)
    both = [str(tmp_path / d / "photo.jpg") for d in "ab"]
    for i, kw in enumerate(({}, {"store_paths": "none"})):
        out = ops.create(str(tmp_path / f"{i}.zip"), both + both[:1], CreateOptions(**kw))
        assert sorted(unpack(out[0], tmp_path / f"x{i}").values()) == [b"a", b"b"]


def test_each_file_to_its_own_archive(tmp_path, files):
    (files / "one.pdf").write_text("pdf")
    ops.create(str(files / "one.7z"), [str(files / "one.txt")], CreateOptions(format="7z"))
    out = ops.create(str(files / "x.7z"), [str(files / n) for n in ("one.txt", "one.pdf", "one.7z", "folder")],
                     CreateOptions(format="7z", each_to_separate=True))
    assert len({os.path.normcase(o) for o in out}) == 4
    assert [names(o) for o in out] == [["one.txt"], ["one.pdf"], ["one.7z"], ["folder/deep/four.txt"]]


def test_suggested_name_is_never_the_file_itself(tmp_path):
    (tmp_path / "a.zip").write_bytes(b"")
    assert default_archive_name([str(tmp_path / "a.zip")], "zip") == str(tmp_path / "a (1).zip")
    assert default_archive_name([str(tmp_path / "a.zip")], "7z") == str(tmp_path / "a.7z")


@pytest.mark.parametrize("mode,expected", [("add", {"one.txt": b"new"}), ("update", {"one.txt": b"new"}),
                                           ("freshen", {"one.txt": b"new"}), ("sync", {"one.txt": b"new"})])
@pytest.mark.parametrize("fmt", ["zip", "7z", "tar.gz"])
def test_update_modes(tmp_path, files, fmt, mode, expected):
    archive = str(tmp_path / f"a.{fmt}")
    ops.create(archive, [str(files / "one.txt"), str(files / "three.txt")], CreateOptions(format=fmt))
    (files / "one.txt").write_text("new")
    os.utime(files / "one.txt", (time.time() + 60,) * 2)
    (files / "extra.txt").write_text("extra")
    ops.create(archive, [str(files / "one.txt"), str(files / "extra.txt")], CreateOptions(format=fmt, update_mode=mode))
    got = unpack(archive, tmp_path / "x")
    assert got["one.txt"] == b"new"
    assert ("extra.txt" in got) == (mode != "freshen")
    assert ("three.txt" in got) == (mode != "sync")


# --------------------------------------------------------------------------- copy / move between folders
class Answer(Interaction):
    def __init__(self, *answers):
        self.answers = list(answers)

    def ask_overwrite(self, path, entry):
        return self.answers.pop(0)


def test_move_and_copy(tmp_path, files):
    before = content(files)
    dest = tmp_path / "dest"
    dest.mkdir()
    fsops.transfer(selection(files), str(dest), move=False)
    assert content(files) == before == content(dest)
    # merging into existing folders: replace the first file, skip the rest
    (files / "one.txt").write_text("newer")
    fsops.transfer(selection(files), str(dest), move=True, ui=Answer("yes", "no_all"))
    assert (dest / "one.txt").read_text() == "newer"
    left = content(files)
    assert "one.txt" not in left and "folder/deep/four.txt" in left      # skipped files are not lost
    fsops.transfer([str(files / "folder")], str(dest), move=True, ui=Answer("yes_all"))
    assert not (files / "folder").exists()


def test_move_a_folder_into_itself_is_refused(tmp_path, files):
    before = content(files)
    with pytest.raises(ArchiveError, match="into itself"):
        fsops.transfer([str(files / "folder")], str(files / "folder" / "deep"), move=True)
    fsops.transfer([str(files / "one.txt")], str(files), move=True)            # already there
    assert content(files) == before
    fsops.transfer([str(files / "one.txt")], str(files), move=False)           # a copy next to it
    assert (files / "one (1).txt").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="needs symlink rights")
def test_symlinked_folder_is_not_followed_when_deleting(tmp_path, files):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious.txt").write_text("keep")
    os.symlink(outside, files / "folder" / "link")
    ops.create(str(tmp_path / "a.zip"), [str(files / "folder")], CreateOptions(delete_after=True))
    assert (outside / "precious.txt").exists()


def test_ppmd_with_data_that_does_not_compress(tmp_path):
    """pyppmd before 1.3.2 wrote broken archives for about one in twelve such files."""
    import random
    for seed in range(30):
        f = tmp_path / f"{seed}.bin"
        f.write_bytes(random.Random(seed).randbytes(200_000))
    out = str(tmp_path / "a.7z")
    for seed in range(30):                        # one archive each: a solid block would hide which one fails
        ops.create(out, [str(tmp_path / f"{seed}.bin")], CreateOptions(format="7z", method="PPMd"))
        assert ops.test(out) == [], seed
        os.remove(out)
