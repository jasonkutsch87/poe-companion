#!/usr/bin/env python3
"""PoE Companion for Windows: item capture + poe.ninja price popup + loot filter.

Characters are read from builds saved in Path of Building. No Claude terminal, no location labels (yet). The dashboard is the same web page as the
Linux app (companion/web), shown in an Edge app window; features it doesn't have are hidden by S.features.

Built into one .exe with build_exe.sh (PyInstaller under Wine). Data lives in %LOCALAPPDATA%\\PoE Companion.

Nothing here talks to GGG. Prices come from poe.ninja (cached 30 min). Listens on 127.0.0.1 only.

Testing on Linux (no Windows bits: no hotkeys/clipboard/click-through, toast via plain Tk):
  COMPANION_DATA=/tmp/x COMPANION_POE_DIR=/path/to/filters COMPANION_PORT=8790 COMPANION_DEBUG=1 python3 companion_win.py
  COMPANION_DEBUG adds POST /api/debug/clip {"text": "..."} to feed item text as if copied in game.
"""
import ctypes, datetime, importlib.util, json, os, queue, re, shutil, subprocess, sys, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
# used by tools/poe_price.py + tools/filter_build.py (loaded at runtime, so PyInstaller must see them here)
import argparse, hashlib, urllib.request, uuid  # noqa: F401,E401

WIN = sys.platform == "win32"
FROZEN = getattr(sys, "frozen", False)
HERE = os.path.dirname(os.path.abspath(__file__))
if FROZEN:                       # PyInstaller one-file: bundled files are unpacked to sys._MEIPASS
    RES = sys._MEIPASS
    WEB, TOOLS = os.path.join(RES, "web"), os.path.join(RES, "tools")
elif os.path.isdir(os.path.join(HERE, "web")):   # the zip (build_zip.sh): app\ holds web\ and tools\ next to this file
    RES = HERE
    WEB, TOOLS = os.path.join(HERE, "web"), os.path.join(HERE, "tools")
else:                            # running from the repo
    RES = HERE
    WEB, TOOLS = os.path.join(HERE, "..", "web"), os.path.join(HERE, "..", "..", "tools")


def documents_dir():
    """The real Documents folder (often moved into OneDrive), where PoE keeps its filters."""
    if os.environ.get("COMPANION_DOCUMENTS"):   # testing
        return os.environ["COMPANION_DOCUMENTS"]
    if WIN:
        try:
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]
            fid = GUID(0xFDD39AD0, 0x238F, 0x46AF, (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
            p = ctypes.c_wchar_p()
            if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(fid), 0, None, ctypes.byref(p)) == 0:
                out = p.value
                ctypes.windll.ole32.CoTaskMemFree(p)
                return out
        except Exception:
            pass
    return os.path.join(os.path.expanduser("~"), "Documents")


DATA = os.environ.get("COMPANION_DATA") or os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "PoE Companion")
POE_DIR = os.environ.get("COMPANION_POE_DIR") or os.path.join(documents_dir(), "My Games", "Path of Exile")
ITEMS = os.path.join(DATA, "items")
SHOTS = os.path.join(DATA, "shots")
SESSION_FILE = os.path.join(DATA, "session.json")
SETTINGS_FILE = os.path.join(DATA, "settings.json")
OVERLAY_FILE = os.path.join(DATA, "overlay.json")
PORT = int(os.environ.get("COMPANION_PORT") or 8787)
DEBUG = bool(os.environ.get("COMPANION_DEBUG"))
HOTKEYS = {"toggle": "<Ctrl><Shift>F9", "shot": "<Ctrl><Shift>F10", "run": "<Ctrl><Shift>F8", "gem": "<Ctrl>d"}
OUTPUT_NAME = "PoE Companion.filter"
SETTINGS_DEFAULT = {"league": "Covens", "capture": True}

for d in (ITEMS, SHOTS, os.path.join(DATA, "filter")):
    os.makedirs(d, exist_ok=True)

if sys.stdout is None:   # pythonw / windowed exe: no console, so print/tracebacks go to a log file
    sys.stdout = sys.stderr = open(os.path.join(DATA, "companion.log"), "a", buffering=1, encoding="utf-8")


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


poe_price = load_module("poe_price", os.path.join(TOOLS, "poe_price.py"))
filter_build = load_module("filter_build", os.path.join(TOOLS, "filter_build.py"))
ai_chat = load_module("ai_chat", os.path.join(RES, "ai_chat.py"))
setup_scan = load_module("setup_scan", os.path.join(RES, "setup_scan.py"))
calc_mod = load_module("calc", os.path.join(RES, "calc.py"))
SHARED = RES if os.path.exists(os.path.join(RES, "pob_save.py")) else os.path.join(HERE, "..")   # next to us in the zip, one up in the repo
char_tree = load_module("char_tree", os.path.join(SHARED, "char_tree.py"))
pob_save = load_module("pob_save", os.path.join(SHARED, "pob_save.py"))
gem_ocr = load_module("gem_ocr", os.path.join(SHARED, "gem_ocr.py"))


def app_version():
    for p in (os.path.join(RES, "VERSION"), os.path.join(HERE, "..", "VERSION")):
        try:
            with open(p, encoding="utf-8") as fh:
                return fh.read().strip()
        except OSError:
            pass
    return "dev"


# ---------------------------------------------------------------- updates
# launcher.py (next to app\) installs updates when the app starts, but only if no copy is running, and it can't be
# updated itself. So the app checks too: if GitHub has a newer version, it quits and runs the launcher again (the
# dashboard window stays open and reconnects). The launcher writes update.log; its last lines go to Activity.
REPO = "jasonkutsch87/poe-companion"
LAUNCHER = os.path.normpath(os.path.join(HERE, "..", "launcher.py"))
UPDATE_LOG = os.path.join(os.environ.get("LOCALAPPDATA") or HERE, "PoE Companion", "update.log")


def vtuple(v):
    return tuple(int(x) if x.isdigit() else 0 for x in str(v).lstrip("v").split("."))


def latest_release():
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/latest",
                                 headers={"User-Agent": "poe-companion-updater", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read()).get("tag_name", "").lstrip("v")


def can_self_update():
    return WIN and os.path.isfile(LAUNCHER) and not os.environ.get("COMPANION_NO_UPDATE")


