#!/usr/bin/env python3
"""Taps through the Android app on an emulator or test phone and checks the files it makes.

    python3 testing/android_ui.py [adb serial [section ...]]

Needs the app installed (./gradlew installDebug). Works only inside /sdcard/OpenRAR-uitest, which it deletes and
recreates. Prints one line per check; the exit code is the number of failures."""
import io
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zipfile

PKG = "io.github.chaoszero6.openrar"
ROOT = "/sdcard/OpenRAR-uitest"
ADB = ["adb"] + (["-s", sys.argv[1]] if len(sys.argv) > 1 else [])
failures = 0


def sh(cmd, binary=False):
    r = subprocess.run(ADB + ["exec-out", cmd], capture_output=True, timeout=60).stdout
    return r if binary else r.decode("utf-8", "replace").strip()


def nodes():
    for _ in range(5):
        x = sh("uiautomator dump /sdcard/ui.xml >/dev/null 2>&1; cat /sdcard/ui.xml")
        try:
            return list(ET.fromstring(x).iter("node"))
        except ET.ParseError:
            time.sleep(0.3)
    return []


def find(label, exact=True):
    for n in nodes():
        for v in (n.get("text"), n.get("content-desc")):
            if v and (v == label if exact else label in v):
                a, b, c, d = map(int, re.findall(r"\d+", n.get("bounds")))
                return (a + c) // 2, (b + d) // 2
    return None


def wait(label, exact=True, t=12):
    end = time.time() + t
    while time.time() < end:
        p = find(label, exact)
        if p:
            return p
    return None


def tap(label, exact=True, long=False):
    p = wait(label, exact)
    if not p:
        sh("screencap -p /sdcard/ui-fail.png")
        raise RuntimeError(f"not on screen: {label!r}; there is: {[n.get('text') for n in nodes() if n.get('text')]}")
    x, y = p
    sh(f"input swipe {x} {y} {x} {y} 1000" if long else f"input tap {x} {y}")
    time.sleep(0.4)


def scroll_to(label):
    for _ in range(4):
        if find(label):
            return
        sh("input swipe 540 1500 540 900 300")
        time.sleep(0.3)


def check(name, ok, extra=""):
    global failures
    failures += not ok
    print(("ok   " if ok else "FAIL ") + name, "" if ok else extra, flush=True)


def files(d=""):
    return sorted(sh(f"cd {ROOT}/{d} && find . -type f").replace("./", "").split("\n")) if exists(d) else []


def exists(p):
    return sh(f"[ -e '{ROOT}/{p}' ] && echo y") == "y"


def until(f, t=12):
    end = time.time() + t
    while time.time() < end:
        if f():
            return True
        time.sleep(0.3)
    return False


def zip_names(p):
    return sorted(n for n in zipfile.ZipFile(io.BytesIO(sh(f"cat '{ROOT}/{p}'", True))).namelist() if not n.endswith("/"))


def select(*names):
    for _ in range(3):                      # a busy emulator can take the long press for a tap, which opens the file
        tap(names[0], long=True)
        if wait("1 selected", t=4):
            break
        sh("input keyevent 4")
    for n in names[1:]:
        tap(n)


def set_name(text):
    """The dialog opens with the name (without extension) selected, so typing replaces it."""
    time.sleep(0.8)
    sh(f"input text '{text}'")


def hide_keyboard():
    time.sleep(1.5)
    if "mInputShown=true" in sh("dumpsys input_method | grep mInputShown"):
        sh("input keyevent 4")
        time.sleep(1)


def section(name, f):
    try:
        f()
    except Exception as exc:  # noqa: BLE001 - keep testing the rest
        check(name, False, str(exc)[:400])
        restart()


def restart(folder=True):
    sh(f"am force-stop {PKG}; am start -W -n {PKG}/.MainActivity >/dev/null")
    if folder:
        scroll_to("OpenRAR-uitest")
        tap("OpenRAR-uitest")


def compress_and_delete():
    select("a.txt", "b.txt", "c.txt", "folder")
    check("4 items selected", bool(wait("4 selected")))
    tap("Compress")
    check("suggested name is the folder name", bool(wait("OpenRAR-uitest", False)))
    scroll_to("Delete the files after archiving")
    tap("Test the archive afterwards")
    tap("Delete the files after archiving")
    tap("Create")
    check("archive created", until(lambda: exists("OpenRAR-uitest.zip")))
    check("originals deleted", until(lambda: not any(map(exists, ("a.txt", "b.txt", "c.txt", "folder")))), files())
    check("all selected files are in it", zip_names("OpenRAR-uitest.zip") == ["a.txt", "b.txt", "c.txt", "folder/in.txt"],
          zip_names("OpenRAR-uitest.zip"))


def add_to_existing_and_delete():
    select("d.txt", "e.txt")
    tap("Compress")
    scroll_to("Delete the files after archiving")
    tap("Delete the files after archiving")
    check("offers to add to the existing archive", bool(wait("Add to the existing", False)))
    tap("Create")
    check("originals deleted after adding", until(lambda: not exists("d.txt") and not exists("e.txt")), files())
    n = zip_names("OpenRAR-uitest.zip")
    check("files added next to the old ones", len(n) == 6 and "d.txt" in n and "e.txt" in n, n)


