"""Path of Building's calculator for the Windows app: the player's own PoB if they have it, else our separate download.

The download is never part of the installer and only starts when the player asks for it. calc.json (made by build_calc.py) says which
files exist and their exact checksums. The calculation runs in its own process (pob_host.py) and stops when it's done.
"""
import base64, binascii, hashlib, json, os, re, shutil, subprocess, sys, threading, urllib.request, zipfile, zlib

NO_WINDOW, LOW_PRIORITY = 0x08000000, 0x00004000   # so a calculation doesn't slow the game down
MAX_XML = 8_000_000


def decode(code):
    """A PoB code (URL-safe base64 of zlib data) -> the build's XML. ValueError with a readable reason."""
    code = re.sub(r"\s+", "", code or "")
    if re.match(r"(https?://|pob:|www\.)", code, re.I):
        raise ValueError("That's a link. Open it in your browser, copy the code there, and paste the code here.")
    if len(code) < 50:
        raise ValueError("Paste the whole code first. It's a long block of letters and numbers.")
    try:
        raw = base64.urlsafe_b64decode(code.replace("+", "-").replace("/", "_").rstrip("=") + "=" * (-len(code.rstrip("=")) % 4))
        d = zlib.decompressobj()
        xml = d.decompress(raw, MAX_XML)
        if d.unconsumed_tail or not d.eof:
            raise ValueError
        xml = xml.decode("utf-8")
    except (ValueError, binascii.Error, zlib.error):
        raise ValueError("That isn't a complete PoB code. Copy it again and make sure you get all of it.") from None
    if "<PathOfBuilding2" in xml[:300]:
        raise ValueError("That's a Path of Exile 2 build. This app is for Path of Exile 1.")
    if "<PathOfBuilding" not in xml[:300]:
        raise ValueError("That code doesn't contain a Path of Building build.")
    return xml


class Calc:
    def __init__(self, data_dir, info, host, user_agent, pob_install, bump, log):
        self.info, self.host, self.ua, self.pob_install, self.bump, self.log = info, host, user_agent, pob_install, bump, log
        self.root = os.path.join(data_dir, "calculator")
        self.dir = os.path.join(self.root, info["version"])
        self.lock = threading.Lock()         # one calculation at a time
        self.job = None                      # running download: {"part", "done", "size"}
        self.error = ""

    # ---------- which calculator
    @staticmethod
    def usable(d):
        return bool(d) and all(os.path.exists(os.path.join(d, f)) for f in ("Launch.lua", "lua51.dll", "lua-utf8.dll", "Modules"))

    def has(self, part):
        return os.path.exists(os.path.join(self.dir, f".{part}"))

    def folder(self):
        p = self.pob_install()
        return p if self.usable(p) else self.dir if self.has("core") else None

    def state(self):
        f = self.folder()
        return {"source": None if not f else "own" if f == self.dir else "pob", "version": self.info["version"], "dir": self.dir, "url": self.info["url"],
                "files": {k: {"size": v["size"], "unpacked": v["unpacked"], "have": self.has(k)} for k, v in self.info["files"].items()},
                "job": self.job, "error": self.error}

    # ---------- download
    def download(self, part, after):
        if self.job or part not in self.info["files"]:
            return False
        self.job, self.error = {"part": part, "done": 0, "size": self.info["files"][part]["size"]}, ""

        def run():
            try:
                self._download(part)
                self.log(f"Calculator: downloaded {part} ({self.job['size'] / 1e6:.0f} MB) to {self.dir}")
            except Exception as ex:
                self.error = f"The download failed: {ex}"
                self.log("Calculator: " + self.error)
            self.job = None
            self.bump()
            if not self.error:
                after()
        threading.Thread(target=run, daemon=True).start()
        return True

    def _download(self, part):
        want, name = self.info["files"][part], f"calc-{part}.zip"
        os.makedirs(self.root, exist_ok=True)
        tmp, new = os.path.join(self.root, name + ".part"), os.path.join(self.root, "unpacking")
        if shutil.disk_usage(self.root).free < want["size"] + want["unpacked"] + 100_000_000:
            raise OSError(f"not enough disk space (needs {(want['size'] + want['unpacked']) / 1e6:.0f} MB)")
        local = os.environ.get("COMPANION_CALC_DIR")   # testing: files that aren't published yet
        req = open(os.path.join(local, name), "rb") if local else urllib.request.urlopen(
            urllib.request.Request(self.info["url"] + name, headers={"User-Agent": self.ua}), timeout=30)
        try:
            h, step = hashlib.sha256(), 0
            with req as r, open(tmp, "wb") as fh:
                while chunk := r.read(262144):
                    fh.write(chunk)
                    h.update(chunk)
                    self.job["done"] += len(chunk)
                    if self.job["done"] > want["size"]:
                        break
                    if self.job["done"] // 2_000_000 != step:
                        step = self.job["done"] // 2_000_000
                        self.bump()
            if h.hexdigest() != want["sha256"]:
                raise ValueError("the file isn't the one we expected, so it was thrown away")
            shutil.rmtree(new, ignore_errors=True)
            with zipfile.ZipFile(tmp) as z:          # zipfile keeps every path inside the folder
                z.extractall(new)
            if part == "core":
                shutil.rmtree(self.dir, ignore_errors=True)
                os.replace(new, self.dir)
                for d in os.listdir(self.root):      # older versions
                    if re.fullmatch(r"[\d.]+", d) and d != self.info["version"]:
                        shutil.rmtree(os.path.join(self.root, d), ignore_errors=True)
            else:
                shutil.copytree(new, self.dir, dirs_exist_ok=True)
            with open(os.path.join(self.dir, f".{part}"), "w"):
                pass
        finally:
            shutil.rmtree(new, ignore_errors=True)
            if os.path.exists(tmp):
                os.remove(tmp)

    def remove(self):
        if self.job:
            return False
        with self.lock:
            shutil.rmtree(self.root, ignore_errors=True)
        return True

    # ---------- calculate
    def run(self, job, timeout=90):
        """One job in a fresh process. Returns the answer; "missing" lists timeless jewel tables it would need."""
        folder = self.folder()
        if not folder:
            return {"error": "The calculator isn't installed.", "missing": []}
        exe, kw = sys.executable, {}
        if sys.platform == "win32":
            con = os.path.join(os.path.dirname(exe), "python.exe")
            exe, kw = con if os.path.exists(con) else exe, {"creationflags": NO_WINDOW | LOW_PRIORITY}
        args = [exe, self.host, folder] + ([os.environ["COMPANION_LUA"]] if os.environ.get("COMPANION_LUA") else [])
        with self.lock:
            p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **kw)
            try:
                out, _ = p.communicate(json.dumps(job).encode() + b"\n", timeout=timeout)
            except subprocess.TimeoutExpired:
                p.kill()
                p.communicate()
                return {"error": f"The calculation took longer than {timeout} seconds.", "missing": []}
        try:
            r = json.loads(out.decode("utf-8", "replace").strip().splitlines()[-1])
        except (IndexError, ValueError):
            r = {"error": f"The calculator stopped unexpectedly (code {p.returncode})."}
        if r.get("ready"):
            r = {"error": "The calculator stopped during the calculation."}
        return {"missing": [], **r}
