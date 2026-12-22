"""Windows plugin: Explorer integration commands, platform loading, SFX module (run under Wine on Linux)."""
import os
import shutil
import subprocess
import sys

import pytest

from openrar import platform
from openrar.core import operations as ops
from openrar.core.model import CreateOptions


@pytest.fixture
def src(tmp_path):
    d = tmp_path / "src"
    (d / "sub").mkdir(parents=True)
    (d / "a.txt").write_text("alpha " * 5000)
    (d / "sub" / "b.bin").write_bytes(os.urandom(50_000))
    return d


def test_plugin_loads_for_windows():
    p = platform.load("win32")
    assert p.name == "windows" and p.supports_integration and p.file_manager == "Explorer"
    cmd = p.app_command()
    assert cmd[-1].endswith("run_openrar.pyw") and os.path.exists(cmd[-1])


def test_explorer_verbs_quote_every_argument():
    from openrar_windows import shell
    app = [r"C:\Program Files\OpenRAR\OpenRAR.exe"]
    cfg = {"add": True, "add_quick": False, "extract": True, "extract_here": True, "extract_to": False,
           "test": True}
    files = shell._verbs(cfg, False, app)
    archives = shell._verbs(cfg, True, app)
    assert [k for k, *_ in files] == ["a_add"]
    assert [k for k, *_ in archives] == ["a_add", "b_extract", "c_here", "e_test"]
    assert archives[2][3] == '"C:\\Program Files\\OpenRAR\\OpenRAR.exe" --extract-here "%1"'
    assert ".run" not in shell.ARCHIVE_TYPES


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI needs Windows")
def test_dpapi_roundtrip():
    p = platform.load("win32")
    blob = p.protect("sécret")
    assert blob.startswith("dpapi:") and p.unprotect(blob) == "sécret"


@pytest.mark.skipif(not shutil.which("wine"), reason="wine not installed")
def test_sfx_runs_under_wine(tmp_path, src):
    exe = str(tmp_path / "run.exe")
    ops.create(exe, [str(src)], CreateOptions(sfx=True, sfx_options={"Silent": True, "Overwrite": 1}))
    dest = tmp_path / "wine_out"
    env = dict(os.environ, WINEDEBUG="-all")
    r = subprocess.run(["wine", exe, "/S", f"/D=Z:{dest}"], env=env, timeout=180, capture_output=True)
    assert r.returncode == 0
    assert (dest / "src" / "sub" / "b.bin").read_bytes() == (src / "sub" / "b.bin").read_bytes()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_native_drag_objects():
    """The drop source unpacks on release over a target, never earlier; the data object lists the files."""
    import ctypes

    from openrar_windows import drag as d
    unpacked = []

    def source(result, effect=d.DROPEFFECT_COPY):
        files = d._Files([r"C:\later.txt"])
        s = d._Source(files, lambda: unpacked.append(1) or result)
        s.GiveFeedback(effect | 0x80000000)
        return files, s
    files, s = source([r"C:\ü.txt", r"C:\b.txt"])
    assert s.QueryContinueDrag(0, d.MK_LBUTTON) == d.S_OK and not unpacked
    assert s.QueryContinueDrag(0, 0) == d.DRAGDROP_S_DROP and s.QueryContinueDrag(0, 0) == d.DRAGDROP_S_DROP
    assert unpacked == [1]                                                  # once
    fmt, medium = d.FORMATETC(d.CF_HDROP, None, d.DVASPECT_CONTENT, -1, d.TYMED_HGLOBAL), d.STGMEDIUM()
    assert files.GetData(ctypes.pointer(fmt), ctypes.pointer(medium)) == d.S_OK
    query = ctypes.windll.shell32.DragQueryFileW
    query.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_uint]
    buf = ctypes.create_unicode_buffer(260)
    assert query(medium.handle, 0xFFFFFFFF, None, 0) == 2 and query(medium.handle, 0, buf, 260)
    assert buf.value == r"C:\ü.txt"
    assert source([])[1].QueryContinueDrag(0, 0) == d.DRAGDROP_S_CANCEL       # cancelled or failed
    unpacked.clear()
    assert source(["x"], d.DROPEFFECT_NONE)[1].QueryContinueDrag(0, 0) == d.DRAGDROP_S_CANCEL
    assert source(["x"])[1].QueryContinueDrag(1, d.MK_LBUTTON) == d.DRAGDROP_S_CANCEL
    assert not unpacked
