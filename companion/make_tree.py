#!/usr/bin/env python3
"""Developer tool: build companion/tree_data.json.gz, the passive tree both apps ship. Run it after a league patch:

  python3 -I companion/make_tree.py 3_30

Sources: GGG's public skill tree export (data/tree/data.json, github.com/grindinggear/skilltree-export) and the cluster jewel
tables of the local Path of Building copy (tools/pob-headless/pob). No artwork is included; icons come from the player's own PoB.
"""
import gzip, json, os, subprocess, sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
POB = os.path.join(ROOT, "tools", "pob-headless")
SHEETS = ("skills-3.jpg", "skills-disabled-3.jpg", "mastery-3.png", "mastery-disabled-3.png", "mastery-active-selected-3.png")
NODE = ("name", "icon", "inactiveIcon", "activeIcon", "stats", "group", "orbit", "orbitIndex", "out", "in", "classStartIndex", "isMastery",
        "isKeystone", "isNotable", "isJewelSocket", "isProxy", "isAscendancyStart", "ascendancyName", "expansionJewel")
LUA = r'''
local d = dofile(arg[1])
local function q(s) return '"' .. tostring(s):gsub('[\\"]', '\\%0'):gsub("\n", "\\n") .. '"' end
local function enc(v)
  if type(v) ~= "table" then return type(v) == "string" and q(v) or tostring(v) end
  local o = {}
  if #v > 0 and v[0] == nil then for _, x in ipairs(v) do o[#o + 1] = enc(x) end return "[" .. table.concat(o, ",") .. "]" end
  if next(v) == nil then return "[]" end
  for k, x in pairs(v) do o[#o + 1] = q(k) .. ":" .. enc(x) end
  return "{" .. table.concat(o, ",") .. "}"
end
io.write(enc(d))
'''


def main():
    version = sys.argv[1]
    with open(os.path.join(ROOT, "data", "tree", "data.json"), encoding="utf-8") as fh:
        d = json.load(fh)
    nodes = {}
    for i, n in d["nodes"].items():
        m = {k: n[k] for k in NODE if k in n}
        if n.get("masteryEffects"):
            m["masteryEffects"] = [{"effect": e["effect"], "stats": e["stats"]} for e in n["masteryEffects"]]
        nodes[i] = m
    sprites = {}
    for key, zooms in d["sprites"].items():
        z = zooms.get("0.3835") or {}
        f = z.get("filename", "").split("/")[-1].split("?")[0]
        if f in SHEETS:
            sprites[key] = {"f": f, "c": {k: [c["x"], c["y"], c["w"], c["h"]] for k, c in z["coords"].items()}}
    short = lambda a: {"id": a["id"], "name": a["name"]}
    lua = subprocess.run([os.path.join(POB, "luajit-src", "src", "luajit"), "-", os.path.join(POB, "pob", "src", "Data", "ClusterJewels.lua")],
                         input=LUA, capture_output=True, text=True, check=True).stdout
    cl = json.loads(lua)
    for j in cl["jewels"].values():
        j["skills"] = {k: {x: s[x] for x in ("name", "icon", "masteryIcon", "stats", "enchant") if x in s} for k, s in j["skills"].items()}
    out = {"version": version, "constants": {k: d["constants"][k] for k in ("skillsPerOrbit", "orbitRadii")},
           "classes": [{"name": c["name"], "ascendancies": [short(a) for a in c["ascendancies"]]} for c in d["classes"]],
           "alternate_ascendancies": [short(a) for a in d.get("alternate_ascendancies", [])],
           "groups": {k: {"x": g["x"], "y": g["y"], "nodes": g.get("nodes", [])} for k, g in d["groups"].items()},
           "nodes": nodes, "icons": sprites, "cluster": cl}
    path = os.path.join(ROOT, "companion", "tree_data.json.gz")
    with open(path, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0, filename="") as fh:
        fh.write(json.dumps(out, separators=(",", ":"), ensure_ascii=False).encode())
    print(path, os.path.getsize(path) // 1024, "KB")


if __name__ == "__main__":
    main()
