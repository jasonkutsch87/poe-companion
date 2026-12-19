#!/usr/bin/env python3
"""PoE Companion: dashboard (left) + Claude terminal (right) in one window.

- Item capture: while Capture is ON, every PoE item you Ctrl+C (or Ctrl+Alt+C) in game is saved and shown.
- Screenshot: grabs the monitor under your mouse (for things that can't be copied).
- Board: Claude posts cards (tools/board.py) that appear on the dashboard.
- Buttons on the dashboard type prompts straight into the Claude terminal.
- Global hotkeys (work while the game has focus):
    Super+Shift+C  toggle capture
    Super+Shift+S  screenshot of the monitor under the mouse
    Super+Shift+A  ask Claude about the last captured item / screenshot

Nothing here talks to GGG on its own. Character refresh (one honest request per character) and trade
searches only run when you press their buttons. Everything listens on 127.0.0.1 only.
"""
import datetime, importlib.util, json, os, re, subprocess, sys, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Vte", "2.91")
gi.require_version("WebKit2", "4.1")
gi.require_version("Keybinder", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk, Keybinder, Pango, Vte, WebKit2  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
WEB = os.path.join(ROOT, "companion", "web")
DATA = os.path.join(ROOT, "data", "companion")
ITEMS = os.path.join(DATA, "items")
SHOTS = os.path.join(DATA, "shots")
BOARD = os.path.join(DATA, "board")
# ---- where a Ctrl+C came from (mouse side + panel-header match). Fractions of the monitor, measured at 1920x1200.
# PoE always opens the stash on the left and the inventory on the right, so the side of the mouse picks the panel.
LOC_FILE = os.path.join(DATA, "loc_calib.json")
LOC_REGIONS = {"L": (250 / 1920, 55 / 1200, 490 / 1920, 100 / 1200),     # STASH / GUILD STASH header
               "R": (1430 / 1920, 55 / 1200, 1670 / 1920, 100 / 1200)}   # INVENTORY header
LOC_SPLIT_Y = 640 / 1200   # right panel: equipped gear above this line, inventory grid below
LOC_OCC = 25               # a header strip differing more than this from every reference is covered (tooltip) or closed
LOC_STICKY = 900           # seconds a clean header reading stays valid when the tooltip hides the header
CALIB = {"inventory": ("R", "inventory"), "stash": ("L", "stash"), "guild": ("L", "guild stash")}
STATE_F = os.path.join(DATA, "state.json")
PORT = 8787
HOTKEYS = {"toggle": "<Ctrl><Shift>F9", "shot": "<Ctrl><Shift>F10", "ask": "<Ctrl><Shift>F11", "run": "<Ctrl><Shift>F8", "gem": "<Ctrl>d"}  # not <Super>: Cinnamon grabs the keyboard while Super is held
CHARS_FILE = os.path.join(DATA, "chars.json")   # {"who": "CharacterName"}: kept out of the repo
try:
    with open(CHARS_FILE) as _fh:
        CHARS = json.load(_fh)
except (OSError, ValueError):
    CHARS = {}

for d in (ITEMS, SHOTS, BOARD):
    os.makedirs(d, exist_ok=True)


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


poe_price = load_module("poe_price", os.path.join(ROOT, "tools", "poe_price.py"))
filter_build = load_module("filter_build", os.path.join(ROOT, "tools", "filter_build.py"))
char_tree = load_module("char_tree", os.path.join(ROOT, "companion", "char_tree.py"))
TREE = char_tree.CharTree(ROOT)
gem_ocr = load_module("gem_ocr", os.path.join(ROOT, "companion", "gem_ocr.py"))
pob_save = load_module("pob_save", os.path.join(ROOT, "companion", "pob_save.py"))
SAVES = pob_save.Builds(TREE)
POB_BUILDS = os.environ.get("COMPANION_POB_BUILDS") or os.path.expanduser(
    "~/.var/app/community.pathofbuilding.PathOfBuilding/data/RustyPathOfBuilding1/userdata/Path of Building/Builds")


def pob_file(char):
    """The character's newest PoB save, if it's newer than the profile data on file. Else None."""
    p, old = pob_save.find_build(POB_BUILDS, char), os.path.join(ROOT, "data", f"{char}_items.json")
    return p if p and (not os.path.exists(old) or os.path.getmtime(p) > os.path.getmtime(old)) else None
SESSION_FILE = os.path.join(ROOT, "data", "companion", "session.json")
SETTINGS_FILE = os.path.join(DATA, "settings.json")   # {"league": ...}, picked on the Items tab
_BASES = None


def base_names():
    """All item base names from PoB data (to find the base inside a magic item's name)."""
    global _BASES
    if _BASES is None:
        _BASES = set()
        d = os.path.join(ROOT, "tools", "pob-headless", "pob", "src", "Data", "Bases")
        for f in os.listdir(d):
            if f.endswith(".lua"):
                with open(os.path.join(d, f), encoding="utf-8", errors="replace") as fh:
                    _BASES.update(re.findall(r'itemBases\["([^"]+)"\]', fh.read()))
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


def notify(msg):
    subprocess.Popen(["notify-send", "-a", "PoE Companion", "-t", "1500", "PoE Companion", msg],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------- on-screen verdict toast
OVERLAY_FILE = os.path.join(DATA, "overlay.json")
OVERLAY_DEFAULT = {"x": 1.0, "y": 0.0, "scale": 1.0, "secs": 5.0}  # x/y: 0..1 across the free space (1,0 = top-right)
TOAST_MARGIN = 24
TOAST_FADE = 0.6
KEEP_C, MID_C = 5.0, 1.0  # chaos: >= KEEP_C keep, >= MID_C mid, else junk
VERDICT_STYLE = {"KEEP": "#3fb950", "MID": "#d29922", "JUNK": "#8b949e", "?": "#58a6ff", "RUN": "#c8a35a"}


def verdict_for(price_c):
    if price_c is None:
        return "?"
    return "KEEP" if price_c >= KEEP_C else "MID" if price_c >= MID_C else "JUNK"


class Toast:
    """Click-through, never-focused popup in the top-right corner of the monitor under the mouse (= PoE's).
    Our own window, so it doesn't depend on the OS notification settings. Shows over windowed fullscreen."""

    def __init__(self):
        import cairo
        self._cairo = cairo
        w = self.win = Gtk.Window(type=Gtk.WindowType.POPUP)
        w.set_app_paintable(True)
        vis = w.get_screen().get_rgba_visual()
        if vis:
            w.set_visual(vis)
        w.set_keep_above(True)
        w.set_accept_focus(False)
        w.set_focus_on_map(False)
        w.set_skip_taskbar_hint(True)
        w.set_skip_pager_hint(True)
        w.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
        w.connect("draw", self._draw)
        w.connect("realize", lambda *_: w.input_shape_combine_region(cairo.Region()))  # clicks pass through
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)
        box.set_margin_top(12); box.set_margin_bottom(12); box.set_margin_start(16); box.set_margin_end(18)
        self.badge = Gtk.Label(); self.badge.set_width_chars(5)
        col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.title = Gtk.Label(xalign=0); self.title.set_ellipsize(Pango.EllipsizeMode.END); self.title.set_max_width_chars(30)
        self.detail = Gtk.Label(xalign=0); self.detail.set_ellipsize(Pango.EllipsizeMode.END); self.detail.set_max_width_chars(50)
        col.pack_start(self.title, False, False, 0); col.pack_start(self.detail, False, False, 0)
        box.pack_start(self.badge, False, False, 0); box.pack_start(col, True, True, 0)
        w.add(box)
        self.box = box
        self.color = "#58a6ff"
        self._timer = None
        self.conf = dict(OVERLAY_DEFAULT)
        try:
            with open(OVERLAY_FILE) as fh:
                self.conf.update(json.load(fh))
        except Exception:
            pass
        self.last_size = None  # (w, h) at scale 1, measured when shown
        self.on_shown = lambda: None

    def set_conf(self, **kw):
        for k, lo, hi in (("x", 0, 1), ("y", 0, 1), ("scale", 0.5, 2.5), ("secs", 1, 15)):
            if k in kw:
                try:
                    self.conf[k] = max(lo, min(hi, float(kw[k])))
                except (TypeError, ValueError):
                    pass
        with open(OVERLAY_FILE, "w") as fh:
            json.dump(self.conf, fh)

    def _scale_widgets(self):
        s = self.conf["scale"]
        b = self.box
        b.set_margin_top(round(12 * s)); b.set_margin_bottom(round(12 * s))
        b.set_margin_start(round(16 * s)); b.set_margin_end(round(18 * s)); b.set_spacing(round(14 * s))
        b.set_size_request(round(400 * s), -1)

    def _draw(self, w, cr):
        a = w.get_allocation()
        rgba = Gdk.RGBA(); rgba.parse(self.color)
        cr.set_operator(self._cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0); cr.paint()
        r, W, H = 10, a.width, a.height
        cr.new_sub_path()
        for x, y, a0 in ((W - r, r, -1.5708), (W - r, H - r, 0), (r, H - r, 1.5708), (r, r, 3.1416)):
            cr.arc(x, y, r, a0, a0 + 1.5708)
        cr.close_path()
        cr.set_source_rgba(0.06, 0.07, 0.09, 0.92); cr.fill_preserve()
        cr.set_source_rgba(rgba.red, rgba.green, rgba.blue, 1); cr.set_line_width(3); cr.stroke()
        return False

    def show(self, verdict, title, detail=""):
        """Thread-safe."""
        GLib.idle_add(self._show, verdict, title, detail)

    def _show(self, verdict, title, detail):
        esc = GLib.markup_escape_text
        s = self.conf["scale"]
        pt = lambda n: f'{round(n * s * 1024)}'
        self._scale_widgets()
        self.color = VERDICT_STYLE.get(verdict, "#58a6ff")
        self.badge.set_markup(f'<span size="{pt(17)}" weight="bold" foreground="{self.color}">{esc(verdict)}</span>')
        self.title.set_markup(f'<span size="{pt(13)}" weight="bold" foreground="#e6edf3">{esc(title)}</span>')
        if "\n" in detail:   # one price per line (gems: BASE / YOURS), the price itself big and bright
            def line(l):
                head, _, rest = l.partition(":  ")
                if not rest:
                    return f'<span size="{pt(11)}" foreground="#b1bac4">{esc(l)}</span>'
                price, _, note = rest.partition("   ")
                return (f'<span size="{pt(11)}" foreground="#b1bac4">{esc(head)}:  </span><span size="{pt(13)}" weight="bold" foreground="#e6edf3">{esc(price)}</span>'
                        + (f'<span size="{pt(9)}" foreground="#8b949e">   {esc(note)}</span>' if note else ""))
            self.detail.set_ellipsize(Pango.EllipsizeMode.NONE)
            self.detail.set_markup("\n".join(line(l) for l in detail.split("\n")))
        else:
            self.detail.set_ellipsize(Pango.EllipsizeMode.END)
            self.detail.set_markup(f'<span size="{pt(10)}" foreground="#b1bac4">{esc(detail)}</span>')
        self.detail.set_visible(bool(detail))
        self.win.resize(1, 1)
        self.win.show_all()
        self.detail.set_visible(bool(detail))
        disp = Gdk.Display.get_default()
        _s, px, py = disp.get_default_seat().get_pointer().get_position()
        g = disp.get_monitor_at_point(px, py).get_geometry()
        ww, hh = self.win.get_size()
        if self.last_size != (round(ww / s), round(hh / s)):
            self.last_size = (round(ww / s), round(hh / s))  # unscaled, so the page can draw it at any scale
            self.on_shown()
        m = TOAST_MARGIN
        self.win.move(g.x + m + round(self.conf["x"] * max(0, g.width - ww - 2 * m)),
                      g.y + m + round(self.conf["y"] * max(0, g.height - hh - 2 * m)))
        self.win.set_opacity(1.0)
        self.win.queue_draw()
        if self._timer:
            GLib.source_remove(self._timer)
        self._t0 = time.monotonic()
        self._timer = GLib.timeout_add(40, self._tick)
        return False

    def _tick(self):
        el = time.monotonic() - self._t0
        if el < self.conf["secs"]:
            return True
        k = (el - self.conf["secs"]) / TOAST_FADE
        if k >= 1:
            self.win.hide()
            self._timer = None
            return False
        self.win.set_opacity(1 - k)
        return True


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


class Store:
    """Captured items + screenshots, newest first, persisted as one JSON file per entry."""

    def __init__(self):
        self.lock = threading.Lock()
        self.entries = []
        self.version = 0
        for f in sorted(os.listdir(ITEMS)):
            if f.endswith(".json"):
                try:
                    with open(os.path.join(ITEMS, f)) as fh:
                        self.entries.insert(0, json.load(fh))
                except Exception:
                    pass

    def _save(self, e):
        with open(os.path.join(ITEMS, e["id"] + ".json"), "w") as fh:
            json.dump(e, fh)
        if e.get("text"):
            with open(os.path.join(ITEMS, e["id"] + ".txt"), "w") as fh:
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
        """Move this session's unpinned items to items/archive/<sid>/ (kept on disk, gone from the page)."""
        dest = os.path.join(ITEMS, "archive", sid)
        os.makedirs(dest, exist_ok=True)
        with self.lock:
            keep, n = [], 0
            for e in self.entries:
                if e.get("pinned"):
                    keep.append(e)
                    continue
                for p in [os.path.join(ITEMS, e["id"] + ext) for ext in (".json", ".txt")] + [os.path.join(SHOTS, e["id"] + ".png")]:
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
            for p in [os.path.join(ITEMS, eid + ext) for ext in (".json", ".txt")] + [os.path.join(SHOTS, eid + ".png")]:
                if os.path.exists(p):
                    os.remove(p)
            self.version += 1

    def latest(self):
        with self.lock:
            return self.entries[0] if self.entries else None

    def get(self, eid):
        with self.lock:
            return next((e for e in self.entries if e["id"] == eid), None)


def new_id(prefix):
    return prefix + datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]


