#!/usr/bin/env python3
"""Smoke: the C++ canvas rasterisers — Build 2026.1121.1.

The visualizer, both VU meters and both waveforms draw into ONE RGBA frame in
C++ (native_uirender) and Tk shows it as one image item. This suite checks:

  1. every rasteriser returns the exact frame size and paints the expected
     pixels (bars, peaks, segments, waveform columns, played/unplayed split)
  2. bad arguments return an error instead of crashing
  3. `ui_render` wraps the calls and returns None on failure
  4. the Blitter keeps ONE canvas image item and updates it in place
  5. the real widgets use the native image item, and fall back to the old
     Tk-item drawing when the native module is taken away
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(tempfile.mkdtemp(prefix="freq_uirender_"))

PASS = 0
FAIL: list[str] = []


def check(name, ok, detail=""):
    global PASS
    if ok:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL.append(name)
        print(f"  FAIL {name}" + (f"  ({detail})" if detail else ""))


def pixel(frame: bytes, w: int, x: int, y: int):
    i = (y * w + x) * 4
    return frame[i], frame[i + 1], frame[i + 2], frame[i + 3]


# ── 1. native rasterisers ───────────────────────────────────────────────
import native_uirender as nu  # noqa: E402

BG = 0x0A0E14
check("module exposes the five rasterisers",
      all(hasattr(nu, n) for n in ("spectrum", "vu_meter", "strip_meter",
                                   "editor_wave", "wave_bars")))

# spectrum: one lit bar in the middle, plus its peak marker
W, H = 400, 100
vals = [0.0] * 32
peaks = [0.0] * 32
vals[16] = 0.5
peaks[16] = 0.9
colors = [0x58A6FF] * 32
f = nu.spectrum(W, H, vals, peaks, colors, 0xFFFFFF, BG)
check("spectrum frame size", len(f) == W * H * 4, str(len(f)))
bar_w = max(1, (W - 33 * 2) // 32)
x16 = 16 * (bar_w + 2) + 2
check("spectrum background is the requested colour",
      pixel(f, W, 1, 1) == (0x0A, 0x0E, 0x14, 255), str(pixel(f, W, 1, 1)))
check("spectrum lit bar is coloured",
      pixel(f, W, x16 + 1, H - 15) == (0x58, 0xA6, 0xFF, 255),
      str(pixel(f, W, x16 + 1, H - 15)))
check("spectrum empty bar stays dark",
      pixel(f, W, 0 * (bar_w + 2) + 2, H - 15) == (0x0A, 0x0E, 0x14, 255))
check("spectrum peak marker is drawn above the bar",
      pixel(f, W, x16 + 1, H - 10 - int(0.9 * (H - 20)) - 1) == (255, 255, 255, 255))

# vu_meter: L at 0.5, R silent
PAL = [0x3FB950, 0xD29922, 0xF85149, 0x1A3A5A, 0x4A3A0A, 0x4A1A1A,
       0x1A2230, 0xFFFFFF, 0x131920]
W, H = 280, 64
f = nu.vu_meter(W, H, 0.5, 0.0, 0.5, 0.0, 0.0, 0.0, PAL)
check("vu_meter frame size", len(f) == W * H * 4)
total_bar_w = (W - 28 - 8) // 2
n_segs = max(4, total_bar_w // 6)
bx = 14
check("vu_meter first lit segment is the ok colour",
      pixel(f, W, bx + 2, 20) == (0x3F, 0xB9, 0x50, 255), str(pixel(f, W, bx + 2, 20)))
check("vu_meter off segment is the off colour",
      pixel(f, W, bx + (n_segs - 1) * 6 + 2, 20) == (0x1A, 0x22, 0x30, 255))
check("vu_meter background is the requested colour",
      pixel(f, W, 1, 1) == (0x13, 0x19, 0x20, 255))
check("vu_meter hold marker is white when held",
      pixel(nu.vu_meter(W, H, 0.2, 0.0, 0.2, 0.0, 0.8, 0.0, PAL), W,
            bx + int(0.8 * n_segs) * 6 + 2, 11) == (255, 255, 255, 255))

# strip_meter
W, H = 200, 28
f = nu.strip_meter(W, H, 0.6, 0.0, 0.6, 0.0, 0.0, 0.0, PAL)
check("strip_meter frame size", len(f) == W * H * 4)
n_segs = max(2, W // 4)
check("strip_meter L row is lit",
      pixel(f, W, 1, 5) == (0x3F, 0xB9, 0x50, 255), str(pixel(f, W, 1, 5)))
check("strip_meter R row is dark",
      pixel(f, W, 1, 15) == (0x1A, 0x22, 0x30, 255), str(pixel(f, W, 1, 15)))
check("strip_meter far segment is dark",
      pixel(f, W, (n_segs - 1) * 4 + 1, 5) == (0x1A, 0x22, 0x30, 255))

# editor_wave: full-height peaks drawn in wave colour + grid line at mid
W, H = 100, 60
peaks = [-0.5, 0.5] * 100          # min/max envelope per pixel column
f = nu.editor_wave(W, H, peaks, 0x58A6FF, 0x1C2431, 0x0D1219, 30.0, 20.0)
check("editor_wave frame size", len(f) == W * H * 4)
check("editor_wave column is the wave colour",
      pixel(f, W, 50, 25) == (0x58, 0xA6, 0xFF, 255), str(pixel(f, W, 50, 25)))
check("editor_wave column spans mid - hi*amp .. mid - lo*amp",
      pixel(f, W, 50, 20) == (0x58, 0xA6, 0xFF, 255)
      and pixel(f, W, 50, 40) == (0x58, 0xA6, 0xFF, 255))
check("editor_wave above the wave is background",
      pixel(f, W, 50, 5) == (0x0D, 0x12, 0x19, 255))
check("editor_wave has the centre grid line",
      pixel(f, W, 50, 30) == (0x1C, 0x24, 0x31, 255))
f = nu.editor_wave(W, H, [0.0, 0.0] * 100, 0x58A6FF, 0x1C2431, 0x0D1219, 30.0, 20.0)
check("editor_wave with no peaks is only background + grid",
      pixel(f, W, 50, 25) == (0x0D, 0x12, 0x19, 255))

# wave_bars: played half in played colour, rest in wave colour
W, H = 100, 40
samples = [0.5] * 50
f = nu.wave_bars(W, H, samples, 0.5, 2, 1, 0x58A6FF, 0x2A5A8A, 0x131920)
check("wave_bars frame size", len(f) == W * H * 4)
step = 3
n_bars = max(1, W // step)
check("wave_bars left half is the played colour",
      pixel(f, W, 2, 20) == (0x2A, 0x5A, 0x8A, 255), str(pixel(f, W, 2, 20)))
check("wave_bars right half is the wave colour",
      pixel(f, W, (n_bars - 1) * step + 1, 20) == (0x58, 0xA6, 0xFF, 255))
check("wave_bars top row is background",
      pixel(f, W, 2, 1) == (0x13, 0x19, 0x20, 255))
check("wave_bars with no samples is all background",
      pixel(nu.wave_bars(W, H, [], 0.0, 2, 1, 0x58A6FF, 0x2A5A8A, 0x131920), W, 2, 20)
      == (0x13, 0x19, 0x20, 255))

# bad arguments must raise, not crash
try:
    nu.spectrum(0, 10, [0.5], [0.5], [0], 0, 0)
    raised = False
except ValueError:
    raised = True
check("bad frame size raises ValueError", raised)
try:
    nu.vu_meter(10, 10, 0.1, 0.1, 0.1, 0.1, 0.0, 0.0, [0, 0, 0])
    raised = False
except ValueError:
    raised = True
check("short palette raises ValueError", raised)

# ── 2. the Python bridge ────────────────────────────────────────────────
import ui_render  # noqa: E402

check("ui_render.ready() is True with native + Pillow", ui_render.ready())
check("ui_render.rgb parses hex colours",
      ui_render.rgb("#58a6ff") == 0x58A6FF and ui_render.rgb("#fff") == 0xFFFFFF
      and ui_render.rgb(0x123456) == 0x123456)
fr = ui_render.spectrum(200, 60, [0.3] * 32, [0.3] * 32, ["#58a6ff"] * 32,
                        "#ffffff", "#0a0e14")
check("ui_render.spectrum returns a frame", isinstance(fr, (bytes, bytearray))
      and len(fr) == 200 * 60 * 4)
check("ui_render returns None on bad input",
      ui_render.vu_meter(10, 10, 0, 0, 0, 0, 0, 0, ["#000"]) is None)

# ── 3. Tk widgets on the real canvas ────────────────────────────────────
import customtkinter as ctk  # noqa: E402
from theme import COLORS  # noqa: E402

root = ctk.CTk()
root.withdraw()

from visualizer import VisualizerWidget  # noqa: E402

vis = VisualizerWidget(root, width=400, height=100, bar_count=32, theme=COLORS)
vis.update_pcm(b"\x00" * 4096)
vis._draw()
items = vis.canvas.find_all()
check("visualizer draws ONE image item on the native path",
      len(items) == 1 and vis.canvas.type(items[0]) == "image",
      f"{len(items)} item(s)")
check("visualizer blitter remembers the item",
      vis._blitter is not None and vis._blitter.item == items[0])
vis._draw()
check("visualizer updates the same item in place",
      vis.canvas.find_all() == (items[0],))

from gui import VumeterWidget, WaveformWidget  # noqa: E402

vu = VumeterWidget(root, width=280, height=64, bg=COLORS["bg_card"])
vu.update_levels(100.0, True, levels=(0.7, 0.4))
vu.update_idletasks()
img_items = [i for i in vu.find_all() if vu.type(i) == "image"]
label_items = [i for i in vu.find_all() if vu.type(i) == "text"]
check("VU meter draws one image item", len(img_items) == 1, str(len(img_items)))
check("VU meter keeps its dB scale and L/R labels", len(label_items) >= 9,
      str(len(label_items)))
first_id = img_items[0]
vu.update_levels(50.0, True, levels=(0.2, 0.1))
check("VU meter updates the same image item in place",
      [i for i in vu.find_all() if vu.type(i) == "image"] == [first_id])
vu.clear()
check("VU meter clear() keeps labels out and next draw rebuilds",
      vu._label_size is None)

wf = WaveformWidget(root, width=400, height=40)
wf.set_waveform([0.2, 0.6, 0.9, 0.4] * 100)
wf.set_position(0.5)
wf.update_idletasks()
items = wf.find_all()
check("queue waveform draws ONE image item",
      len(items) == 1 and wf.type(items[0]) == "image", str(len(items)))
wf.set_position(0.8)
check("queue waveform updates the same item in place",
      wf.find_all() == (items[0],))
wf.clear()
check("queue waveform clear() empties the canvas", len(wf.find_all()) == 0)

# ── 4. fallback: native path taken away → old Tk-items drawing ──────────
saved_render = ui_render.ready
ui_render.ready = lambda: False
try:
    vis2 = VisualizerWidget(root, width=400, height=100, bar_count=32, theme=COLORS)
    vis2.update_spectrum([0.5] * 1024)
    vis2._draw()
    fb = vis2.canvas.find_all()
    check("visualizer falls back to Tk rectangles without native",
          len(fb) > 0 and all(vis2.canvas.type(i) == "rectangle" for i in fb),
          f"{len(fb)} item(s)")
    wf2 = WaveformWidget(root, width=200, height=30)
    wf2.set_waveform([0.5] * 100)
    check("waveform falls back to Tk rectangles without native",
          len(wf2.find_all()) > 0 and all(wf2.type(i) == "rectangle" for i in wf2.find_all()))
    vu2 = VumeterWidget(root, width=280, height=64, bg=COLORS["bg_card"])
    vu2.update_levels(100.0, True, levels=(0.5, 0.5))
    kinds = {vu2.type(i) for i in vu2.find_all()}
    check("VU meter falls back to Tk items without native",
          "rectangle" in kinds and "text" in kinds)
finally:
    ui_render.ready = saved_render

try:
    root.destroy()
except Exception:
    pass

print("\n" + "=" * 62)
total = PASS + len(FAIL)
print(f"  {PASS}/{total} checks passed")
for name in FAIL:
    print(f"  FAILED: {name}")
print("=" * 62)
raise SystemExit(0 if not FAIL else 1)
