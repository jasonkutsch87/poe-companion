#!/usr/bin/env python3
"""PoE loot filter = a base filter (any filter you like, untouched) + our rule list on top.

Rules live in data/filter/config.json. The base keeps all its styles, sounds and tiers; our rules are inserted
just before the base's first block (first match wins), Show/copy rules first, then Hide rules.

Rule kinds:
  hide  conds: filter condition lines                         -> Hide block
  show  conds + style_from: a tag from a base block header,   -> Show block using that block's style
        e.g. "$type->currency $tier->t1"
  copy  tag: copy every base block whose header contains it   -> e.g. "!apex_sunique" keeps apex uniques above a
        broad hide
Suggested rules (state "suggested") are not built until accepted.

CLI:
  filter_build.py build [--dry]           write the output filter (backup of the old one in old-filters/)
  filter_build.py list
  filter_build.py add hide --cond 'BaseType == "Orb of Alchemy"' [--cond ...] --note "why" [--suggest]
  filter_build.py add show --cond '...' --style '$type->currency $tier->t1' --note "..." [--suggest]
  filter_build.py add copy --tag '!apex_sunique' --note "..."
  filter_build.py set <id> on|off|accept|delete
"""
import argparse, datetime, hashlib, json, os, re, shutil, sys, uuid

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CONF = os.path.join(ROOT, "data", "filter", "config.json")
POE_DIR = os.path.expanduser("~/.steam/debian-installation/steamapps/compatdata/238960/pfx/drive_c/users/steamuser/"
                             "Documents/My Games/Path of Exile")
BACKUPS = os.path.join(ROOT, "old-filters")
STYLE = re.compile(r"^\s*(SetFontSize|SetTextColor|SetBorderColor|SetBackgroundColor|PlayAlertSound\w*|PlayEffect|"
                   r"MinimapIcon|CustomAlertSound\w*|DisableDropSound\w*|EnableDropSound\w*)\b")
BLOCK_START = re.compile(r"^(Show|Hide|Minimal)\b")


def load():
    with open(CONF, encoding="utf-8") as fh:
        return json.load(fh)


def save(conf):
    tmp = CONF + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(conf, fh, indent=1, ensure_ascii=False)
    os.replace(tmp, CONF)


def resolve(path):
    return path if os.path.isabs(path) else os.path.join(ROOT, path)


def read_text(path):
    with open(path, "rb") as fh:
        raw = fh.read()
    nl = "\r\n" if b"\r\n" in raw[:20000] else "\n"
    return raw.decode("utf-8-sig").replace("\r\n", "\n"), nl


def blocks(lines):
    """Yield (start, end) line ranges of every Show/Hide block (block ends at the first blank/comment-only line
    or the next block)."""
    i, n = 0, len(lines)
    while i < n:
        if BLOCK_START.match(lines[i]):
            j = i + 1
            while j < n and lines[j].strip() and not BLOCK_START.match(lines[j]) and not lines[j].startswith("#"):
                j += 1
            yield i, j
            i = j
        else:
            i += 1


def new_rule(kind, conds=None, note="", style_from=None, tag=None, source="manual", state="on"):
    r = {"id": uuid.uuid4().hex[:8], "kind": kind, "state": state, "note": note, "source": source,
         "added": datetime.date.today().isoformat()}
    if conds:
        r["conds"] = conds
    if style_from:
        r["style_from"] = style_from
    if tag:
        r["tag"] = tag
    return r