# What the AI may look up (all local: this app's captures + the cached poe.ninja lists; nothing touches GGG)
AI_TOOLS = [
    {"name": "get_loot", "description": "The player's captured items (Ctrl+C in game) grouped by map run, with poe.ninja prices, quantities and KEEP/MID/JUNK. Use for 'what's this worth', 'what should I sell', 'how did my maps go'.",
     "parameters": {"type": "object", "properties": {"scope": {"type": "string", "enum": ["current_run", "session"], "description": "current_run = only the run in progress; session = all runs this loot session"}}}},
    {"name": "get_item_text", "description": "Full in-game text (mods, sockets, item level) of one captured item, for judging rares or crafting bases.",
     "parameters": {"type": "object", "properties": {"name": {"type": "string", "description": "Item name as shown in get_loot"}}, "required": ["name"]}},
    {"name": "price_check", "description": "poe.ninja price of any item by exact name (currency, uniques, gems, cards, fragments...) in the player's league. Not for rare items.",
     "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}},
    {"name": "get_filter_info", "description": "The player's loot filter setup in this app: base filter, strictness, custom rules.",
     "parameters": {"type": "object", "properties": {}}},
]
poe_price.CACHE = os.path.join(DATA, "cache")
filter_build.ROOT = DATA
filter_build.CONF = os.path.join(DATA, "filter", "config.json")
filter_build.POE_DIR = POE_DIR
filter_build.BACKUPS = os.path.join(DATA, "old-filters")


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def save_json(path, data):
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(path + ".tmp", path)


# setup: "new" until the first-run setup is finished or skipped. Until then the app looks for nothing, downloads nothing and
# captures nothing. look_filters: the player let us list the filters in PoE's folder. Installs from before the setup keep working.
FIRST_RUN = not os.path.exists(SETTINGS_FILE)
SETTINGS = dict(SETTINGS_DEFAULT, setup="new" if FIRST_RUN else "done", look_filters=not FIRST_RUN) | load_json(SETTINGS_FILE, {})
if SETTINGS.get("poe_dir") and not os.environ.get("COMPANION_POE_DIR"):
    POE_DIR = filter_build.POE_DIR = SETTINGS["poe_dir"]
save_json(SETTINGS_FILE, SETTINGS)   # so the league can be changed by hand: %LOCALAPPDATA%\PoE Companion\settings.json


def char_id(path):
    return hashlib.md5(path.encode("utf-8", "replace")).hexdigest()[:10]


def icon_dirs():
    """Passive tree icons come from the player's own Path of Building folder, or from the calculator download."""
    inst = (SETTINGS.get("pob") or {}).get("install")
    own = APP.calc.dir if APP and APP.calc.has("core") else None
    return [os.path.join(d, "TreeData") for d in (inst, own) if d]


PASTED = os.path.join(DATA, "builds")   # builds added by pasting a PoB code
SETTINGS.setdefault("characters", [])   # paths of the PoB builds shown on the Characters tab
TREE = char_tree.CharTree(DATA, icon_dirs)
SAVES = pob_save.Builds(TREE)


def init_filter_config():
    """An empty filter setup: the base filter is chosen in the first-run setup or on the Loot filter tab."""
    if not os.path.exists(filter_build.CONF):
        filter_build.save({"base": "", "output": os.path.join(POE_DIR, OUTPUT_NAME), "rules": []})


init_filter_config()

_BASES = None


def base_names():
    global _BASES
    if _BASES is None:
        _BASES = set(load_json(os.path.join(RES, "bases.json"), []))
    return _BASES


def hide_conds(e):
    """Filter conditions that match this captured item (as narrowly as the filter language allows)."""
    klass, rarity, name, base = e.get("klass", ""), e.get("rarity", ""), e.get("name", ""), e.get("base", "")
    if rarity == "Magic" and base == name:
        hits = [b for b in base_names() if b in name]
        base = max(hits, key=len) if hits else base
    q = lambda v: '"' + v.replace('"', "") + '"'
    if rarity in ("Normal", "Magic", "Rare", "Unique"):
        conds = [f"Rarity == {rarity}", f"BaseType == {q(base)}"]
    else:
        conds = [f"BaseType == {q(base or name)}"]
    if klass:
        conds.append(f"Class == {q(klass)}")
    return conds


# ---------------------------------------------------------------- Windows helpers (ctypes, no extra packages)
if WIN:
    from ctypes import wintypes
    user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # real pixels, so the popup lands where the page says
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass

    class MONITORINFOEX(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32)]

    user32.MonitorFromPoint.restype = wintypes.HMONITOR
    user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFOEX)]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
    user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    MonitorEnumProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

    def _mon_info(h):
        mi = MONITORINFOEX()
        mi.cbSize = ctypes.sizeof(MONITORINFOEX)
        user32.GetMonitorInfoW(h, ctypes.byref(mi))
        r = mi.rcMonitor
        return {"x": r.left, "y": r.top, "w": r.right - r.left, "h": r.bottom - r.top, "primary": bool(mi.dwFlags & 1),
                "name": mi.szDevice.replace("\\\\.\\", "")}

    def cursor_pos():
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        return pt.x, pt.y

    def monitor_under_mouse():
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        return _mon_info(user32.MonitorFromPoint(pt, 2))

    def monitors():
        out = []
        cb = MonitorEnumProc(lambda h, _dc, _r, _l: (out.append(_mon_info(h)), True)[1])
        user32.EnumDisplayMonitors(None, None, cb, 0)
        return out

    def clipboard_text():
        for _ in range(10):   # PoE may still hold the clipboard for a moment
            if user32.OpenClipboard(None):
                break
            time.sleep(0.03)
        else:
            return None
        try:
            h = user32.GetClipboardData(13)   # CF_UNICODETEXT
            if not h:
                return None
            p = kernel32.GlobalLock(h)
            if not p:
                return None
            try:
                return ctypes.wstring_at(p)
            finally:
                kernel32.GlobalUnlock(h)
        finally:
            user32.CloseClipboard()

    def watch_clipboard(on_text):
        last = user32.GetClipboardSequenceNumber()
        while True:
            time.sleep(0.1)
            n = user32.GetClipboardSequenceNumber()
            if n != last:
                last = n
                try:
                    t = clipboard_text()
                    if t:
                        on_text(t)
                except Exception as ex:
                    print("clipboard:", ex)

    VK = {f"F{i}": 0x6F + i for i in range(1, 13)}
    MODS = {"Ctrl": 0x2, "Shift": 0x4, "Alt": 0x1}

    def hotkey_loop(binds, report):
        """binds: {name: (accel, callback)}. RegisterHotKey + message loop on this thread."""
        ok, ids = {}, {}
        for i, (name, (accel, _cb)) in enumerate(binds.items(), 1):
            parts = re.findall(r"<(\w+)>", accel)
            key = re.sub(r"<\w+>", "", accel)
            mods = sum(MODS.get(p, 0) for p in parts) | 0x4000   # MOD_NOREPEAT
            for _try in range(10):   # right after an update the old copy may still hold them for a moment
                ok[name] = bool(user32.RegisterHotKey(None, i, mods, VK.get(key, ord(key.upper()[:1] or "?"))))
                if ok[name]:
                    break
                time.sleep(1)
            ids[i] = name
        report(ok)
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == 0x0312 and msg.wParam in ids:   # WM_HOTKEY
                try:
                    binds[ids[msg.wParam]][1]()
                except Exception as ex:
                    print("hotkey:", ex)
    gdi32 = ctypes.windll.gdi32
    user32.GetDC.restype = wintypes.HDC
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
    gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]
    gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT]
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteDC.argtypes = [wintypes.HDC]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long), ("biPlanes", wintypes.WORD),
                    ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD), ("biSizeImage", wintypes.DWORD),
                    ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD),
                    ("biClrImportant", wintypes.DWORD)]

    def grab_screen(x, y, w, h):
        """Screen pixels (top-down BGRA) via plain GDI, so no extra packages are needed."""
        sdc = user32.GetDC(None)
        mdc = gdi32.CreateCompatibleDC(sdc)
        bmp = gdi32.CreateCompatibleBitmap(sdc, w, h)
        old = gdi32.SelectObject(mdc, bmp)
        try:
            gdi32.BitBlt(mdc, 0, 0, w, h, sdc, x, y, 0x00CC0020 | 0x40000000)   # SRCCOPY | CAPTUREBLT
            bi = BITMAPINFOHEADER(biSize=40, biWidth=w, biHeight=-h, biPlanes=1, biBitCount=32, biCompression=0)
            buf = ctypes.create_string_buffer(w * h * 4)
            gdi32.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
            return buf.raw
        finally:
            gdi32.SelectObject(mdc, old)
            gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(mdc)
            user32.ReleaseDC(None, sdc)

    def write_png(path, w, h, bgra):
        import struct, zlib
        src = memoryview(bgra)
        rgb = bytearray(w * h * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = src[2::4], src[1::4], src[0::4]
        stride = w * 3
        raw = b"".join(b"\x00" + bytes(rgb[r * stride:(r + 1) * stride]) for r in range(h))
        chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
        with open(path, "wb") as fh:
            fh.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
else:
    def cursor_pos():
        return 960, 540

    def monitor_under_mouse():
        return {"x": 0, "y": 0, "w": 1920, "h": 1080, "primary": True, "name": "Test"}

    def monitors():
        return [monitor_under_mouse()]


# ---------------------------------------------------------------- on-screen verdict popup (Tk)
TOAST_MARGIN = 24
TOAST_FADE = 0.6
KEEP_C, MID_C = 5.0, 1.0  # chaos: >= KEEP_C keep, >= MID_C mid, else junk
VERDICT_STYLE = {"KEEP": "#3fb950", "MID": "#d29922", "JUNK": "#8b949e", "?": "#58a6ff", "ON": "#3fb950", "OFF": "#8b949e", "RUN": "#c8a35a"}
OVERLAY_DEFAULT = {"x": 1.0, "y": 0.0, "scale": 1.0, "secs": 5.0}
KEY_COLOR = "#010203"   # painted transparent: gives the box rounded corners


def verdict_for(price_c):
    if price_c is None:
        return "?"
    return "KEEP" if price_c >= KEEP_C else "MID" if price_c >= MID_C else "JUNK"


class Toast:
    """Click-through, never-focused, always-on-top popup on the monitor under the mouse (= PoE's).
    Shows over PoE in windowed fullscreen (not exclusive fullscreen). All Tk calls run on the Tk thread."""

    def __init__(self, root):
        import tkinter as tk
        import tkinter.font as tkfont
        self.tk, self.tkfont, self.root = tk, tkfont, root
        self.q = queue.Queue()
        self.conf = dict(OVERLAY_DEFAULT, **load_json(OVERLAY_FILE, {}))
        self.last_size = None
        self.on_shown = lambda: None
        w = self.win = tk.Toplevel(root)
        w.overrideredirect(True)
        w.attributes("-topmost", True)
        w.configure(bg=KEY_COLOR)
        if WIN:
            w.attributes("-transparentcolor", KEY_COLOR)
        w.attributes("-alpha", 0.0)
        self.cv = tk.Canvas(w, bg=KEY_COLOR, highlightthickness=0, bd=0)
        self.cv.pack(fill="both", expand=True)
        w.geometry("10x10+0+0")
        w.update_idletasks()
        self.hwnd = None
        if WIN:
            self.hwnd = user32.GetParent(w.winfo_id()) or w.winfo_id()
            GWL_EXSTYLE = -20
            ex = user32.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
            # layered | transparent (click-through) | toolwindow (no taskbar/alt-tab) | topmost | noactivate
            user32.SetWindowLongW(self.hwnd, GWL_EXSTYLE, ex | 0x80000 | 0x20 | 0x80 | 0x8 | 0x08000000)
        self._t0 = None
        root.after(30, self._pump)

    def set_conf(self, **kw):
        for k, lo, hi in (("x", 0, 1), ("y", 0, 1), ("scale", 0.5, 2.5), ("secs", 1, 15)):
            if k in kw:
                try:
                    self.conf[k] = max(lo, min(hi, float(kw[k])))
                except (TypeError, ValueError):
                    pass
        save_json(OVERLAY_FILE, self.conf)

    def show(self, verdict, title, detail=""):
        """Thread-safe."""
        self.q.put((verdict, title, detail))

    def _pump(self):
        try:
            while True:
                self._show(*self.q.get_nowait())
        except queue.Empty:
            pass
        except Exception as ex:
            print("toast:", ex)
        self._tick()
        self.root.after(40, self._pump)

    def _fit(self, font, text, width):
        if font.measure(text) <= width:
            return text
        while text and font.measure(text + "…") > width:
            text = text[:-1]
        return text + "…"

    def _show(self, verdict, title, detail):
        s, cv, F = self.conf["scale"], self.cv, self.tkfont.Font
        col = VERDICT_STYLE.get(verdict, "#58a6ff")
        fb = F(family="Segoe UI", size=-round(23 * s), weight="bold")
        ft = F(family="Segoe UI", size=-round(17 * s), weight="bold")
        fd = F(family="Segoe UI", size=-round(13 * s))
        W, px, py, gap = round((470 if "\n" in detail else 400) * s), round(16 * s), round(12 * s), round(14 * s)
        bw = max(fb.measure(v) for v in ("KEEP", "JUNK", "MID", "RUN"))
        tx = px + bw + gap
        lines = detail.split("\n") if "\n" in detail else None   # gems: BASE / YOURS, one price per line
        fp = F(family="Segoe UI", size=-round(16 * s), weight="bold")
        fn = F(family="Segoe UI", size=-round(11 * s))
        lh = max(fd.metrics("linespace"), fp.metrics("linespace")) + round(2 * s)
        th, dh = ft.metrics("linespace"), (len(lines) * lh if lines else (fd.metrics("linespace") + round(2 * s)) if detail else 0)
        H = 2 * py + th + dh
        cv.delete("all")
        r, x1, y1 = round(10 * s), W - 2, H - 2
        pts = [2 + r, 2, x1 - r, 2, x1, 2, x1, 2 + r, x1, y1 - r, x1, y1, x1 - r, y1, 2 + r, y1, 2, y1, 2, y1 - r, 2, 2 + r, 2, 2]
        cv.create_polygon(pts, smooth=True, fill="#0f1217", outline=col, width=max(2, round(3 * s)))
        cv.create_text(px, H / 2, text=verdict, fill=col, font=fb, anchor="w")
        cv.create_text(tx, py, text=self._fit(ft, title, W - tx - px), fill="#e6edf3", font=ft, anchor="nw")
        if lines:
            for i, l in enumerate(lines):
                y0 = py + th + round(2 * s) + i * lh + lh / 2
                head, _, rest = l.partition(":  ")
                price, _, note = rest.partition("   ")
                x = tx
                for text, font, colour in ((head + (":  " if rest else ""), fd, "#b1bac4"), (price, fp, "#e6edf3"), (("   " + note) if note else "", fn, "#8b949e")):
                    if text:
                        cv.create_text(x, y0, text=self._fit(font, text, max(10, W - x - px)), fill=colour, font=font, anchor="w")
                        x += font.measure(text)
        elif detail:
            cv.create_text(tx, py + th + round(2 * s), text=self._fit(fd, detail, W - tx - px), fill="#b1bac4", font=fd, anchor="nw")
        size = (round(W / s), round(H / s))
        if self.last_size != size:
            self.last_size = size
            self.on_shown()
        g, m = monitor_under_mouse(), TOAST_MARGIN
        x = g["x"] + m + round(self.conf["x"] * max(0, g["w"] - W - 2 * m))
        y = g["y"] + m + round(self.conf["y"] * max(0, g["h"] - H - 2 * m))
        self.win.geometry(f"{W}x{H}+{x}+{y}")
        self.win.attributes("-alpha", 1.0)
        if self.hwnd:   # back on top of PoE without taking focus (HWND_TOPMOST, NOMOVE|NOSIZE|NOACTIVATE|SHOWWINDOW)
            user32.SetWindowPos(self.hwnd, -1, 0, 0, 0, 0, 0x2 | 0x1 | 0x10 | 0x40)
        else:
            self.win.lift()
        self._t0 = time.monotonic()

    def _tick(self):
        if self._t0 is None:
            return
        el = time.monotonic() - self._t0
        if el < self.conf["secs"]:
            return
        k = (el - self.conf["secs"]) / TOAST_FADE
        if k >= 1:
            self.win.attributes("-alpha", 0.0)
            self._t0 = None
        else:
            self.win.attributes("-alpha", 1 - k)


# ---------------------------------------------------------------- item parsing / storage
def priceable(info):
    """Worth a poe.ninja lookup: uniques, currency, cards, gems, normal-rarity drops (scarabs, fragments, maps...),
    magic/rare maps (priced by their base). Not magic/rare gear: poe.ninja has no price for those."""
    r, k = info.get("rarity", ""), info.get("klass", "")
    return r in ("Unique", "Currency", "Divination Card", "Gem", "Normal") or k == "Stackable Currency" or (r in ("Magic", "Rare") and "Map" in k)


def parse_item(text):
    t = text.replace("\r", "").strip()
    lines = t.splitlines()
    info = {"klass": "", "rarity": "", "name": "", "base": ""}
    i = 0
    if lines and lines[0].startswith("Item Class:"):
        info["klass"] = lines[0].split(":", 1)[1].strip()
        i = 1
    if i < len(lines) and lines[i].startswith("Rarity:"):
        info["rarity"] = lines[i].split(":", 1)[1].strip()
        i += 1
    head = []
    while i < len(lines) and not lines[i].startswith("--------"):
        head.append(lines[i].strip())
        i += 1
    if len(head) >= 2:
        info["name"], info["base"] = head[0], head[1]
    elif head:
        info["name"] = info["base"] = head[0]
    m = re.search(r"^Stack Size: ([\d,.\s]+)/", t, re.M)
    if m:
        n = int(re.sub(r"\D", "", m.group(1)) or 1)
        if n > 1:
            info["stack"] = n
    return info


def new_id(prefix):
    return prefix + datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]


