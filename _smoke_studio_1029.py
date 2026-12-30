#!/usr/bin/env python3
"""Smoke: Studio Display — the control-room screen for Release 2026.1029.2.

Driven through the real RadioApp, the real queue and the real window:

  1. the toolbar carries a 📺 Studio button wired to the opener
  2. the state provider is read-only and safe with an empty queue
  3. with music queued it reports the song on air, its length and the next
     song (the same walk the rundown takes)
  4. a skip-flagged next song is stepped over — the screen never promises a
     song the rundown will skip
  5. a stop-note shows up as "STOP AT NOTE" instead of a song title
  6. the window renders title / artist / times / next up from that state
  7. the ON AIR lamp follows playback, and the status line says AD BREAK /
     JINGLE / MIC LIVE when one of those holds the stage
  8. the VU meter uses the tick's OWN measurement (levels are drained once
     per tick — a second read in the same tick would paint silence)
  9. the header carries the station's own name (not a fixed mark), sanitises
     it, and remembers it for the next window
 10. F11 goes fullscreen, Esc leaves it; closing is clean and the window
     reopens on the next click
 11. the screen can be chosen (a second monitor) and the choice is kept
 12. the display never starts, stops or seeks playback (read-only)
"""

import os
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(tempfile.mkdtemp(prefix="freq_studio_smoke_"))

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, ok, detail))
    print(f"{'PASS' if ok else 'FAIL'}: {name}" + (f" — {detail}" if detail else ""))


import gui as gui_mod           # noqa: E402
import studio_display as studio_mod   # noqa: E402
from gui import RadioApp        # noqa: E402
from radio_manager import Song  # noqa: E402

# Keep the operator's real %APPDATA%\FreQ\studio_prefs.json out of this run.
PREFS = Path("studio_prefs_test.json")
studio_mod.studio_prefs_path = lambda: PREFS

calls = []
gui_mod.messagebox.showinfo = lambda *a, **k: calls.append(("info", a))
gui_mod.messagebox.showwarning = lambda *a, **k: calls.append(("warn", a))
gui_mod.messagebox.showerror = lambda *a, **k: calls.append(("error", a))
gui_mod.messagebox.askyesno = lambda *a, **k: True

app = RadioApp()
app._show_toast = lambda text="", **kw: None