def render_rules(conf, lines):
    """Text of our rule blocks, plus a list of problems."""
    out, problems = [], []
    active = [r for r in conf["rules"] if r.get("state") == "on"]
    tier_hides = []
    defaults = {l["key"]: l["default"] for l in ladders(lines)}
    for cat, cut in effective_cuts(conf, lines).items():
        if cut == defaults.get(cat):
            continue
        sh, hi, pr = tier_blocks(lines, cat, cut)
        problems += pr
        if sh or hi:
            out.append(f"# companion tier slider {cat}: keep up to {cut or 'nothing'} (strictness {conf.get('strictness', 0):+d})")
        for blk in sh:
            out += blk + [""]
        tier_hides += [blk + [""] for blk in hi]
    for r in [r for r in active if r["kind"] == "stack"]:
        out += [f"# companion stack rule {r['id']}: {r['name']} at {r['min']}+",
                "Show", f'\tBaseType == "{r["name"]}"', f"\tStackSize >= {int(r['min'])}"] + item_look(lines, r["name"]) + [""]
    order = [r for r in active if r["kind"] in ("copy", "show")] + [r for r in active if r["kind"] == "hide"]
    for r in order:
        head = f"# companion rule {r['id']}: {r.get('note', '')}".rstrip()
        if r["kind"] == "copy":
            found = [lines[a:b] for a, b in blocks(lines) if r["tag"] in lines[a]]
            if not found:
                problems.append(f"{r['id']}: no base block has tag {r['tag']!r}")
                continue
            out.append(head)
            for blk in found:
                out += blk + [""]
        elif r["kind"] == "show":
            src = next((lines[a:b] for a, b in blocks(lines) if r.get("style_from", "\0") in lines[a]), None)
            if not src:
                problems.append(f"{r['id']}: no base block has tag {r.get('style_from')!r} to copy the style from")
                continue
            out += [head, "Show"] + ["\t" + c.strip() for c in r.get("conds", [])] + [l for l in src if STYLE.match(l)] + [""]
        elif r["kind"] == "hide":
            out += [head, "Hide"] + ["\t" + c.strip() for c in r.get("conds", [])] + [""]
        for c in r.get("conds", []):
            if c.count('"') % 2:
                problems.append(f"{r['id']}: unbalanced quotes in {c!r}")
        if r["kind"] in ("show", "hide") and not r.get("conds"):
            problems.append(f"{r['id']}: no conditions (would match every item)")
    for blk in tier_hides:   # slider hides go after all Show rules, so a custom Show still wins
        out += blk
    return out, problems


def build(dry=False):
    conf = load()
    base, out_path = resolve(conf["base"]), resolve(conf["output"])
    if os.path.realpath(base) == os.path.realpath(out_path):
        raise SystemExit("output must not be the base filter")
    text, nl = read_text(base)
    lines = text.split("\n")
    first = next((i for i, l in enumerate(lines) if BLOCK_START.match(l)), None)
    if first is None:
        raise SystemExit("base has no Show/Hide blocks")
    rule_lines, problems = render_rules(conf, lines)
    if any("no conditions" in p or "unbalanced" in p for p in problems):
        return {"ok": False, "problems": problems}
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    banner = [f"# ===== PoE Companion rules ({stamp}; base: {os.path.basename(base)}) =====", ""]
    new = lines[:first] + banner + rule_lines + ["# ===== end of PoE Companion rules =====", ""] + lines[first:]
    data = nl.join(new)
    res = {"ok": True, "problems": problems, "output": out_path, "rules": sum(r.get("state") == "on" for r in conf["rules"]),
           "lines": len(new)}
    if dry:
        res["text"] = data
        return res
    if os.path.exists(out_path):
        os.makedirs(BACKUPS, exist_ok=True)
        bk = os.path.join(BACKUPS, f"{os.path.splitext(os.path.basename(out_path))[0]}-{datetime.datetime.now():%Y%m%d-%H%M%S}.filter")
        shutil.copy2(out_path, bk)
        res["backup"] = bk
    with open(out_path + ".tmp", "w", encoding="utf-8", newline="") as fh:
        fh.write(data)
    os.replace(out_path + ".tmp", out_path)
    conf["built"] = {"time": datetime.datetime.now().timestamp(), "rules_hash": rules_hash(conf), "base": conf["base"],
                     "problems": problems}
    save(conf)
    return res


def rules_hash(conf):
    # hashlib, not hash(): str hashes change every run, which made the filter look unbuilt after each restart
    return hashlib.md5(json.dumps([conf["base"], conf["output"], conf.get("strictness", 0)] + [r for r in conf["rules"] if r.get("state") == "on"],
                                  sort_keys=True).encode()).hexdigest()


def parse_style(block):
    """In-game look of a block: colours (r,g,b,a), font size, minimap icon, beam."""
    st = {}
    for l in block[1:]:
        w = l.split()
        if not w:
            continue
        k = w[0]
        try:
            if k in ("SetTextColor", "SetBorderColor", "SetBackgroundColor"):
                st[k[3:-5].lower()] = [int(x) for x in w[1:5]] + ([255] if len(w) < 5 else [])
            elif k == "SetFontSize":
                st["size"] = int(w[1])
            elif k == "MinimapIcon" and len(w) >= 4:
                st["icon"] = [int(w[1]), w[2], w[3]]
            elif k == "PlayEffect" and len(w) >= 2 and w[1] != "None":
                st["beam"] = w[1]
            elif k.startswith("PlayAlertSound") or k.startswith("CustomAlertSound"):
                st["sound"] = True
        except ValueError:
            pass
    return st