class Store:
    """Captured items + screenshots, newest first, persisted as one JSON file per entry."""

    def __init__(self):
        self.lock = threading.Lock()
        self.entries = []
        self.version = 0
        for f in sorted(os.listdir(ITEMS)):
            if f.endswith(".json"):
                e = load_json(os.path.join(ITEMS, f), None)
                if e:
                    self.entries.insert(0, e)

    def _files(self, eid):
        return [os.path.join(ITEMS, eid + ext) for ext in (".json", ".txt")] + [os.path.join(SHOTS, eid + ".png")]

    def _save(self, e):
        with open(os.path.join(ITEMS, e["id"] + ".json"), "w", encoding="utf-8") as fh:
            json.dump(e, fh)
        if e.get("text"):
            with open(os.path.join(ITEMS, e["id"] + ".txt"), "w", encoding="utf-8") as fh:
                fh.write(e["text"])

    def add(self, e):
        with self.lock:
            self.entries.insert(0, e)
            self._save(e)
            self.version += 1
        return e

    def update(self, eid, **kw):
        with self.lock:
            for e in self.entries:
                if e["id"] == eid:
                    e.update(kw)
                    self._save(e)
                    self.version += 1
                    return e

    def archive_unpinned(self, sid):
        dest = os.path.join(ITEMS, "archive", sid)
        os.makedirs(dest, exist_ok=True)
        with self.lock:
            keep, n = [], 0
            for e in self.entries:
                if e.get("pinned"):
                    keep.append(e)
                    continue
                for p in self._files(e["id"]):
                    if os.path.exists(p):
                        os.replace(p, os.path.join(dest, os.path.basename(p)))
                n += 1
            self.entries = keep
            self.version += 1
        return n

    def find_dup(self, text, sid, rid=None):
        with self.lock:
            return next((e for e in self.entries if e.get("text") == text and e.get("session") == sid and e.get("run") == rid), None)

    def delete(self, eid):
        with self.lock:
            self.entries = [e for e in self.entries if e["id"] != eid]
            for p in self._files(eid):
                if os.path.exists(p):
                    os.remove(p)
            self.version += 1

    def get(self, eid):
        with self.lock:
            return next((e for e in self.entries if e["id"] == eid), None)


