"""Read a character from a build saved in Path of Building (PoE 1). Both apps. Only reads the file: no PoB run, no network.

PoB stores the stats it calculated when the build was saved, so the numbers are PoB's own.
"""
import os, re
import xml.etree.ElementTree as ET

RARITY = {"NORMAL": 0, "MAGIC": 1, "RARE": 2, "UNIQUE": 3, "RELIC": 3}
SLOTS = ["Weapon 1", "Weapon 2", "Helmet", "Body Armour", "Gloves", "Boots", "Amulet", "Ring 1", "Ring 2", "Ring 3", "Belt",
         "Flask 1", "Flask 2", "Flask 3", "Flask 4", "Flask 5", "Weapon 1 Swap", "Weapon 2 Swap"]


def _num(s):
    try:
        f = float(s)
        return int(f) if f == int(f) else round(f, 1)
    except (TypeError, ValueError, OverflowError):
        return None


def _mod(line, variant):
    """One mod line without PoB's {tags}. None when it belongs to another variant of the item."""
    tags = dict(re.findall(r"\{(\w+)(?::([^}]*))?\}", line))
    if variant and tags.get("variant") and str(variant) not in tags["variant"].split(","):
        return None
    text = re.sub(r"\{\w+(?::[^}]*)?\}", "", line).strip()
    r = float(tags.get("range") or 0.5)

    def roll(m):
        a, b = float(m.group(1)), float(m.group(2))
        v = a + (b - a) * r
        return str(round(v, 2) if "." in m.group(0) else int(round(v)))
    return re.sub(r"\((-?\d+(?:\.\d+)?)-(-?\d+(?:\.\d+)?)\)", roll, text)


def parse_item(text):
    lines = [l.strip() for l in (text or "").strip().splitlines() if l.strip()]
    m = re.match(r"Rarity: (\w+)", lines[0]) if lines else None
    if not m:
        return None
    rar = m.group(1).upper()
    two = rar in ("RARE", "UNIQUE", "RELIC") and len(lines) > 2 and ":" not in lines[2]
    name, base = lines[1] if len(lines) > 1 else "?", lines[2] if two else ""
    meta, mods, n_imp = {}, [], None
    for l in lines[3 if two else 2:]:
        k = re.match(r"([A-Z][A-Za-z ]+): ?(.*)$", l)
        if n_imp is None and k:
            meta.setdefault(k.group(1), k.group(2))
            if k.group(1) == "Implicits":
                n_imp = int(_num(k.group(2)) or 0)
        elif n_imp is not None:
            t = _mod(l, meta.get("Selected Variant"))
            if t:
                mods.append(t)
    return {"name": " ".join(x for x in (name, base) if x), "title": name, "base": base, "frame": RARITY.get(rar, 0), "mods": mods, "meta": meta}


def _active(parent, tag, attr):
    """The active <Spec>/<ItemSet>/<SkillSet> of a section."""
    if parent is None:
        return None
    sets, want = parent.findall(tag), parent.get(attr)
    if tag == "Spec":   # by position
        i = int(want or 1) - 1
        return sets[i] if 0 <= i < len(sets) else (sets[0] if sets else None)
    return next((s for s in sets if s.get("id") == want), sets[0] if sets else None)