def _values(line):
    return re.findall(r'"([^"]*)"', line)


def previews(conf):
    """Per rule: how the base filter shows the affected items (style), and what a copy rule keeps."""
    text, _ = read_text(resolve(conf["base"]))
    lines = text.split("\n")
    blks = [lines[a:b] for a, b in blocks(lines)]
    shows = [b for b in blks if b[0].startswith("Show")]
    out = {}
    for r in conf["rules"]:
        if r["kind"] == "copy":
            found = [b for b in blks if r.get("tag", "\0") in b[0]]
            bases_ = sorted({v for b in found for l in b if l.strip().startswith("BaseType") for v in _values(l)})
            out[r["id"]] = {"blocks": len(found), "style": parse_style(found[0]) if found else {}, "bases": bases_}
        elif r["kind"] == "stack":
            out[r["id"]] = {"style": parse_style(["Show"] + item_look(lines, r["name"]))}
        elif r["kind"] == "show":
            src = next((b for b in blks if r.get("style_from", "\0") in b[0]), None)
            out[r["id"]] = {"style": parse_style(src) if src else {}}
        else:
            names = [v for c in r.get("conds", []) if c.strip().startswith("BaseType") for v in _values(c)]
            looks = {}
            for n in names[:40]:
                # the last matching Show block is the general one (earlier ones are special cases like big stacks)
                b = next((b for b in reversed(shows) if any(l.strip().startswith("BaseType") and n in _values(l) for l in b)), None)
                if b:
                    looks[n] = parse_style(b)
            out[r["id"]] = {"looks": looks}
    return out


# Tier sliders: category -> base $type values; the first type defines the slider steps.
CATEGORIES = [
    ("currency", "Currency", ["currency"]),
    ("divination", "Divination cards", ["divination"]),
    ("uniques", "Uniques", ["uniques", "uniques->replicas", "uniques->foulborn"]),
    ("fragments", "Fragments", ["fragments"]),
    ("essence", "Essences", ["currency->essence"]),
    ("fossil", "Fossils", ["currency->fossil"]),
    ("oil", "Oils", ["currency->oil"]),
    ("omen", "Omens", ["currency->trial->omen"]),
    ("tattoo", "Tattoos", ["currency->trial->tattoo"]),
    ("delirium", "Delirium orbs", ["currency->deliriumorbs"]),
    ("viscera", "Wickerman parts", ["viscera"]),
]
TIER_RE = re.compile(r"\$type->(\S+) \$tier->(\S+)")


def _ladder_rank(tier):
    """Slider position of a tier name: t1.. by number, 'hideable*' last; None = not part of the slider (exceptions)."""
    m = re.match(r"^t(\d+)", tier)
    if m:
        return int(m.group(1))
    if tier.startswith("hideable"):
        return 90 + (0 if tier[-1:].isdigit() else 1)
    return None


def _typed_blocks(lines):
    for a, b in blocks(lines):
        m = TIER_RE.search(lines[a])
        if m:
            yield m.group(1), m.group(2), lines[a:b]


def item_look(lines, name):
    """Style lines of the block that normally styles this item: its last Show block, else its last Hide block
    (NeverSink keeps a style on hidden tiers too)."""
    found_show = found_any = None
    for a, b in blocks(lines):
        if any(l.strip().startswith("BaseType") and name in _values(l) for l in lines[a:b]):
            found_any = lines[a:b]
            if lines[a].startswith("Show"):
                found_show = lines[a:b]
    blk = found_show or found_any
    return [l for l in blk if STYLE.match(l)] if blk else []


def ladders(lines):
    """Per category: slider steps in order, which the base shows, their look and sample items."""
    tb = list(_typed_blocks(lines))
    out = []
    for key, label, types in CATEGORIES:
        steps, seen = [], {}
        for typ, tier, blk in tb:
            if typ != types[0] or _ladder_rank(tier) is None or tier in seen:
                continue
            names = [v for l in blk if l.strip().startswith("BaseType") for v in _values(l)]
            seen[tier] = len(steps)
            steps.append({"tier": tier, "rank": _ladder_rank(tier), "shown": blk[0].startswith("Show"),
                          "style": parse_style(blk), "count": len(names), "sample": names[:8], "names": names, "pos": len(steps)})
        if not steps:
            continue
        # order: by rank, base-shown before base-hidden within the same rank, then file order
        steps.sort(key=lambda x: (x["rank"], not x["shown"], x["pos"]))
        shown = [i for i, st in enumerate(steps) if st["shown"]]
        out.append({"key": key, "label": label, "steps": steps, "default": steps[max(shown)]["tier"] if shown else None})
    return out


