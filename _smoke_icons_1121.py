#!/usr/bin/env python3
"""Smoke: SVG icon set in `icons/` — Build 2026.1121.1.

The operator asked to replace the UI emoji with SVG icons kept in `icons/`.
This suite checks the whole pipeline without touching the broadcast path:

  1. every UI icon has an SVG source and a baked PNG in `icons/`
  2. `icons.py` loads, tints, sizes and caches them (PIL + CTkImage)
  3. an unknown icon name returns None and never raises
  4. the shared window shell paints its icon as an image and keeps a text
     fallback only for unknown names; footer buttons accept an icon too
  5. the queue row icon map returns icon names, not emoji
  6. the main UI source files carry no emoji text anymore (the preview
     button helper keeps its symbols as internal state markers)
"""

import os
import sys
import tempfile
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(tempfile.mkdtemp(prefix="freq_icons_smoke_"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}: {name}" + (f" — {detail}" if detail else ""))


import icons  # noqa: E402

ICON_DIR = HERE / "icons"

# ── 1. sources and baked PNGs ───────────────────────────────────────
svg_missing = [n for n in icons.UI_ICON_NAMES
               if not (ICON_DIR / f"{n}.svg").is_file()]
check("every UI icon has an SVG source in icons/", not svg_missing, str(svg_missing))

png_missing = [n for n in icons.UI_ICON_NAMES
               if not (ICON_DIR / f"{n}.png").is_file()]
check("every UI icon has a baked PNG in icons/", not png_missing, str(png_missing))

bad_png = []
for name in icons.UI_ICON_NAMES:
    path = ICON_DIR / f"{name}.png"
    try:
        head = path.read_bytes()[:8]
        if head != b"\x89PNG\r\n\x1a\n" or path.stat().st_size < 100:
            bad_png.append(name)
    except Exception:
        bad_png.append(name)
check("every baked PNG is a real, non-empty PNG", not bad_png, str(bad_png))

svg_empty = []
for name in icons.UI_ICON_NAMES:
    path = ICON_DIR / f"{name}.svg"
    try:
        text = path.read_text(encoding="utf-8")
        if "<svg" not in text or "viewBox" not in text:
            svg_empty.append(name)
    except Exception:
        svg_empty.append(name)
check("every SVG source is a valid <svg> with a viewBox", not svg_empty, str(svg_empty))

check("ICON_PATHS lists exactly the icons on disk",
      set(icons.ICON_PATHS) == set(icons.UI_ICON_NAMES)
      and all(Path(p).is_file() for p in icons.ICON_PATHS.values()),
      f"{len(icons.ICON_PATHS)} icons")

# ── 2. loader, tint, size, cache ────────────────────────────────────
from PIL import Image  # noqa: E402

pil = icons.get_pil_icon("music_note", 32, "#ff0000")
check("get_pil_icon returns a 32px RGBA image",
      pil is not None and pil.size == (32, 32) and pil.mode == "RGBA",
      f"{getattr(pil, 'size', None)} {getattr(pil, 'mode', None)}")
alphas = list(pil.getchannel("A").getdata()) if pil is not None else []
opaque_rgb = []
if pil is not None:
    for y in range(pil.height):
        for x in range(pil.width):
            r, g, b, a = pil.getpixel((x, y))
            if a > 128:
                opaque_rgb.append((r, g, b))
check("the icon has real, visible pixels", bool(opaque_rgb), f"{len(opaque_rgb)} px")
check("the icon is tinted to the requested colour",
      bool(opaque_rgb) and all(c == (255, 0, 0) for c in opaque_rgb),
      str(opaque_rgb[:2]))
check("the tinted image is cached per name/size/colour",
      icons.get_pil_icon("music_note", 32, "#ff0000") is pil)

big = icons.get_pil_icon("play", 48, "#00ff00")
check("a different size is resampled, not cropped",
      big is not None and big.size == (48, 48))

tk_img = icons.get_tk_image("save", 20, "#58a6ff")
check("get_tk_image returns a CTkImage",
      tk_img is not None and tk_img.__class__.__name__ == "CTkImage",
      tk_img.__class__.__name__)
check("get_tk_image is cached per name/size/colour",
      icons.get_tk_image("save", 20, "#58a6ff") is tk_img)
check("cached_icon is the historical alias",
      icons.cached_icon("save", 20, "#58a6ff") is tk_img)

# ── 3. unknown / missing ────────────────────────────────────────────
check("has_icon is False for an unknown name", not icons.has_icon("no_such_icon"))
check("get_pil_icon returns None for an unknown name",
      icons.get_pil_icon("no_such_icon", 16, "#ffffff") is None)
check("get_tk_image returns None for an unknown name",
      icons.get_tk_image("no_such_icon", 16, "#ffffff") is None)
icons._pil_cache.clear()
icons._ctk_cache.clear()

# ── 4. shared window shell ──────────────────────────────────────────
import customtkinter as ctk  # noqa: E402
from window_shell import FreQWindow  # noqa: E402

root = ctk.CTk()
root.withdraw()
try:
    win = FreQWindow(root, "Icons test", subtitle="svg on the header",
                     icon="mic", size=(380, 240))
    root.update()
    check("the shell paints a known icon as an image, not text",
          win.title_label.cget("text") == "Icons test",
          str(win.title_label.cget("text")))
    check("the shell header holds an icon label with an image",
          any(getattr(child, "_image", None) is not None
              for child in win.winfo_children()[0].winfo_children()[0].winfo_children()))
    check("the close button uses the close icon",
          getattr(win.btn_close, "_image", None) is not None
          and str(win.btn_close.cget("text")) == "")
    btn = win.add_button("Save", lambda: None, kind="primary", icon="save")
    check("footer buttons accept an icon name",
          getattr(btn, "_image", None) is not None
          and str(btn.cget("text")) == "Save")

    fb = FreQWindow(root, "Fallback", icon="not_a_real_icon", size=(300, 180))
    root.update()
    check("an unknown icon name falls back to text instead of crashing",
          fb.title_label.cget("text") == "not_a_real_icon  Fallback",
          str(fb.title_label.cget("text")))
    win.close()
    fb.close()
finally:
    root.destroy()

# ── 5. queue row icon map ───────────────────────────────────────────
import gui as gui_mod  # noqa: E402


def row_icon(source, **kw):
    song = types.SimpleNamespace(source=source, **kw)
    return gui_mod.RadioApp._queue_row_icon(song)


check("youtube uncached row -> link icon", row_icon("youtube", id="__smoke_nope__") == "link")
check("mic row -> mic icon", row_icon("mic") == "mic")
check("file row -> folder icon", row_icon("file") == "folder")
check("stream row -> broadcast icon", row_icon("stream") == "broadcast")
check("note row -> note icon", row_icon("note") == "note")
check("other row -> music note icon", row_icon("other") == "music_note")
check("every queue row icon exists in icons/",
      all(icons.has_icon(row_icon(s)) for s in
          ("youtube", "mic", "file", "stream", "note", "other")))

# ── 6. no emoji left in the UI source ───────────────────────────────
import re  # noqa: E402

emoji_re = re.compile(
    "[\U0001F000-\U0001FAFF\u2300-\u23FF\u25A0-\u25FF\u2600-\u27BF\u2B00-\u2BFF\uFE0F]")
leftover = []
for filename in ("gui.py", "editor_window.py", "keys_tab.py"):
    path = HERE / filename
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if "_set_preview_button_text(" in line:
            continue        # internal state markers (⏳ / ▶ / ■), shown as icons
        if emoji_re.search(line):
            leftover.append(f"{filename}:{lineno}")
check("no emoji text in gui.py / editor_window.py / keys_tab.py",
      not leftover, ", ".join(leftover[:8]))

import keys_tab  # noqa: E402

key_icons = [icon for _label, _key, icon in keys_tab.DEFAULT_KEYS.values()]
check("keyboard shortcut rows use icon names from icons/",
      all(icons.has_icon(name) for name in key_icons), str(key_icons))

# ── summary ─────────────────────────────────────────────────────────
passed = sum(1 for _n, ok, _d in RESULTS if ok)
total = len(RESULTS)
print(f"\n=== {passed}/{total} checks passed ===")
failed = [n for n, ok, _d in RESULTS if not ok]
if failed:
    print("FAILED:")
    for name in failed:
        print("  " + name)
sys.exit(0 if passed == total else 1)
