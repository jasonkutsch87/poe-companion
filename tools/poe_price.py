#!/usr/bin/env python3
"""Look up current poe.ninja prices (PoE1).

Usage:
  python3 -I poe_price.py "mageblood"                 # search all categories
  python3 -I poe_price.py "eldritch ichor" -t Currency  # one category
  python3 -I poe_price.py "lifeforce" --league Covens

Matches are case-insensitive substrings of the item name. Prices are in chaos and divine.
Responses are cached for 30 minutes in ~/.cache/poe-ninja.
"""
import argparse, json, os, re, sys, time, urllib.parse, urllib.request

BASE = "https://poe.ninja/poe1/api/economy"
CACHE = os.path.expanduser("~/.cache/poe-ninja")
UA = "PoE-Companion (+https://github.com/jasonkutsch87/poe-companion; price lookups)"
# poe.ninja serves currency-like things from the exchange API and items from the stash API.
EXCHANGE = ["Currency", "Fragment", "Scarab", "Fossil", "Resonator", "Essence", "Oil",
            "DeliriumOrb", "Omen", "Incubator", "Artifact", "DivinationCard", "Tattoo", "Runegraft",
            "AllflameEmber", "KalguuranRune", "Djinn", "Astrolabe"]
STASH = ["UniqueWeapon", "UniqueArmour", "UniqueAccessory", "UniqueFlask", "UniqueJewel",
         "UniqueMap", "UniqueTincture", "UniqueRelic", "SkillGem", "ClusterJewel", "Map",
         "BlightedMap", "BlightRavagedMap", "Invitation", "Memory", "Beast", "Coffin",
         "Wombgift", "Forbidden", "Vial"]


_MEM = {}


def fetch(url):
    os.makedirs(CACHE, exist_ok=True)
    path = os.path.join(CACHE, urllib.parse.quote(url, safe="") [:200])
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < 1800:
        m = os.path.getmtime(path)
        if url in _MEM and _MEM[url][0] == m:
            return _MEM[url][1]
        with open(path) as f:
            data = json.load(f)
        _MEM[url] = (m, data)
        return data
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read())
    except Exception:
        return None
    with open(path, "w") as f:
        json.dump(data, f)
    return data


def exchange(league, typ, q):
    d = fetch(f"{BASE}/exchange/current/overview?league={league}&type={typ}")
    if not d or "lines" not in d:
        return []
    names = {i["id"]: i["name"] for i in d.get("items", [])}
    div = d.get("core", {}).get("rates", {}).get("divine")
    out = []
    for l in d["lines"]:
        n = names.get(l["id"], l["id"])
        if q in n.lower():
            c = l.get("primaryValue") or 0
            out.append((typ, n, "", c, c * div if div else None, l.get("volumePrimaryValue"), None))
    return out


def stash(league, typ, q):
    d = fetch(f"{BASE}/stash/current/item/overview?league={league}&type={typ}")
    if not d or "lines" not in d:
        return []
    out = []
    for l in d["lines"]:
        n = l.get("name", "")
        if q in n.lower() or q in (l.get("baseType") or "").lower():
            extra = " ".join(str(x) for x in [l.get("variant"), l.get("links") and f"{l['links']}L",
                                              l.get("gemLevel") and f"L{l['gemLevel']}",
                                              l.get("gemQuality") and f"Q{l['gemQuality']}",
                                              l.get("corrupted") and "corrupted"] if x)
            out.append((typ, n, extra, l.get("chaosValue"), l.get("divineValue"), l.get("listingCount"), l.get("baseType")))
    return out


def item_props(text):
    """What poe.ninja splits prices by, read from in-game item text (Ctrl+C): links, gem level/quality, corrupted."""
    t = (text or "").replace("\r", "")
    p = {"links": 0, "level": None, "quality": 0, "corrupted": bool(re.search(r"^Corrupted$", t, re.M))}
    m = re.search(r"^Sockets: (.+)$", t, re.M)
    if m:
        p["links"] = max(len(g.split("-")) for g in m.group(1).split())
    if re.search(r"^Rarity: Gem$", t, re.M):
        m = re.search(r"^Level: (\d+)", t, re.M)
        p["level"] = int(m.group(1)) if m else 1
        m = re.search(r"^Quality: \+(\d+)%", t, re.M)
        p["quality"] = int(m.group(1)) if m else 0
    return p


def _score(r, p):
    """0 = this exact variant; higher = further off (links, gem level/quality, corruption)."""
    extra, sc = r[2] or "", 0
    num = lambda pat: int(m.group(1)) if (m := re.search(pat, extra)) else 0
    if r[0] in STASH:
        want = p["links"] if p["links"] >= 5 else 0
        sc += 0 if num(r"\b(\d)L\b") == want else 100
        if p["level"] is not None:
            sc += abs(num(r"\bL(\d+)\b") - p["level"]) * 5 + abs(num(r"\bQ(\d+)\b") - p["quality"]) / 2
            sc += 0 if ("corrupted" in extra) == p["corrupted"] else 20
        elif "corrupted" in extra and not p["corrupted"]:
            sc += 5
    return sc