def tier_blocks(lines, cat_key, cut):
    """Show/Hide blocks implementing 'keep tiers up to <cut>' for a category."""
    cat = next((c for c in CATEGORIES if c[0] == cat_key), None)
    lad = next((l for l in ladders(lines) if l["key"] == cat_key), None)
    if not cat or not lad:
        return [], [], [f"tier slider {cat_key}: category not in this base filter"]
    order = [s["tier"] for s in lad["steps"]]
    if cut is not None and cut not in order:
        return [], [], [f"tier slider {cat_key}: tier {cut} not in this base filter"]
    keep_primary = set(order[: order.index(cut) + 1]) if cut else set()
    max_rank = max([s["rank"] for s in lad["steps"] if s["tier"] in keep_primary] or [0])
    shows, hides, exc = [], [], []
    for typ, tier, blk in _typed_blocks(lines):
        if typ not in cat[2]:
            continue
        rank = _ladder_rank(tier)
        if rank is None:
            # exception tiers (e.g. 6-links, special uniques): keep them above our hides if they target items
            conds = [l for l in blk[1:] if not STYLE.match(l)]
            if blk[0].startswith("Show") and any(c.strip().split()[0] not in ("Rarity", "Class") for c in conds):
                exc.append(blk)
            continue
        kept = tier in keep_primary if typ == cat[2][0] else rank <= max_rank
        conds = [l for l in blk[1:] if not STYLE.match(l)]
        style = [l for l in blk[1:] if STYLE.match(l)]
        if kept and blk[0].startswith("Hide"):
            shows.append(["Show # companion tier slider: " + TIER_RE.search(blk[0]).group(0)] + conds + style)
        elif not kept and blk[0].startswith("Show"):
            hides.append(["Hide # companion tier slider: " + TIER_RE.search(blk[0]).group(0)] + conds)
    if hides:
        shows = [list(b) for b in exc] + shows
    return shows, hides, []


STRICTNESS = {-2: "Much looser", -1: "Looser", 0: "Base", 1: "Stricter", 2: "Much stricter", 3: "Extreme"}


def effective_cuts(conf, lines):
    """Per category: the last tier to keep. Category override (a 'tiers' rule) wins; otherwise the base default
    shifted by the overall strictness (each step hides one more tier; never hides tier 1)."""
    off = int(conf.get("strictness", 0))
    overrides = {r["cat"]: r.get("cut") for r in conf["rules"] if r["kind"] == "tiers" and r.get("state") == "on"}
    out = {}
    for lad in ladders(lines):
        order = [st["tier"] for st in lad["steps"]]
        if lad["key"] in overrides:
            out[lad["key"]] = overrides[lad["key"]]
        elif off and lad["default"]:
            i = max(0, min(len(order) - 1, order.index(lad["default"]) - off))
            out[lad["key"]] = order[i]
        else:
            out[lad["key"]] = lad["default"]
    return out


def meta(conf):
    """For the visual editor: every item name and class the base filter mentions, and its Show tiers with their look."""
    text, _ = read_text(resolve(conf["base"]))
    lines = text.split("\n")
    names, classes, tiers, seen = set(), set(), [], set()
    for a, b in blocks(lines):
        blk = lines[a:b]
        for l in blk[1:]:
            k = l.strip().split(" ", 1)[0]
            if k == "BaseType":
                names.update(_values(l))
            elif k == "Class":
                classes.update(_values(l))
        m = re.search(r"\$type->(\S+) \$tier->(\S+)", blk[0])
        if blk[0].startswith("Show") and m and m.group(0) not in seen:
            seen.add(m.group(0))
            tiers.append({"tag": m.group(0), "type": m.group(1), "tier": m.group(2), "style": parse_style(blk)})
    m = re.search(r"^# TYPE:\s*\d*-?(.+)$", text[:3000], re.M)
    return {"names": sorted(names), "classes": sorted(classes), "tiers": tiers, "ladders": ladders(lines),
            "strictness_name": m.group(1).strip().title() if m else ""}


