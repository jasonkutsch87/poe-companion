#!/usr/bin/env python3
"""Developer tool: package Path of Building's calculator as a separate download, for players who don't have PoB.

  python3 -I companion/win/build_calc.py v2.69.0      (a PoB release tag, fetched into tools/pob-headless/pob)

Writes dist/calc/*.zip and companion/win/calc.json (version, sizes, checksums: the app only accepts these exact files).
Publish them with publish_calc.sh. core = the whole calculator. The biggest timeless jewel tables are separate files, downloaded
only when a build uses that jewel. PoB is MIT licensed (LICENSE.md is in the package, with the licences of the parts it uses).
"""
import hashlib, io, json, os, re, shutil, subprocess, sys, tarfile, zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
POB = os.path.join(HERE, "..", "..", "tools", "pob-headless", "pob")
OUT = os.path.join(HERE, "dist", "calc")
REPO = "https://github.com/jasonkutsch87/poe-companion/releases/download/"
SHEETS = ("skills-3.jpg", "skills-disabled-3.jpg", "mastery-3.png", "mastery-disabled-3.png", "mastery-active-selected-3.png")
BIG = re.compile(r"Data/TimelessJewelData/(\w+)\.zip\.part\d+$")
RUNTIME = ("lua51.dll", "lua-utf8.dll", "zlib1.dll")


def main():
    tag = sys.argv[1]
    with open(os.path.join(HERE, "..", "tree_data.json.gz"), "rb") as fh:
        import gzip
        tree = json.loads(gzip.decompress(fh.read()))["version"]
    tar = tarfile.open(fileobj=io.BytesIO(subprocess.run(["git", "-C", POB, "archive", tag, "src", "runtime", "LICENSE.md"], check=True, capture_output=True).stdout))
    core, big = {}, {}
    for m in tar.getmembers():
        if not m.isfile():
            continue
        data = lambda: tar.extractfile(m).read()
        if m.name == "LICENSE.md":
            core["LICENSE.md"] = data()
        elif m.name.startswith("runtime/"):
            n = m.name[8:]
            if n in RUNTIME or n.startswith("lua/"):
                core[n] = data()
        else:
            n = m.name[4:]
            b = BIG.match(n)
            if b:
                big.setdefault(b.group(1), {})[n] = data()
            elif n.endswith((".lua", ".json")) and not n.startswith(("Export/", "HeadlessWrapper")) or n.startswith("Data/") or n in [f"TreeData/{tree}/{s}" for s in SHEETS]:
                core[n] = data()
    version = tag.lstrip("v")
    core["manifest.xml"] = f'<?xml version="1.0" encoding="UTF-8"?>\n<PoBVersion>\n\t<Version number="{version}" branch="master" platform="win32" />\n</PoBVersion>\n'.encode()
    core["ABOUT.txt"] = (f"The calculator of Path of Building Community {version}, for PoE Companion.\r\nUnmodified files from "
                         "https://github.com/PathOfBuildingCommunity/PathOfBuilding\r\nwithout its window and artwork. Licences: LICENSE.md\r\n").encode()
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT)
    info = {"version": version, "tree": tree, "url": f"{REPO}calc-{version}/", "files": {}}
    for part, files in [("core", core)] + sorted(big.items()):
        p = os.path.join(OUT, f"calc-{part}.zip")
        with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for n in sorted(files):
                z.writestr(zipfile.ZipInfo(n, (2026, 1, 1, 0, 0, 0)), files[n], zipfile.ZIP_STORED if part != "core" else zipfile.ZIP_DEFLATED)
        with open(p, "rb") as fh:
            d = fh.read()
        info["files"][part] = {"size": len(d), "sha256": hashlib.sha256(d).hexdigest(), "unpacked": sum(map(len, files.values()))}
        print(f"{part:16} {len(d) / 1e6:6.1f} MB  ({len(files)} files)")
    with open(os.path.join(HERE, "calc.json"), "w") as fh:
        json.dump(info, fh, indent=1)


if __name__ == "__main__":
    main()