# ---------------------------------------------------------------- app
class Companion:
    def __init__(self, root):
        self.root = root
        self.store = Store()
        self.capture = bool(SETTINGS.get("capture", True)) and SETTINGS["setup"] != "new"   # remembered; off until the setup is done
        self.price_lock = threading.Lock()   # one poe.ninja download at a time (no duplicate requests)
        self.busy = {}
        self.log = []
        self.version = 0
        self.last_clip = None
        self.hotkeys_ok = {}
        self.session = load_json(SESSION_FILE, None) or {"id": new_id("s-"), "started": time.time()}
        save_json(SESSION_FILE, self.session)
        self.toast = Toast(root)
        self.toast.on_shown = self.bump
        self.chat = ai_chat.Chat(DATA, app_version(), AI_TOOLS, self.ai_tool, self.league)
        self.chat.bump = self.bump
        self.calc = calc_mod.Calc(DATA, load_json(os.path.join(RES, "calc.json"), {}), os.path.join(SHARED, "pob_host.py"),
                                  f"PoE-Companion/{app_version()} (+https://github.com/jasonkutsch87/poe-companion; calculator)",
                                  lambda: (SETTINGS.get("pob") or {}).get("install"), self.bump, self.add_log)
        self.calc_notes = {}   # pasted build -> {"error", "missing"} of its last calculation
        self.monitors = monitors()
        if WIN:
            try:
                self.last_clip = clipboard_text()
            except Exception:
                pass
            threading.Thread(target=watch_clipboard, args=(self.on_clip,), daemon=True).start()
            binds = {"toggle": (HOTKEYS["toggle"], lambda: self.set_capture(not self.capture, toast=True)),
                     "shot": (HOTKEYS["shot"], lambda: self.screenshot(toast=True)),
                     "run": (HOTKEYS["run"], lambda: self.new_run(toast=True)),
                     "gem": (HOTKEYS["gem"], self.read_gem)}
            threading.Thread(target=hotkey_loop, args=(binds, self._hotkeys_done), daemon=True).start()

    def _hotkeys_done(self, ok):
        self.hotkeys_ok = ok
        bad = [HOTKEYS[k] for k, v in ok.items() if not v]
        if bad:
            self.add_log("Could not grab hotkeys (in use by something else): " + ", ".join(bad))

    def notify(self, title, detail="", badge="?"):
        self.toast.show(badge, title, detail)

    def set_capture(self, on, toast=False):
        self.capture = bool(on)
        SETTINGS["capture"] = self.capture
        save_json(SETTINGS_FILE, SETTINGS)
        self.bump()
        if toast:
            self.notify("Capture ON" if self.capture else "Capture OFF", "Ctrl+C items in game" if self.capture else "",
                        "ON" if self.capture else "OFF")

    def on_clip(self, text):
        now = time.monotonic()
        if not text or (text == self.last_clip and now - getattr(self, "_clip_t", 0) < 0.8):
            return
        self.last_clip, self._clip_t = text, now
        if self.chat.on_clip(text):   # an AI key copied during the guided setup (never treated or logged as an item)
            return
        t = text.replace("\r", "")
        if not self.capture or not (t.startswith("Item Class:") or t.startswith("Rarity:")):
            return
        info = parse_item(t)
        dup = self.store.find_dup(t.strip(), self.session["id"], self._run()["id"])
        if dup:
            self.store.update(dup["id"], count=dup.get("count", 1) + 1, time=time.time())
            self.bump()
            self.toast_item(self.store.get(dup["id"]) or dup)
            return
        e = {"id": new_id("item-"), "kind": "item", "time": time.time(), "text": t.strip(), **info,
             "session": self.session["id"], "run": self._run()["id"], "count": 1}
        self.store.add(e)
        self.bump()
        if priceable(info):
            self.toast.show("?", e.get("name") or "item", "checking poe.ninja…")   # right away, so she knows it saw the Ctrl+C
            threading.Thread(target=self.price_ninja, args=(e["id"],), daemon=True).start()   # toasts again when priced
        else:
            self.toast_item(e)

    def _all_rows(self, league, q):
        rows = []
        for t in poe_price.EXCHANGE + poe_price.STASH:
            rows += (poe_price.exchange(league, t, q) if t in poe_price.EXCHANGE else poe_price.stash(league, t, q)) or []
        return rows

    def warm_prices(self):
        """Load poe.ninja's price lists in the background (once capture is on, then each time the 30-min cache runs out), so a
        Ctrl+C prices instantly instead of waiting ~40 downloads. poe.ninja only, never GGG; cached 30 min."""
        first = True
        while True:
            while not self.capture:   # off during the first-run setup, and for anyone who doesn't want it: no downloads
                time.sleep(1)
            t0 = time.time()
            try:
                with self.price_lock:
                    n = len(self._all_rows(self.league(), ""))
                if first:
                    self.add_log(f"Prices loaded from poe.ninja ({n} entries, {time.time() - t0:.0f} s)")
            except Exception as ex:
                self.add_log(f"Price preload failed: {ex}")
            first = False
            time.sleep(31 * 60)

    def toast_item(self, e):
        name = e.get("name") or e.get("base") or "item"
        qty = e.get("qty") or 1
        if qty > 1:
            name += f"  ×{qty}"
        if "price_c" in e:
            p = e.get("price") or ""
            self.toast.show(verdict_for(e["price_c"] * qty), name, p if "\n" in p else f"{p}  ·  poe.ninja")
        elif e.get("price"):
            self.toast.show("?", name, e["price"])
        else:
            kind = " ".join(x for x in (e.get("rarity"), e.get("base") if e.get("base") != e.get("name") else "") if x)
            self.toast.show("?", name, kind or "no price")

    def league(self):
        return SETTINGS.get("league") or "Covens"

    def _save_league(self, league):
        SETTINGS["league"] = league
        save_json(SETTINGS_FILE, SETTINGS)

    def price_ninja(self, eid, toast=True):
        e = self.store.get(eid)
        if not e:
            return
        q, league = (e.get("name") or "").lower(), self.league()
        try:
            with self.price_lock:
                rows = self._all_rows(league, "")   # all of them: the matcher loosens to base / unid uniques
            m = poe_price.match(rows, e.get("name") or "", e.get("base") or "", e.get("text", ""))   # exact, else loosened
            p = poe_price.item_props(e.get("text", ""))
            g = p["level"] is not None and poe_price.gem_prices(rows, e.get("name") or "", p["level"], p["quality"], p["corrupted"])
            if g:   # gems: fresh (1/0) and as it is
                self.store.update(eid, price=g["text"], price_src="poe.ninja", price_c=g["chaos"], price_unit=g["chaos"], stack=1, price_how="exact", price_hi=None)
            elif m:
                lo = m["row"]
                n = e.get("stack") or parse_item(e.get("text", "")).get("stack") or 1
                unit = lo[3] or 0
                total, div = unit * n, (lo[4] or 0) * n
                fmt = lambda c: f"{c:.2f}c" if c < 1 else f"{c:.1f}c"
                txt = (f"{n}× {fmt(unit)} = {fmt(total)}" if n > 1 else fmt(total)) + (f" ({div:.2f} div)" if div >= 0.2 else "")
                if m["how"] != "exact":
                    txt = "≈ " + txt + f" · {m['note']}"   # a loosened match: say what it was priced as
                elif lo[2]:
                    txt += f" · {lo[2]}"   # which poe.ninja variant it matched (6L, 21/20c ...)
                self.store.update(eid, price=txt, price_src="poe.ninja", price_c=total, price_unit=unit, stack=n,
                                  price_how=m["how"], price_hi=(m["hi"] * n if m["hi"] else None),
                                  **({"div_rate": lo[3] / lo[4]} if lo[3] and lo[4] and lo[0] in poe_price.EXCHANGE else {}))
            else:
                self.store.update(eid, price=f"no poe.ninja price ({league})", price_src="poe.ninja")
        except Exception as ex:
            self.store.update(eid, price=f"price error: {ex}")
        self.bump()
        if toast:
            self.toast_item(self.store.get(eid) or e)

    def read_gem(self, at=None, png=None):
        """Hotkey: read the gem tooltip under the mouse from the screen (the Divine Font's gems can't be copied) and price it.
        at/png: for testing, a picture and the mouse position in it."""
        try:
            path = png
            if not png:
                x, y = cursor_pos()
                g = monitor_under_mouse()
                x0, y0 = max(g["x"], x - 700), max(g["y"], y - 900)
                x1, y1 = min(g["x"] + g["w"], x + 700), min(g["y"] + g["h"], y + 300)
                path = os.path.join(DATA, "gem-last.png")   # overwritten each time; kept to check a bad read
                if WIN:
                    write_png(path, x1 - x0, y1 - y0, grab_screen(x0, y0, x1 - x0, y1 - y0))
                else:
                    from PIL import ImageGrab
                    ImageGrab.grab(bbox=(x0, y0, x1, y1)).save(path)
                at = (x - x0, y - y0)
            self.toast.show("…", "Reading the gem", "")
            threading.Thread(target=self._price_gem, args=(path, at), daemon=True).start()
        except Exception as ex:
            self.toast.show("?", "Gem reader failed", str(ex)[:60])
            self.add_log(f"Gem reader failed: {ex}")

    def _price_gem(self, path, cursor):
        try:
            with self.price_lock:
                rows = poe_price.stash(self.league(), "SkillGem", "")
            if not rows:
                self.toast.show("?", "No gem prices", f"poe.ninja didn't answer ({self.league()})")
                return
            hit = gem_ocr.find_gem(path, {r[1] for r in rows}, cursor)
            if not hit:
                self.toast.show("?", "No gem name found", "Hover the gem so its tooltip shows")
                self.add_log("Gem reader: no gem name found")
                return
            name = hit["name"]
            g = poe_price.gem_prices(rows, name, hit.get("level"), hit.get("quality") or 0, hit.get("corrupted"))
            if not g:
                self.toast.show("?", name, f"no poe.ninja price ({self.league()})")
                return
            self.toast.show(verdict_for(g["chaos"]), name, g["text"])
            self.add_log(f"Gem reader: {name}: " + g["text"].replace("\n", " / "))
        except Exception as ex:
            self.toast.show("?", "Gem reader failed", str(ex)[:60])
            self.add_log(f"Gem reader failed: {ex}")

    def screenshot(self, toast=False):
        try:
            g = monitor_under_mouse()
            eid = new_id("shot-")
            path = os.path.join(SHOTS, eid + ".png")
            if WIN:
                write_png(path, g["w"], g["h"], grab_screen(g["x"], g["y"], g["w"], g["h"]))
            else:
                from PIL import ImageGrab
                ImageGrab.grab(bbox=(g["x"], g["y"], g["x"] + g["w"], g["y"] + g["h"])).save(path)
            self.store.add({"id": eid, "kind": "shot", "time": time.time(), "path": path,
                            "name": "Screenshot", "rarity": "", "session": self.session["id"], "run": self._run()["id"], "base": f"{g['w']}x{g['h']}"})
            self.bump()
            if toast:
                self.notify("Screenshot saved")
        except Exception as ex:
            self.add_log(f"Screenshot failed: {ex}")

    # ---- runs: groups of captures inside the loot session (one per map; hotkey starts the next)
    def _run(self):
        runs = self.session.setdefault("runs", [])
        if not runs:
            runs.append({"id": new_id("r-"), "n": 1, "started": self.session.get("started", time.time())})
            save_json(SESSION_FILE, self.session)   # else a restart forgets run 1 and its items lose their group
        return runs[-1]

    def run_value(self, rid):
        with self.store.lock:
            es = [e for e in self.store.entries if e.get("run") == rid and e.get("kind") == "item"]
        return sum(e.get("price_c") or 0 for e in es), len(es)

    def new_run(self, toast=False):
        cur = self._run()
        val, n = self.run_value(cur["id"])
        if n:
            self.session["runs"].append({"id": new_id("r-"), "n": cur["n"] + 1, "started": time.time()})
        else:   # nothing captured in this one yet: just restart its clock
            cur["started"] = time.time()
        save_json(SESSION_FILE, self.session)
        self.bump()
        if toast:
            self.toast.show("RUN", f"Run {self._run()['n']} started", f"Run {cur['n']}: ≈ {val:.0f}c from {n} item(s)" if n else "")

    LEAGUES = ["Covens", "Hardcore Covens", "Standard", "Hardcore"]

    def set_league(self, league):
        league = (league or "").strip()[:60]
        if not league or league == self.league():
            return False
        self._save_league(league)
        self.add_log(f"League: {league}. Re-pricing the items on the page from poe.ninja…")

        def run():
            with self.store.lock:
                ids = [e["id"] for e in self.store.entries if e.get("price_src") == "poe.ninja"]
            for eid in ids:
                self.price_ninja(eid, toast=False)
            self.add_log(f"Re-priced {len(ids)} item(s) for {league}")
        threading.Thread(target=run, daemon=True).start()
        return True

    def new_session(self):
        n = self.store.archive_unpinned(self.session["id"])
        self.add_log(f"New loot session (archived {n} item(s))")
        self.session = {"id": new_id("s-"), "started": time.time()}
        save_json(SESSION_FILE, self.session)
        self.bump()
        return n

    # ---- loot filter (tools/filter_build.py: base filter + our rules)
    def filter_state(self):
        try:
            conf = filter_build.load()
        except Exception as ex:
            return {"error": str(ex)}
        built = conf.get("built") or {}
        return {"base": conf["base"], "output": conf["output"], "rules": conf["rules"], "built": built,
                "strictness": conf.get("strictness", 0), "neversink": self._neversink(filter_build.resolve(conf["base"])) if conf["base"] else None,
                "dirty": bool(conf["base"]) and built.get("rules_hash") != filter_build.rules_hash(conf), "bases": self._filter_bases(),
                "previews": self._filter_previews(conf)}

    def filter_meta(self):
        try:
            conf = filter_build.load()
            key = (conf["base"], os.path.getmtime(filter_build.resolve(conf["base"])))
            if getattr(self, "_fm_cache", (None,))[0] != key:
                self._fm_cache = (key, filter_build.meta(conf))
            return self._fm_cache[1]
        except Exception as ex:
            return {"error": str(ex), "names": [], "classes": [], "tiers": []}

    def _filter_previews(self, conf):
        try:
            key = (conf["base"], os.path.getmtime(filter_build.resolve(conf["base"])), os.path.getmtime(filter_build.CONF))
            if getattr(self, "_fp_cache", (None,))[0] != key:
                self._fp_cache = (key, filter_build.previews(conf))
            return self._fp_cache[1]
        except Exception as ex:
            return {"_error": str(ex)}

    def _filter_bases(self):
        if not SETTINGS["look_filters"]:   # not allowed to list PoE's folder: only show the chosen one
            base = filter_build.load()["base"]
            return [{"path": base, "name": os.path.basename(base), "kind": "saved"}] if base else []
        if not hasattr(self, "_fb_cache") or time.time() - self._fb_cache[0] > 30:
            out = os.path.realpath(filter_build.load().get("output", ""))
            self._fb_cache = (time.time(), [b for b in filter_build.bases() if os.path.realpath(filter_build.resolve(b["path"])) != out])
        return self._fb_cache[1]

    def filter_op(self, body):
        op = body.get("op")
        conf = filter_build.load()
        rules = conf["rules"]
        r = next((x for x in rules if x["id"] == body.get("id")), None)
        if op == "state" and r and body.get("state") in ("on", "off"):
            r["state"] = body["state"]
        elif op == "delete" and r:
            rules.remove(r)
        elif op == "edit" and r:
            if "conds" in body:
                r["conds"] = [c.strip() for c in body["conds"] if c.strip()]
            if "note" in body:
                r["note"] = body["note"]
            if "style_from" in body:
                r["style_from"] = body["style_from"]
        elif op == "add":
            kind = body.get("kind", "hide")
            conds = [c.strip() for c in body.get("conds", []) if c.strip()]
            if kind not in ("hide", "show", "copy") or (kind != "copy" and not conds) or (kind == "copy" and not body.get("tag")):
                return {"ok": False, "error": "a rule needs conditions (or a tag for copy)"}
            rules.append(filter_build.new_rule(kind, conds, body.get("note", ""), body.get("style_from"), body.get("tag"),
                                               source=body.get("source", "manual")))
        elif op == "hide_item":
            e = self.store.get(body.get("item", ""))
            if not e:
                return {"ok": False, "error": "no such item"}
            conds = hide_conds(e)
            if any(x.get("conds") == conds and x["kind"] == "hide" for x in rules):
                return {"ok": True, "note": "already hidden"}
            rules.append(filter_build.new_rule("hide", conds, f"from captured {e.get('name')}", source="item"))
            self.add_log(f"Filter rule added: hide {e.get('name')} (rebuild to apply)")
        elif op == "stack":
            name = (body.get("name") or "").strip()
            rules[:] = [x for x in rules if not (x["kind"] == "stack" and x.get("name") == name)]
            try:
                mn = int(body.get("min") or 0)
            except ValueError:
                mn = 0
            if name and mn > 0:
                rules.append(dict(filter_build.new_rule("stack", note="stack rescue", source="manual"), name=name, min=mn))
        elif op == "strictness":
            conf["strictness"] = max(-2, min(3, int(body.get("value", 0))))
        elif op == "tiers":
            cat, cut = body.get("cat"), body.get("cut")
            r = next((x for x in rules if x["kind"] == "tiers" and x.get("cat") == cat), None)
            if cut == body.get("default"):
                if r:
                    rules.remove(r)
            elif r:
                r["cut"], r["state"] = cut, "on"
            else:
                rules.append(dict(filter_build.new_rule("tiers", note="tier slider", source="slider"), cat=cat, cut=cut))
        elif op == "config":
            if body.get("base"):
                conf["base"] = body["base"]
            if body.get("output"):
                conf["output"] = body["output"]
        elif op == "move" and r:
            i = rules.index(r)
            j = max(0, min(len(rules) - 1, i + (1 if body.get("dir") == "down" else -1)))
            rules[i], rules[j] = rules[j], rules[i]
        else:
            return {"ok": False, "error": "unknown op"}
        filter_build.save(conf)
        self.bump()
        return {"ok": True}

    def filter_rebuild(self):
        def run():
            try:
                r = filter_build.build()
                if r.get("ok"):
                    name = os.path.splitext(os.path.basename(r["output"]))[0]
                    self.add_log(f"Filter rebuilt: {r['output']} ({r['rules']} rules"
                                 + (f"; problems: {'; '.join(r['problems'])}" if r["problems"] else "")
                                 + f"). In game: Options > Game > Item Filter > pick \"{name}\" (or reload it).")
                    self.notify("Filter rebuilt", f"In game: Options > Game > Item Filter > \"{name}\"", "ON")
                else:
                    self.add_log("Filter NOT built: " + "; ".join(r["problems"]))
            except BaseException as ex:
                self.add_log(f"Filter build failed: {ex}")
            finally:
                self.busy.pop("filter", None)
                self.bump()
        if "filter" in self.busy:
            return False
        self.busy["filter"] = "Building filter"
        threading.Thread(target=run, daemon=True).start()
        return True

    # ---- first-run setup (page: web/setup.js; looking for things: setup_scan.py)
    def setup_state(self):
        conf = filter_build.load()
        return {"needed": SETTINGS["setup"] == "new", "pob": SETTINGS.get("pob"), "characters": [b or {"path": p, "name": os.path.basename(p), "level": "?", "klass": "", "league": ""}
                               for p, b in ((p, setup_scan.read_build(p)) for p in SETTINGS["characters"])] if SETTINGS["characters"] else [],
                "data_dir": DATA, "poe_dir": POE_DIR, "output": conf["output"], "filter": os.path.basename(conf["base"]) if conf["base"] else "",
                "levels": setup_scan.LEVELS, "neversink_url": setup_scan.NEVERSINK, "neversink_page": setup_scan.NEVERSINK_PAGE}

    def _neversink(self, base):
        """Version of the base filter, if it's a NeverSink file this app downloaded (the player's own files are never updated)."""
        own = os.path.abspath(os.path.join(filter_build.ROOT, "data", "filter", "bases"))
        return setup_scan.neversink_info(base) if os.path.dirname(os.path.abspath(base)) == own else None

    def _set_base(self, path):
        conf = filter_build.load()
        root = os.path.abspath(filter_build.ROOT)
        conf["base"] = os.path.relpath(path, root) if os.path.abspath(path).startswith(root + os.sep) else path   # as in filter_build.bases()
        filter_build.save(conf)
        self._fb_cache = (0, [])

    def _set_poe_dir(self, folder):
        global POE_DIR
        POE_DIR = filter_build.POE_DIR = SETTINGS["poe_dir"] = folder
        conf = filter_build.load()
        conf["output"] = os.path.join(folder, OUTPUT_NAME)
        filter_build.save(conf)

    def ask_path(self, kind):
        """Windows' own file/folder picker. Tk must run it on its own thread, so wait for the answer here."""
        box, done = [""], threading.Event()

        def show():
            import tkinter as tk
            from tkinter import filedialog
            top = tk.Toplevel(self.root)
            top.withdraw()
            top.attributes("-topmost", True)   # else it opens behind the app window
            try:
                box[0] = (filedialog.askopenfilename(parent=top, title="Choose a loot filter", filetypes=[("Loot filter", "*.filter")]) if kind == "filter"
                          else filedialog.askdirectory(parent=top, title="Choose a folder")) or ""
            finally:
                top.destroy()
                done.set()
        self.root.after(0, show)
        done.wait(600)
        return os.path.normpath(box[0]) if box[0] else ""

    def setup_op(self, body):
        op, path = body.get("op"), str(body.get("path") or "").strip().strip('"')
        if op == "browse":
            return {"ok": True, "path": self.ask_path(body.get("kind"))}
        if op in ("scan_pob", "check_pob"):
            if op == "check_pob" and not path:
                return {"ok": False, "error": "Type or choose a path first."}
            r = setup_scan.scan_pob(documents_dir()) if op == "scan_pob" else setup_scan.check_pob(path, documents_dir())
            if r["install"] or r["builds_dir"]:
                SETTINGS["pob"] = {"install": r["install"], "builds_dir": r["builds_dir"]}
                save_json(SETTINGS_FILE, SETTINGS)
            return dict(r, ok=True)
        if op == "character":
            chars = [p for p in SETTINGS["characters"] if p != path]
            if not body.get("on") and path in SETTINGS["characters"] and self.is_pasted(path) and os.path.exists(path):
                os.remove(path)   # our own copy
            if body.get("on"):
                if not setup_scan.read_build(path):
                    return {"ok": False, "error": "That file isn't a Path of Building build for PoE 1."}
                chars.append(path)
            SETTINGS["characters"] = chars
            save_json(SETTINGS_FILE, SETTINGS)
            return {"ok": True, "who": char_id(path)}
        if op == "code":
            return self.add_code(body.get("code"), body.get("name"), body.get("who"))
        if op == "calc_get":
            return {"ok": self.calc.download(body.get("part"), self.recalc)}
        if op == "calc_remove":
            return {"ok": self.calc.remove()}
        if op == "open_pob_page":
            open_url("https://pathofbuilding.community")
            return {"ok": True}
        if op == "league":
            league = str(body.get("league") or "").strip()[:60]
            if not league:
                return {"ok": False, "error": "Pick a league."}
            if SETTINGS["setup"] == "new":
                self._save_league(league)   # prices are downloaded when the setup is finished
            else:
                self.set_league(league)
            return {"ok": True}
        if op in ("scan_filters", "check_filter"):
            if op == "check_filter":
                if os.path.isfile(path):
                    if not setup_scan.is_filter(path):
                        return {"ok": False, "error": "That file isn't a loot filter (no Show/Hide blocks)."}
                    if os.path.basename(path) == OUTPUT_NAME:
                        return {"ok": False, "error": "That's the file this app writes. Choose the filter it should start from."}
                    self._set_base(path)
                    return {"ok": True, "chosen": os.path.basename(path)}
                if not os.path.isdir(path):
                    return {"ok": False, "error": "That path doesn't exist."}
                self._set_poe_dir(path)
            SETTINGS["look_filters"] = True
            save_json(SETTINGS_FILE, SETTINGS)
            return dict(setup_scan.scan_filters(POE_DIR, OUTPUT_NAME), ok=True)
        if op == "neversink":
            try:
                p = setup_scan.download_neversink(body.get("level"), os.path.join(filter_build.ROOT, "data", "filter", "bases"),
                                                  "PoE-Companion (+https://github.com/jasonkutsch87/poe-companion; starter filter)")
            except Exception as ex:
                return {"ok": False, "error": f"Download failed: {ex}"}
            self._set_base(p)
            self.add_log(f"Downloaded {os.path.basename(p)} from NeverSink's GitHub")
            return {"ok": True, "chosen": os.path.basename(p)}
        if op == "neversink_update":
            base = filter_build.resolve(filter_build.load()["base"])
            old = self._neversink(base)
            if not old:
                return {"ok": False, "error": "The current base isn't a NeverSink filter downloaded by this app."}
            folder = os.path.dirname(base)
            try:
                tmp = setup_scan.download_neversink(old["level"], os.path.join(folder, "new"),
                                                    "PoE-Companion (+https://github.com/jasonkutsch87/poe-companion; filter update)")
                new = setup_scan.neversink_info(tmp)
                if not new:
                    raise ValueError("the download has no version number")
                newer = [int(x) for x in new["version"].split(".") if x] > [int(x) for x in old["version"].split(".") if x]
                if newer:
                    os.replace(tmp, base)
            except Exception as ex:
                return {"ok": False, "error": f"Update failed, your filter is unchanged: {ex}"}
            finally:
                shutil.rmtree(os.path.join(folder, "new"), ignore_errors=True)
            if not newer:
                return {"ok": True, "msg": f"You already have the newest version ({old['version']})."}
            conf = filter_build.load()
            if conf.get("built"):
                conf["built"]["rules_hash"] = ""   # the file in PoE's folder is out of date now
            filter_build.save(conf)
            self.add_log(f"NeverSink {old['level']} updated from {old['version']} to {new['version']} (your rules are kept; rebuild to apply)")
            return {"ok": True, "msg": f"Updated from {old['version']} to {new['version']}. Your rules are kept. Press Rebuild filter to put it in the game."}
        if op == "build_filter":
            conf = filter_build.load()
            if not conf["base"]:
                return {"ok": False, "error": "Choose a filter first."}
            if not os.path.isdir(os.path.dirname(conf["output"])):
                return {"ok": False, "error": f"PoE's folder doesn't exist: {os.path.dirname(conf['output'])}. Start PoE once, or choose the folder."}
            try:
                r = filter_build.build()
            except (Exception, SystemExit) as ex:
                return {"ok": False, "error": f"Could not write the filter: {ex}"}
            return {"ok": r["ok"], "error": "; ".join(r["problems"]), "output": conf["output"]}
        if op == "finish":
            SETTINGS["setup"] = "done"
            self.set_capture(bool(body.get("capture")))   # also saves the settings
            self.add_log("Setup finished" if not body.get("skipped") else "Setup skipped (run it again from the Activity tab)")
            return {"ok": True}
        return {"ok": False, "error": "unknown op"}

    # ---- builds added by pasting a PoB code, and the calculator (calc.py)
    def is_pasted(self, path):
        return os.path.dirname(os.path.abspath(path)) == os.path.abspath(PASTED)

    def add_code(self, code, name, who):
        """who: an already added pasted build to replace."""
        old = next((p for p in SETTINGS["characters"] if char_id(p) == who and self.is_pasted(p)), None)
        os.makedirs(PASTED, exist_ok=True)
        tmp = os.path.join(PASTED, "new.tmp")
        try:
            xml = calc_mod.decode(code)
            with open(tmp, "w", encoding="utf-8", newline="") as fh:
                fh.write(xml)
            b = pob_save.load(tmp)
            name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name or "").strip(" .")[:60] or f"{b['klass']} level {b['level']}"
            path, n = old or os.path.join(PASTED, name + ".xml"), 2
            while not old and os.path.exists(path):
                path, n = os.path.join(PASTED, f"{name} ({n}).xml"), n + 1
            os.replace(tmp, path)
        except (ValueError, OSError) as ex:
            return {"ok": False, "error": str(ex)}
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        if path not in SETTINGS["characters"]:
            SETTINGS["characters"].append(path)
            save_json(SETTINGS_FILE, SETTINGS)
        self.add_log(f"{'Updated' if old else 'Added'} {os.path.basename(path)[:-4]} from a pasted PoB code")
        self.calc_notes.pop(path, None)
        self.recalc([path])
        return {"ok": True, "who": char_id(path)}

    def recalc(self, paths=None):
        """Calculate the stats of pasted builds (builds saved in PoB already have PoB's own numbers)."""
        paths = [p for p in (paths or SETTINGS["characters"]) if self.is_pasted(p)]
        if not paths or not self.calc.folder():
            return

        def run():
            for p in paths:
                self.busy["calc"] = f"Calculating {os.path.basename(p)[:-4]}"
                self.bump()
                try:
                    with open(p, encoding="utf-8") as fh:
                        xml = fh.read()
                    r = self.calc.run({"op": "recalc", "xml": xml})
                    if r.get("xml") and not r["missing"]:
                        with open(p, encoding="utf-8") as fh:
                            same = fh.read() == xml
                        if same:   # not replaced or removed meanwhile
                            with open(p + ".tmp", "w", encoding="utf-8", newline="") as fh:
                                fh.write(r["xml"])
                            os.replace(p + ".tmp", p)
                    self.calc_notes[p] = {"error": r.get("error") or "", "missing": r["missing"]}
                    if r.get("error") and not r["missing"]:
                        self.add_log(f"Couldn't calculate {os.path.basename(p)[:-4]}: {r['error'].strip()}")
                except Exception as ex:
                    self.calc_notes[p] = {"error": str(ex), "missing": []}
            self.busy.pop("calc", None)
            self.bump()
        threading.Thread(target=run, daemon=True).start()

    def chars_state(self):
        out = {}
        for p in SETTINGS["characters"]:
            d = out[char_id(p)] = SAVES.char(p, char_id(p))
            if self.is_pasted(p):
                note = self.calc_notes.get(p) or {}
                d.update(pasted=True, calc_error=note.get("error") or "", calc_missing=note.get("missing") or [])
        return out

    # ---- misc
    def add_log(self, msg):
        print(time.strftime("%H:%M:%S"), msg)
        self.log.insert(0, {"t": time.time(), "msg": msg})
        del self.log[30:]
        self.bump()

    def bump(self):
        self.version += 1

    # ---- tools the AI can call (see AI_TOOLS)
    def ai_tool(self, name, args):
        with self.store.lock:
            items = [e for e in self.store.entries if e.get("kind") == "item"]
        if name == "get_loot":
            runs = self.session.get("runs") or []
            cur = runs[-1]["id"] if runs else None
            if args.get("scope") == "current_run":
                items = [e for e in items if e.get("run") == cur]
            else:
                items = [e for e in items if e.get("session") == self.session["id"]]
            out = {"league": self.league(), "runs": []}
            known = {r["id"] for r in runs}
            groups = [(r["n"], r["id"], [e for e in items if e.get("run") == r["id"]]) for r in runs]
            groups.insert(0, ("earlier", None, [e for e in items if e.get("run") not in known]))
            for rn, rid, its in groups:
                its = sorted(its, key=lambda e: -(e.get("price_c") or 0) * (e.get("qty") or 1))
                if not its:
                    continue
                tot = sum((e.get("price_c") or 0) * (e.get("qty") or 1) for e in its)
                out["runs"].append({"run": rn, "current": rid == cur and rid is not None, "total_chaos": round(tot, 1), "items": [
                    {"name": e.get("name"), "base": e.get("base") if e.get("base") != e.get("name") else None, "rarity": e.get("rarity"),
                     "class": e.get("klass"), "qty": e.get("qty") or 1, "price": e.get("price"),
                     "value_chaos": round((e.get("price_c") or 0) * (e.get("qty") or 1), 1) if e.get("price_c") is not None else None}
                    for e in its[:25]]})
            return out
        if name == "get_item_text":
            n = (args.get("name") or "").lower()
            e = next((e for e in items if (e.get("name") or "").lower() == n), None) or next((e for e in items if n and n in (e.get("name") or "").lower()), None)
            return {"text": e["text"][:2500]} if e else {"error": "no captured item with that name"}
        if name == "price_check":
            nm = (args.get("name") or "").strip()
            with self.price_lock:
                rows = self._all_rows(self.league(), "")
            m = poe_price.match(rows, nm, nm, "")
            if not m:
                return {"name": nm, "price": None, "note": f"not on poe.ninja ({self.league()})"}
            r = m["row"]
            return {"name": r[1], "variant": r[2] or None, "chaos": r[3], "divine": r[4], "how": m["how"], "note": m["note"] or None}
        if name == "get_filter_info":
            f = self.filter_state()
            return {"base": os.path.basename(f.get("base") or ""), "strictness": f.get("strictness"),
                    "rules": [{"kind": r["kind"], "state": r.get("state"), "conds": r.get("conds"), "note": r.get("note")} for r in (f.get("rules") or [])][:30]}
        return {"error": f"unknown tool {name}"}

    def update_log_tail(self, n=4):
        try:
            with open(UPDATE_LOG, encoding="utf-8", errors="replace") as fh:
                return [l.strip() for l in fh.readlines()[-n:] if l.strip()]
        except OSError:
            return []

    def check_update(self, forced=False):
        """At start (and the Activity button): if GitHub has a newer version, restart through the launcher to install it.
        At start a version that already failed in the last hour isn't tried again (no restart loop); the button always tries."""
        have = app_version()
        self.update = {"have": have, "checking": True, "msg": "Checking GitHub…"}
        self.bump()
        try:
            if not can_self_update():
                self.update = {"have": have, "msg": "This copy doesn't update itself (no launcher next to it)."}
                return
            tag = latest_release()
            if not tag or vtuple(tag) <= vtuple(have):
                self.update = {"have": have, "latest": tag, "msg": f"Up to date (v{have})."}
                if forced:
                    self.add_log(f"Checked for updates: v{have} is the newest")
                return
            tried = SETTINGS.get("update_tried") or {}
            if not forced and tried.get("tag") == tag and time.time() - tried.get("t", 0) < 3600:
                self.update = {"have": have, "latest": tag, "msg": f"v{tag} is out, but installing it failed. See the Updater lines below, or try the button again."}
                self.add_log(f"v{tag} is out, but the last try to install it failed")
                return
            SETTINGS["update_tried"] = {"tag": tag, "t": time.time()}
            save_json(SETTINGS_FILE, SETTINGS)
            self.update = {"have": have, "latest": tag, "msg": f"Installing v{tag}: the app restarts, this window reconnects in a few seconds.", "restarting": True}
            self.add_log(f"Updating v{have} -> v{tag}: restarting through the launcher")
            self.notify(f"Updating to v{tag}", "back in a few seconds")
            self.bump()
            time.sleep(1.5)   # let the page show it
            self.restart_for_update()
        except Exception as ex:
            self.update = {"have": have, "msg": f"Couldn't check for updates: {ex}"}
            self.add_log(f"Update check failed: {ex}")
        finally:
            self.bump()

    def restart_for_update(self):
        """Quit, and in a new process wait until our port is free, then run the launcher (which updates, then starts the app)."""
        code = ("import ctypes, os, runpy, socket, sys, time\n"
                # first the old app must be gone completely: it holds the hotkeys until its process ends
                f"h = ctypes.windll.kernel32.OpenProcess(0x100000, False, {os.getpid()})\n"
                "if h: ctypes.windll.kernel32.WaitForSingleObject(h, 30000); ctypes.windll.kernel32.CloseHandle(h)\n"
                "for _ in range(60):\n"
                "    s = socket.socket(); s.settimeout(0.3)\n"
                f"    busy = s.connect_ex(('127.0.0.1', {PORT})) == 0; s.close()\n"
                "    if not busy: break\n"
                "    time.sleep(0.5)\n"
                "time.sleep(1)\n"
                f"sys.argv = [{LAUNCHER!r}]\n"
                f"runpy.run_path({LAUNCHER!r}, run_name='__main__')\n")
        env = {**os.environ, "COMPANION_KEEP_WINDOW": "1"}   # the open window reconnects by itself: don't open a second one
        env.pop("COMPANION_UPDATED", None)
        subprocess.Popen([sys.executable, "-c", code], cwd=os.path.dirname(LAUNCHER), env=env, close_fds=True,
                         creationflags=0x00000008 | 0x00000200)   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
        self.root.after(0, self.root.quit)

    def state(self):
        with self.store.lock:
            items = list(self.store.entries[:200])
        return {"capture": self.capture, "items": items, "board": [], "chars": self.chars_state(), "calc": self.calc.state(), "busy": self.busy, "log": self.log,
                "hotkeys": HOTKEYS, "hotkeys_ok": self.hotkeys_ok, "loc": {"calibrating": None, "done": []},
                "session": self.session, "league": self.league(), "leagues": self.LEAGUES, "filter": self.filter_state(), "update": getattr(self, "update", None), "features": {"update": can_self_update(), "claude": False, "chars": True, "location": False, "ai": True}, "ai": self.chat.state(), "setup": self.setup_state(),
                "overlay": {"conf": self.toast.conf, "size": self.toast.last_size, "margin": TOAST_MARGIN, "monitors": self.monitors}}


