"""Passive tree + upgrade plan data for the Characters tab. Local files only: no network, no PoB run.

Tree:   companion/tree_data.json.gz (built by make_tree.py from GGG's public tree export).
Player: a saved Path of Building build (pob_save.py), or on Linux an older data/<char>_passives.json.
Icons:  the sprite sheets in the player's own Path of Building folder (TreeData/<version>/). Without them, nodes are plain dots.
Plan:   data/companion/plans/<char>.json, written by Claude (format: see tools/plan.py). Linux only.
"""
import gzip, json, math, os, re, threading

ANGLES16 = [0, 30, 45, 60, 90, 120, 135, 150, 180, 210, 225, 240, 270, 300, 315, 330]
ANGLES40 = [0, 10, 20, 30, 40, 45, 50, 60, 70, 80, 90, 100, 110, 120, 130, 135, 140, 150, 160, 170,
            180, 190, 200, 210, 220, 225, 230, 240, 250, 260, 270, 280, 290, 300, 310, 315, 320, 330, 340, 350]
SPRITES = ("skills-3.jpg", "skills-disabled-3.jpg", "mastery-3.png", "mastery-disabled-3.png",
           "mastery-active-selected-3.png")


def _clean(s):
    """'[Barkskin::20|Barkskin]' -> 'Barkskin'"""
    return re.sub(r"\[(?:[^\]|]*\|)?([^\]]*)\]", r"\1", s)


