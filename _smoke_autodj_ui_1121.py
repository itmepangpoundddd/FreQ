#!/usr/bin/env python3
"""Smoke: the 🤖 Fill button in the queue header — Build 2026.1121.1.

Driven through the real RadioApp (the real queue, the real header):

  1. the queue header carries a 🤖 Fill button
  2. pressing it appends ten songs to the rundown
  3. the library keeps exactly one copy of each song
  4. the item on air and the playback state do not move
  5. an empty library says so instead of adding nothing silently
"""

import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(tempfile.mkdtemp(prefix="freq_autodj_ui_smoke_"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}: {name}" + (f" — {detail}" if detail else ""))


import gui as gui_mod           # noqa: E402
from gui import RadioApp        # noqa: E402
from radio_manager import Song  # noqa: E402

gui_mod.messagebox.showerror = lambda *a, **k: None
gui_mod.messagebox.showinfo = lambda *a, **k: None
gui_mod.messagebox.showwarning = lambda *a, **k: None

app = RadioApp()
toasts = []
app._show_toast = lambda text="", **kw: toasts.append(text)


def pump(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            app.update()
        except Exception:
            pass
        time.sleep(0.02)


def song(title, artist):
    return Song(title=title, artist=artist, duration=180.0,
                file_path=f"{title}.mp3", source="local")


# ── 1. the entry point ──────────────────────────────────────────────
check("the queue header has a 🤖 Fill button",
      hasattr(app, "btn_autodj") and "Fill" in str(app.btn_autodj.cget("text")),
      getattr(app, "btn_autodj", None) and app.btn_autodj.cget("text"))

# ── 2. press it ─────────────────────────────────────────────────────
app.rq.library = [song(f"Lib {i}", f"Artist {i % 4}") for i in range(1, 13)]
app.rq.queue = [app.rq.library[0]]
app.rq.current_index = 0
library_before = len(app.rq.library)
playing_before = bool(getattr(app, "_playing", False))
index_before = app.rq.current_index

app.btn_autodj.invoke()
pump(0.35)

check("pressing it adds ten songs", len(app.rq.queue) == 11,
      f"queue {len(app.rq.queue)}")
check("the songs it added are real copies",
      len({s.id for s in app.rq.queue}) == len(app.rq.queue),
      "no duplicate ids")
check("the library does not grow",
      len(app.rq.library) == library_before, str(len(app.rq.library)))
check("the item on air does not move",
      app.rq.current_index == index_before
      and bool(getattr(app, "_playing", False)) == playing_before,
      f"index {app.rq.current_index}")
check("the operator is told what happened",
      any("Auto-DJ added" in str(t) for t in toasts), str(toasts[-1:]))

# ── 5. an empty library ─────────────────────────────────────────────
app.rq.library = []
app.rq.queue = []
toasts.clear()
app.btn_autodj.invoke()
pump(0.2)
check("an empty library says so instead of doing nothing silently",
      len(app.rq.queue) == 0
      and any("nothing eligible" in str(t).lower() for t in toasts),
      str(toasts[-1:]))

# ── Summary ─────────────────────────────────────────────────────────
passed = sum(1 for _n, ok, _d in RESULTS if ok)
total = len(RESULTS)
print(f"\n{passed}/{total} checks passed")
if passed != total:
    for name, ok, detail in RESULTS:
        if not ok:
            print(f"  FAILED: {name} — {detail}")
raise SystemExit(0 if passed == total else 1)
