"""Stand-in for the Edge app window when testing under Wine: same size, empty private profile (nothing is remembered)."""
import subprocess, sys
import gi
gi.require_version("Gtk", "3.0")
try:
    gi.require_version("WebKit2", "4.1")
except ValueError:
    gi.require_version("WebKit2", "4.0")
from gi.repository import Gtk, WebKit2  # noqa: E402

w = Gtk.Window(title="PoE Companion (Windows test, fresh copy)")
w.set_default_size(1500, 950)
v = WebKit2.WebView.new_with_context(WebKit2.WebContext.new_ephemeral())


def new_window(_view, action):   # target=_blank links open in the normal browser, as in Edge's app mode
    uri = action.get_request().get_uri()
    if uri.startswith(("http://", "https://")):
        subprocess.Popen(["xdg-open", uri])


v.connect("create", new_window)
v.load_uri(sys.argv[1])
w.add(v)
w.connect("destroy", Gtk.main_quit)
w.show_all()
w.present()
Gtk.main()
