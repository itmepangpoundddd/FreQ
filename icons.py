#!/usr/bin/env python3
"""FreQ UI icon loader — SVG sources in `icons/`, baked PNGs at runtime.

The SVG source for every icon lives in `icons/<name>.svg`. Tk cannot draw
SVG and FreQ ships no SVG library, so `make_ui_icons.py` bakes each source
ONCE into `icons/<name>.png` (white strokes on a transparent background).
This module loads those PNGs, resizes and tints them to the active theme
colour with Pillow, and caches the result.

`get_tk_image()` returns a `CTkImage` (for CTkButton / CTkLabel);
`get_pil_icon()` returns a tinted PIL image (for canvas / PhotoImage users);
`cached_icon()` is the historical alias for `get_tk_image()`.
Everything returns None when Pillow, customtkinter or the baked PNG is
missing, so callers keep working without icons.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

ICON_DIR = Path(__file__).resolve().parent / "icons"

# Every icon that make_ui_icons.py knows. ICON_PATHS only lists the ones whose
# PNG is actually on disk, so `bool(ICON_PATHS)` is a safe "icons ready" test.
UI_ICON_NAMES = (
    "file_new", "folder_open", "import", "save", "moon", "sun", "chart",
    "clock", "phone", "flag", "bell", "list", "sidebar", "monitor",
    "music_note", "headphones", "mic", "autodj", "target", "search", "inbox",
    "rocket", "receipt", "keyboard", "settings", "close", "remove",
    "fullscreen", "fullscreen_exit",
    "play", "pause", "stop", "prev", "next", "forward", "rewind", "shuffle",
    "repeat", "repeat_one", "refresh", "megaphone", "timer", "volume",
    "volume_low", "volume_off", "ban",
    "plus", "clipboard", "link", "folder", "broadcast", "edit", "pin", "book",
    "history", "dice", "download",
    "delete", "delete_sweep", "arrow_upward", "arrow_downward", "tune",
    "content_cut", "trim", "copy", "undo", "redo", "note", "bolt", "lock",
    "check", "upload", "record",
)

ICON_PATHS: dict[str, str] = {
    name: str(ICON_DIR / f"{name}.png")
    for name in UI_ICON_NAMES
    if (ICON_DIR / f"{name}.png").is_file()
}

_pil_cache: dict[tuple, object] = {}
_ctk_cache: dict[tuple, object] = {}
_ctk_root = None


def has_icon(name: str) -> bool:
    """True when the baked PNG for `name` is available."""
    return name in ICON_PATHS


def get_pil_icon(name: str, size: int = 24, color: str = "#e8edf4"):
    """Tinted RGBA PIL image for `name`, or None when unavailable."""
    path = ICON_PATHS.get(name)
    if not path:
        return None
    key = (name, int(size), str(color))
    cached = _pil_cache.get(key)
    if cached is not None:
        return cached
    try:
        from PIL import Image, ImageColor
        img = Image.open(path).convert("RGBA")
        if img.size != (size, size):
            img = img.resize((int(size), int(size)), Image.LANCZOS)
        try:
            rgb = ImageColor.getrgb(color)[:3]
        except Exception:
            rgb = (232, 237, 244)
        tinted = Image.new("RGBA", img.size, rgb + (0,))
        tinted.putalpha(img.getchannel("A"))
    except Exception:
        return None
    _pil_cache[key] = tinted
    return tinted


def get_tk_image(name: str, size: int = 24, color: str = "#e8edf4"):
    """A CTkImage for `name` (tinted to `color`), or None on failure.

    CTkImage caches its scaled PhotoImage per size only, and a PhotoImage
    belongs to the Tk interpreter that made it. A new RadioApp in the same
    process (tests, a restart) has a new interpreter, so the cache is dropped
    whenever the default Tk root changes.
    """
    global _ctk_root
    try:
        import tkinter as _tk
        root = _tk._default_root
    except Exception:
        root = None
    if root is not _ctk_root:
        _ctk_cache.clear()
        _ctk_root = root
    key = (name, int(size), str(color))
    cached = _ctk_cache.get(key)
    if cached is not None:
        return cached
    pil = get_pil_icon(name, size, color)
    if pil is None:
        return None
    try:
        import customtkinter as ctk
        image = ctk.CTkImage(light_image=pil, dark_image=pil,
                             size=(int(size), int(size)))
    except Exception:
        return None
    _ctk_cache[key] = image
    return image


def cached_icon(name: str, size: int = 24, color: str = "#e8edf4"):
    """Alias kept for older callers; same as get_tk_image()."""
    return get_tk_image(name, size, color)