APP = None
LAST_HIT = [time.monotonic()]   # last request from the page: the window is open while it keeps polling
IDLE_QUIT = 180                 # s without the page polling -> window closed -> quit (minimized pages still poll ~1/min)
BYE = [0.0]                     # when the page said it is closing (pagehide beacon); a reload polls again within 2 s
BYE_QUIT = 5                    # s after that without a poll -> quit, so reopening right away gets the update


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        LAST_HIT[0] = time.monotonic()
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/version":
            w = max(os.path.getmtime(os.path.join(WEB, f)) for f in os.listdir(WEB))
            try:
                fm = os.path.getmtime(filter_build.CONF)
            except OSError:
                fm = 0
            return self._send(200, {"v": APP.version + APP.store.version, "b": f"{SAVES.stamp(SETTINGS['characters'])}:{fm}", "w": w})
        if u.path == "/api/filter/meta":
            return self._send(200, APP.filter_meta())
        if u.path == "/api/state":
            return self._send(200, APP.state())
        if u.path == "/api/tree":
            return self._send(200, TREE.static())
        if u.path == "/api/tree/char":
            who = urllib.parse.parse_qs(u.query).get("who", [""])[0]
            path = next((p for p in SETTINGS["characters"] if char_id(p) == who), None)
            try:
                t = SAVES.get(path)[2] if path else None
            except ValueError:
                t = None
            return self._send(200, t) if t else self._send(404, {"error": "no passive tree"})
        if u.path.startswith("/tree-img/"):
            p = TREE.sprite(os.path.basename(u.path))
            if p:
                with open(p, "rb") as fh:
                    return self._send(200, fh.read(), "image/jpeg" if p.endswith(".jpg") else "image/png")
            return self._send(404, "nope", "text/plain")
        if u.path.startswith("/shots/"):
            p = os.path.join(SHOTS, os.path.basename(u.path))
            if os.path.exists(p):
                with open(p, "rb") as fh:
                    return self._send(200, fh.read(), "image/png")
            return self._send(404, "nope", "text/plain")
        name = "index.html" if u.path in ("/", "") else os.path.basename(u.path)
        p = os.path.join(WEB, name)
        if os.path.exists(p):
            ctype = {"html": "text/html", "js": "application/javascript", "css": "text/css", "svg": "image/svg+xml",
                     "ico": "image/x-icon"}.get(name.rsplit(".", 1)[-1], "text/plain")
            with open(p, "rb") as fh:
                return self._send(200, fh.read(), ctype + ("; charset=utf-8" if ctype.startswith("text") or "javascript" in ctype else ""))
        self._send(404, "not found", "text/plain")

    def do_POST(self):
        origin = self.headers.get("Origin", "")
        if origin and origin not in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"):
            return self._send(403, {"error": "forbidden"})
        if urllib.parse.urlparse(self.path).path == "/api/bye":   # the window is closing (or reloading): not a sign of life
            BYE[0] = time.monotonic()
            return self._send(200, {"ok": True})
        LAST_HIT[0] = time.monotonic()
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            body = {}
        path = urllib.parse.urlparse(self.path).path
        r = {"ok": True}
        if path == "/api/update":
            threading.Thread(target=APP.check_update, args=(True,), daemon=True).start()
        elif path == "/api/capture":
            APP.set_capture(body.get("on", not APP.capture))
        elif path == "/api/shot":
            threading.Thread(target=APP.screenshot, daemon=True).start()
        elif path == "/api/delete":
            APP.store.delete(body.get("id", ""))
        elif path == "/api/item/qty":
            try:
                APP.store.update(body.get("id", ""), qty=max(1, min(9999, int(body.get("qty", 1)))))
            except (TypeError, ValueError):
                r = {"ok": False}
        elif path == "/api/settings":
            r["changed"] = APP.set_league(body.get("league", ""))
        elif path == "/api/item/pin":
            APP.store.update(body.get("id", ""), pinned=bool(body.get("on")))
        elif path == "/api/run/new":
            APP.new_run(toast=bool(body.get("toast")))
        elif path == "/api/session/new":
            r["archived"] = APP.new_session()
        elif path == "/api/setup":
            r = APP.setup_op(body)
        elif path == "/api/filter":
            r = APP.filter_op(body)
        elif path == "/api/filter/build":
            r["started"] = APP.filter_rebuild()
        elif path == "/api/overlay":
            APP.toast.set_conf(**{k: body[k] for k in ("x", "y", "scale", "secs") if k in body})
            if body.get("test"):
                APP.toast.show("KEEP", "Headhunter", "312.0c (2.10 div)  ·  poe.ninja")
        elif path == "/api/overlay/reset":
            APP.toast.set_conf(**OVERLAY_DEFAULT)
            APP.toast.show("KEEP", "Headhunter", "312.0c (2.10 div)  ·  poe.ninja")
        elif path == "/api/ai/ask":
            ok, err = APP.chat.ask(body.get("text", ""), APP.bump)
            r = {"ok": ok, "error": err}
        elif path == "/api/ai/settings":
            r = APP.chat.set_conf(body)
        elif path == "/api/ai/setup":
            r = APP.chat.start_setup(body.get("provider", "gemini"), open_url) if not body.get("cancel") else (APP.chat.cancel_setup() or {"ok": True})
        elif path == "/api/ai/clear":
            APP.chat.clear()
        elif path == "/api/price":
            threading.Thread(target=APP.price_ninja, args=(body.get("id", ""),), daemon=True).start()
        elif path == "/api/debug/clip" and DEBUG:
            APP.on_clip(body.get("text", ""))
        elif path == "/api/debug/gem" and DEBUG:   # {"png": path, "x": .., "y": ..}: Ctrl+D on a saved picture
            APP.read_gem(at=(body.get("x", 0), body.get("y", 0)), png=body.get("png"))
        else:
            return self._send(404, {"error": "unknown"})
        APP.bump()
        self._send(200, r)