# ---------------------------------------------------------------- app
class Companion:
    def __init__(self):
        self.store = Store()
        self.settings = {"league": "Covens"}
        try:
            with open(SETTINGS_FILE) as fh:
                self.settings.update(json.load(fh))
        except Exception:
            pass
        self.capture = False
        self.busy = {}  # action -> message, shown on the page
        self.log = []   # small activity log for the page
        self.last_clip = None
        self.snap = None
        self.calibrating = None
        self.last_hdr = {}   # side -> (label, time): last clean header reading
        self.loc_mtime = 0
        try:
            with open(SESSION_FILE) as fh:
                self.session = json.load(fh)
        except Exception:
            self.session = {"id": new_id("s-"), "started": time.time()}
            self._save_session()
        try:
            with open(LOC_FILE) as fh:
                self.loc_calib = json.load(fh)
        except Exception:
            self.loc_calib = {"templates": []}
        self.version = 0
        self.board_mtime = 0
        self._build_window()
        self.toast = Toast()
        self.toast.on_shown = self.bump
        self._read_monitors()
        Gdk.Display.get_default().connect("monitor-added", self._read_monitors)
        Gdk.Display.get_default().connect("monitor-removed", self._read_monitors)
        self._bind_hotkeys()
        self.clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        self.clipboard.connect("owner-change", self._on_clip)
        try:
            self.last_clip = self.clipboard.wait_for_text()
        except Exception:
            pass

    # ---- window
    def _build_window(self):
        self.win = Gtk.Window(title="PoE Companion")
        self.win.set_default_size(1800, 1000)
        self.win.maximize()
        self.win.connect("destroy", Gtk.main_quit)
        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        self.win.add(paned)

        self.web = WebKit2.WebView()
        s = self.web.get_settings()
        s.set_enable_developer_extras(True)
        self.web.load_uri(f"http://127.0.0.1:{PORT}/")
        paned.pack1(self.web, resize=True, shrink=False)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        bar = Gtk.Box(spacing=6)
        bar.set_margin_start(6); bar.set_margin_end(6); bar.set_margin_top(4); bar.set_margin_bottom(4)
        lbl = Gtk.Label(label="Claude")
        lbl.set_xalign(0)
        bar.pack_start(lbl, True, True, 0)
        for text, cb in (("A−", lambda *_: self._zoom(-0.1)), ("A+", lambda *_: self._zoom(0.1)),
                         ("Restart Claude", lambda *_: self._spawn_claude(restart=True)),
                         ("Restart app", lambda *_: self.restart_app())):
            b = Gtk.Button(label=text)
            b.connect("clicked", cb)
            bar.pack_end(b, False, False, 0)
        right.pack_start(bar, False, False, 0)

        self.term = Vte.Terminal()
        self.term.set_scrollback_lines(20000)
        self.term.set_font(Pango.FontDescription("Monospace 11"))
        self.term.connect("child-exited", lambda *_: None)
        self.term.connect("key-press-event", self._term_key)
        sw = Gtk.ScrolledWindow()
        sw.add(self.term)
        right.pack_start(sw, True, True, 0)
        paned.pack2(right, resize=True, shrink=False)
        paned.set_position(1050)
        self._spawn_claude()
        self.win.show_all()

    def _term_key(self, _w, ev):
        """Shift+Enter → newline in Claude's prompt (sent as ESC+CR, i.e. Meta+Enter)."""
        if ev.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter) and ev.state & Gdk.ModifierType.SHIFT_MASK:
            try:
                self.term.feed_child(b"\x1b\r")
            except TypeError:
                self.term.feed_child("\x1b\r", 2)
            return True
        return False

    def _zoom(self, d):
        self.term.set_font_scale(max(0.6, min(2.0, self.term.get_font_scale() + d)))

    def _spawn_claude(self, restart=False):
        if restart:
            self.term.reset(True, True)
        shell = os.environ.get("SHELL", "/bin/bash")
        claude = "claude --continue" if (os.environ.get("COMPANION_RESUME") and not restart) else "claude"
        cmd = "exec " + shell if os.environ.get("COMPANION_NO_CLAUDE") else claude + "; exec " + shell
        self.term.spawn_async(Vte.PtyFlags.DEFAULT, ROOT, [shell, "-lc", cmd], None,
                              GLib.SpawnFlags.DEFAULT, None, None, -1, None, None, None)

    def restart_app(self):
        """Re-exec the whole program (picks up code changes) and resume the same Claude conversation."""
        def do():
            env = dict(os.environ, COMPANION_RESUME="1")
            os.execve(sys.executable, [sys.executable, "-I", os.path.abspath(__file__)], env)
        GLib.timeout_add(300, do)

    def send_to_claude(self, text, submit=True):
        def do():
            self.term.paste_text(text)
            if submit:
                GLib.timeout_add(150, lambda: (self.term.feed_child(b"\r"), False)[1])
            self.term.grab_focus()
            return False
        GLib.idle_add(do)

    # ---- hotkeys
    def _bind_hotkeys(self):
        Keybinder.init()
        ok = {}
        ok["toggle"] = Keybinder.bind(HOTKEYS["toggle"], lambda *_: self.set_capture(not self.capture, toast=True))
        ok["shot"] = Keybinder.bind(HOTKEYS["shot"], lambda *_: self.screenshot(toast=True))
        ok["ask"] = Keybinder.bind(HOTKEYS["ask"], lambda *_: self.ask_latest(toast=True))
        ok["run"] = Keybinder.bind(HOTKEYS["run"], lambda *_: self.new_run(toast=True))
        ok["gem"] = Keybinder.bind(HOTKEYS["gem"], lambda *_: self.read_gem())
        self.hotkeys_ok = ok
        bad = [HOTKEYS[k] for k, v in ok.items() if not v]
        if bad:
            self.add_log("Could not grab hotkeys (in use by something else): " + ", ".join(bad))

    # ---- capture
    def set_capture(self, on, toast=False):
        self.capture = bool(on)
        if self.capture and not getattr(self, "_loc_timer", None):
            self._loc_timer = GLib.timeout_add(1500, self._tick_loc)
        self.bump()
        self.win.set_title("PoE Companion" + ("  ●  CAPTURING" if self.capture else ""))
        if toast:
            notify("Capture ON — Ctrl+C items in game" if self.capture else "Capture OFF")

    def _on_clip(self, *_):
        if self.capture:
            try:
                self.snap = self._snap_location()   # right now, while the mouse is still on the item
            except Exception as ex:
                self.snap = None
                self.add_log(f"location snapshot failed: {ex}")
        self.clipboard.request_text(self._got_clip)

    # ---- item location (mouse side + header crops; nothing leaves this PC)
    @staticmethod
    def _gray(root, mon, frac):
        x0, y0, x1, y1 = frac
        pb = Gdk.pixbuf_get_from_window(root, mon.x + int(x0 * mon.width), mon.y + int(y0 * mon.height),
                                        int((x1 - x0) * mon.width), int((y1 - y0) * mon.height))
        pb = pb.scale_simple(96, 18, GdkPixbuf.InterpType.BILINEAR)
        px, n, rs = pb.get_pixels(), pb.get_n_channels(), pb.get_rowstride()
        return [(px[r * rs + c * n] * 30 + px[r * rs + c * n + 1] * 59 + px[r * rs + c * n + 2] * 11) // 100
                for r in range(18) for c in range(96)]

    def _snap_location(self):
        disp = Gdk.Display.get_default()
        _s, x, y = disp.get_default_seat().get_pointer().get_position()
        mon = disp.get_monitor_at_point(x, y).get_geometry()
        root = Gdk.get_default_root_window()
        rx, ry = (x - mon.x) / mon.width, (y - mon.y) / mon.height
        return {"rx": rx, "ry": ry, "side": "L" if rx < 0.39 else "R" if rx > 0.61 else "M",
                "crops": {k: self._gray(root, mon, f) for k, f in LOC_REGIONS.items()}}

    def _templates(self):
        try:
            m = os.path.getmtime(LOC_FILE)
            if m != self.loc_mtime:
                with open(LOC_FILE) as fh:
                    self.loc_calib = json.load(fh)
                self.loc_mtime = m
        except Exception:
            pass
        return self.loc_calib.get("templates", [])

    def _read_header(self, crop, side):
        """Match one header crop against the references for that side, strip by strip, ignoring covered strips.
        Returns (label or None, info) where label is None if covered/closed/ambiguous; info['closed'] if nothing matches."""
        temps = [t for t in self._templates() if t["side"] == side]
        if not temps:
            return None, {"why": "no references"}
        K, w = 12, 8
        diffs = {t["label"]: [sum(abs(crop[r * 96 + c] - t["px"][r * 96 + c]) for r in range(18) for c in range(s * w, s * w + w)) / (18 * w)
                              for s in range(K)] for t in temps}
        valid = [s for s in range(K) if min(d[s] for d in diffs.values()) < LOC_OCC]
        if not valid:
            return None, {"closed": True}
        score = sorted((sum(d[s] for s in valid) / len(valid), lab) for lab, d in diffs.items())
        info = {"valid": len(valid), "score": round(score[0][0], 1)}
        if len(valid) < 3 or score[0][0] > 12:
            return None, info
        if len(score) > 1:
            info["margin"] = round(score[1][0] - score[0][0], 1)
            if info["margin"] < 3:
                return None, info
        return score[0][1], info

    def _tick_loc(self):
        """While capturing: peek at both panel headers so a tooltip-covered Ctrl+C can use the last clean reading."""
        if not self.capture:
            self._loc_timer = None
            return False
        try:
            snap = self._snap_location()
            now = time.time()
            for side in ("L", "R"):
                lab, info = self._read_header(snap["crops"][side], side)
                if lab:
                    self.last_hdr[side] = (lab, now)
                elif info.get("closed") and snap["side"] != side:
                    self.last_hdr.pop(side, None)   # mouse elsewhere and nothing matches: panel is closed
        except Exception:
            pass
        return True

    def _classify(self, snap, klass):
        if klass == "Viscera":
            return "wickerman", None
        if not snap or snap["side"] == "M":
            return "other", None
        side = snap["side"]
        lab, info = self._read_header(snap["crops"][side], side)
        if lab:
            self.last_hdr[side] = (lab, time.time())
        else:
            last = self.last_hdr.get(side)
            if last and time.time() - last[1] < LOC_STICKY:
                lab, info = last[0], dict(info, sticky=round(time.time() - last[1]))
        if not lab:
            return "other", info
        if lab == "inventory":
            lab = "equipped" if snap["ry"] < LOC_SPLIT_Y else "inventory"
        return lab, info

    def _calibrate_with(self, snap, which):
        side, label = CALIB[which]
        if not snap:
            return "other"
        t = {"label": label, "side": side, "px": snap["crops"][side], "rx": snap["rx"], "ry": snap["ry"]}
        temps = [x for x in self.loc_calib.get("templates", []) if x["label"] != label] + [t]
        self.loc_calib = {"templates": temps, "done": sorted(set(self.loc_calib.get("done", [])) | {which})}
        with open(LOC_FILE, "w") as fh:
            json.dump(self.loc_calib, fh)
        self.add_log(f"Calibrated: {label} (mouse side {snap['side']})")
        notify(f"Calibrated: {label}")
        if snap["side"] != side:
            self.add_log(f"Warning: the mouse was on side {snap['side']}, expected {side}")
        return "equipped" if label == "inventory" and snap["ry"] < LOC_SPLIT_Y else label

    def set_calibrating(self, which):
        self.calibrating = which if which in CALIB else None
        if self.calibrating and not self.capture:
            self.set_capture(True)
        self.bump()

    def _save_session(self):
        with open(SESSION_FILE, "w") as fh:
            json.dump(self.session, fh)

    # ---- runs: groups of captures inside the loot session (one per map; hotkey starts the next)
    def _run(self):
        runs = self.session.setdefault("runs", [])
        if not runs:
            runs.append({"id": new_id("r-"), "n": 1, "started": self.session.get("started", time.time())})
            self._save_session()   # else a restart forgets run 1 and its items lose their group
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
        self._save_session()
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
        self.add_log(f"New loot session (archived {n} item(s) to data/companion/items/archive/{self.session['id']})")
        self.session = {"id": new_id("s-"), "started": time.time()}
        self._save_session()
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
                "strictness": conf.get("strictness", 0),
                "dirty": built.get("rules_hash") != filter_build.rules_hash(conf), "bases": self._filter_bases(),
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
        """How the base filter styles each rule's items (cached until the base or the rules change)."""
        try:
            key = (conf["base"], os.path.getmtime(filter_build.resolve(conf["base"])), os.path.getmtime(filter_build.CONF))
            if getattr(self, "_fp_cache", (None,))[0] != key:
                self._fp_cache = (key, filter_build.previews(conf))
            return self._fp_cache[1]
        except Exception as ex:
            return {"_error": str(ex)}

    def _filter_bases(self):
        if not hasattr(self, "_fb_cache") or time.time() - self._fb_cache[0] > 30:
            self._fb_cache = (time.time(), filter_build.bases())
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
        elif op == "stack":   # stack rescue: {name, min}; empty/0 min = remove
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
        elif op == "tiers":   # tier slider: {cat, cut, default}; cut == default (what the overall slider gives) = no override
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
                    self.add_log(f"Filter rebuilt: {r['output']} ({r['rules']} rules"
                                 + (f"; problems: {'; '.join(r['problems'])}" if r["problems"] else "") + "). Reload it in game.")
                    notify("Filter rebuilt. Reload it in game (Options > Game > Item Filter)")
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

    def save_wickerman(self, eid, who):
        """Put a captured Wickerman part into data/<char>_wickerman.txt (replacing the same slot), then recalc."""
        e, char = self.store.get(eid), CHARS.get(who)
        if not e or not char or e.get("klass") != "Viscera":
            return False
        def slot(t):
            parts = t.replace("\r", "").split("--------")
            return parts[1].strip().splitlines()[0].strip() if len(parts) > 1 and parts[1].strip() else "?"
        new = e["text"].strip()
        path = os.path.join(ROOT, "data", f"{char}_wickerman.txt")
        old = []
        if os.path.exists(path):
            with open(path) as fh:
                old = [b.strip() for b in re.split(r"\n=+\s*\n", fh.read().replace("\r", "")) if b.strip()]
        keep = [b for b in old if slot(b) != slot(new)] + [new]
        with open(path, "w") as fh:
            fh.write("\n=====\n".join(keep) + "\n")
        self.add_log(f"{char}: Wickerman {slot(new)} = {e.get('name')}")
        return self.recalc_char(who)

    def _got_clip(self, _clip, text):
        now = time.monotonic()
        if not text or (text == self.last_clip and now - getattr(self, "_clip_t", 0) < 0.8):
            return
        self.last_clip, self._clip_t = text, now
        t = text.replace("\r", "")
        if not self.capture or not (t.startswith("Item Class:") or t.startswith("Rarity:")):
            return
        info = parse_item(t)
        snap, self.snap = self.snap, None
        if self.calibrating:
            loc, diff = self._calibrate_with(snap, self.calibrating), 0
            self.calibrating = None
        else:
            loc, diff = self._classify(snap, info["klass"])
        dup = self.store.find_dup(t.strip(), self.session["id"], self._run()["id"])
        if dup:
            self.store.update(dup["id"], count=dup.get("count", 1) + 1, time=time.time(),
                              **({"loc": loc, "loc_diff": diff} if loc != "other" or not dup.get("loc") else {}))
            self.bump()
            self.toast_item(self.store.get(dup["id"]) or dup)
            return
        e = {"id": new_id("item-"), "kind": "item", "time": time.time(), "text": t.strip(), **info,
             "loc": loc, "loc_diff": diff, "loc_xy": snap and [round(snap["rx"], 3), round(snap["ry"], 3)],
             "session": self.session["id"], "run": self._run()["id"], "count": 1}
        self.store.add(e)
        self.bump()
        if priceable(info):
            threading.Thread(target=self.price_ninja, args=(e["id"],), daemon=True).start()  # toasts when priced
        else:
            self.toast_item(e)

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
            self.toast.show("?", name, (kind + "  ·  " if kind else "") + "Ctrl+Shift+F11 to ask")

    def league(self):
        return self.settings.get("league") or "Covens"

    def _save_league(self, league):
        self.settings["league"] = league
        with open(SETTINGS_FILE, "w") as fh:
            json.dump(self.settings, fh)

    def price_ninja(self, eid, toast=True):
        e = self.store.get(eid)
        if not e:
            return
        q, league = (e.get("name") or "").lower(), self.league()
        try:
            rows = []
            for t in poe_price.EXCHANGE + poe_price.STASH:
                rows += (poe_price.exchange(league, t, "") if t in poe_price.EXCHANGE else poe_price.stash(league, t, "")) or []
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

    def screenshot(self, toast=False):
        def do():
            disp = Gdk.Display.get_default()
            _scr, x, y = disp.get_default_seat().get_pointer().get_position()
            mon = disp.get_monitor_at_point(x, y).get_geometry()
            root = Gdk.get_default_root_window()
            pb = Gdk.pixbuf_get_from_window(root, mon.x, mon.y, mon.width, mon.height)
            eid = new_id("shot-")
            path = os.path.join(SHOTS, eid + ".png")
            pb.savev(path, "png", [], [])
            self.store.add({"id": eid, "kind": "shot", "time": time.time(), "path": path,
                            "name": "Screenshot", "rarity": "", "session": self.session["id"], "run": self._run()["id"], "base": f"{mon.width}x{mon.height}"})
            self.bump()
            if toast:
                notify("Screenshot saved")
            return False
        GLib.idle_add(do)

    def read_gem(self):
        """Hotkey: read the gem tooltip under the mouse from the screen (the Divine Font's gems can't be copied) and price it."""
        if not gem_ocr.available():
            self.toast.show("?", "Can't read the screen", "tesseract isn't installed")
            return
        disp = Gdk.Display.get_default()
        _scr, x, y = disp.get_default_seat().get_pointer().get_position()
        mon = disp.get_monitor_at_point(x, y).get_geometry()
        x0, y0 = max(mon.x, x - 700), max(mon.y, y - 900)
        x1, y1 = min(mon.x + mon.width, x + 700), min(mon.y + mon.height, y + 300)
        pb = Gdk.pixbuf_get_from_window(Gdk.get_default_root_window(), x0, y0, x1 - x0, y1 - y0)
        path = os.path.join(DATA, "gem-last.png")   # overwritten each time; kept to check a bad read
        pb.savev(path, "png", [], [])
        self.toast.show("…", "Reading the gem", "")
        threading.Thread(target=self._price_gem, args=(path, (x - x0, y - y0)), daemon=True).start()

    def _price_gem(self, path, cursor):
        try:
            rows = poe_price.stash(self.league(), "SkillGem", "")
            if not rows:
                self.toast.show("?", "No gem prices", f"poe.ninja didn't answer ({self.league()})")
                return
            hit = gem_ocr.find_gem(path, {r[1] for r in rows}, cursor)
            if not hit:
                self.toast.show("?", "No gem name found", "Hover the gem so its tooltip shows")
                self.add_log("Gem reader: no gem name found (data/companion/gem-last.png)")
                return
            name = hit["name"]
            g = poe_price.gem_prices(rows, name, hit.get("level"), hit.get("quality") or 0, hit.get("corrupted"))
            if not g:
                self.toast.show("?", name, f"no poe.ninja price ({self.league()})")
                return
            detail = g["text"]
            self.toast.show(verdict_for(g["chaos"]), name, detail)
            self.add_log(f"Gem reader: {name} (read \"{hit['read']}\") {detail}")
            self.bump()
        except Exception as ex:
            self.toast.show("?", "Gem reader failed", str(ex)[:60])

    def ask_latest(self, toast=False):
        e = self.store.latest()
        if not e:
            notify("Nothing captured yet")
            return
        self.ask_about(e["id"])
        if toast:
            notify("Sent to Claude: " + (e.get("name") or "item"))

    def ask_about(self, eid, question=""):
        e = self.store.get(eid)
        if not e:
            return
        rel = os.path.relpath(os.path.join(ITEMS, eid + ".txt") if e["kind"] == "item" else e["path"], ROOT)
        what = f'the item "{e.get("name")}"' if e["kind"] == "item" else "this screenshot"
        q = question.strip() or "Is it worth using or selling for us? Use the poe-advisor skill."
        self.send_to_claude(f"[companion] Look at {what} ({rel}). {q}")

    # ---- misc
    def add_log(self, msg):
        self.log.insert(0, {"t": time.time(), "msg": msg})
        del self.log[30:]
        self.bump()

    def bump(self):
        self.version += 1

    def board_version(self):
        try:
            m = max([os.path.getmtime(os.path.join(BOARD, f)) for f in os.listdir(BOARD)] + [os.path.getmtime(BOARD)])
        except ValueError:
            m = 0
        return m

    def run_bg(self, key, label, argv, after=None):
        if key in self.busy:
            return False
        self.busy[key] = label
        self.bump()

        def work():
            try:
                p = subprocess.run(argv, cwd=ROOT, capture_output=True, text=True, timeout=600)
                out = (p.stdout + p.stderr).strip().splitlines()
                self.add_log(f"{label}: " + (" | ".join(out[-4:]) if out else "done"))
                if after:
                    after()
            except Exception as ex:
                self.add_log(f"{label} failed: {ex}")
            finally:
                self.busy.pop(key, None)
                self.bump()
        threading.Thread(target=work, daemon=True).start()
        return True

    def refresh_char(self, who):
        """Look at the PoB saves again. Doesn't contact pathofexile.com: PoB does the import, with its own registered login."""
        char = CHARS[who]
        save, newest = pob_file(char), pob_save.find_build(POB_BUILDS, char)
        how = f'In Path of Building: Import/Export Build, import the character, then save the build as "{char}". This page updates by itself.'
        if save:
            msg = f"Showing {os.path.basename(save)}, saved {time.strftime('%b %d, %H:%M', time.localtime(os.path.getmtime(save)))}.\n\nFor newer data: {how}"
        elif newest:
            msg = f"The newest PoB save ({os.path.basename(newest)}) is older than the data shown here.\n\n{how}"
        else:
            msg = f"No PoB save for {char} yet.\n\n{how}"
        self.bump()
        return msg

    def recalc_char(self, who):
        char = CHARS[who]
        return self.run_bg("recalc_" + who, f"PoB stats {char}",
                           ["nice", "-n", "19", "bash", "-c",
                            'cd tools/pob-headless/pob/src && LUA_PATH="../runtime/lua/?.lua;../runtime/lua/?/init.lua;./?.lua;;" '
                            'LUA_CPATH="../../luautf8-src/?.so;;" ../../luajit-src/src/luajit ../../char_stats.lua '
                            f'"$0" "$1" "$2"', os.path.join(ROOT, "data", f"{char}_items.json"),
                            os.path.join(ROOT, "data", f"{char}_passives.json"), os.path.join(DATA, f"stats_{char}.json")])

    def toggle_skill(self, who, gem, on):
        """Switch a gem on/off for PoB (data/<char>_inactive_gems.txt, read by wickerman.lua), then recalc."""
        char = CHARS.get(who)
        gem = gem.strip()
        if not char or not gem or "\n" in gem:
            return False
        path = os.path.join(ROOT, "data", f"{char}_inactive_gems.txt")
        lines = []
        if os.path.exists(path):
            with open(path) as fh:
                lines = fh.read().splitlines()
        keep = [l for l in lines if l.split("#")[0].strip().lower() != gem.lower()]
        if not on:
            keep.append(gem)
        if not any(l.startswith("#") for l in keep):
            keep.insert(0, "# Gems socketed but not active in game (toggled from the dashboard)")
        with open(path, "w") as fh:
            fh.write("\n".join(keep) + "\n")
        self.add_log(f"{char}: {gem} {'on' if on else 'off'} in PoB")
        return self.recalc_char(who)

    def chars_state(self):
        out = {}
        for who, char in CHARS.items():
            save = pob_file(char)
            if save:
                d = SAVES.char(save, who, char)
                d["plan"] = TREE.plan(char, [g["name"] for g in d["gear"]], SAVES.get(save)[2] if d.get("tree") else None)
                out[who] = d
                continue
            d = {"who": who, "char": char}
            f = os.path.join(ROOT, "data", f"{char}_items.json")
            if os.path.exists(f):
                d["pulled"] = os.path.getmtime(f)
                try:
                    with open(f) as fh:
                        items = json.load(fh)
                    c = items.get("character", {})
                    d.update(level=c.get("level"), klass=c.get("class"), league=c.get("league"))
                    gear = []
                    for it in items.get("items", []):
                        slot = it.get("inventoryId")
                        if slot in ("MainInventory", "ExpandedMainInventory"):
                            continue
                        gear.append({"slot": slot, "name": " ".join(x for x in (it.get("name"), it.get("typeLine")) if x),
                                     "frame": it.get("frameType"),
                                     "mods": [m if isinstance(m, str) else m.get("description", "")
                                              for k in ("implicitMods", "explicitMods", "craftedMods", "fracturedMods", "enchantMods")
                                              for m in (it.get(k) or [])],
                                     "gems": [g.get("typeLine") for g in (it.get("socketedItems") or [])]})
                    order = ["Weapon", "Offhand", "Helm", "BodyArmour", "Gloves", "Boots", "Amulet", "Ring", "Ring2",
                             "Belt", "Flask", "Weapon2", "Offhand2"]
                    gear.sort(key=lambda g: order.index(g["slot"]) if g["slot"] in order else 99)
                    d["gear"] = gear
                except Exception as ex:
                    d["error"] = str(ex)
            sf = os.path.join(DATA, f"stats_{char}.json")
            if os.path.exists(sf):
                try:
                    with open(sf) as fh:
                        d["stats"] = json.load(fh)
                    d["stats_time"] = os.path.getmtime(sf)
                except Exception:
                    pass
            wf = os.path.join(ROOT, "data", f"{char}_wickerman.txt")
            d["wickerman"] = os.path.exists(wf)
            try:   # summary only; the drawing data comes from /api/tree/char when the tab needs it
                t = TREE.char(char)
                d["tree"] = pob_save.summary(t)
                d["plan"] = TREE.plan(char, [g["name"] for g in d.get("gear", [])])
            except Exception as ex:
                d["tree_error"] = f"{type(ex).__name__}: {ex}"
            out[who] = d
        return out

    def board_cards(self):
        cards = []
        for f in os.listdir(BOARD):
            if f.endswith(".json"):
                try:
                    with open(os.path.join(BOARD, f)) as fh:
                        c = json.load(fh)
                    c["id"] = f[:-5]
                    cards.append(c)
                except Exception:
                    pass
        cards.sort(key=lambda c: (c.get("pinned", False), c.get("time", 0)), reverse=True)
        return cards

    def state(self):
        with self.store.lock:
            items = list(self.store.entries[:200])
        return {"capture": self.capture, "items": items, "board": self.board_cards(), "chars": self.chars_state(),
                "busy": self.busy, "log": self.log, "hotkeys": HOTKEYS, "hotkeys_ok": self.hotkeys_ok,
                "loc": {"calibrating": self.calibrating, "done": self.loc_calib.get("done", [])},
                "session": self.session, "league": self.league(), "leagues": self.LEAGUES,
                "filter": self.filter_state(), "overlay": self.overlay_state(), "pob_saves": True}

    def overlay_state(self):
        t = self.toast
        return {"conf": t.conf, "size": t.last_size, "margin": TOAST_MARGIN, "monitors": self.monitors}

    def _read_monitors(self, *_):
        disp = Gdk.Display.get_default()
        mons = []
        for i in range(disp.get_n_monitors()):
            m = disp.get_monitor(i)
            g = m.get_geometry()
            mons.append({"w": g.width, "h": g.height, "primary": m.is_primary(), "name": m.get_model() or f"Monitor {i + 1}"})
        self.monitors = mons


