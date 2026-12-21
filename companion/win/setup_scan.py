"""First-run setup: find loot filters, and fetch a starter filter. Windows app.

Nothing here runs until the player clicks a button in the setup. Every function reports exactly which places it looked at, and the
page shows that list. Files are only read, never changed. The only network request is download_neversink().
"""
import os, re, urllib.parse, urllib.request

NEVERSINK = "https://raw.githubusercontent.com/NeverSinkDev/NeverSink-Filter/master/"
NEVERSINK_PAGE = "https://github.com/NeverSinkDev/NeverSink-Filter"
LEVELS = ["0-SOFT", "1-REGULAR", "2-SEMI-STRICT", "3-STRICT", "4-VERY-STRICT", "5-UBER-STRICT", "6-UBER-PLUS-STRICT"]


def scan_filters(poe_dir, own_output):
    """Loot filters in PoE's own folder: your .filter files and the ones you follow online."""
    looked, found = [], []
    for d, kind in ((poe_dir, "file"), (os.path.join(poe_dir, "OnlineFilters"), "followed online")):
        ok = os.path.isdir(d)
        looked.append({"path": d, "found": ok})
        for f in sorted(os.listdir(d)) if ok else []:
            p = os.path.join(d, f)
            if not os.path.isfile(p) or f == own_output or (kind == "file" and not f.lower().endswith(".filter")):
                continue
            name = f
            if kind != "file":
                with open(p, encoding="utf-8", errors="replace") as fh:
                    m = re.search(r"^#name:(.*)$", fh.read(400), re.M)
                name = m.group(1).strip() if m else f
            found.append({"path": p, "name": name, "kind": kind, "time": os.path.getmtime(p)})
    found.sort(key=lambda x: x["time"], reverse=True)
    return {"looked": looked, "filters": found, "poe_dir": poe_dir, "poe_dir_exists": os.path.isdir(poe_dir)}


def is_filter(path):
    try:
        with open(path, "rb") as fh:
            return bool(re.search(rb"^\s*(Show|Hide|Minimal)\b", fh.read(5_000_000), re.M))
    except OSError:
        return False


def neversink_name(level):
    return f"NeverSink's filter - {level}.filter"


def neversink_url(level):
    return NEVERSINK + urllib.parse.quote(neversink_name(level))


def neversink_info(path):
    """{version, level} of a NeverSink filter file, from its header. None if it isn't one."""
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            head = fh.read(3000)
    except OSError:
        return None
    v, t = re.search(r"^# VERSION:\s*([\d.]+)", head, re.M), re.search(r"^# TYPE:\s*(\S+)", head, re.M)
    return {"version": v.group(1), "level": t.group(1)} if v and t and t.group(1) in LEVELS else None


def download_neversink(level, folder, user_agent):
    """Download one of NeverSink's filters (MIT licence) from his GitHub. Returns the saved path."""
    if level not in LEVELS:
        raise ValueError("unknown strictness")
    req = urllib.request.Request(neversink_url(level), headers={"User-Agent": user_agent})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read(5_000_001)
    if not 50_000 < len(data) <= 5_000_000 or not re.search(rb"^\s*Show\b", data, re.M):
        raise ValueError("the download doesn't look like a loot filter")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, neversink_name(level))
    with open(path + ".tmp", "wb") as fh:
        fh.write(data)
    os.replace(path + ".tmp", path)
    return path
