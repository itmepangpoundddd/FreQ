#!/usr/bin/env python3
"""Screenshot the shared window shell on three real FreQ dialogs.

Opens the rename, note-line and master-chain windows and saves one PNG each,
so the header/footer skeleton can be looked at instead of assumed.
"""

import os
import sys
import tempfile
import time
import tkinter as tk
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.chdir(tempfile.mkdtemp(prefix="freq_shell_shot_"))

import customtkinter as ctk
from PIL import ImageGrab

ctk.set_appearance_mode("dark")

import gui                                   # noqa: E402
from radio_manager import Song               # noqa: E402

app = gui.RadioApp()
app.geometry("1280x800+20+20")
app._show_toast = lambda *a, **k: None


def pump(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            app.update()
        except Exception:
            pass
        time.sleep(0.02)


pump(0.8)
app.rq.queue = [Song(title="Midnight Drive", artist="Nova Kline",
                     duration=254.0, file_path="x.mp3", source="local")]
app.rq.library = list(app.rq.queue)
app.rq.current_index = 0
app._refresh_queue()
pump(0.3)


def newest():
    windows = [w for w in app.winfo_children() if isinstance(w, tk.Toplevel)]
    return windows[-1] if windows else None


def by_title(text):
    for window in app.winfo_children():
        if not isinstance(window, tk.Toplevel):
            continue
        try:
            if text in str(window.title()):
                return window
        except Exception:
            pass
    return None


def wait_mapped(window, seconds=4.0):
    """CTk withdraws a fresh Toplevel while it paints its frame — wait it out."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        pump(0.15)
        try:
            if window.winfo_ismapped():
                return True
        except Exception:
            return False
    return False


def shot(window, name):
    print(name, "mapped:", wait_mapped(window))
    try:
        window.lift()
        window.attributes("-topmost", True)
    except Exception:
        pass
    pump(0.5)
    x, y = window.winfo_rootx(), window.winfo_rooty()
    box = (x, y, x + window.winfo_width(), y + window.winfo_height())
    path = HERE / f"_ui_shell_{name}.png"
    ImageGrab.grab(box).save(path)
    print("saved", path, box)


app._rename_queue_song(0)
win = newest()
shot(win, "rename")
win.close()
pump(0.2)

app._open_note_editor(1)
win = newest()
shot(win, "note")
win.close()
pump(0.2)

app._open_master_chain()
win = by_title("Master Broadcast Chain") or newest()
shot(win, "master")
win.close()
pump(0.2)

app.destroy()
