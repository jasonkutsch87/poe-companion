"""First-run setup: find Path of Building and loot filters, and fetch a starter filter. Windows app.

Nothing here runs until the player clicks a button in the setup. Every function reports exactly which places it looked at, and the
page shows that list. Files are only read, never changed. The only network request is download_neversink().
"""
import os, re, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

NEVERSINK = "https://raw.githubusercontent.com/NeverSinkDev/NeverSink-Filter/master/"
NEVERSINK_PAGE = "https://github.com/NeverSinkDev/NeverSink-Filter"
LEVELS = ["0-SOFT", "1-REGULAR", "2-SEMI-STRICT", "3-STRICT", "4-VERY-STRICT", "5-UBER-STRICT", "6-UBER-PLUS-STRICT"]
MAX_BUILDS = 60
EXE = "Path of Building.exe"


def _poe2(name):
    return "poe2" in name.lower().replace(" ", "")


def _registry_dirs():
    """Install folders of programs called "Path of Building" in Windows' list of installed programs."""
    try:
        import winreg
    except ImportError:
        return []
    out = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for sub in (r"Software\Microsoft\Windows\CurrentVersion\Uninstall", r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"):
            try:
                with winreg.OpenKey(hive, sub) as k:
                    for i in range(winreg.QueryInfoKey(k)[0]):
                        try:
                            with winreg.OpenKey(k, winreg.EnumKey(k, i)) as p:
                                name = str(winreg.QueryValueEx(p, "DisplayName")[0])
                                if "path of building" in name.lower() and not _poe2(name):
                                    out.append(str(winreg.QueryValueEx(p, "InstallLocation")[0]).strip('"'))
                        except OSError:
                            pass
            except OSError:
                pass
    return [d for d in out if d]


def _install_places(env):
    if env.get("COMPANION_POB"):   # testing
        yield env["COMPANION_POB"]
    for var, sub in (("APPDATA", "Path of Building Community"), ("LOCALAPPDATA", "Path of Building Community"),
                     ("ProgramData", "Path of Building"), ("ProgramFiles", "Path of Building Community"),
                     ("ProgramFiles(x86)", "Path of Building Community"), ("ProgramFiles(x86)", "Path of Building")):
        if env.get(var):
            yield os.path.join(env[var], sub)


def _custom_builds(user_dir):
    """PoB lets you move the Builds folder; the setting is in its Settings.xml."""
    try:
        for n in ET.parse(os.path.join(user_dir, "Settings.xml")).getroot().iter("Misc"):
            if n.get("buildPath"):
                return os.path.normpath(n.get("buildPath"))
    except (OSError, ET.ParseError):
        pass
    return None


def read_build(path):
    """Class, level and league of one saved PoB build, or None if it isn't a PoE 1 build."""
    try:
        if os.path.getsize(path) > 8_000_000:
            return None
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return None
    b, imp = root.find("Build"), root.find("Import")
    if root.tag != "PathOfBuilding" or b is None:
        return None
    asc = b.get("ascendClassName")
    return {"path": path, "name": os.path.splitext(os.path.basename(path))[0], "time": os.path.getmtime(path),
            "klass": asc if asc and asc != "None" else b.get("className") or "", "level": b.get("level") or "",
            "league": (imp.get("lastLeague") if imp is not None else None) or ""}


def builds_in(folder):
    files = []
    for d, _dirs, names in os.walk(folder):
        files += [os.path.join(d, n) for n in names if n.lower().endswith(".xml") and n.lower() not in ("settings.xml", "manifest.xml")]
        if len(files) > 2000:
            break
    files.sort(key=os.path.getmtime, reverse=True)
    return [b for b in map(read_build, files[:MAX_BUILDS]) if b]


def scan_pob(documents, env=os.environ):
    """Look in the usual places. Returns {looked: [{path, found}], install, builds_dir, builds}."""
    looked, install = [], None
    places = list(dict.fromkeys(list(_install_places(env)) + _registry_dirs()))
    for d in places:
        ok = os.path.isfile(os.path.join(d, EXE))
        looked.append({"path": d, "found": ok})
        install = install or (d if ok else None)
    user = os.path.join(documents, "Path of Building")
    cands = [_custom_builds(user), os.path.join(user, "Builds")] + ([os.path.join(install, "Builds")] if install else [])
    builds_dir = None
    for d in filter(None, cands):
        ok = os.path.isdir(d)
        looked.append({"path": d, "found": ok})
        builds_dir = builds_dir or (d if ok else None)
    return {"looked": looked, "install": install, "builds_dir": builds_dir, "builds": builds_in(builds_dir) if builds_dir else []}


def check_pob(path, documents):
    """A path the player gave: the PoB folder, its .exe, a Builds folder or one build file."""
    path = os.path.normpath(path.strip().strip('"'))
    if os.path.isfile(path) and path.lower().endswith(".xml"):
        b = read_build(path)
        return {"looked": [{"path": path, "found": bool(b)}], "install": None, "builds_dir": os.path.dirname(path), "builds": [b] if b else [],
                **({} if b else {"error": "That file isn't a Path of Building build for PoE 1."})}
    if os.path.isfile(path):
        path = os.path.dirname(path)
    if not os.path.isdir(path):
        return {"looked": [{"path": path, "found": False}], "install": None, "builds_dir": None, "builds": [], "error": "That folder doesn't exist."}
    install = path if os.path.isfile(os.path.join(path, EXE)) else None
    user = os.path.join(documents, "Path of Building")
    cands = [os.path.join(path, "Builds")] + ([_custom_builds(user), os.path.join(user, "Builds")] if install else [path])
    looked, builds_dir = [{"path": path, "found": True}], None
    for d in filter(None, cands):
        ok = os.path.isdir(d) and (d != path or any(f.lower().endswith(".xml") for f in os.listdir(d)))
        looked.append({"path": d, "found": ok}) if d != path else None
        builds_dir = builds_dir or (d if ok else None)
    r = {"looked": looked, "install": install, "builds_dir": builds_dir, "builds": builds_in(builds_dir) if builds_dir else []}
    if not install and not r["builds"]:
        r["error"] = "No Path of Building program or saved builds in there."
    return r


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
