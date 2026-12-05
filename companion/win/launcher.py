"""PoE Companion launcher (Windows): update the app from GitHub Releases if there is a newer one, then start it.

"PoE Companion.bat" runs this with the bundled pythonw.exe. One small request to api.github.com per start
(5 s timeout); offline, rate-limited or any error -> start the version already here. Only the app\\ folder is
replaced (the previous one is kept as app.old\\); the bundled Python and your data (%LOCALAPPDATA%\\PoE Companion)
are never touched. Keep this file small and stable: it is NOT updated itself.
"""
import io, json, os, shutil, socket, sys, time, urllib.request, zipfile, runpy

REPO = "jasonkutsch87/poe-companion"
ASSET = "app.zip"
HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "app")
LOG = os.path.join(os.environ.get("LOCALAPPDATA") or HERE, "PoE Companion", "update.log")


def log(msg):
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


def version_of(path):
    try:
        with open(os.path.join(path, "VERSION"), encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return "0"


def vtuple(v):
    return tuple(int(x) if x.isdigit() else 0 for x in v.lstrip("v").split("."))


def already_running(port=int(os.environ.get("COMPANION_PORT") or 8787)):
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def get(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": "poe-companion-updater", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def update():
    """Returns the new version string if it updated, else None."""
    if already_running():   # files in use: the running copy just opens another window
        log("already running: no update check")
        return None
    have = version_of(APP)
    rel = json.loads(get(f"https://api.github.com/repos/{REPO}/releases/latest", 5))
    tag = rel.get("tag_name", "").lstrip("v")
    if not tag or vtuple(tag) <= vtuple(have):
        return None
    url = next((a["browser_download_url"] for a in rel.get("assets", []) if a.get("name") == ASSET), None)
    if not url:
        return None
    log(f"updating {have} -> {tag}")
    z = zipfile.ZipFile(io.BytesIO(get(url, 60)))
    names = z.namelist()
    if "companion_win.py" not in names or "VERSION" not in names or any(n.startswith(("/", "\\")) or ".." in n for n in names):
        log("update skipped: unexpected zip contents")
        return None
    new, old = APP + ".new", APP + ".old"
    shutil.rmtree(new, ignore_errors=True)
    z.extractall(new)
    shutil.rmtree(old, ignore_errors=True)
    if os.path.isdir(APP):
        os.replace(APP, old)
    try:
        os.replace(new, APP)
    except OSError:
        os.replace(old, APP)   # put the old one back
        raise
    log(f"updated to {tag}")
    return tag


def main():
    try:
        tag = update()
        if tag:
            os.environ["COMPANION_UPDATED"] = tag
    except Exception as ex:   # never let an update problem stop the app from starting
        log(f"update check failed: {ex!r}")
        if not os.path.isfile(os.path.join(APP, "companion_win.py")) and os.path.isdir(APP + ".old"):
            shutil.rmtree(APP, ignore_errors=True)
            os.replace(APP + ".old", APP)
    sys.argv = [os.path.join(APP, "companion_win.py")]
    sys.path.insert(0, APP)
    runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    main()
