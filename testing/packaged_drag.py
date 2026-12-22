#!/usr/bin/env python3
"""Drags a big file out of the built OpenRAR.exe into another program's window (drop_target.exe) under Wine.

    xvfb-run -a -s "-screen 0 1700x900x24" python3 testing/packaged_drag.py drop_target.exe [work folder]

Checks that nothing opens while the button is held and that the file arrives. Needs python-xlib and pillow."""
import os
import subprocess
import sys
import tempfile
import time
import zipfile

from PIL import Image, ImageChops
from Xlib import X, display
from Xlib.ext import xtest

EXE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "windows/dist/OpenRAR/OpenRAR.exe")
WORK = tempfile.mkdtemp(prefix="drag-", dir=sys.argv[2] if len(sys.argv) > 2 else None)
SIZE = 400_000_000
ENV = dict(os.environ, WINEDEBUG="-all", APPDATA="Z:" + WORK + "/cfg")
os.makedirs(WORK + "/target")
with zipfile.ZipFile(WORK + "/big.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z, z.open("big.bin", "w") as f:
    for _ in range(SIZE // 1_000_000):
        f.write(b"0123456789" * 100_000)
win = lambda p: "Z:" + p.replace("/", "\\")  # noqa: E731
target = subprocess.Popen(["wine", sys.argv[1], win(WORK + "/target")], env=ENV)
time.sleep(3)
app = subprocess.Popen(["wine", EXE, win(WORK + "/big.zip")], env=ENV)
d = display.Display()


def shot(name):
    r = d.screen().root
    g = r.get_geometry()
    i = Image.frombytes("RGB", (g.width, g.height), r.get_image(0, 0, g.width, g.height, X.ZPixmap, 0xffffffff).data,
                        "raw", "BGRX")
    i.save(f"{WORK}/{name}.png")
    return i


def move(x, y):
    xtest.fake_input(d, X.MotionNotify, x=x, y=y)
    d.sync()


def button(down):
    xtest.fake_input(d, X.ButtonPress if down else X.ButtonRelease, 1)
    d.sync()


time.sleep(15)
shot("start")
x, y, tx, ty = 380, 285, 1000, 99       # the file row, and the strip of the target window above the app
move(x, y)
time.sleep(.3)
button(True)
time.sleep(.1)
for k in range(1, 21):
    move(x + (tx - x) * k // 20, y + (ty - y) * k // 20)
    time.sleep(.04)
time.sleep(1)
a = shot("held1")
time.sleep(3)
b = shot("held2")
ok = ImageChops.difference(a, b).getbbox() is None
button(False)
time.sleep(1)
shot("released")
out = WORK + "/target/big.bin"
end = time.time() + 40
while time.time() < end and not (os.path.exists(out) and os.path.getsize(out) == SIZE):
    time.sleep(.3)
arrived = os.path.exists(out) and os.path.getsize(out) == SIZE
time.sleep(2)
shot("end")
print("ok  " if ok else "FAIL", "nothing opens while the button is held")
print("ok  " if arrived else "FAIL", "the file arrives complete")
app.terminate()
target.terminate()
print("pictures:", WORK)
sys.exit(not (ok and arrived))
