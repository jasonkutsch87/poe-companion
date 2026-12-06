# PoE Companion

A small Path of Exile 1 helper: **Ctrl+C an item in game → instant price popup** (from [poe.ninja](https://poe.ninja)), loot grouped per map run with running totals, and a **loot filter editor** that layers your own rules on top of any filter you already use.

Nothing here talks to GGG's servers or reads game memory: it only watches the clipboard (what PoE puts there when you press Ctrl+C on an item) and asks poe.ninja for prices (cached 30 min).

It also goes online for its own updates (GitHub) and, in the next release and only if you choose them, for a NeverSink filter (GitHub) and an AI chat with your own key.

**This product isn't affiliated with or endorsed by Grinding Gear Games in any way.**

## Windows

1. Download **PoE-Companion-Setup.exe** from the [latest release](../../releases/latest) and run it. It installs for your user only (no admin), adds Start Menu + desktop shortcuts and an uninstaller. Windows may say "unknown publisher" the first time (More info → Run anyway): it isn't code-signed.
2. Set PoE to **Windowed Fullscreen** so the price popup can show over the game.

No installer wanted? **PoE-Companion.zip** is the same app: unzip it somewhere permanent and run `PoE Companion.bat`.

It updates itself: every start checks this repo's latest release and swaps in the new version (your settings, captures and filter rules in `%LOCALAPPDATA%\PoE Companion` are kept). The zip contains the official, signed Python 3.12 from python.org plus plain `.py` files, no packed .exe.

| Hotkey | |
|---|---|
| Ctrl+C on an item | capture + price popup (while Capture is on) |
| Ctrl+Shift+F9 | capture on/off |
| Ctrl+Shift+F8 | new run: closes this map's group and shows its total |
| Ctrl+Shift+F10 | screenshot of the monitor under the mouse |

**Items** tab: one group per run, sorted by value (KEEP / MID / JUNK), quantities, league picker. Prices marked ≈ are approximate (closest variant, item base, or the range of uniques for an unidentified one).
**Loot filter** tab: pick a base filter, tighten/loosen it per category, add hide/show rules (🚫 on any captured item); writes `PoE Companion.filter` next to your filters.

**Characters** tab (in the source, coming in the next release): gear, stats and passive tree of builds you saved in [Path of Building](https://pathofbuilding.community). The app only reads the files, and updates when you save the build again.

## Linux

`companion/companion.py` is the original GTK version (WebKit2 dashboard + optional [Claude Code](https://claude.com/claude-code) terminal on the right, global hotkeys via Keybinder). Needs `python3-gi`, `gir1.2-webkit2-4.1`, `gir1.2-vte-2.91`, `gir1.2-keybinder-3.0`. The character/PoB panels rely on local tooling that isn't in this repo.

## Layout

- `companion/web/`: the dashboard page (shared by both versions)
- `companion/win/`: Windows app, launcher/updater, `build_zip.sh`, `release.sh`
- `tools/poe_price.py`: poe.ninja lookup + item matching · `tools/filter_build.py`: loot filter builder
