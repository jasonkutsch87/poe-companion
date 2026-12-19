#!/bin/bash
# Run the Windows app under Wine exactly as a brand-new user gets it: built from the current code, no data, no settings,
# no API key, an empty PoE folder, and an empty browser profile. Everything is wiped at the start of EVERY run.
#   companion/win/test_fresh.sh            new user with nothing (close the window to quit)
#   companion/win/test_fresh.sh existing   new to the app, but already has PoB builds and a loot filter (copies of yours)
# Runs on port 8790, so the Linux companion (8787) keeps running. Skips launcher.py, so it never self-updates over your changes.
# Leftovers of the last run, for debugging: build/fresh/data (companion.log, settings, items) and build/fresh/run.log.
set -e
cd "$(dirname "$0")"
F=$PWD/build/fresh; PORT=8790
stop_app() { pkill -f 'build.fresh.*companion_win\.py' 2>/dev/null || true; }

# replace a test copy that is still open
[ -f build/fresh.pid ] && kill "$(cat build/fresh.pid)" 2>/dev/null && sleep 1
stop_app
for _ in $(seq 20); do ss -ltn | grep -q "127.0.0.1:$PORT " || break; sleep .5; done
if ss -ltn | grep -q "127.0.0.1:$PORT "; then echo "port $PORT is still in use"; exit 1; fi

rm -rf "$F"; mkdir -p "$F/data" "$F/documents/My Games/Path of Exile"
if [ "$1" = existing ]; then
  mkdir -p "$F/documents/Path of Building/Builds"
  cp "$HOME/.var/app/community.pathofbuilding.PathOfBuilding/data/RustyPathOfBuilding1/userdata/Path of Building/Builds/"*.xml "$F/documents/Path of Building/Builds/" || true
  mkdir -p "$F/pob/TreeData/3_30"; touch "$F/pob/Path of Building.exe"   # stand-in PoB install: only the passive tree pictures
  cp ../../tools/pob-headless/pob/src/TreeData/3_30/*-3.* "$F/pob/TreeData/3_30/" || true
  SRC="$HOME/.steam/debian-installation/steamapps/compatdata/238960/pfx/drive_c/users/steamuser/Documents/My Games/Path of Exile"
  cp "$SRC"/*.filter "$F/documents/My Games/Path of Exile/" || true
fi
STAGE_ONLY=1 ./build_zip.sh
cp -r "build/zip/PoE Companion" "$F/app"
[ -n "$TEST_FAKE_VERSION" ] && echo "$TEST_FAKE_VERSION" > "$F/app/app/VERSION"   # test the self-update: pretend to be older

export WINEPREFIX=$HOME/.local/share/wine-pybuild WINEDEBUG=-all WINEDLLOVERRIDES="winemenubuilder.exe=d"
export COMPANION_PORT=$PORT COMPANION_WINDOW=external
export COMPANION_NO_UPDATE=${COMPANION_NO_UPDATE-1}   # never replace the code under test with a release (COMPANION_NO_UPDATE= to test updating)
COMPANION_DATA=$(winepath -w "$F/data" 2>/dev/null); COMPANION_DOCUMENTS=$(winepath -w "$F/documents" 2>/dev/null)
export COMPANION_DATA COMPANION_DOCUMENTS
if [ -f dist/calc/calc-core.zip ]; then COMPANION_CALC_DIR=$(winepath -w "$PWD/dist/calc" 2>/dev/null); export COMPANION_CALC_DIR; fi   # the calculator "download" comes from this PC
if [ -d "$F/pob" ]; then COMPANION_POB=$(winepath -w "$F/pob" 2>/dev/null); export COMPANION_POB; fi
nice -n 10 wine "$F/app/python/pythonw.exe" "$(winepath -w "$F/app/app/companion_win.py" 2>/dev/null)" >"$F/run.log" 2>&1 &
trap 'stop_app; rm -f build/fresh.pid' EXIT
for _ in $(seq 80); do curl -sf "http://127.0.0.1:$PORT/api/version" >/dev/null && break; sleep .5; done
curl -sf "http://127.0.0.1:$PORT/api/version" >/dev/null || { echo "The app did not start:"; cat "$F/run.log" "$F/data/companion.log" 2>/dev/null; exit 1; }
echo "Fresh copy running on http://127.0.0.1:$PORT (data: $F/data)"
python3 -I test_window.py "http://127.0.0.1:$PORT/" & W=$!
echo $W > build/fresh.pid
wait $W || true
