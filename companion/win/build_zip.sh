#!/bin/bash
# Build the Windows release files in dist/:
#   PoE-Companion.zip  full install: official (PSF-signed) Windows Python 3.12 + launcher + app\ (first install)
#   app.zip            just the app\ folder: what the launcher downloads from GitHub Releases to update itself
# No packed .exe (Google Drive flagged the PyInstaller one as a virus: packed exe + clipboard + global hotkeys).
# Python comes from the Wine prefix where the python.org installer was run, copied as-is.
set -e
cd "$(dirname "$0")"
PY=$HOME/.local/share/wine-pybuild/drive_c/py312
OUT=build/zip/"PoE Companion"
rm -rf build/zip && mkdir -p "$OUT/app/tools"

# Python: the official files, minus what the app never uses (pip, tests, headers, docs, installed packages)
cp -r "$PY" "$OUT/python"
( cd "$OUT/python"
  rm -rf include libs Scripts Doc Tools NEWS.txt
  rm -rf Lib/site-packages/* Lib/test Lib/idlelib Lib/ensurepip Lib/lib2to3 Lib/pydoc_data Lib/turtledemo Lib/venv
  rm -rf tcl/tix* DLLs/_msi.pyd
  find . -name __pycache__ -type d -prune -exec rm -rf {} + )

# The app: same web page as the Linux companion, plus the two tools it imports
cp companion_win.py ai_chat.py setup_scan.py bases.json icon.ico ../VERSION ../char_tree.py ../pob_save.py ../tree_data.json.gz ../pob_host.py ../pob_host.lua calc.py calc.json ../gem_ocr.py "$OUT/app/"
cp -r ../web "$OUT/app/web"
cp ../../tools/poe_price.py ../../tools/filter_build.py "$OUT/app/tools/"
cp launcher.py "$OUT/"

# Launcher: pythonw = no console window; launcher.py updates app\ from GitHub, then starts it
printf '@echo off\r\nstart "" "%%~dp0python\\pythonw.exe" "%%~dp0launcher.py"\r\n' > "$OUT/PoE Companion.bat"
printf 'PoE Companion\r\n=============\r\n\r\nDouble-click "PoE Companion.bat" to start it.\r\nTip: right-click it > Send to > Desktop (create shortcut).\r\nIt updates itself: each start checks GitHub for a new version (just close and reopen it).\r\n\r\nHotkeys (work while PoE has focus):\r\n  Ctrl+Shift+F9   capture on/off\r\n  Ctrl+Shift+F8   new run (shows the last run'"'"'s total)\r\n  Ctrl+Shift+F10  screenshot\r\n  Ctrl+D          price the gem under the mouse (reads the screen; for the Divine Font)\r\n\r\nPoE must be in Windowed Fullscreen for the price popup to show over the game.\r\nYour data and settings live in %%LOCALAPPDATA%%\\PoE Companion (kept across updates).\r\n' > "$OUT/README.txt"

[ -n "$STAGE_ONLY" ] && exit 0   # test_fresh.sh only needs the folder, not the zips

mkdir -p dist && rm -f dist/PoE-Companion.zip dist/app.zip
( cd build/zip && zip -qr9 ../../dist/PoE-Companion.zip "PoE Companion" )
( cd "$OUT/app" && zip -qr9 ../../../../dist/app.zip . )
ls -la dist/*.zip
