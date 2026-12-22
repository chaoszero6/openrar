# Tests that use the real programs

The normal test suites (`shared/tests`, `linux/tests`, `windows/tests`, `android/archive-core/src/test`) check the code.
The scripts here click, type and tap in the running programs. All of them print one line per check, and their exit code
is the number of failures.

| Script | What it does | Needs |
|---|---|---|
| `mouse.sh linux` | Selects files, drags them onto a folder and onto an archive, presses Enter and Backspace; drags small and big files out of archives into another program's window (`drop_target.py`): nothing may open or be unpacked while the button is held, Cancel must work | xvfb, python-xlib |
| `mouse.sh wine` | The same with the Windows version (`drop_target.cpp`) | also Wine and Windows Python with PySide6 |
| `explorer_multiselect.py` | Starts the built `OpenRAR.exe` once per selected file at uneven times, as Explorer does; checks for one archive with every file, with and without "Delete files after archiving" | Wine, xvfb, python-xlib, pillow, `windows/dist/OpenRAR` |
| `packaged_drag.py` | Drags a big file out of the built `OpenRAR.exe` | as above, and `drop_target.exe` |
| `android_ui.py` | Taps through the Android app: compress and delete, add to an archive, test, extract, rename, delete, new folder, 7Z, TAR.XZ, passwords, Enter on a hardware keyboard | adb, an emulator or test phone with the app installed |

`android_ui.py` deletes and recreates `/sdcard/OpenRAR-uitest` on the device and touches nothing else there.

Not covered by any of these: Explorer on a real Windows PC. Before a release, check there once: select several files,
right-click, *Add to archive*; drag files from an archive to a folder window; press Enter on a file.