def bases():
    """Filters he can pick as the base: local .filter files, subscribed online filters, our saved bases."""
    out = []
    for d, kind in ((os.path.join(ROOT, "data", "filter", "bases"), "saved"), (POE_DIR, "local"),
                    (os.path.join(POE_DIR, "OnlineFilters"), "online")):
        if not os.path.isdir(d):
            continue
        for f in sorted(os.listdir(d)):
            p = os.path.join(d, f)
            if not os.path.isfile(p) or (kind != "online" and not f.endswith(".filter")):
                continue
            name = f
            if kind == "online":
                with open(p, encoding="utf-8", errors="replace") as fh:
                    m = re.search(r"^#name:(.*)$", fh.read(400), re.M)
                name = (m.group(1).strip() if m else f) + " (online)"
            out.append({"path": os.path.relpath(p, ROOT) if p.startswith(ROOT) else p, "name": name, "kind": kind})
    return out


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build"); b.add_argument("--dry", action="store_true")
    sub.add_parser("list")
    a = sub.add_parser("add"); a.add_argument("kind", choices=["hide", "show", "copy"])
    a.add_argument("--cond", action="append", default=[]); a.add_argument("--style"); a.add_argument("--tag")
    a.add_argument("--note", default=""); a.add_argument("--suggest", action="store_true")
    stk = sub.add_parser("stack"); stk.add_argument("name"); stk.add_argument("min", help="smallest stack to show, or 'off'")
    ssub = sub.add_parser("strictness"); ssub.add_argument("level", type=int, choices=sorted(STRICTNESS))
    tsub = sub.add_parser("tiers"); tsub.add_argument("cat"); tsub.add_argument("cut", help="last tier to keep, or 'default'")
    s = sub.add_parser("set"); s.add_argument("id"); s.add_argument("what", choices=["on", "off", "accept", "delete"])
    args = ap.parse_args()
    if args.cmd == "build":
        r = build(args.dry); r.pop("text", None); print(json.dumps(r, indent=1))
    elif args.cmd == "list":
        conf = load()
        print("base:", conf["base"], "\noutput:", conf["output"])
        for r in conf["rules"]:
            what = (f"{r['cat']}: keep up to {r.get('cut')}" if r["kind"] == "tiers" else f"{r['name']} at {r['min']}+" if r["kind"] == "stack" else r.get("tag")) or " / ".join(r.get("conds", [])) + (f"  [style {r['style_from']}]" if r.get("style_from") else "")
            print(f"{r['id']} {r['state']:9} {r['kind']:4} {what}  # {r.get('note', '')}")
    elif args.cmd == "add":
        conf = load()
        r = new_rule(args.kind, args.cond, args.note, args.style, args.tag, source="claude" if args.suggest else "manual",
                     state="suggested" if args.suggest else "on")
        conf["rules"].append(r); save(conf); print("added", r["id"])
    elif args.cmd == "stack":
        conf = load()
        conf["rules"] = [r for r in conf["rules"] if not (r["kind"] == "stack" and r.get("name") == args.name)]
        if args.min != "off":
            r = new_rule("stack", note="stack rescue", source="claude"); r.update(name=args.name, min=int(args.min)); conf["rules"].append(r)
        save(conf); print("ok", args.name, args.min)
    elif args.cmd == "strictness":
        conf = load(); conf["strictness"] = args.level; save(conf); print("ok strictness", args.level, STRICTNESS[args.level])
    elif args.cmd == "tiers":
        conf = load()
        t, _ = read_text(resolve(conf["base"]))
        lad = next((l for l in ladders(t.split("\n")) if l["key"] == args.cat), None)
        if not lad:
            sys.exit("categories: " + ", ".join(l["key"] for l in ladders(t.split("\n"))))
        tiers_ = [st["tier"] for st in lad["steps"]]
        if args.cut != "default" and args.cut not in tiers_:
            sys.exit("tiers: " + ", ".join(tiers_))
        conf["rules"] = [r for r in conf["rules"] if not (r["kind"] == "tiers" and r.get("cat") == args.cat)]
        if args.cut != "default":
            r = new_rule("tiers", note="tier slider", source="claude"); r.update(cat=args.cat, cut=args.cut)
            conf["rules"].append(r)
        save(conf); print("ok", args.cat, "->", args.cut)
    elif args.cmd == "set":
        conf = load()
        r = next((x for x in conf["rules"] if x["id"] == args.id), None)
        if not r:
            sys.exit("no such rule")
        if args.what == "delete":
            conf["rules"].remove(r)
        else:
            r["state"] = "on" if args.what in ("on", "accept") else "off"
        save(conf); print("ok")


if __name__ == "__main__":
    main()
