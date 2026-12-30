#!/usr/bin/env python3
"""FreQ Studio Display — the control-room screen.

A second window built for a screen the whole studio can read from across the
room: the song on air, what comes next, a stereo VU meter, an ON AIR lamp and
the wall clock. It is **read-only**: it polls a snapshot the main window
already computed and never touches the player, the queue or the rundown, so
opening (or closing) it mid-broadcast cannot disturb what is airing.

`F11` toggles fullscreen (the point of a second monitor), `Esc` leaves
fullscreen, `Ctrl+W` closes.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

import customtkinter as ctk

from theme import COLORS

# Big type: this window is read from across a control room, not at 60 cm.
FONT_FAMILY_FALLBACK = "Segoe UI"
CLOCK_FMT = "%H:%M:%S"
DB_FLOOR = -60.0          # bottom of the meter scale
DB_TOP = 0.0

# The header carries the STATION's name, not a fixed mark: one building can
# run several screens and each should say whose air it is. Kept in the
# operator's own prefs file (never in the playlist), so it survives restarts
# and does not travel with a .freq handed to someone else.
DEFAULT_STATION = "FreQ"
STATION_MAX = 28          # long enough for a callsign, short enough for the clock

# A logo shares the header strip with the clock and the ON AIR lamp, so it is
# fitted into a small box: a 4000 px photograph is never drawn at its own size
# (that would push the clock off the screen or blow the window open). The
# aspect ratio is kept — the picture is scaled, never cropped.
HEADER_LOGO_MAX_W = 150
HEADER_LOGO_MAX_H = 34


def list_monitors() -> list[dict]:
    """Every screen this PC reports, with its real pixel area.

    Windows is asked directly (``EnumDisplayMonitors``), because Tk only
    knows the primary screen: a second monitor's position is invisible to it.
    Each entry is ``{"index", "name", "x", "y", "width", "height",
    "primary"}``, with the main screen first. Returns ``[]`` when the list
    cannot be read (not Windows, or a locked-down session), so the caller can
    fall back to the one screen it can see.
    """
    found: list[dict] = []
    if os.name != "nt":
        return found
    try:
        import ctypes
        from ctypes import wintypes

        class _RECT(ctypes.Structure):
            _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                        ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

        class _MONITORINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _RECT),
                        ("rcWork", _RECT), ("dwFlags", wintypes.DWORD)]

        user32 = ctypes.windll.user32
        user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR,
                                          ctypes.POINTER(_MONITORINFO)]
        user32.GetMonitorInfoW.restype = wintypes.BOOL
        callback_type = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC,
            ctypes.POINTER(_RECT), wintypes.LPARAM)

        def _collect(handle, _hdc, _rect, _data):
            info = _MONITORINFO()
            info.cbSize = ctypes.sizeof(_MONITORINFO)
            if not user32.GetMonitorInfoW(handle, ctypes.byref(info)):
                return True
            box = info.rcMonitor
            found.append({
                "index": len(found),
                "name": f"Display {len(found) + 1}",
                "x": int(box.left), "y": int(box.top),
                "width": int(box.right - box.left),
                "height": int(box.bottom - box.top),
                "primary": bool(info.dwFlags & 1),
            })
            return True

        user32.EnumDisplayMonitors(None, None, callback_type(_collect), 0)
    except Exception:
        return []
    # The main screen first: "Display 1" should mean the usual one, not
    # whichever screen Windows happens to list first.
    found.sort(key=lambda screen: (not screen["primary"], screen["index"]))
    for position, screen in enumerate(found):
        screen["index"] = position
    return found


def monitor_label(screen: dict) -> str:
    """The line an operator reads in the screen menu."""
    name = str(screen.get("name") or "Display")
    width = int(screen.get("width") or 0)
    height = int(screen.get("height") or 0)
    text = f"{name}  ·  {width}×{height}"
    if screen.get("primary"):
        text += "  (main)"
    return text


def studio_data_dir() -> Path:
    """FreQ's own folder for this screen's files (prefs + its logo copy)."""
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "FreQ"


def studio_prefs_path() -> Path:
    return studio_data_dir() / "studio_prefs.json"


LOGO_COPY_STEM = "studio_logo"


def copy_logo_beside_prefs(path) -> str:
    """Copy the chosen picture into FreQ's folder and return the copy's path.

    The screen keeps a **copy it owns**, so moving, renaming or deleting the
    original afterwards cannot take the logo away — the header would otherwise
    lose it silently. The copy is written beside the prefs file, so wherever
    the prefs live (the operator's ``%APPDATA%\\FreQ`` in real use) the logo lives
    with them, and a later pick replaces it instead of piling up files.

    Returns "" when the copy cannot be made; the caller then keeps using the
    original for this session rather than refusing the pick.
    """
    try:
        source = Path(str(path))
        suffix = source.suffix.lower() or ".png"
        folder = studio_prefs_path().parent
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{LOGO_COPY_STEM}{suffix}"
        if source.resolve() != target.resolve():
            shutil.copyfile(source, target)
        # One logo only: a pick with a different extension must not leave the
        # previous copy behind for the next start-up to find.
        for stale in folder.glob(f"{LOGO_COPY_STEM}.*"):
            if stale.name != target.name:
                try:
                    stale.unlink()
                except OSError:
                    pass
        return str(target)
    except Exception:
        return ""


def resolve_logo_file(stored) -> str:
    """The logo's real path, from what the prefs hold.

    The prefs keep only a **file name** (``studio_logo.png``) and it is
    resolved inside the folder the prefs themselves live in, so moving that
    folder — another Windows profile, a changed ``%APPDATA%`` — does not hide
    the logo. An older build stored an **absolute** path: a path that still
    points inside our folder is taken by name, and one pointing at the
    operator's own file is pulled in (copied) so the logo keeps working
    instead of disappearing. Returns "" when there is nothing to show.
    """
    text = str(stored or "").strip()
    if not text:
        return ""
    folder = studio_prefs_path().parent
    candidate = Path(text)
    if candidate.is_absolute() or len(candidate.parts) > 1:
        if candidate.exists():
            if candidate.parent == folder:
                return str(candidate)
            migrated = copy_logo_beside_prefs(candidate)
            return migrated or str(candidate)
        # The old absolute path is gone: the copy may still be ours by name.
        by_name = folder / candidate.name
        return str(by_name) if by_name.exists() else ""
    path = folder / candidate.name
    return str(path) if path.exists() else ""


def remove_logo_copy(path) -> None:
    """Delete our own copy of the logo — never a file the operator picked."""
    try:
        folder = studio_prefs_path().parent
        candidate = Path(str(path or ""))
        if not candidate.is_absolute() and len(candidate.parts) == 1:
            candidate = folder / candidate.name
        if (candidate.name.startswith(LOGO_COPY_STEM)
                and candidate.parent == folder):
            candidate.unlink()
    except Exception:
        pass


def load_studio_prefs() -> dict:
    try:
        data = json.loads(studio_prefs_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_studio_prefs(data: dict) -> None:
    try:
        path = studio_prefs_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception:
        pass


def clean_station_name(name, fallback: str = DEFAULT_STATION) -> str:
    """One tidy line, trimmed and cut to what the header can show."""
    text = " ".join(str(name or "").split())
    return (text[:STATION_MAX].strip() or fallback)


def load_station_logo(path, max_w: int = HEADER_LOGO_MAX_W,
                      max_h: int = HEADER_LOGO_MAX_H):
    """A header-sized ``CTkImage`` for ``path``, or ``None``.

    ``None`` covers every reason a logo cannot be shown — no path, the file was
    moved or deleted, it is not an image, Pillow is missing — so the caller can
    fall back to the station's name without a special case. The picture is
    scaled to fit the header box (never enlarged past it, never cropped), which
    is what keeps a big file from taking over the header.
    """
    if not path:
        return None
    try:
        from PIL import Image
        with Image.open(str(path)) as raw:
            image = raw.convert("RGBA")
        width, height = image.size
        if width < 1 or height < 1:
            return None
        scale = min(max_w / float(width), max_h / float(height))
        size = (max(1, int(width * scale)), max(1, int(height * scale)))
        image = image.resize(size, Image.LANCZOS)
        return ctk.CTkImage(light_image=image, dark_image=image, size=size)
    except Exception:
        return None


def _db(level: Optional[float]) -> float:
    """Linear peak → dBFS, floored at the meter's bottom."""
    try:
        value = float(level)
    except (TypeError, ValueError):
        return DB_FLOOR
    if value <= 0.0:
        return DB_FLOOR
    return max(DB_FLOOR, min(DB_TOP, 20.0 * math.log10(value)))


def _meter_color(db: float) -> str:
    if db >= -3.0:
        return COLORS["red"]
    if db >= -12.0:
        return COLORS["orange"]
    return COLORS["green"]


def _fmt(seconds: float) -> str:
    try:
        total = max(0, int(float(seconds)))
    except (TypeError, ValueError):
        return "0:00"
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return (f"{hours}:{minutes:02d}:{secs:02d}" if hours
            else f"{minutes}:{secs:02d}")


class StudioDisplay(ctk.CTkToplevel):
    """The studio's own readout: now playing, next up, VU, ON AIR, clock."""

    TICK_MS = 120             # fast enough for a meter, cheap enough to idle

    def __init__(self, master, state_provider: Callable[[], dict]):
        super().__init__(master)
        self._state_provider = state_provider
        self._after_id = None
        self._fullscreen = False
        self._geometry = "1180x680"
        self._screen_index = -1      # -1: no screen picked yet
        self._last = {}
        self._peak_l = DB_FLOOR
        self._peak_r = DB_FLOOR
        self._peak_at = 0.0
        self._on_air = False
        self._blink = 0
        _prefs = load_studio_prefs()
        self._station = clean_station_name(_prefs.get("station"))
        # The prefs hold the logo's FILE NAME, resolved beside the prefs file,
        # so the folder may move. An older build's absolute path is adopted
        # here (and rewritten as a name) instead of showing no logo at all.
        _stored_logo = str(_prefs.get("logo") or "")
        self._logo_path = resolve_logo_file(_stored_logo)
        self._logo_image = None
        if self._logo_path and _stored_logo != Path(self._logo_path).name:
            self._save_pref("logo", Path(self._logo_path).name)

        self.title("FreQ Studio Display")
        self.geometry(self._geometry)
        self.minsize(760, 420)
        self.configure(fg_color="#05070b")
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.bind("<F11>", lambda _e: self.toggle_fullscreen())
        self.bind("<Escape>", lambda _e: self._leave_fullscreen())
        self.bind("<Control-w>", lambda _e: self.close())
        self.bind("<Control-W>", lambda _e: self.close())

        self._build()
        self._apply_start_monitor(_prefs.get("monitor"))
        self.after(80, self._tick)

    # ── Layout ────────────────────────────────────────────────────
    def _build(self) -> None:
        root = ctk.CTkFrame(self, fg_color="transparent")
        root.pack(fill="both", expand=True, padx=26, pady=18)

        # Top bar: station mark, clock, ON AIR lamp.
        top = ctk.CTkFrame(root, fg_color="transparent")
        top.pack(fill="x")
        # The station's mark: the logo when one is set, and the name always —
        # no logo is no problem, the header simply starts with the name.
        # Double-click the name to change it; right-click either for the menu.
        self.logo_label = ctk.CTkLabel(top, text="")
        self.brand_label = ctk.CTkLabel(
            top, text=self._station, font=ctk.CTkFont(size=22, weight="bold"),
            text_color=COLORS["accent"])
        self.brand_label.pack(side="left")
        self._apply_logo(self._logo_path)
        self.brand_label.bind("<Double-Button-1>", lambda _e: self.rename_station())
        self.brand_label.bind("<Button-3>", lambda _e: self._header_menu(_e))
        self.logo_label.bind("<Button-3>", lambda _e: self._header_menu(_e))
        self.station_label = ctk.CTkLabel(
            top, text="STUDIO DISPLAY", font=ctk.CTkFont(size=12),
            text_color=COLORS["text3"])
        self.station_label.pack(side="left", padx=(10, 0), pady=(8, 0))

        self.on_air_frame = ctk.CTkFrame(top, fg_color="#3a1013", corner_radius=10,
                                         border_width=2, border_color="#5a1a1f")
        self.on_air_frame.pack(side="right")
        self.on_air_dot = ctk.CTkLabel(self.on_air_frame, text="●",
                                       font=ctk.CTkFont(size=18),
                                       text_color="#7a2a30")
        self.on_air_dot.pack(side="left", padx=(14, 6), pady=6)
        self.on_air_label = ctk.CTkLabel(
            self.on_air_frame, text="OFF AIR",
            font=ctk.CTkFont(size=20, weight="bold"),
            text_color=COLORS["text3"])
        self.on_air_label.pack(side="left", padx=(0, 16), pady=6)

        self.clock_label = ctk.CTkLabel(
            top, text="00:00:00", font=ctk.CTkFont(size=44, weight="bold"),
            text_color=COLORS["text"])
        self.clock_label.pack(side="right", padx=(0, 22))
        self.date_label = ctk.CTkLabel(
            top, text="", font=ctk.CTkFont(size=12), text_color=COLORS["text3"])
        self.date_label.pack(side="right", padx=(0, 8), pady=(14, 0))

        # Now playing card.
        card = ctk.CTkFrame(root, fg_color=COLORS["bg_card"], corner_radius=16)
        card.pack(fill="both", expand=True, pady=(20, 12))
        inner = ctk.CTkFrame(card, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=26, pady=20)

        # Equal spacers above and below centre the block on a tall screen
        # (height=1: a plain CTkFrame would ask for 200 px and squeeze the
        # next-up/meter row off the window).
        ctk.CTkFrame(inner, fg_color="transparent", height=1).pack(fill="both", expand=True)
        ctk.CTkLabel(inner, text="NOW PLAYING", font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=COLORS["text3"]).pack(anchor="w")
        self.title_label = ctk.CTkLabel(
            inner, text="—", font=ctk.CTkFont(size=52, weight="bold"),
            text_color=COLORS["text"], anchor="w", justify="left")
        self.title_label.pack(fill="x", pady=(4, 0))
        self.artist_label = ctk.CTkLabel(
            inner, text="", font=ctk.CTkFont(size=22),
            text_color=COLORS["text2"], anchor="w")
        self.artist_label.pack(fill="x")

        self.progress = ctk.CTkProgressBar(inner, height=10, corner_radius=5,
                                           progress_color=COLORS["accent"])
        self.progress.set(0)
        self.progress.pack(fill="x", pady=(18, 6))
        times = ctk.CTkFrame(inner, fg_color="transparent")
        times.pack(fill="x")
        self.elapsed_label = ctk.CTkLabel(
            times, text="0:00", font=ctk.CTkFont(size=20),
            text_color=COLORS["text2"])
        self.elapsed_label.pack(side="left")
        self.remaining_label = ctk.CTkLabel(
            times, text="—", font=ctk.CTkFont(size=20),
            text_color=COLORS["text2"])
        self.remaining_label.pack(side="right")
        ctk.CTkFrame(inner, fg_color="transparent", height=1).pack(fill="both", expand=True)

        # Bottom row: next up (left) + VU meters (right).
        bottom = ctk.CTkFrame(root, fg_color="transparent")
        bottom.pack(fill="x")
        next_card = ctk.CTkFrame(bottom, fg_color=COLORS["bg_card"], corner_radius=14)
        next_card.pack(side="left", fill="both", expand=True, padx=(0, 12))
        next_inner = ctk.CTkFrame(next_card, fg_color="transparent")
        next_inner.pack(fill="both", expand=True, padx=20, pady=14)
        ctk.CTkLabel(next_inner, text="NEXT UP",
                     font=ctk.CTkFont(size=11, weight="bold"),
                     text_color=COLORS["text3"]).pack(anchor="w")
        self.next_label = ctk.CTkLabel(
            next_inner, text="—", font=ctk.CTkFont(size=26, weight="bold"),
            text_color=COLORS["text"], anchor="w")
        self.next_label.pack(fill="x")
        self.next_sub_label = ctk.CTkLabel(
            next_inner, text="", font=ctk.CTkFont(size=14),
            text_color=COLORS["text2"], anchor="w")
        self.next_sub_label.pack(fill="x")

        meter_card = ctk.CTkFrame(bottom, fg_color=COLORS["bg_card"], corner_radius=14,
                                  width=430, height=132)
        meter_card.pack(side="right")
        meter_card.pack_propagate(False)
        self.meter = _StudioMeter(meter_card)
        self.meter.pack(fill="both", expand=True, padx=16, pady=12)

    # ── Fullscreen ────────────────────────────────────────────────
    def toggle_fullscreen(self) -> None:
        if self._fullscreen:
            self._leave_fullscreen()
            return
        try:
            self._geometry = self.geometry()
        except Exception:
            pass
        self._fullscreen = True
        try:
            self.attributes("-fullscreen", True)
        except Exception:
            pass

    def _leave_fullscreen(self) -> None:
        if not self._fullscreen:
            return
        self._fullscreen = False
        try:
            self.attributes("-fullscreen", False)
            self.geometry(self._geometry)
        except Exception:
            pass

    # ── Ticking ───────────────────────────────────────────────────
    def _tick(self) -> None:
        self._after_id = None
        try:
            self._render_clock()
            state = self._state_provider() or {}
            self._render_state(state)
        except Exception:
            # A readout must never take the broadcast down: swallow, and the
            # next tick will try again.
            pass
        try:
            self._after_id = self.after(self.TICK_MS, self._tick)
        except Exception:
            self._after_id = None

    def _render_clock(self) -> None:
        now = datetime.now()
        text = now.strftime(CLOCK_FMT)
        if text != self._last.get("clock"):
            self.clock_label.configure(text=text)
            self._last["clock"] = text
        date_text = now.strftime("%a %d %b %Y")
        if date_text != self._last.get("date"):
            self.date_label.configure(text=date_text)
            self._last["date"] = date_text

    def _render_state(self, state: dict) -> None:
        title = str(state.get("title") or "—")
        artist = str(state.get("artist") or "")
        if title != self._last.get("title"):
            self.title_label.configure(text=title[:64])
            self._last["title"] = title
        if artist != self._last.get("artist"):
            self.artist_label.configure(text=artist[:80])
            self._last["artist"] = artist

        position = float(state.get("position") or 0.0)
        duration = float(state.get("duration") or 0.0)
        live = bool(state.get("live"))
        if live:
            self.elapsed_label.configure(text=_fmt(position))
            self.remaining_label.configure(text="LIVE")
            self.progress.set(0)
        else:
            self.elapsed_label.configure(text=_fmt(position))
            self.remaining_label.configure(
                text=("—" if duration <= 0 else f"-{_fmt(max(0.0, duration - position))}"))
            self.progress.set(0.0 if duration <= 0
                              else min(1.0, max(0.0, position / duration)))

        next_title = str(state.get("next_title") or "—")
        next_sub = str(state.get("next_sub") or "")
        if next_title != self._last.get("next_title"):
            self.next_label.configure(text=next_title[:64])
            self._last["next_title"] = next_title
        if next_sub != self._last.get("next_sub"):
            self.next_sub_label.configure(text=next_sub[:80])
            self._last["next_sub"] = next_sub

        self._set_on_air(bool(state.get("on_air")), str(state.get("status") or ""))
        levels = state.get("levels")
        self.meter.set_levels(levels)

    def _set_on_air(self, on_air: bool, status: str) -> None:
        self._blink = (self._blink + 1) % 8
        if on_air != self._on_air:
            self._on_air = on_air
            if on_air:
                self.on_air_frame.configure(fg_color="#5c1116", border_color="#ff2d3f")
                self.on_air_label.configure(text="ON AIR", text_color="#ffffff")
            else:
                self.on_air_frame.configure(fg_color="#3a1013", border_color="#5a1a1f")
                self.on_air_label.configure(text="OFF AIR",
                                            text_color=COLORS["text3"])
        # A live lamp pulses only while something is actually airing.
        dot_color = "#ff2d3f" if (on_air and self._blink < 5) else (
            "#7a2a30" if on_air else "#7a2a30")
        try:
            self.on_air_dot.configure(text_color=dot_color)
        except Exception:
            pass
        suffix = f"  ·  {status}" if status else ""
        self.station_label.configure(text="STUDIO DISPLAY" + suffix[:48])

    # ── Station name & logo ───────────────────────────────────────
    def rename_station(self) -> None:
        """Ask for the name this screen should show. Nothing airs changes."""
        try:
            from tkinter import simpledialog
            name = simpledialog.askstring(
                "Studio Display",
                "Station name shown on this screen:",
                initialvalue=self._station, parent=self)
        except Exception:
            return
        if name is not None:
            self.set_station_name(name)

    def set_station_name(self, name) -> str:
        """Apply a station name to the header and remember it."""
        cleaned = clean_station_name(name)
        self._station = cleaned
        try:
            self.brand_label.configure(text=cleaned)
        except Exception:
            pass
        self._save_pref("station", cleaned)
        return cleaned

    def choose_logo(self) -> None:
        """Pick a picture for the header. The name stays either way."""
        try:
            from tkinter import filedialog
            path = filedialog.askopenfilename(
                parent=self, title="Station logo",
                filetypes=[("Images", "*.png *.jpg *.jpeg *.gif *.bmp *.webp"),
                           ("All files", "*.*")])
        except Exception:
            return
        if path:
            self.set_logo(path)

    def set_logo(self, path) -> bool:
        """Show ``path`` in the header, sized to it, and remember it.

        The picture is **copied into FreQ's own folder** first and the copy is
        what gets remembered, so the logo does not depend on the file that was
        picked still being where it was.

        Returns False (and leaves the header as it was) when the file cannot
        be read as an image, so a bad pick never blanks a working logo.
        """
        image = load_station_logo(path)
        if image is None:
            return False
        self._logo_path = copy_logo_beside_prefs(path) or str(path)
        self._logo_image = image
        try:
            self.logo_label.configure(image=image, text="")
            self.logo_label.pack(side="left", padx=(0, 10),
                                 before=self.brand_label)
        except Exception:
            return False
        # Only the name goes in the file: the folder is resolved at load time.
        self._save_pref("logo", Path(self._logo_path).name)
        return True

    def clear_logo(self) -> bool:
        """Drop the logo — the header goes back to just the station name."""
        remove_logo_copy(self._logo_path)
        self._logo_path = ""
        self._logo_image = None
        try:
            self.logo_label.pack_forget()
            self.logo_label.configure(image=None, text="")
        except Exception:
            return False
        self._save_pref("logo", "")
        return True

    def _apply_logo(self, path) -> None:
        """Paint a stored logo at start-up; a stale path is simply ignored."""
        image = load_station_logo(path)
        if image is None:
            try:
                self.logo_label.pack_forget()
            except Exception:
                pass
            return
        self._logo_image = image
        try:
            self.logo_label.configure(image=image, text="")
            self.logo_label.pack(side="left", padx=(0, 10),
                                 before=self.brand_label)
        except Exception:
            pass

    def _header_menu(self, _event=None) -> None:
        """Right-click menu: name, logo and the screen all live here."""
        try:
            import tkinter as tk
            menu = tk.Menu(self, tearoff=0)
            menu.add_command(label="Station name\u2026", command=self.rename_station)
            menu.add_command(label="Choose logo\u2026", command=self.choose_logo)
            menu.add_command(label="Remove logo", command=self.clear_logo,
                             state=("normal" if self._logo_path else "disabled"))
            menu.add_separator()
            screen_menu = tk.Menu(menu, tearoff=0)
            current = tk.IntVar(master=self, value=self._screen_index)
            for screen in self.monitors():
                screen_menu.add_radiobutton(
                    label=monitor_label(screen), value=screen["index"],
                    variable=current,
                    command=lambda index=screen["index"]: self.apply_monitor(index))
            screen_menu.add_separator()
            screen_menu.add_command(label="Leave fullscreen (Esc)",
                                    command=self._leave_fullscreen)
            menu.add_cascade(label="Display on\u2026", menu=screen_menu)
            menu.tk_popup(self.winfo_pointerx(), self.winfo_pointery())
        except Exception:
            pass

    # ── Which screen ──────────────────────────────────────────────
    def monitors(self) -> list[dict]:
        """The screens to offer — always at least one."""
        screens = list_monitors()
        if screens:
            return screens
        try:
            width = self.winfo_screenwidth()
            height = self.winfo_screenheight()
        except Exception:
            width, height = 1180, 680
        return [{"index": 0, "name": "Primary screen", "x": 0, "y": 0,
                 "width": max(1, width), "height": max(1, height),
                 "primary": True}]

    def apply_monitor(self, index, fullscreen: bool = True) -> bool:
        """Put this window on screen ``index`` and remember the choice.

        The window is moved onto that screen **before** the fullscreen
        request, because Windows makes a fullscreen window cover the screen
        its window rectangle is on. A number that is not a screen returns
        False and changes nothing — a monitor unplugged since the menu was
        built cannot blank the readout.
        """
        try:
            index = int(index)
        except (TypeError, ValueError):
            return False
        screens = self.monitors()
        if not 0 <= index < len(screens):
            return False
        screen = screens[index]
        width = max(320, int(screen.get("width") or 0))
        height = max(240, int(screen.get("height") or 0))
        try:
            self.attributes("-fullscreen", False)
        except Exception:
            pass
        self._fullscreen = False
        self._geometry = f"{width}x{height}+{int(screen.get('x') or 0)}+{int(screen.get('y') or 0)}"
        try:
            self.geometry(self._geometry)
            self.update_idletasks()
        except Exception:
            pass
        self._screen_index = index
        if fullscreen:
            self._fullscreen = True
            try:
                self.attributes("-fullscreen", True)
            except Exception:
                self._fullscreen = False
        self._save_pref("monitor", index)
        return True

    def _apply_start_monitor(self, stored) -> None:
        """Open on the screen chosen last time — windowed, not forced.

        The stored number is only a memory aid: no screen, or fewer screens
        than last time, leaves the usual place alone.
        """
        try:
            index = int(stored)
        except (TypeError, ValueError):
            return
        screens = list_monitors()
        if not 0 <= index < len(screens):
            return
        screen = screens[index]
        self._screen_index = index
        self._geometry = (f"{min(1180, int(screen['width']))}"
                          f"x{min(680, int(screen['height']))}"
                          f"+{int(screen['x'])}+{int(screen['y'])}")
        try:
            self.geometry(self._geometry)
        except Exception:
            pass

    def _save_pref(self, key: str, value) -> None:
        """Name, logo and screen share one small file, so none clobbers another."""
        prefs = load_studio_prefs()
        prefs[key] = value
        save_studio_prefs(prefs)

    # ── Lifecycle ─────────────────────────────────────────────────
    def close(self) -> None:
        if self._after_id is not None:
            try:
                self.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass


class _StudioMeter(ctk.CTkFrame):
    """Stereo horizontal VU with a dB scale and peak hold — one canvas."""

    def __init__(self, master):
        super().__init__(master, fg_color="transparent")
        self.canvas = ctk.CTkCanvas(self, bg=COLORS["bg_card"], highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.levels = (0.0, 0.0)
        self._peak = [DB_FLOOR, DB_FLOOR]
        self._peak_hold = [0.0, 0.0]

    def set_levels(self, levels) -> None:
        try:
            left, right = (float(levels[0]), float(levels[1]))
        except (TypeError, ValueError, IndexError):
            left, right = 0.0, 0.0
        self.levels = (left, right)
        self.redraw()

    def redraw(self) -> None:
        canvas = self.canvas
        try:
            width = max(120, canvas.winfo_width())
            height = max(60, canvas.winfo_height())
        except Exception:
            return
        canvas.delete("all")
        left_margin, right_margin = 20, 54
        bar_left = left_margin
        bar_right = width - right_margin
        bar_w = max(20, bar_right - bar_left)
        is_live = any(value > 0.0001 for value in self.levels)
        rows = (height * 0.32, height * 0.66)
        bar_h = max(10, int(height * 0.24))
        canvas.create_text(6, rows[0], text="L", anchor="w",
                           fill=COLORS["text3"], font=(FONT_FAMILY_FALLBACK, 10))
        canvas.create_text(6, rows[1], text="R", anchor="w",
                           fill=COLORS["text3"], font=(FONT_FAMILY_FALLBACK, 10))

        now = time.monotonic()
        for index, level in enumerate(self.levels):
            y = rows[index]
            db = _db(level)
            fill_w = int(bar_w * ((db - DB_FLOOR) / (DB_TOP - DB_FLOOR)))
            canvas.create_rectangle(bar_left, y - bar_h / 2, bar_right, y + bar_h / 2,
                                    fill="#10151d", outline="")
            if fill_w > 0:
                canvas.create_rectangle(bar_left, y - bar_h / 2,
                                        bar_left + fill_w, y + bar_h / 2,
                                        fill=_meter_color(db), outline="")
            if db > self._peak[index]:
                self._peak[index] = db
                self._peak_hold[index] = now + 1.2
            elif now > self._peak_hold[index]:
                self._peak[index] = max(DB_FLOOR, self._peak[index] - 1.5)
            peak_x = bar_left + int(bar_w * ((self._peak[index] - DB_FLOOR)
                                             / (DB_TOP - DB_FLOOR)))
            canvas.create_rectangle(peak_x - 2, y - bar_h / 2,
                                    peak_x + 2, y + bar_h / 2,
                                    fill="#e6edf5", outline="")
            canvas.create_text(bar_right + 8, y, anchor="w",
                               text=("--" if db <= DB_FLOOR + 0.5
                                     else f"{db:.1f}"),
                               fill=COLORS["text2"],
                               font=(FONT_FAMILY_FALLBACK, 10))
        # dB scale along the bottom edge, under both bars (labels sit above
        # the edge so the canvas never clips them)
        scale_y = height - 2
        for tick in (0, -6, -12, -24, -48):
            x = bar_left + int(bar_w * ((tick - DB_FLOOR) / (DB_TOP - DB_FLOOR)))
            anchor = "se" if tick == 0 else ("sw" if tick == -48 else "s")
            canvas.create_text(x, scale_y - 5, text=str(tick), anchor=anchor,
                               fill=COLORS["text3"],
                               font=(FONT_FAMILY_FALLBACK, 8))
        if not is_live:
            canvas.create_text(bar_left + bar_w / 2, rows[0] - bar_h * 0.9,
                               text="SILENCE", fill=COLORS["text3"],
                               font=(FONT_FAMILY_FALLBACK, 9))
