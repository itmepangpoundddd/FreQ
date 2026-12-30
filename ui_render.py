#!/usr/bin/env python3
"""Bridge to the C++ canvas rasterisers (native_uirender).

The spectrum visualizer, the VU meters and both waveforms repaint on every
tick. In pure Tk that is one canvas item per bar, segment or pixel column.
`native_uirender.cpp` paints the same widget into ONE RGBA frame; this
module turns that frame into one canvas image item (updated in place through
Pillow's ImageTk), so a repaint costs a single Tcl call.

Pure-Tk drawing stays in every widget as the fallback: when the extension or
Pillow is missing, `ready()` is False and the old code path runs unchanged.
"""

from __future__ import annotations

try:
    import native_uirender as _native

    NATIVE_AVAILABLE = True
except Exception:                     # not built / wrong Python ABI
    _native = None
    NATIVE_AVAILABLE = False

try:
    from PIL import Image, ImageTk

    PIL_AVAILABLE = True
except Exception:
    Image = None
    ImageTk = None
    PIL_AVAILABLE = False


def ready() -> bool:
    """True when the C++ rasteriser AND Pillow's Tk bridge are usable."""
    return bool(NATIVE_AVAILABLE and PIL_AVAILABLE and _native is not None)


def rgb(color) -> int:
    """'#rrggbb' (or '#rgb') -> 0xRRGGBB; an int passes through."""
    if isinstance(color, int):
        return color & 0xFFFFFF
    s = str(color).strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    return int(s[:6], 16)


# ── Frame producers (bytes or None; never raise) ───────────────────────

def spectrum(width, height, values, peaks, colors, peak_color, bg_color):
    if not ready():
        return None
    try:
        return _native.spectrum(int(width), int(height), list(values),
                                list(peaks), [rgb(c) for c in colors],
                                rgb(peak_color), rgb(bg_color))
    except Exception:
        return None


def vu_meter(width, height, rms_l, rms_r, peak_l, peak_r, hold_l, hold_r,
             palette):
    if not ready():
        return None
    try:
        return _native.vu_meter(int(width), int(height), float(rms_l),
                                float(rms_r), float(peak_l), float(peak_r),
                                float(hold_l), float(hold_r),
                                [rgb(c) for c in palette])
    except Exception:
        return None


def strip_meter(width, height, rms_l, rms_r, peak_l, peak_r, hold_l, hold_r,
                palette):
    if not ready():
        return None
    try:
        return _native.strip_meter(int(width), int(height), float(rms_l),
                                   float(rms_r), float(peak_l), float(peak_r),
                                   float(hold_l), float(hold_r),
                                   [rgb(c) for c in palette])
    except Exception:
        return None


def editor_wave(width, height, peaks, wave_color, grid_color, bg_color,
                mid, amp):
    if not ready():
        return None
    try:
        return _native.editor_wave(int(width), int(height), list(peaks),
                                   rgb(wave_color), rgb(grid_color),
                                   rgb(bg_color), float(mid), float(amp))
    except Exception:
        return None


def wave_bars(width, height, samples, position, bar_w, gap,
              wave_color, played_color, bg_color):
    if not ready():
        return None
    try:
        return _native.wave_bars(int(width), int(height), list(samples),
                                 float(position), int(bar_w), int(gap),
                                 rgb(wave_color), rgb(played_color),
                                 rgb(bg_color))
    except Exception:
        return None


# ── Blitting a frame onto a Tk canvas ──────────────────────────────────

class Blitter:
    """Keeps one Tk image item on a canvas and updates it in place.

    The PhotoImage is created once per frame size and pasted into on later
    frames, so a repaint never builds a new canvas item.
    """

    def __init__(self, canvas, tags=()):
        self.canvas = canvas
        self.tags = tuple(tags)
        self._photo = None
        self._item = None
        self._size = (0, 0)

    @property
    def item(self):
        """Canvas id of the image item (valid after the first show())."""
        return self._item

    def _item_alive(self) -> bool:
        if self._item is None:
            return False
        try:
            return bool(self.canvas.type(self._item))
        except Exception:
            return False

    def show(self, frame, width: int, height: int) -> bool:
        """Blit one RGBA frame (width*height*4 bytes). Never raises."""
        if not frame or not PIL_AVAILABLE or width <= 0 or height <= 0:
            return False
        try:
            img = Image.frombytes("RGBA", (width, height), frame)
            if self._photo is None or self._size != (width, height):
                if self._item_alive():
                    try:
                        self.canvas.delete(self._item)
                    except Exception:
                        pass
                self._photo = ImageTk.PhotoImage(img, master=self.canvas)
                self._size = (width, height)
                self._item = None
            else:
                self._photo.paste(img)
            if not self._item_alive():
                self._item = self.canvas.create_image(
                    0, 0, anchor="nw", image=self._photo, tags=self.tags)
            return True
        except Exception:
            return False
