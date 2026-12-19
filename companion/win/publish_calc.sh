#!/bin/bash
# Publish the calculator download (dist/calc, made by build_calc.py) as its own GitHub release, separate from the app's releases.
# Never marked "latest": installed copies look at the latest release for app updates, and this isn't one.
set -e
cd "$(dirname "$0")"
v=$(python3 -I -c 'import json; print(json.load(open("calc.json"))["version"])')
python3 -I - <<'PY'
import hashlib, json
for n, f in json.load(open("calc.json"))["files"].items():
    assert hashlib.sha256(open(f"dist/calc/calc-{n}.zip", "rb").read()).hexdigest() == f["sha256"], f"{n}: not the file in calc.json, run build_calc.py again"
PY
gh release create "calc-$v" dist/calc/*.zip --latest=false --title "Calculator $v (optional download)" --notes "The calculator of [Path of Building Community $v](https://github.com/PathOfBuildingCommunity/PathOfBuilding) (MIT licence, unmodified files, without its window). PoE Companion downloads it only if you choose the built-in calculator. You don't need to download anything here yourself."
gh release view --json tagName -q '"latest is still: " + .tagName'
