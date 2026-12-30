#!/usr/bin/env python3
"""Write the FreQ UI icon set as SVG and bake it into tintable PNGs.

Icons live in `icons/` as SVG source files (24x24 viewBox, white strokes on
a transparent background). Tk cannot draw SVG and FreQ ships no SVG library,
so this script rasterizes each SVG ONCE with the Chrome/Edge already on the
machine (the same way `make_end_icons.py` bakes the end-of-song marks). The
app loads the PNGs at runtime and tints them to the active theme colour with
Pillow.

Run after adding or changing an icon:

    python make_ui_icons.py             # writes icons/<name>.svg + .png
    python make_ui_icons.py --only save # one icon only
    python make_ui_icons.py --svg-only  # sources only, no bake
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ICON_DIR = HERE / "icons"
BAKE_SIZE = 64

_HEAD = ('<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" '
         'viewBox="0 0 24 24" fill="none" stroke="#ffffff" '
         'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">')
_TAIL = "</svg>"

# name -> inner SVG markup. All strokes are white so the runtime can tint
# the alpha mask to any colour (text, accent, red, ...).
UI_ICONS: dict[str, str] = {
    # ── toolbar / window chrome ──
    "file_new": '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/>'
                '<path d="M14 3v6h6M12 12v6M9 15h6"/>',
    "folder_open": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v1H3z"/>'
                   '<path d="M3 10l2 9a1 1 0 0 0 1 1h12a1 1 0 0 0 1-.8L21 10"/>',
    "import": '<path d="M12 3v12M7 10l5 5 5-5"/>'
              '<path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>',
    "save": '<path d="M5 3h11l3 3v13a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2z"/>'
            '<path d="M7 3v6h8V3M7 21v-7h10v7"/>',
    "moon": '<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a7 7 0 1 0 10.5 10.5z"/>',
    "sun": '<circle cx="12" cy="12" r="4"/>'
           '<path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4'
           'M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    "chart": '<path d="M4 20h16M7 20V10M12 20V4M17 20v-7"/>',
    "clock": '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    "phone": '<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/>',
    "flag": '<path d="M5 21V4M5 4h11l-2 4 2 4H5"/>',
    "bell": '<path d="M6 16V10a6 6 0 0 1 12 0v6l2 2H4z"/>'
            '<path d="M10 20a2 2 0 0 0 4 0"/>',
    "list": '<path d="M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01"/>',
    "sidebar": '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/>',
    "monitor": '<rect x="3" y="4" width="18" height="12" rx="2"/>'
               '<path d="M8 20h8M12 16v4"/>',
    "music_note": '<path d="M9 18V5l12-2v13"/>'
                  '<circle cx="6" cy="18" r="3"/><circle cx="18" cy="16" r="3"/>',
    "headphones": '<path d="M4 14v-2a8 8 0 0 1 16 0v2"/>'
                  '<rect x="3" y="14" width="4" height="6" rx="1.5"/>'
                  '<rect x="17" y="14" width="4" height="6" rx="1.5"/>',
    "mic": '<rect x="9" y="3" width="6" height="11" rx="3"/>'
           '<path d="M5 11a7 7 0 0 0 14 0M12 18v3M8 21h8"/>',
    "autodj": '<path d="M12 3l1.8 4.2L18 9l-4.2 1.8L12 15l-1.8-4.2L6 9l4.2-1.8z"/>'
              '<path d="M19 15l.8 1.8L21.5 18l-1.7.8L19 21l-.8-2.2L16.5 18l1.7-1.2z"/>',
    "target": '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3"/>'
              '<path d="M12 2v2M12 20v2M2 12h2M20 12h2"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/>',
    "inbox": '<path d="M22 12h-6l-2 3h-4l-2-3H2"/>'
             '<path d="M5.5 5h13l3.5 7v6a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-6z"/>',
    "rocket": '<path d="M14 4c3 1 5 4 5 7l-4 4-6-6 1-5c1-1 2-1 4 0z"/>'
              '<path d="M9 9l-4 1-2 5 5-2 1-4M15 15l-1 4-5 2 2-5 4-1"/>'
              '<circle cx="14.5" cy="9.5" r="1.5"/>',
    "receipt": '<path d="M6 3h12v18l-3-2-3 2-3-2-3 2z"/><path d="M9 8h6M9 12h6"/>',
    "keyboard": '<rect x="2" y="6" width="20" height="12" rx="2"/>'
                '<path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M8 14h8"/>',
    "settings": '<circle cx="12" cy="12" r="3"/>'
                '<path d="M12 2v3M12 19v3M2 12h3M19 12h3'
                'M4.9 4.9l2.1 2.1M17 17l2.1 2.1M4.9 19.1L7 17M17 7l2.1-2.1"/>',
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "remove": '<path d="M5 12h14"/>',
    "fullscreen": '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
    "fullscreen_exit": '<path d="M9 4v5H4M15 4v5h5M9 20v-5H4M15 20v-5h5"/>',
    # ── transport ──
    "play": '<path fill="#ffffff" stroke="none" d="M7 4l13 8-13 8z"/>',
    "pause": '<rect fill="#ffffff" stroke="none" x="6" y="4" width="4" height="16" rx="1"/>'
             '<rect fill="#ffffff" stroke="none" x="14" y="4" width="4" height="16" rx="1"/>',
    "stop": '<rect fill="#ffffff" stroke="none" x="6" y="6" width="12" height="12" rx="2"/>',
    "prev": '<path fill="#ffffff" stroke="none" d="M6 5h2v14H6z"/>'
            '<path fill="#ffffff" stroke="none" d="M20 4L9 12l11 8z"/>',
    "next": '<path fill="#ffffff" stroke="none" d="M16 5h2v14h-2z"/>'
            '<path fill="#ffffff" stroke="none" d="M4 4l11 8L4 20z"/>',
    "forward": '<path fill="#ffffff" stroke="none" d="M4 5l7 7-7 7z"/>'
               '<path fill="#ffffff" stroke="none" d="M12 5l7 7-7 7z"/>',
    "rewind": '<path fill="#ffffff" stroke="none" d="M20 5l-7 7 7 7z"/>'
              '<path fill="#ffffff" stroke="none" d="M12 5l-7 7 7 7z"/>',
    "shuffle": '<path d="M16 3h5v5M4 20L21 3M21 16v5h-5M15 15l6 6M4 4l5 5"/>',
    "repeat": '<path d="M17 2l4 4-4 4M3 11V9a4 4 0 0 1 4-4h14"/>'
              '<path d="M7 22l-4-4 4-4M21 13v2a4 4 0 0 1-4 4H3"/>',
    "repeat_one": '<path d="M17 2l4 4-4 4M3 11V9a4 4 0 0 1 4-4h14"/>'
                  '<path d="M7 22l-4-4 4-4M21 13v2a4 4 0 0 1-4 4H3"/>'
                  '<path d="M11 10l1.5-1v5"/>',
    "refresh": '<path d="M20 11a8 8 0 0 0-15-3L3 10M3 5v5h5"/>'
               '<path d="M4 13a8 8 0 0 0 15 3l2-2M21 19v-5h-5"/>',
    "megaphone": '<path d="M3 10v4l3 1 2 5 3-1-1-4 10 4V5L8 9H3z"/>',
    "timer": '<circle cx="12" cy="13" r="8"/><path d="M12 9v4l2 2M9 2h6M12 2v3"/>',
    "volume": '<path d="M4 9v6h4l5 4V5L8 9z"/>'
              '<path d="M16 9a4 4 0 0 1 0 6M19 6a8 8 0 0 1 0 12"/>',
    "volume_low": '<path d="M4 9v6h4l5 4V5L8 9z"/>'
                  '<path d="M16 9a4 4 0 0 1 0 6"/>',
    "volume_off": '<path d="M4 9v6h4l5 4V5L8 9z"/><path d="M16 9l5 5M21 9l-5 5"/>',
    "ban": '<circle cx="12" cy="12" r="9"/><path d="M5.6 5.6l12.8 12.8"/>',
    # ── add tab / library / presets / history ──
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "clipboard": '<rect x="8" y="2" width="8" height="4" rx="1"/>'
                 '<rect x="5" y="4" width="14" height="17" rx="2"/>'
                 '<path d="M9 11h6M9 15h6"/>',
    "link": '<path d="M10 14a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1 1"/>'
            '<path d="M14 10a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l1-1"/>',
    "folder": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8'
              'a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "broadcast": '<path d="M4 11a9 9 0 0 1 9 9M4 4a16 16 0 0 1 16 16"/>'
                 '<circle cx="5" cy="19" r="1.5" fill="#ffffff" stroke="none"/>',
    "edit": '<path d="M4 20h4l11-11a2.8 2.8 0 0 0-4-4L4 16z"/>'
            '<path d="M13 5l4 4"/>',
    "pin": '<path d="M9 4h6l-1 6 3 3v2H7v-2l3-3z"/><path d="M12 15v6"/>',
    "book": '<path d="M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2z"/>'
            '<path d="M4 19a2 2 0 0 1 2-2h13"/>',
    "history": '<path d="M3 12a9 9 0 1 0 3-7L3 8"/><path d="M3 4v4h4M12 7v5l3 2"/>',
    "dice": '<rect x="4" y="4" width="16" height="16" rx="3"/>'
            '<circle cx="9" cy="9" r="1.2" fill="#ffffff" stroke="none"/>'
            '<circle cx="15" cy="15" r="1.2" fill="#ffffff" stroke="none"/>'
            '<circle cx="15" cy="9" r="1.2" fill="#ffffff" stroke="none"/>'
            '<circle cx="9" cy="15" r="1.2" fill="#ffffff" stroke="none"/>',
    "download": '<path d="M12 3v12M7 10l5 5 5-5"/>'
                '<path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>',
    # ── queue / notes / as-run ──
    "delete": '<path d="M4 7h16M9 7V4h6v3M6 7l1 13a2 2 0 0 0 2 2h6'
              'a2 2 0 0 0 2-2l1-13M10 11v6M14 11v6"/>',
    "delete_sweep": '<path d="M3 6h8M3 10h6M3 14h4"/>'
                    '<path d="M13 7h8M20 7l-1 13a2 2 0 0 1-2 2h-3'
                    'a2 2 0 0 1-2-2L11 7M15 4h4"/>',
    "arrow_upward": '<path d="M12 19V5M6 11l6-6 6 6"/>',
    "arrow_downward": '<path d="M12 5v14M6 13l6 6 6-6"/>',
    "tune": '<path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/>'
            '<circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/>'
            '<circle cx="18" cy="18" r="2"/>',
    "content_cut": '<circle cx="6" cy="6" r="2.5"/><circle cx="6" cy="18" r="2.5"/>'
                   '<path d="M8 8l12 11M8 16L20 5"/>',
    "trim": '<path d="M6 2v16a2 2 0 0 0 2 2h14M2 6h16a2 2 0 0 1 2 2v14"/>',
    "copy": '<rect x="9" y="9" width="11" height="11" rx="2"/>'
            '<path d="M5 15V6a2 2 0 0 1 2-2h9"/>',
    "undo": '<path d="M9 14L4 9l5-5"/><path d="M4 9h10a6 6 0 0 1 6 6v3"/>',
    "redo": '<path d="M15 14l5-5-5-5"/><path d="M20 9H10a6 6 0 0 0-6 6v3"/>',
    "note": '<path d="M6 3h9l3 3v15H6z"/><path d="M9 10h6M9 14h6M9 18h3"/>',
    "bolt": '<path d="M13 2L5 13h6l-1 9 9-12h-6z"/>',
    "lock": '<rect x="5" y="11" width="14" height="10" rx="2"/>'
            '<path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    "check": '<path d="M5 13l4 4L19 7"/>',
    "upload": '<path d="M12 16V4M7 9l5-5 5 5"/>'
              '<path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>',
    "record": '<circle cx="12" cy="12" r="7" fill="#ffffff" stroke="none"/>',
}


def svg_text(name: str) -> str:
    return _HEAD + UI_ICONS[name] + _TAIL


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", default="", help="bake one icon by name")
    parser.add_argument("--svg-only", action="store_true",
                        help="write the SVG sources only (no browser bake)")
    args = parser.parse_args()

    names = [args.only] if args.only else list(UI_ICONS)
    missing = [n for n in names if n not in UI_ICONS]
    if missing:
        raise SystemExit(f"unknown icon(s): {', '.join(missing)}")

    ICON_DIR.mkdir(parents=True, exist_ok=True)
    for name in names:
        (ICON_DIR / f"{name}.svg").write_text(svg_text(name), encoding="utf-8")
    print(f"wrote {len(names)} SVG source file(s) to {ICON_DIR}")
    if args.svg_only:
        return 0

    import make_end_icons as mei
    browser = mei.find_browser()
    print(f"browser: {browser}")
    for name in names:
        png = mei.bake(browser, name, BAKE_SIZE, ICON_DIR)
        print(f"  {png.name}: {png.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