def open_extract_edit():
    restart()
    tap("OpenRAR-uitest.zip")
    check("archive opens", bool(wait("6 files", False)))
    tap("Test")
    check("test finds no errors", bool(wait("No errors found", False)))
    tap("OK")
    tap("Information")
    check("information", bool(wait("Folders")))
    tap("Close")
    select("a.txt", "b.txt")
    tap("Extract selected")
    tap("Extract")
    check("selected files extracted", until(lambda: len(files("OpenRAR-uitest")) == 2), files("OpenRAR-uitest"))
    check("only those two", files("OpenRAR-uitest") == ["a.txt", "b.txt"], files("OpenRAR-uitest"))
    if find("Clear selection"):
        tap("Clear selection")
    select("c.txt")
    tap("Rename")
    set_name("renamed")
    sh("input keyevent 66")                       # Enter confirms the dialog
    check("rename in archive", until(lambda: "renamed.txt" in zip_names("OpenRAR-uitest.zip")))
    select("renamed.txt")
    tap("Delete")
    tap("Delete")
    check("delete in archive", until(lambda: "renamed.txt" not in zip_names("OpenRAR-uitest.zip")))


def browse():
    restart()
    tap("More")
    tap("New folder")
    set_name("made")
    sh("input keyevent 66")
    check("new folder", until(lambda: exists("made")))
    select("made")
    tap("Rename")
    set_name("made2")
    sh("input keyevent 66")
    check("rename folder", until(lambda: exists("made2")))
    select("made2")
    tap("Delete")
    tap("Delete")
    check("delete folder", until(lambda: not exists("made2")))
    # hardware keyboard: arrow keys move, Enter opens
    for _ in range(12):
        sh("input keyevent 20")
        if any(n.get("focused") == "true" and any(c.get("text") == "keys" for c in n.iter("node")) for n in nodes()):
            break
    sh("input keyevent 66")
    check("Enter opens the focused folder", bool(wait(f"{ROOT.replace('/sdcard', '/storage/emulated/0')}/keys")))


def formats():
    for label, ext in (("7Z", "7z"), ("TAR.XZ", "tar.xz")):
        restart()
        select("x.txt", "empty.txt")
        tap("Compress")
        tap("ZIP")
        tap(label)
        scroll_to("Delete the files after archiving")
        tap("Test the archive afterwards")
        tap("Create")
        check(f"{label} created", until(lambda: exists(f"OpenRAR-uitest.{ext}")))
        wait("Open")
        tap(f"OpenRAR-uitest.{ext}")
        check(f"{label} lists both files", bool(wait("2 files", False)))
        tap("Extract")
        tap("Other folder")
        tap(f"{ROOT.replace('/sdcard', '/storage/emulated/0')}/", exact=False)
        sh("input keyevent KEYCODE_MOVE_END")
        sh(f"input text '-{ext}'")
        hide_keyboard()                     # it slides in and moves the button
        sh(f"screencap -p /sdcard/ui-{ext}.png")
        tap("Extract")
        check(f"{label} extracted with the empty file",
              until(lambda: files(f"OpenRAR-uitest-{ext}") == ["empty.txt", "x.txt"]), files(f"OpenRAR-uitest-{ext}"))


def password():
    restart()
    select("x.txt")
    tap("Compress")
    scroll_to("Password (optional, AES-256)")
    tap("Password (optional, AES-256)")
    sh("input text 'secret'")
    hide_keyboard()
    scroll_to("Repeat password")
    tap("Repeat password")
    sh("input text 'secret'")
    hide_keyboard()
    tap("Create")
    check("encrypted ZIP created", until(lambda: exists("x.zip")))
    z = zipfile.ZipFile(io.BytesIO(sh(f"cat {ROOT}/x.zip", True)))
    check("it is encrypted", bool(z.infolist()[0].flag_bits & 1))
    restart()
    tap("x.zip")
    tap("Test")
    wait("x.zip is encrypted", False)
    sh("input text 'wrong'; input keyevent 66")
    check("wrong password is reported", bool(wait("Wrong password")))
    tap("Remember until I close OpenRAR")
    tap("Password")
    sh("input text 'secret'; input keyevent 66")
    check("right password works", bool(wait("No errors found", False)))
    tap("OK")
    tap("More")
    tap("Close archive")
    tap("x.zip")
    tap("Test")
    check("remembered password: tested without asking", bool(wait("No errors found", False)))
    tap("OK")
    tap("More")
    tap("Forget remembered passwords")
    tap("More")
    tap("Close archive")
    tap("x.zip")
    tap("Test")
    check("asks again after Forget", bool(wait("x.zip is encrypted", False)))


def main():
    if sh("getprop sys.boot_completed") != "1":
        sys.exit("no booted device")
    sh("settings put global hide_error_dialogs 1")   # a slow emulator's "System UI isn't responding" box covers the app
    sh(f"appops set {PKG} MANAGE_EXTERNAL_STORAGE allow; pm grant {PKG} android.permission.WRITE_EXTERNAL_STORAGE")
    sh(f"rm -rf {ROOT}; mkdir -p {ROOT}/folder {ROOT}/keys; cd {ROOT}; for n in a b c d e x; do echo $n > $n.txt; done; "
       "echo in > folder/in.txt; : > empty.txt")
    restart()
    for f in (compress_and_delete, add_to_existing_and_delete, open_extract_edit, browse, formats, password):
        if not sys.argv[2:] or f.__name__ in sys.argv[2:]:
            section(f.__name__, f)
    print("failures:", failures)
    sys.exit(failures)


main()