APP = None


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
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/version":
            w = max(os.path.getmtime(os.path.join(WEB, f)) for f in os.listdir(WEB))
            try:  # rule changes made from the terminal (tools/filter_build.py) refresh the page too
                fm = os.path.getmtime(filter_build.CONF)
            except OSError:
                fm = 0
            return self._send(200, {"v": APP.version + APP.store.version, "b": f"{APP.board_version()}:{fm}:{TREE.version()}:{SAVES.stamp(filter(None, map(pob_file, CHARS.values())))}", "w": w})
        if u.path == "/api/filter/meta":
            return self._send(200, APP.filter_meta())
        if u.path == "/api/state":
            return self._send(200, APP.state())
        if u.path == "/api/tree":
            return self._send(200, TREE.static()) if os.path.exists(TREE.file) else self._send(404, {"error": "no tree data"})
        if u.path == "/api/tree/char":
            char = CHARS.get(urllib.parse.parse_qs(u.query).get("who", [""])[0], "")
            save = char and pob_file(char)
            try:
                t = SAVES.get(save)[2] if save else TREE.char(char)
            except ValueError:
                t = None
            return self._send(200, t) if t else self._send(404, {"error": "no passives on file"})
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
            ctype = {"html": "text/html", "js": "application/javascript", "css": "text/css"}.get(name.rsplit(".", 1)[-1], "text/plain")
            with open(p, "rb") as fh:
                return self._send(200, fh.read(), ctype + "; charset=utf-8")
        self._send(404, "not found", "text/plain")

    def do_POST(self):
        # only accept requests from our own page (simple CSRF guard for a localhost server)
        origin = self.headers.get("Origin", "")
        if origin and origin != f"http://127.0.0.1:{PORT}":
            return self._send(403, {"error": "forbidden"})
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            body = {}
        path = urllib.parse.urlparse(self.path).path
        r = {"ok": True}
        if path == "/api/capture":
            GLib.idle_add(lambda: (APP.set_capture(body.get("on", not APP.capture)), False)[1])
        elif path == "/api/shot":
            APP.screenshot()
        elif path == "/api/ask":
            if body.get("id"):
                APP.ask_about(body["id"], body.get("question", ""))
            elif body.get("text"):
                APP.send_to_claude(body["text"], submit=body.get("submit", True))
        elif path == "/api/delete":
            APP.store.delete(body.get("id", ""))
        elif path == "/api/board/delete":
            p = os.path.join(BOARD, os.path.basename(body.get("id", "")) + ".json")
            if os.path.exists(p):
                os.remove(p)
        elif path == "/api/refresh":
            r["msg"] = APP.refresh_char(body["who"]) if body.get("who") in CHARS else "Unknown character."
        elif path == "/api/recalc":
            r["started"] = body.get("who") in CHARS and APP.recalc_char(body["who"])
        elif path == "/api/skill_toggle":
            r["started"] = APP.toggle_skill(body.get("who", ""), body.get("gem", ""), bool(body.get("on")))
        elif path == "/api/loc/calibrate":
            GLib.idle_add(lambda: (APP.set_calibrating(body.get("which")), False)[1])
        elif path == "/api/wickerman":
            r["started"] = APP.save_wickerman(body.get("id", ""), body.get("who", ""))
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
        elif path == "/api/filter":
            r = APP.filter_op(body)
        elif path == "/api/filter/build":
            r["started"] = APP.filter_rebuild()
        elif path == "/api/restart":
            APP.restart_app()
        elif path == "/api/overlay":
            APP.toast.set_conf(**{k: body[k] for k in ("x", "y", "scale", "secs") if k in body})
            if body.get("test"):
                APP.toast.show("KEEP", "Headhunter", "312.0c (2.10 div)  ·  poe.ninja")
        elif path == "/api/overlay/reset":
            APP.toast.set_conf(**OVERLAY_DEFAULT)
            APP.toast.show("KEEP", "Headhunter", "312.0c (2.10 div)  ·  poe.ninja")
        elif path == "/api/price":
            threading.Thread(target=APP.price_ninja, args=(body.get("id", ""),), daemon=True).start()
        else:
            return self._send(404, {"error": "unknown"})
        APP.bump()
        self._send(200, r)


def reap_old_children():
    """After a restart (exec), children of the previous instance exit as zombies; collect them."""
    me = os.getpid()
    for d in os.listdir("/proc"):
        if not d.isdigit():
            continue
        try:
            with open(f"/proc/{d}/stat") as fh:
                parts = fh.read().rsplit(")", 1)[1].split()
            if parts[0] == "Z" and int(parts[1]) == me:
                os.waitpid(int(d), os.WNOHANG)
        except (OSError, IndexError, ValueError, ChildProcessError):
            pass
    return True  # keep running every 10 s (cheap)


def main():
    global APP
    GLib.set_prgname("poe-companion")   # WM_CLASS, matches StartupWMClass in the .desktop launcher
    try:
        icon = os.path.join(ROOT, "companion", "icon.svg")
        Gtk.Window.set_default_icon_list([GdkPixbuf.Pixbuf.new_from_file_at_size(icon, n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
    except Exception:
        pass
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    APP = Companion()  # page load is async, so the server is up before the web view asks for it
    threading.Thread(target=server.serve_forever, daemon=True).start()
    GLib.timeout_add_seconds(10, reap_old_children)
    Gtk.main()
    server.shutdown()


if __name__ == "__main__":
    main()
