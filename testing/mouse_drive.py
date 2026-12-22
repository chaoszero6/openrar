import json, os, sys, time, subprocess, zipfile
from Xlib import X, display, XK
from Xlib.ext import xtest
state, data = sys.argv[1], sys.argv[2]
d = display.Display(); fails = 0
def st():
    for _ in range(100):
        try: return json.load(open(state))
        except (OSError, ValueError): time.sleep(.1)
def move(x, y): xtest.fake_input(d, X.MotionNotify, x=int(x), y=int(y)); d.sync()
def btn(down): xtest.fake_input(d, X.ButtonPress if down else X.ButtonRelease, 1); d.sync()
def key(name, *mods):
    c = [d.keysym_to_keycode(XK.string_to_keysym(k)) for k in (*mods, name)]
    for k in c: xtest.fake_input(d, X.KeyPress, k); d.sync(); time.sleep(.03)
    for k in reversed(c): xtest.fake_input(d, X.KeyRelease, k); d.sync()
    time.sleep(.6)
def click(p, *mods):
    c = [d.keysym_to_keycode(XK.string_to_keysym(k)) for k in mods]
    move(*p); time.sleep(.05)
    for k in c: xtest.fake_input(d, X.KeyPress, k)
    d.sync(); time.sleep(.05); btn(1); time.sleep(.05); btn(0); time.sleep(.05)
    for k in c: xtest.fake_input(d, X.KeyRelease, k)
    d.sync(); time.sleep(.6)                      # longer than a double click
def drag(a, b):
    move(*a); time.sleep(.1); btn(1); time.sleep(.1)
    for i in range(1, 21): move(a[0] + (b[0]-a[0])*i/20, a[1] + (b[1]-a[1])*i/20); time.sleep(.04)
    time.sleep(.5); btn(0); time.sleep(1.2)
def check(name, ok, extra=""):
    global fails; fails += not ok; print(("ok   " if ok else "FAIL ") + name, extra if not ok else "", flush=True)
def wait(f, t=8):
    e = time.time() + t
    while time.time() < e:
        if f(): return True
        time.sleep(.15)
    return False
ex = lambda *p: os.path.exists(os.path.join(data, *p))
wait(lambda: "a.txt" in (st() or {}).get("rows", {}), 40); time.sleep(1)
R = lambda n: st()["rows"][n]
check("nothing selected at start", st()["selected"] == [])
click(R("a.txt")); click(R("b.txt"), "Control_L"); click(R("c.txt"), "Control_L")
check("ctrl+click selects 3 files", sorted(st()["selected"]) == ["a.txt", "b.txt", "c.txt"], st()["selected"])
drag(R("b.txt"), R("folder")); check("drop asks move/copy", wait(lambda: "Move here" in st()["buttons"]), st())
if "Move here" in st()["buttons"]: click(st()["buttons"]["Move here"])
check("all 3 moved into the folder", wait(lambda: all(ex("folder", n) and not ex(n) for n in ("a.txt", "b.txt", "c.txt"))))
click(R("folder")); key("Return"); check("Enter opens the folder", wait(lambda: st()["path"].endswith("folder")), st()["path"])
key("BackSpace"); check("Backspace goes up", wait(lambda: not st()["path"].endswith("folder")))
drag(R("d.txt"), R("arc.zip"))
if wait(lambda: "Yes" in st()["buttons"]): click(st()["buttons"]["Yes"])
check("file dropped on an archive is added", wait(lambda: "d.txt" in zipfile.ZipFile(os.path.join(data, "arc.zip")).namelist()))
check("the archive is open now", wait(lambda: st()["mode"] == "archive"))
if len(sys.argv) > 3:                         # x,y of another program's folder window, and its folder
    x, y, target = sys.argv[3:6]
    click(R("inside1.txt")); click(R("inside2.txt"), "Control_L")
    drag(R("inside1.txt"), (int(x), int(y)))
    check("archive files dropped on another program's folder window are extracted there",
          wait(lambda: all(os.path.exists(os.path.join(target, n)) for n in ("inside1.txt", "inside2.txt")), 10), os.listdir(target))
print("failures:", fails)
sys.exit(fails)