def _best(cands, p):
    return min(cands, key=lambda r: (_score(r, p), -(r[5] or 0)))   # ties: most listed = most reliable


def match(rows, name, base="", text=""):
    """Best poe.ninja price for an item, loosening step by step instead of giving up. Never an unrelated item.
    Returns None or {"row", "how", "note", "hi"}; how: exact | closest | base | unid.
      exact    same name, same variant (links / gem level+quality / corruption)
      closest  same name, nearest variant (note says which)
      base     no price under its name: priced by its base (magic/rare maps by map base, normal items)
      unid     unidentified unique: cheapest of the uniques on that base, "hi" = the dearest"""
    p, nl, bl = item_props(text), (name or "").lower(), (base or "").lower()
    rarity = (re.search(r"^Rarity: (.+)$", text or "", re.M) or [None, ""])[1].strip()
    cands = [r for r in rows if r[1].lower() == nl]
    if cands:
        r = _best(cands, p)
        if _score(r, p) == 0:
            return {"row": r, "how": "exact", "note": "", "hi": None}
        return {"row": r, "how": "closest", "note": f"closest: {r[2] or 'base version'}", "hi": None}
    if rarity == "Unique" and bl:   # unidentified unique: name == base
        uniq = [r for r in rows if r[0].startswith("Unique") and (r[6] or "").lower() == bl]
        if uniq:
            per = {}
            for r in uniq:
                per.setdefault(r[1], []).append(r)
            best = sorted((_best(v, p) for v in per.values()), key=lambda r: r[3] or 0)
            lo, hi = best[0], best[-1]
            note = f"unidentified: {len(best)} unique{'s' if len(best) > 1 else ''} on this base" + (f", up to {hi[3]:.0f}c ({hi[1]})" if len(best) > 1 else f" ({lo[1]})")
            return {"row": lo, "how": "unid", "note": note, "hi": hi[3]}
    if bl and bl != nl:
        cands = [r for r in rows if r[1].lower() == bl]
        if cands:
            r = _best(cands, p)
            return {"row": r, "how": "base", "note": f"priced as {r[1]}", "hi": None}
    if rarity in ("Magic", "Normal") and nl:   # magic maps: "Strand Map of the Gorge" -> "Strand Map"
        cands = [r for r in rows if r[0] in ("Map", "BlightedMap", "BlightRavagedMap", "UniqueMap") and len(r[1]) > 5 and r[1].lower() in nl]
        if cands:
            longest = max(len(r[1]) for r in cands)
            r = _best([r for r in cands if len(r[1]) == longest], p)
            return {"row": r, "how": "base", "note": f"priced as {r[1]}", "hi": None}
    return None


def _lq(r):
    e = r[2] or ""
    lv, q = re.search(r"\bL(\d+)\b", e), re.search(r"\bQ(\d+)\b", e)
    return f"{lv.group(1) if lv else 1}/{q.group(1) if q else 0}"


def gem_prices(rows, name, level=None, quality=0, corrupted=False):
    """A gem's price twice, one line each: BASE (level 1, no quality) and YOURS (the given level/quality).
    Returns None or {"text", "chaos"}; chaos = YOURS (BASE without a level).
    poe.ninja only prices some variants (1/0, 20/20, 21/20c ...): the nearest one is used and named after "≈"."""
    c = [r for r in rows if r[1].lower() == (name or "").lower() and r[3] is not None]
    if not c:
        return None
    fmt = lambda v: f"{v:.1f} chaos" if v < 10 and round(v) != v else f"{v:.0f} chaos"
    fresh = {"links": 0, "level": 1, "quality": 0, "corrupted": False}
    b = _best(c, fresh)
    text = f"BASE (lvl 1 / Q 0):  {fmt(b[3])}" + ("" if _score(b, fresh) == 0 else f"   ≈ price of {_lq(b)}")
    chaos = b[3]
    if level is None:
        text += "\nYOURS: level not read"
    elif (level, quality, corrupted) != (1, 0, False):
        want = {"links": 0, "level": level, "quality": quality, "corrupted": corrupted}
        m = _best(c, want)
        text += f"\nYOURS (lvl {level} / Q {quality}{', corrupted' if corrupted else ''}):  {fmt(m[3])}" + ("" if _score(m, want) == 0 else f"   ≈ price of {_lq(m)}")
        chaos = m[3]
    return {"text": text, "chaos": chaos}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("-t", "--type", help="poe.ninja category, e.g. Currency, UniqueArmour, SkillGem")
    ap.add_argument("--league", default="Covens")
    ap.add_argument("-n", type=int, default=25, help="max rows")
    a = ap.parse_args()
    q = a.query.lower()
    rows = []
    for t in ([a.type] if a.type else EXCHANGE + STASH):
        rows += exchange(a.league, t, q) if t in EXCHANGE else stash(a.league, t, q)
    if not rows:
        print("no matches (check spelling, league name, or try -t)")
        return 1
    rows.sort(key=lambda r: -(r[3] or 0))
    for typ, n, extra, c, d, vol, *_ in rows[: a.n]:
        dv = f"{d:.2f} div" if d else ""
        print(f"{c or 0:>10.1f}c  {dv:>11}  {n}  {extra}  [{typ}, vol/listings {vol}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
