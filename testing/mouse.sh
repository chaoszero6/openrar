#!/bin/bash
# Drives the desktop app with real mouse and key events on a virtual screen: select, drag onto a folder, Enter, drag out.
#   testing/mouse.sh linux     the app from source, with linux/.venv
#   testing/mouse.sh wine      with Windows Python under Wine: set WINPY=.../python.exe (needs PySide6), and
#                              DROP_TARGET=.../drop_target.exe (built from drop_target.cpp) to test dragging into another program
# PY = a Python with python-xlib. Needs xvfb.
cd "$(dirname "$0")/.." || exit 2
ROOT=$PWD PY=${PY:-python3}
[ -n "$IN_XVFB" ] || IN_XVFB=1 exec xvfb-run -a -s "-screen 0 1700x900x24" "$ROOT/testing/mouse.sh" "$@"
W=$(mktemp -d); mkdir -p "$W/data/folder" "$W/cfg" "$W/target"
for n in a b c d; do echo $n > "$W/data/$n.txt"; done
(cd "$W" && echo 1 > inside1.txt && echo 2 > inside2.txt && python3 -m zipfile -c data/arc.zip inside1.txt inside2.txt
 python3 - <<'P'
import zipfile
block = bytes(range(256)) * 4000
with zipfile.ZipFile("data/big.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
    for n in ("big1.bin", "big2.bin"):
        with z.open(n, "w", force_zip64=True) as f:
            for _ in range(390): f.write(block)
            f.write(bytes(400_000_000 - 390 * len(block)))
    z.writestr("small.txt", "small")
P
)
mkdir "$W/tmp"; export TEMP_ROOT=$W/tmp XDG_CONFIG_HOME=$W/cfg; unset QT_QPA_PLATFORM
if [ "$1" = wine ]; then
    export WINEDEBUG=-all APPDATA="Z:$W/cfg" ORAR_TEMP="Z:$W/tmp"
    [ -n "$DROP_TARGET" ] && { wine "$DROP_TARGET" "Z:${W//\//\\}\\target" & sleep 2; }
    ORAR_ROOT="Z:$ROOT" wine "$WINPY" "Z:$ROOT/testing/mouse_app.py" "Z:$W/data" "Z:$W/state.json" > "$W/app.log" 2>&1 & A=$!
    timeout 110 "$PY" testing/mouse_drive.py "$W/state.json" "$W/data" ${DROP_TARGET:+1200 480 "$W/target"}
else
    linux/.venv/bin/python testing/drop_target.py "$W/target" > "$W/target.log" 2>&1 & B=$!
    export ORAR_TEMP="$W/tmp"
    ORAR_ROOT=$ROOT linux/.venv/bin/python testing/mouse_app.py "$W/data" "$W/state.json" > "$W/app.log" 2>&1 & A=$!
    timeout 110 "$PY" testing/mouse_drive.py "$W/state.json" "$W/data" 1100 480 "$W/target"
fi
R=$?
kill $A $B 2>/dev/null
grep -vE "propagate|^$" "$W/app.log" | tail -5; cat "$W/target.log" 2>/dev/null; echo "log: $W/app.log"
rm -rf "${W:?}/tmp" "${W:?}/target" "${W:?}/data"
exit $R