def load(path):
    """Everything the Characters tab needs. Raises ValueError with a readable reason."""
    try:
        if os.path.getsize(path) > 8_000_000:
            raise ValueError("the build file is too big")
        root = ET.parse(path).getroot()
    except FileNotFoundError:
        raise ValueError("the build file is gone (renamed or deleted in Path of Building?)") from None
    except (OSError, ET.ParseError) as ex:
        raise ValueError(f"can't read the build file: {ex}") from None
    b = root.find("Build")
    if root.tag != "PathOfBuilding" or b is None:
        raise ValueError("not a Path of Building save for PoE 1")
    st = {s.get("stat"): _num(s.get("value")) for s in b.findall("PlayerStat")}
    items = {i.get("id"): parse_item(i.text) for i in root.findall("Items/Item")}

    # gems by slot + the main skill
    skills = root.find("Skills")
    sset = _active(skills, "SkillSet", "activeSkillSet")
    groups = (sset if sset is not None else skills).findall("Skill") if skills is not None else []
    gems, main = {}, None
    support = lambda g: (g.get("skillId") or "").startswith("Support") or "/Support" in (g.get("gemId") or "")
    for i, g in enumerate(groups, 1):
        named = [x for x in g.findall("Gem") if x.get("nameSpec")]
        if g.get("slot"):
            gems.setdefault(g.get("slot"), []).extend(f"{x.get('nameSpec')} {x.get('level')}" + (f"/{x.get('quality')}" if x.get("quality") not in (None, "0") else "")
                                                      + (" (off)" if x.get("enabled") == "false" else "") for x in named)
        if str(i) == b.get("mainSocketGroup"):
            act = [x.get("nameSpec") for x in named if not support(x) and x.get("enabled") != "false"]
            k = int(_num(g.get("mainActiveSkill")) or 1) - 1
            main = act[k] if 0 <= k < len(act) else act[0] if act else None

    iset = _active(root.find("Items"), "ItemSet", "activeItemSet")
    gear = []
    for s in iset.findall("Slot") if iset is not None else []:
        it = items.get(s.get("itemId"))
        if it:
            gear.append({"slot": s.get("name"), "name": it["name"], "frame": it["frame"], "mods": it["mods"], "gems": gems.get(s.get("name"), [])})
    gear.sort(key=lambda g: SLOTS.index(g["slot"]) if g["slot"] in SLOTS else 99)

    tot = lambda k: None if st.get(k) is None else st[k] + (st.get(k + "OverCap") or 0)
    mana, free = st.get("Mana"), st.get("ManaUnreserved")
    stats = {k: st.get(k) for k in ("Mana", "ManaUnreserved", "EnergyShield", "Life", "Armour", "Evasion", "FireResist", "ColdResist",
                                    "LightningResist", "ChaosResist", "Str", "Dex", "Int")}
    stats.update(ManaReserved=mana - free if mana is not None and free is not None else None, BlockChance=st.get("EffectiveBlockChance"),
                 SpellBlockChance=st.get("EffectiveSpellBlockChance"), EHP=round(st["TotalEHP"]) if st.get("TotalEHP") is not None else None, MainSkill=main,
                 DPS=st.get("FullDPS") or st.get("CombinedDPS") or st.get("TotalDPS"),
                 **{k + "Total": tot(k) for k in ("FireResist", "ColdResist", "LightningResist")})

    spec, tree = _active(root.find("Tree"), "Spec", "activeSpec"), None
    if spec is not None:
        tree = {"version": spec.get("treeVersion"), "cls": int(_num(spec.get("classId")) or 0), "asc": int(_num(spec.get("ascendClassId")) or 0),
                "blood": int(_num(spec.get("secondaryAscendClassId")) or 0), "nodes": [n for n in (spec.get("nodes") or "").split(",") if n],
                "masteries": dict(re.findall(r"\{(\d+),(\d+)\}", spec.get("masteryEffects") or "")),
                "jewels": {s.get("nodeId"): items[s.get("itemId")] for s in spec.findall("Sockets/Socket") if items.get(s.get("itemId"))}}
    imp, asc = root.find("Import"), b.get("ascendClassName")
    return {"name": os.path.splitext(os.path.basename(path))[0], "level": _num(b.get("level")), "time": os.path.getmtime(path),
            "klass": asc if asc and asc != "None" else b.get("className") or "", "league": (imp.get("lastLeague") if imp is not None else "") or "",
            "gear": gear, "stats": stats if st else None, "tree": tree}


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())


def find_build(folder, char):
    """Newest save in the folder whose file name starts with the character's name, or None."""
    best = None
    for d, _dirs, names in os.walk(folder):
        for n in names:
            if n.lower().endswith(".xml") and _norm(n).startswith(_norm(char)):
                p = os.path.join(d, n)
                try:
                    best = max(best or (0, ""), (os.path.getmtime(p), p))
                except OSError:
                    pass
    return best[1] if best else None


class Builds:
    """Saved builds as characters for the page. A file is re-read only when it changed."""

    def __init__(self, tree):
        self.tree, self._cache = tree, {}   # path -> (mtime, build, drawing data, tree error)

    @staticmethod
    def stamp(paths):
        out = []
        for p in paths:
            try:
                out.append(str(os.path.getmtime(p)))
            except OSError:
                out.append("gone")
        return ",".join(out)

    def get(self, path):
        old = self._cache.get(path)
        try:
            mt = os.path.getmtime(path)
        except OSError:
            raise ValueError("the build file is gone (renamed, moved or deleted?)") from None
        if old and old[0] == mt:
            return old
        try:
            b = load(path)
        except ValueError:
            if old:      # PoB may be halfway through writing it: keep the last good one, and try again on the next look
                return old
            raise
        t = err = None
        if b["tree"]:
            try:
                t = self.tree.from_pob(b["tree"], mt)
            except Exception as ex:
                err = f"Couldn't read the passive tree: {type(ex).__name__}: {ex}"
        self._cache[path] = (mt, b, t, err)
        return self._cache[path]

    def char(self, path, who, name=None):
        """One character in the shape the Characters tab expects."""
        d = {"who": who, "char": name or os.path.splitext(os.path.basename(path))[0], "source": "pob", "path": path, "gear": []}
        try:
            mt, b, t, err = self.get(path)
        except ValueError as ex:
            return dict(d, error=str(ex))
        d.update({k: b[k] for k in ("level", "klass", "league", "gear", "stats")}, pulled=mt, stats_time=mt, tree=summary(t))
        if err:
            d["tree_error"] = err
        return d


def summary(t):
    """What the page lists next to the tree (the drawing data comes from /api/tree/char)."""
    return t and {"time": t["time"], "asc": t["asc"], "bloodline": t["bloodline"], "masteries": t["masteries"], **t["summary"]}