class CharTree:
    def __init__(self, root, treedata=None):
        self.root = root
        self.file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tree_data.json.gz")
        self.treedata = treedata or (lambda: [os.path.join(root, "tools", "pob-headless", "pob", "src", "TreeData")])   # where icon sheets may be
        self.plans = os.path.join(root, "data", "companion", "plans")
        self.lock = threading.Lock()
        self._raw = None
        self._static = None
        self._char = {}      # char -> (mtime, summary)

    # ---------- static tree
    def raw(self):
        with self.lock:
            if self._raw is None:
                with gzip.open(self.file, "rt", encoding="utf-8") as fh:
                    self._raw = json.load(fh)
            return self._raw

    def _pos(self, gx, gy, orbit, idx):
        c = self.raw()["constants"]
        n = c["skillsPerOrbit"][orbit]
        a = ANGLES16[idx] if n == 16 else ANGLES40[idx] if n == 40 else 360 * idx / n
        a, r = math.radians(a), c["orbitRadii"][orbit]
        return round(gx + math.sin(a) * r, 1), round(gy - math.cos(a) * r, 1)

    @staticmethod
    def _kind(n):
        return ("start" if "classStartIndex" in n else "ascstart" if n.get("isAscendancyStart") else
                "mastery" if n.get("isMastery") else "keystone" if n.get("isKeystone") else
                "socket" if n.get("isJewelSocket") else "notable" if n.get("isNotable") else "small")

    def _node(self, n, gx, gy, gid):
        x, y = self._pos(gx, gy, n.get("orbit", 0), n.get("orbitIndex", 0))
        d = {"x": x, "y": y, "cx": round(gx, 1), "cy": round(gy, 1), "g": gid, "o": n.get("orbit", 0), "k": self._kind(n), "n": n.get("name", "").strip(),
             "i": n.get("icon", ""), "s": [_clean(s) for s in n.get("stats", [])]}
        if d["k"] == "mastery":      # sheets are keyed by the state-specific icon
            d["i"], d["ia"] = n.get("inactiveIcon") or d["i"], n.get("activeIcon") or d["i"]
        if n.get("ascendancyName"):
            d["a"] = n["ascendancyName"]
        return d

    def static(self):
        """Slim tree for the page: nodes with coordinates, edges, icon coordinates, bloodline names."""
        if self._static is None:
            raw = self.raw()
            nodes, edges = {}, []
            for nid, n in raw["nodes"].items():
                g = raw["groups"].get(str(n.get("group")))
                if not g or n.get("isProxy") or n.get("expansionJewel", {}).get("parent"):
                    continue   # cluster jewel placeholders: the real ones come with the character
                nodes[nid] = self._node(n, g["x"], g["y"], n["group"])
                if "classStartIndex" in n:
                    nodes[nid]["c"] = n["classStartIndex"]
            for nid in nodes:
                for o in raw["nodes"][nid].get("out", []):
                    a, b = nodes[nid], nodes.get(str(o))
                    if b and a.get("a") == b.get("a") and not {"mastery", "start"} & {a["k"], b["k"]}:
                        edges.append([nid, str(o)])
            self._static = {"nodes": nodes, "edges": edges, "icons": raw["icons"], "radii": raw["constants"]["orbitRadii"],
                            "bloodlines": [{"id": a["id"], "name": a["name"]} for a in raw.get("alternate_ascendancies", [])]}
        return self._static

    def sprite(self, name):
        """Path of a whitelisted sprite sheet from the newest local PoB tree, or None."""
        if name not in SPRITES:
            return None
        for base in filter(os.path.isdir, self.treedata()):
            vers = sorted((d for d in os.listdir(base) if re.fullmatch(r"3_\d+", d)), key=lambda d: int(d[2:]), reverse=True)
            vers.sort(key=lambda d: d != self.raw()["version"])   # the sheet must belong to our tree's icon positions
            for v in vers[:1]:
                if os.path.exists(os.path.join(base, v, name)) and v == self.raw()["version"]:
                    return os.path.join(base, v, name)
        return None

    # ---------- one character
    def char(self, char):
        """Allocated nodes, cluster jewel nodes and a readable summary. None when there's no data."""
        pf = os.path.join(self.root, "data", f"{char}_passives.json")
        if not (os.path.exists(pf) and os.path.exists(self.file)):
            return None
        mt = os.path.getmtime(pf)
        if char in self._char and self._char[char][0] == mt:
            return self._char[char][1]
        with open(pf) as fh:
            p = json.load(fh)
        raw, st = self.raw(), self.static()
        alloc = [str(h) for h in p.get("hashes", []) if str(h) in st["nodes"]]
        ex = {str(h) for h in p.get("hashes_ex", [])}
        extra, by_skill, links = {}, {}, []
        for slot, j in (p.get("jewel_data") or {}).items():
            sub = j.get("subgraph") or {}
            for k, n in sub.get("nodes", {}).items():
                g = sub["groups"][n["group"]]
                eid = f"e{k}"
                extra[eid] = self._node(n, g["x"], g["y"], n["group"])
                by_skill.setdefault(str(n.get("skill")), eid) if n.get("isJewelSocket") else None
                if k in ex:
                    alloc.append(eid)
                links += [(slot, str(i), eid) for i in n.get("in", []) + n.get("out", [])]   # some links are listed on one end only
        edges, seen = [], set()
        for slot, src, eid in links:
            sub = p["jewel_data"][slot]["subgraph"]["nodes"]
            a = f"e{src}" if src in sub else by_skill.get(src) or (src if src in st["nodes"] else None)
            if a and frozenset((a, eid)) not in seen and "mastery" not in (extra[eid]["k"], (extra.get(a) or st["nodes"].get(a))["k"]):
                seen.add(frozenset((a, eid)))
                edges.append([a, eid])
        jewels = [" ".join(x for x in (i.get("name"), i.get("typeLine")) if x) for i in p.get("items", [])]
        num = lambda v: v if isinstance(v, int) else 0
        out = self._result(mt, alloc, extra, edges, p.get("mastery_effects") or {}, num(p.get("character")), num(p.get("ascendancy")),
                           num(p.get("alternate_ascendancy")), jewels)
        self._char[char] = (mt, out)
        return out

    def _result(self, time, alloc, extra, edges, mastery, cls, ai, bi, jewels, version=None):
        raw, both = self.raw(), {**self.static()["nodes"], **extra}
        masteries = {}
        for nid, eff in mastery.items():
            for e in raw["nodes"].get(str(nid), {}).get("masteryEffects", []):
                if str(e["effect"]) == str(eff):
                    masteries[str(nid)] = [_clean(s) for s in e["stats"]]
        asc = raw["classes"][cls]["ascendancies"] if 0 <= cls < len(raw["classes"]) else []
        alts = raw["alternate_ascendancies"]
        blood = alts[bi - 1] if 0 < bi <= len(alts) else None
        pick = lambda k, ascend=False: sorted({both[i]["n"] for i in alloc if both[i]["k"] == k and bool(both[i].get("a")) == ascend})
        main = [i for i in alloc if not both[i].get("a") and both[i]["k"] != "start"]
        return {"time": time, "alloc": alloc, "extra": extra, "edges": edges, "masteries": masteries, "cls": cls,
                "asc": asc[ai - 1]["id"] if 0 < ai <= len(asc) else None, "bloodline": blood,
                "summary": {"points": len(main), "ascPoints": sum(1 for i in alloc if both[i].get("a") and both[i]["k"] != "ascstart"),
                            "keystones": pick("keystone"), "notables": pick("notable"), "ascNotables": pick("notable", True), "jewels": jewels,
                            "old_tree": version if version and version != raw["version"] else None}}

    # ---------- from a Path of Building save
    def from_pob(self, tree, time):
        """tree = pob_save.load()["tree"]. Same result as char()."""
        st, wanted = self.static()["nodes"], set(tree["nodes"])
        extra, edges = {}, []
        for sock, item in tree["jewels"].items():
            ej = self.raw()["nodes"].get(sock, {}).get("expansionJewel")
            if sock in st and sock in wanted and ej and ej.get("size") == 2:
                self._cluster(tree, wanted, sock, sock, ej, item, 0x10000, extra, edges)
        alloc = [n for n in tree["nodes"] if n in st or n in extra]
        return self._result(time, alloc, extra, edges, tree["masteries"], tree["cls"], tree["asc"], tree["blood"],
                            [j["name"] for j in tree["jewels"].values()], tree["version"])

    def _cluster_info(self, item):
        """What a cluster jewel adds, from its mod lines."""
        cl = self.raw()["cluster"]
        base = next((b for b in cl["jewels"] if b in item["name"]), None)
        if not base:
            return None
        J, low = cl["jewels"][base], [m.lower() for m in item["mods"]]
        find = lambda rx: next((int(m.group(1)) for m in (re.fullmatch(rx, l) for l in low) if m), None)
        info = {"J": J, "key": next((k for k in cl["keystones"] if f"adds {k.lower()}" in low), None),
                "notables": sorted((n for n in cl["notableSortOrder"] if f"1 added passive skill is {n.lower()}" in low), key=lambda n: cl["notableSortOrder"][n]),
                "also": [m.split(": ", 1)[1] for m in item["mods"] if m.lower().startswith("added small passive skills also grant: ")]}
        over = find(r"adds (\d+) jewel socket passive skills?")
        info["sockets"] = over if over is not None else 1 if "1 added passive skill is a jewel socket" in low else find(r"(\d+) added passive skills are jewel sockets") or 0
        nothing = find(r"adds (\d+) small passive skills? which grants? nothing") or 0
        n = find(r"adds (\d+) passive skills") or int(item["meta"].get("Cluster Jewel Node Count") or 0)
        info["count"] = max(J["minNodes"], min(J["maxNodes"], n)) if n else info["sockets"] + len(info["notables"]) + nothing
        info["skill"] = J["skills"].get(item["meta"].get("Cluster Jewel Skill")) or {"name": "Nothingness", "icon": "", "stats": []}
        return info

    def _cluster(self, tree, wanted, parent, parent_id, ej, item, gid, extra, edges):
        """Lay out one cluster jewel the way PoB does (PassiveSpec.lua, BuildSubgraph): same node ids, same positions."""
        raw, info = self.raw(), self._cluster_info(item)
        proxy = raw["nodes"].get(str(ej.get("proxy")))
        if not info or not proxy:
            return
        J, si, g = info["J"], info["J"]["sizeIndex"], raw["groups"][str(proxy["group"])]
        gid += ej["index"] << 6 if ej["size"] == 2 else ej["index"] << 9 if ej["size"] == 1 else 0
        first, gkey, by_name = gid + (si << 4), f"c{gid + (si << 4)}", raw["cluster_names"] if "cluster_names" in raw else None
        if by_name is None:   # notables and keystones that only exist on cluster jewels
            by_name = raw["cluster_names"] = {}
            for n in raw["nodes"].values():
                if n.get("isNotable") or n.get("isKeystone"):
                    if n.get("name") not in by_name or "group" not in n:
                        by_name[n["name"]] = n

        def put(nid, src, orbit, idx, **kw):
            extra[nid] = self._node(dict(src, orbit=orbit, orbitIndex=idx, **kw), g["x"], g["y"], gkey)
        if info["key"]:
            put(str(first), by_name.get(info["key"], {"name": info["key"], "isKeystone": True}), 0, 0)
            edges.append([parent_id, str(first)])
            return
        size, count, socks, places = J["size"], info["count"], info["sockets"], {}

        # sockets
        sock_at = [(6, 1)] if size == "Large" and socks == 1 else list(zip(J["socketIndicies"][:socks], (0, 2, 1)))
        for idx, which in sock_at:
            nid = next((str(i) for i in g["nodes"] if (raw["nodes"][str(i)].get("expansionJewel") or {}).get("index") == which), None)
            if nid:
                places[idx] = (nid, raw["nodes"][nid], {})
        # notables
        spots = []
        for i in J["notableIndicies"]:
            if len(spots) == len(info["notables"]):
                break
            if size == "Medium":
                if socks == 0 and len(info["notables"]) == 2:
                    i = {6: 4, 10: 8}.get(i, i)
                elif count == 4:
                    i = {10: 9, 2: 3}.get(i, i)
            if i not in places:
                spots.append(i)
        for i, name in zip(sorted(spots), info["notables"]):
            places[i] = (str(first + i), by_name.get(name, {"name": name, "isNotable": True}), {})
        # small passives fill the rest
        small, left = info["skill"], count - socks - len(info["notables"])
        for i in J["smallIndicies"]:
            if left <= 0:
                break
            if size == "Medium":
                i = {4: 3}.get(i, i) if count == 5 else {8: 9, 4: 3}.get(i, i) if count == 4 else i
            if i not in places:
                places[i] = (str(first + i), {"name": small["name"], "icon": small.get("icon", ""), "stats": list(small.get("stats") or []) + info["also"]}, {})
                left -= 1
        # from the jewel's own numbering to positions on the tree's orbit
        total, per = J["totalIndicies"], raw["constants"]["skillsPerOrbit"][si + 1]
        start = (raw["cluster"]["orbitOffsets"].get(str(ej["proxy"])) or {}).get(str(si), 0)
        to = {(12, 16): [0, 1, 3, 4, 5, 7, 8, 9, 11, 12, 13, 15], (6, 16): [0, 3, 5, 8, 11, 13]}.get((total, per))
        for i, (nid, src, kw) in places.items():
            o = (i + start) % total
            put(nid, src, si + 1, to[o] if to else o * per // total, **kw)
        ring = [places[i][0] for i in sorted(places)]
        edges += [[a, b] for a, b in zip(ring, ring[1:])]
        if len(ring) > 2 and size != "Small":
            edges.append([ring[-1], ring[0]])
        if 0 in places:
            edges.append([parent_id, places[0][0]])
        for nid, src, _ in list(places.values()):
            if src.get("expansionJewel") and nid in wanted and nid in tree["jewels"]:
                self._cluster(tree, wanted, nid, nid, src["expansionJewel"], tree["jewels"][nid], gid, extra, edges)

    # ---------- plan
    def plan_path(self, char):
        return os.path.join(self.plans, os.path.basename(char) + ".json")

    def version(self):
        try:
            return max([os.path.getmtime(self.plans)] + [os.path.getmtime(os.path.join(self.plans, f)) for f in os.listdir(self.plans)])
        except OSError:
            return 0

    def plan(self, char, gear_names, t=None):
        """The plan, with each step compared to what's worn now (equipped / gear changed since it was tested)."""
        try:
            with open(self.plan_path(char)) as fh:
                plan = json.load(fh)
        except (OSError, ValueError) as ex:
            return None if isinstance(ex, FileNotFoundError) else {"error": f"plan file: {ex}"}
        t = t or self.char(char) or {"alloc": [], "summary": {"jewels": []}}
        worn = [n.lower() for n in list(gear_names) + t["summary"]["jewels"]]
        has = lambda name: bool(name) and any(name.lower() in w for w in worn)
        for s in plan.get("steps", []):
            for it in s.get("items", []):
                it["equipped"] = has(it.get("match") or it.get("name"))
                it["changed"] = bool(it.get("replaces")) and not it["equipped"] and not has(it["replaces"])
            s["done"] = bool(s.get("items")) and all(i["equipped"] for i in s["items"])
            s["recheck"] = not s["done"] and any(i["changed"] for i in s["items"])
        alloc = set(t["alloc"])
        for o in (plan.get("tree") or {}).get("options", []):
            add, rem = {str(x) for x in o.get("add", [])}, {str(x) for x in o.get("remove", [])}
            o["done"] = bool(add) and add <= alloc and not rem & alloc
            o["recheck"] = not o["done"] and bool(add & alloc or rem - alloc)
        return plan
