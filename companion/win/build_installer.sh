#!/bin/bash
# Build dist/PoE-Companion-Setup.exe (Inno Setup 6 under Wine) from the folder build_zip.sh stages.
# One-time setup (done 2026-12-05): Inno Setup 6.7.4 installed to C:\InnoSetup in the Wine prefix below.
set -e
cd "$(dirname "$0")"
[ -d "build/zip/PoE Companion/app" ] || ./build_zip.sh >/dev/null
export WINEPREFIX=$HOME/.local/share/wine-pybuild WINEDEBUG=-all WINEDLLOVERRIDES="winemenubuilder.exe=d"   # keep Wine out of the Linux menu
nice -n 19 wine 'C:\InnoSetup\ISCC.exe' /Q "/DAppVersion=$(cat ../VERSION)" installer.iss
ls -la dist/PoE-Companion-Setup.exe
