#!/usr/bin/env python3
"""Selecting several files in Explorer starts one OpenRAR process per file. This starts the built Windows program the
same way, at uneven times, and checks that one archive with every file comes out.

    xvfb-run -a -s "-screen 0 1200x800x24" python3 testing/explorer_multiselect.py [work folder]

Needs wine, python-xlib and windows/dist/OpenRAR (WINEPREFIX is used as set)."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

from Xlib import X, XK, display
from Xlib.ext import xtest

EXE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "windows/dist/OpenRAR/OpenRAR.exe")
WORK = tempfile.mkdtemp(prefix="explorer-", dir=sys.argv[1] if len(sys.argv) > 1 else None)
ENV = dict(os.environ, WINEDEBUG="-all", APPDATA="Z:" + WORK + "/cfg")
DELAYS = (0, 0.1, 0.1, 0.9, 1.8)          # seconds between two starts
NAMES = [f"file {i}.txt" for i in range(1, len(DELAYS) + 1)]
fails = 0


def check(name, ok, extra=""):
    global fails
    fails += not ok
    print(("ok   " if ok else "FAIL ") + name, "" if ok else extra, flush=True)


def until(f, t=40):
    end = time.time() + t
    while time.time() < end:
        if f():
            return True
        time.sleep(0.2)
    return False


def key(d, name, *mods):
    codes = [d.keysym_to_keycode(XK.string_to_keysym(k)) for k in (*mods, name)]
    for c in codes:
        xtest.fake_input(d, X.KeyPress, c)
    for c in reversed(codes):
        xtest.fake_input(d, X.KeyRelease, c)
    d.sync()
    time.sleep(0.5)


def run(mode, title, during=None):
    folder = os.path.join(WORK, title)
    os.makedirs(folder)
    for n in NAMES:
        with open(os.path.join(folder, n), "w") as f:
            f.write(n)
    procs = []
    for n, delay in zip(NAMES, DELAYS):
        time.sleep(delay)
        procs.append(subprocess.Popen(["wine", EXE, mode, "Z:" + os.path.join(folder, n).replace("/", "\\")], env=ENV,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
    if during:
        during(folder, procs)
    done = until(lambda: all(p.poll() is not None for p in procs))
    check(f"{title}: every process ended", done, [p.poll() for p in procs])
    for p in procs:
        if p.poll() is None:
            p.kill()
    zips = [n for n in os.listdir(folder) if n.endswith(".zip")]
    check(f"{title}: one archive", len(zips) == 1, os.listdir(folder))
    for z in zips:
        got = sorted(zipfile.ZipFile(os.path.join(folder, z)).namelist())
        check(f"{title}: all {len(NAMES)} files in it", got == NAMES, got)
    return folder


def dialog(delete):
    def drive(folder, procs):
        # only the process with the window stays
        check("dialog: one window for all files", until(lambda: sum(p.poll() is None for p in procs) == 1),
              [p.poll() for p in procs])
        time.sleep(3)
        d = display.Display()
        if delete:
            xtest.fake_input(d, X.MotionNotify, x=667, y=248)      # "Delete files after archiving", 1200x800 screen
            for kind in (X.ButtonPress, X.ButtonRelease):
                xtest.fake_input(d, kind, 1)
            d.sync()
            time.sleep(0.5)
        subprocess.run([sys.executable, "-c", SHOT, os.path.join(WORK, "dialog.png")], check=False)
        key(d, "Return")
        time.sleep(2)
        if delete:
            subprocess.run([sys.executable, "-c", SHOT, os.path.join(WORK, "after.png")], check=False)
    return drive


SHOT = """
import sys
from Xlib import display, X
from PIL import Image
d = display.Display(); r = d.screen().root; g = r.get_geometry()
i = r.get_image(0, 0, g.width, g.height, X.ZPixmap, 0xffffffff)
Image.frombytes('RGB', (g.width, g.height), i.data, 'raw', 'BGRX').save(sys.argv[1])
"""

run("--add-quick", "quick")
f = run("--add-dialog", "dialog", dialog(False))
check("dialog: originals kept", all(os.path.exists(os.path.join(f, n)) for n in NAMES), os.listdir(f))
f = run("--add-dialog", "dialog with delete", dialog(True))
check("dialog with delete: originals gone", not any(os.path.exists(os.path.join(f, n)) for n in NAMES), os.listdir(f))
print("failures:", fails, " work folder:", WORK)
if not fails and len(sys.argv) < 2:
    shutil.rmtree(WORK)
sys.exit(fails)