def pump(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            app.update()
        except Exception:
            pass
        time.sleep(0.02)


def song(title, seconds=180.0, artist="Artist"):
    return Song(title=title, artist=artist, duration=seconds,
                file_path="x.mp3", source="local")


# ── 1. the toolbar entry point ──────────────────────────────────────
check("the toolbar has the Studio button",
      hasattr(app, "btn_studio")
      and getattr(app.btn_studio, "_image", None) is not None)

app.btn_studio.invoke()
pump(0.2)
win = getattr(app, "studio_display", None)
check("clicking it opens the studio display",
      win is not None and bool(win.winfo_exists()))
if win is None:
    print("cannot continue without the window")
    raise SystemExit(1)

# ── 2. empty queue ──────────────────────────────────────────────────
state = app._studio_state()
check("the state is safe with an empty queue",
      state["title"] == "" and state["on_air"] is False
      and state["next_title"] in ("", "—"),
      f"next={state['next_title']!r}")
check("nothing airs → OFF AIR in the window",
      win.on_air_label.cget("text") == "OFF AIR",
      win.on_air_label.cget("text"))

# ── 3. music on air + next up ───────────────────────────────────────
app.rq.queue = [song("Track One", 200.0, "First Artist"),
                song("Track Two", 155.0, "Second Artist")]
app.rq.library = list(app.rq.queue)
app.rq.current_index = 0
app._refresh_queue()
pump(0.35)
state = app._studio_state()
check("the screen reports the song on air",
      state["title"] == "Track One" and state["artist"] == "First Artist",
      f"{state['title']!r} / {state['artist']!r}")
check("and its length in seconds", abs(state["duration"] - 200.0) < 0.01,
      str(state["duration"]))
check("next up is the following song",
      state["next_title"] == "Track Two" and "2:35" in state["next_sub"],
      f"{state['next_title']!r} / {state['next_sub']!r}")
check("the window shows that title",
      "Track One" in win.title_label.cget("text"),
      win.title_label.cget("text"))
check("the window shows the next song",
      "Track Two" in win.next_label.cget("text"),
      win.next_label.cget("text"))

# ── 4. skip flag is honoured ────────────────────────────────────────
app.rq.queue[1].skip = True
app.rq.queue.append(song("Track Three", 90.0, "Third Artist"))
app._refresh_queue()
pump(0.2)
state = app._studio_state()
check("a skip-flagged next song is stepped over",
      state["next_title"] == "Track Three",
      state["next_title"])
app.rq.queue[1].skip = False

# ── 5. a stop note is announced as such ─────────────────────────────
app.rq.add_note(1, "Station ID break", color="#d29922", action="stop")
app._refresh_queue()
pump(0.2)
state = app._studio_state()
check("a stop note reads STOP AT NOTE, not a song",
      "STOP" in state["next_title"].upper() and "Station ID" in state["next_sub"],
      f"{state['next_title']!r} / {state['next_sub']!r}")
app.rq.queue = [s for s in app.rq.queue if not app.rq.is_note(s)]
app.rq.current_index = 0
app._refresh_queue()
pump(0.2)

# ── 6. ON AIR lamp + status ────────────────────────────────────────
app._playing = True
state = app._studio_state()
check("playback lights the ON AIR lamp", state["on_air"] is True)
win._render_state(state)
check("the lamp text flips to ON AIR",
      win.on_air_label.cget("text") == "ON AIR",
      win.on_air_label.cget("text"))

app._ad_playing = True
check("an ad break is named in the header",
      "AD BREAK" in app._studio_state()["status"],
      app._studio_state()["status"])
app._ad_playing = False
app._jingle_playing = True
check("a jingle is named too",
      "JINGLE" in app._studio_state()["status"],
      app._studio_state()["status"])
app._jingle_playing = False
app._playing = False
pump(0.25)
check("stopping returns the lamp to OFF AIR",
      win.on_air_label.cget("text") == "OFF AIR",
      win.on_air_label.cget("text"))

# ── 7. the meter reads the tick's measurement ──────────────────────
app._last_tap_levels = (0.5, 0.25)
app._last_meter_active = True
state = app._studio_state()
check("the meter is fed from the cached tick levels, not a fresh tap",
      state["levels"] == (0.5, 0.25), str(state["levels"]))
win.meter.set_levels(state["levels"])
pump(0.1)
check("the meter accepts the levels", win.meter.levels == (0.5, 0.25),
      str(win.meter.levels))
items = win.meter.canvas.find_all()
check("the meter draws meters and a scale", len(items) > 6, str(len(items)))
win.meter.set_levels(None)
check("a missing measurement paints silence, not a crash",
      win.meter.levels == (0.0, 0.0), str(win.meter.levels))
app._last_tap_levels = None

# ── 8. clock ────────────────────────────────────────────────────────
pump(0.3)
clock = win.clock_label.cget("text")
check("the wall clock runs in HH:MM:SS",
      len(clock) == 8 and clock.count(":") == 2, clock)

# ── 8b. the station's own name ──────────────────────────────────────
check("the header starts with the FreQ mark",
      win.brand_label.cget("text") == "FreQ", win.brand_label.cget("text"))
check("a renamed station shows on the header",
      win.set_station_name("SocieticsTV Radio") == "SocieticsTV Radio"
      and win.brand_label.cget("text") == "SocieticsTV Radio",
      win.brand_label.cget("text"))
remembered = studio_mod.load_studio_prefs().get("station")
check("the name is kept in the operator's prefs file",
      remembered == "SocieticsTV Radio", str(remembered))
check("an empty name falls back to the mark",
      win.set_station_name("   ") == "FreQ", win.brand_label.cget("text"))
long_name = win.set_station_name("X" * 80)
check("a long name is cut to fit the header",
      len(long_name) == studio_mod.STATION_MAX, str(len(long_name)))
win.set_station_name("SocieticsTV Radio")

# ── 8c. the station's logo in the same header ─────────────────────
from PIL import Image as _Image      # noqa: E402

LOGO = Path("logo_test.png")
_Image.new("RGBA", (900, 200), (88, 166, 255, 255)).save(LOGO)

check("a station logo can be put in the header", win.set_logo(str(LOGO)) is True)
size = tuple(win._logo_image.cget("size")) if win._logo_image else ()
check("the logo is fitted to the header, not drawn at full size",
      bool(size) and size[0] <= studio_mod.HEADER_LOGO_MAX_W
      and size[1] <= studio_mod.HEADER_LOGO_MAX_H, str(size))
check("it keeps the picture's shape (no squashing)",
      bool(size) and abs(size[0] / size[1] - 900 / 200) < 0.25, str(size))
check("the header really shows it",
      bool(win.logo_label.winfo_manager()), win.logo_label.winfo_manager())
check("the station name still shows beside the logo",
      win.brand_label.cget("text") == "SocieticsTV Radio",
      win.brand_label.cget("text"))
stored = studio_mod.load_studio_prefs().get("logo") or ""
copied = Path(stored)
check("the picture is copied into FreQ's own folder",
      stored == "studio_logo.png" and copied.exists()
      and not os.path.isabs(stored), stored)
check("the header reads that copy, not the file that was picked",
      Path(getattr(win, "_logo_path", "")).name == stored,
      getattr(win, "_logo_path", ""))
LOGO.unlink()
check("deleting the original picture leaves the logo intact",
      studio_mod.load_station_logo(stored) is not None
      and bool(win.logo_label.winfo_manager()), stored)
check("a file that is not an image is refused and the header stays put",
      win.set_logo("missing.png") is False
      and bool(win.logo_label.winfo_manager()))

# A newer pick in another format must not leave the old copy behind.
LOGO2 = Path("logo_test2.jpg")
_Image.new("RGB", (400, 400), (200, 60, 60)).save(LOGO2, "JPEG")
check("picking another picture replaces the old copy",
      win.set_logo(str(LOGO2)) is True and not copied.exists()
      and len(list(Path(".").glob("studio_logo.*"))) == 1)
stored2 = studio_mod.load_studio_prefs().get("logo") or ""
size = tuple(win._logo_image.cget("size")) if win._logo_image else ()

# ── 9. fullscreen ───────────────────────────────────────────────────
win.toggle_fullscreen()
pump(0.05)
check("F11 goes fullscreen", win._fullscreen is True)
win._leave_fullscreen()
pump(0.05)
check("Esc leaves fullscreen", win._fullscreen is False)

# ── 9b. choosing the screen ────────────────────────────────────────
FAKE_SCREENS = [
    {"index": 0, "name": "Display 1", "x": 0, "y": 0, "width": 1920,
     "height": 1080, "primary": True},
    {"index": 1, "name": "Display 2", "x": 1920, "y": 0, "width": 1280,
     "height": 720, "primary": False},
]
real_list_monitors = studio_mod.list_monitors
studio_mod.list_monitors = lambda: [dict(s) for s in FAKE_SCREENS]
listed = [s["name"] for s in win.monitors()]
check("the screen menu lists every display",
      listed == ["Display 1", "Display 2"], str(listed))
label = studio_mod.monitor_label(FAKE_SCREENS[0])
check("each menu line names the screen and its size",
      "1920×1080" in label and "(main)" in label, label)
check("picking a screen moves the display there and goes fullscreen",
      win.apply_monitor(1) is True and win._fullscreen is True
      and win._screen_index == 1,
      f"{win._screen_index} / {win._fullscreen}")
check("the window is placed on that screen's own area",
      win._geometry.endswith("+1920+0"), win._geometry)
check("the choice is remembered for the next window",
      studio_mod.load_studio_prefs().get("monitor") == 1,
      str(studio_mod.load_studio_prefs().get("monitor")))
check("a screen that is not there is refused and nothing moves",
      win.apply_monitor(7) is False and win._screen_index == 1)
check("a value that is not a number is refused too",
      win.apply_monitor("left") is False)
win._leave_fullscreen()
pump(0.1)
check("Esc leaves fullscreen but stays on the chosen screen",
      win._fullscreen is False and win._screen_index == 1)

picked = studio_mod.StudioDisplay(app, lambda: app._studio_state())
pump(0.3)
check("a new window opens on the screen chosen last time",
      picked._screen_index == 1 and picked._fullscreen is False
      and picked._geometry.endswith("+1920+0"), picked._geometry)
picked.close()

studio_mod.list_monitors = lambda: []
one_screen = win.monitors()
check("with no screen list the window still offers one screen",
      len(one_screen) == 1 and one_screen[0]["width"] > 0, str(one_screen))
check("and picking it still works",
      win.apply_monitor(0) is True and win._screen_index == 0)
win._leave_fullscreen()
studio_mod.list_monitors = real_list_monitors
pump(0.1)

# ── 10. read-only ───────────────────────────────────────────────────
started = []
app.audio_player.play_file = lambda *a, **k: started.append(a)
app.audio_player.stop = lambda *a, **k: started.append(("stop",))
app.audio_player.seek = lambda *a, **k: started.append(("seek",))
win._tick()
app._studio_state()
check("the display never starts, stops or seeks the player",
      not started, str(started[:3]))

# ── 11. close / reopen ──────────────────────────────────────────────
win.close()
pump(0.15)
try:
    alive = bool(win.winfo_exists())
except Exception:
    alive = False
check("closing the window is clean", alive is False)
app._open_studio_display()
pump(0.2)
again = getattr(app, "studio_display", None)
check("clicking again reopens it",
      again is not None and bool(again.winfo_exists()))
check("the re-opened window reads the saved station name",
      again is not None and again.brand_label.cget("text") == "SocieticsTV Radio",
      again.brand_label.cget("text") if again is not None else "no window")
again_size = (tuple(again._logo_image.cget("size"))
              if again is not None and again._logo_image else ())
check("the re-opened window reads the saved logo",
      again is not None and bool(again.logo_label.winfo_manager())
      and again_size == size, str(again_size))
check("it reads the stored copy, not a file that was picked",
      again is not None and Path(getattr(again, "_logo_path", "")).name == stored2
      and Path(stored2).exists(), getattr(again, "_logo_path", ""))
check("removing the logo leaves the name in the header",
      again is not None and again.clear_logo() is True
      and not again.logo_label.winfo_manager()
      and again.brand_label.cget("text") == "SocieticsTV Radio")
check("and takes our copy with it",
      bool(stored2) and not Path(stored2).exists(), stored2)
app._open_studio_display()
pump(0.1)
check("asking again raises the same window (one display only)",
      app.studio_display is again)
if again is not None:
    again.close()

# ── 12. the folder can move, and old absolute paths still work ─────
import json      # noqa: E402
import shutil    # noqa: E402

FRESH = Path("logo_move.png")
_Image.new("RGBA", (600, 150), (120, 200, 140, 255)).save(FRESH)

app._open_studio_display()
pump(0.25)
mv = getattr(app, "studio_display", None)
mv.set_logo(str(FRESH))
name_only = studio_mod.load_studio_prefs().get("logo") or ""
check("the prefs keep only the file name, not a path",
      name_only == "studio_logo.png" and not os.path.isabs(name_only)
      and "/" not in name_only and "\\" not in name_only, name_only)

# Same files, different folder: what a Windows profile move looks like.
MOVE_DIR = Path("profile_moved")
MOVE_DIR.mkdir(exist_ok=True)
if PREFS.exists():
    shutil.copy2(PREFS, MOVE_DIR / "studio_prefs.json")
if Path(name_only).exists():
    shutil.copy2(Path(name_only), MOVE_DIR / Path(name_only).name)
studio_mod.studio_prefs_path = lambda: MOVE_DIR / "studio_prefs.json"
moved = studio_mod.StudioDisplay(app, lambda: app._studio_state())
pump(0.25)
check("the logo is still found after the prefs folder moves",
      moved._logo_image is not None and bool(moved.logo_label.winfo_manager()),
      str(moved._logo_path))
moved.close()
studio_mod.studio_prefs_path = lambda: PREFS

# An older build stored the absolute path of the file the operator picked.
LEGACY = Path("legacy_pick.png").resolve()
_Image.new("RGBA", (300, 100), (240, 200, 60, 255)).save(LEGACY)
PREFS.write_text(json.dumps({"station": "SocieticsTV Radio",
                             "logo": str(LEGACY)}), encoding="utf-8")
legacy = studio_mod.StudioDisplay(app, lambda: app._studio_state())
pump(0.25)
migrated = studio_mod.load_studio_prefs().get("logo") or ""
check("an absolute path from an older build is taken over by name",
      legacy._logo_image is not None and migrated == "studio_logo.png"
      and Path(migrated).exists(), migrated)
legacy.close()
if mv is not None:
    mv.close()

# ── Summary ─────────────────────────────────────────────────────────
passed = sum(1 for _n, ok, _d in RESULTS if ok)
total = len(RESULTS)
print(f"\n{passed}/{total} checks passed")
if passed != total:
    for name, ok, detail in RESULTS:
        if not ok:
            print(f"  FAILED: {name} — {detail}")
raise SystemExit(0 if passed == total else 1)