# ---------------------------------------------------------------- the window: Edge in app mode (on every Win10/11 PC)
def find_edge():
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            p = os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")
            if os.path.exists(p):
                return p
    return shutil.which("msedge")


def open_window(url):
    """Returns the Edge process (exits when the window is closed), or None if we fell back to the default browser."""
    if os.environ.get("COMPANION_NO_WINDOW"):   # testing
        return None
    if os.environ.get("COMPANION_WINDOW") == "external":   # test_fresh.sh shows the window itself (Wine has no Edge)
        return True
    edge = find_edge() if WIN else None
    if edge:
        return subprocess.Popen([edge, f"--app={url}", f"--user-data-dir={os.path.join(DATA, 'edge-profile')}",
                                 "--no-first-run", "--no-default-browser-check", "--window-size=1500,950"])
    import webbrowser
    webbrowser.open(url)
    return None


def open_url(url):
    """Open a web page in the user's normal browser."""
    if os.environ.get("COMPANION_NO_WINDOW"):
        print("open_url:", url)
        return
    import webbrowser
    webbrowser.open(url)


def main():
    global APP
    import tkinter as tk
    url = f"http://127.0.0.1:{PORT}/"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:   # already running: just open another window onto it
        open_window(url)
        return
    root = tk.Tk()
    root.withdraw()
    root.title("PoE Companion")
    APP = Companion(root)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    threading.Thread(target=APP.warm_prices, daemon=True).start()
    try:
        with open(os.path.join(RES, "VERSION") if os.path.exists(os.path.join(RES, "VERSION")) else os.path.join(HERE, "..", "VERSION"), encoding="utf-8") as fh:
            version = fh.read().strip()
    except OSError:
        version = "dev"
    if os.environ.get("COMPANION_UPDATED"):
        APP.notify(f"Updated to v{version}", "PoE Companion")
    APP.add_log(f"Started v{version}. Data: {DATA} · Filters: {POE_DIR} · League: {SETTINGS.get('league')}")
    for line in APP.update_log_tail():
        APP.add_log("Updater: " + line)
    keep = os.environ.pop("COMPANION_KEEP_WINDOW", None)   # restarted for an update: the old window reconnects
    proc = True if keep else open_window(url)
    threading.Thread(target=APP.check_update, daemon=True).start()
    if proc:
        # Don't watch the Edge process: Edge often keeps running in the background and hands our window to that
        # process, so ours exits at once. Instead quit when the page stops polling (window closed).
        def watchdog():
            while True:
                time.sleep(1)
                now = time.monotonic()
                if BYE[0] > LAST_HIT[0] and now - BYE[0] > BYE_QUIT or now - LAST_HIT[0] > IDLE_QUIT:
                    APP.add_log("Dashboard window closed: quitting")
                    root.after(0, root.quit)
                    return
        threading.Thread(target=watchdog, daemon=True).start()
    else:
        # no Edge: keep a small window so there is a way to quit
        w = tk.Toplevel(root)
        w.title("PoE Companion")
        tk.Label(w, text=f"PoE Companion is running.\nDashboard: {url}\nClose this window to quit.", padx=20, pady=16).pack()
        tk.Button(w, text="Open dashboard", command=lambda: __import__("webbrowser").open(url)).pack(pady=(0, 12))
        w.protocol("WM_DELETE_WINDOW", root.quit)
    root.mainloop()
    server.shutdown()


if __name__ == "__main__":
    main()
