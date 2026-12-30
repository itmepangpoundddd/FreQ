"""Player bar — bottom now-playing bar (Nov 2026 prototype design).

Three-row layout:

    row 0  queue position / title / artist / status   time left | next up
    row 1  elapsed  [ waveform, click to seek ]  total
    row 2  prev / big Pause pill / next               Output + mode pills

The bar paints what the caller passes in and fires callbacks. Legacy widget
names (`np_title`, `np_artist`, `np_time_cur`, …) point at these labels in
`RadioApp`, so the rest of the app keeps working unchanged.
"""

from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

import customtkinter as ctk

from icons import get_tk_image
from theme import COLORS
import ui_render


def _fmt(seconds: float) -> str:
    """Seconds -> m:ss (or h:mm:ss past an hour). Never raises."""
    try:
        total = max(0, int(round(float(seconds))))
    except (TypeError, ValueError):
        total = 0
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def _icon(name: str, size: int, color: str):
    try:
        return get_tk_image(name, size, color)
    except Exception:
        return None


class _ProgressShim:
    """Compatibility shim for the old `np_progress` slider (0-100)."""

    def __init__(self, bar: "PlayerBar"):
        self._bar = bar
        self._value = 0.0

    def set(self, value) -> None:
        try:
            self._value = float(value)
            self._bar.waveform.set_position(self._value / 100.0)
        except Exception:
            pass

    def get(self) -> float:
        return self._value


class _WaveBars(tk.Canvas):
    """Bar waveform with a played/unplayed split; click seeks (fraction)."""

    def __init__(self, parent, height: int = 28, bg: str = COLORS["bg_card"],
                 on_seek: Optional[Callable[[float], None]] = None, **kwargs):
        super().__init__(parent, height=height, bg=bg, highlightthickness=0,
                         bd=0, **kwargs)
        self._samples: list[float] = []
        self._pos = 0.0
        self._on_seek = on_seek
        self._blitter = None
        self._bar_w = 5
        self._gap = 3
        self._wave_color = COLORS["text3"]
        self._played_color = COLORS["accent"]
        self._bg = bg
        self.configure(cursor="hand2")
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._click)

    def set_waveform(self, samples: list[float]) -> None:
        self._samples = list(samples or [])
        self._draw()

    def set_position(self, pct: float) -> None:
        self._pos = max(0.0, min(1.0, float(pct)))
        self._draw()

    def clear(self) -> None:
        self._samples = []
        self._pos = 0.0
        self.delete("all")

    def _click(self, event) -> None:
        if not self._samples or self._on_seek is None:
            return
        w = max(1, self.winfo_width())
        try:
            self._on_seek(max(0.0, min(1.0, event.x / w)))
        except Exception:
            pass

    def _draw(self) -> None:
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 8 or h < 4:
            return
        if self._samples:
            frame = ui_render.wave_bars(
                w, h, self._samples, self._pos, self._bar_w, self._gap,
                self._wave_color, self._played_color, self._bg)
            if frame is not None:
                if self._blitter is None:
                    self._blitter = ui_render.Blitter(self)
                if self._blitter.show(frame, w, h):
                    return
        self.delete("all")
        if not self._samples:
            return
        mid = h / 2
        step = self._bar_w + self._gap
        n = max(1, w // step)
        chunk = max(1, len(self._samples) // n)
        pos_idx = int(self._pos * n)
        for i in range(n):
            start = i * chunk
            end = min(start + chunk, len(self._samples))
            if start >= len(self._samples):
                break
            amp = max(self._samples[start:end]) if end > start else self._samples[start]
            bar_h = max(2, int(amp * (h - 4) / 2))
            color = self._played_color if i < pos_idx else self._wave_color
            x = i * step
            self.create_rectangle(x, mid - bar_h, x + self._bar_w, mid + bar_h,
                                  fill=color, outline="", width=0)


class PlayerBar(ctk.CTkFrame):
    """Bottom player bar. Callbacks are optional."""

    MODE_LABELS = (
        ("shuffle", "Shuffle", 88),
        ("repeat", "Repeat", 82),
        ("crossfade", "Crossfade", 92),
        ("auto_gain", "Auto-gain", 92),
        ("auto_cue", "Auto-cue", 88),
    )

    def __init__(self, parent, *,
                 on_prev=None, on_play=None, on_next=None,
                 on_shuffle=None, on_repeat=None, on_crossfade=None,
                 on_auto_gain=None, on_auto_cue=None, on_output=None,
                 on_ad_break=None, on_announce=None, on_schedule=None,
                 on_seek=None, **kwargs):
        super().__init__(parent, fg_color=COLORS["bg_card"],
                         corner_radius=0, height=184, **kwargs)
        self.pack_propagate(False)
        self._cb = {
            "prev": on_prev, "play": on_play, "next": on_next,
            "shuffle": on_shuffle, "repeat": on_repeat,
            "crossfade": on_crossfade, "auto_gain": on_auto_gain,
            "auto_cue": on_auto_cue, "output": on_output,
            "ad_break": on_ad_break, "announce": on_announce,
            "schedule": on_schedule,
        }
        self._playing = False
        self._mode_btns: dict[str, ctk.CTkButton] = {}
        self._mode_on: dict[str, bool] = {
            "shuffle": False, "repeat": False, "crossfade": False,
            "auto_gain": False, "auto_cue": False,
        }
        self._total = 0.0
        self._cur = 0.0
        self._build()
        self._on_seek = on_seek
        self.progress = _ProgressShim(self)

        # Public button names (legacy aliases in RadioApp point here).
        self.btn_shuffle = self._mode_btns["shuffle"]
        self.btn_repeat = self._mode_btns["repeat"]
        self.btn_crossfade = self._mode_btns["crossfade"]
        self.btn_auto_gain = self._mode_btns["auto_gain"]
        self.btn_auto_cue = self._mode_btns["auto_cue"]

    # ── layout ───────────────────────────────────────────────────────
    def _build(self) -> None:
        inner = ctk.CTkFrame(self, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=18, pady=(8, 6))

        # ── row 0: info left / time-left + next right ──
        top = ctk.CTkFrame(inner, fg_color="transparent")
        top.pack(fill="x")

        info = ctk.CTkFrame(top, fg_color="transparent")
        right = ctk.CTkFrame(top, fg_color="transparent")
        # Right block first, then the left info takes the remaining width so
        # the title label is wide enough for the marquee to measure.
        right.pack(side="right", anchor="e")
        info.pack(side="left", anchor="w", fill="x", expand=True)
        self.lbl_position = ctk.CTkLabel(
            info, text="-- / --", font=ctk.CTkFont(size=10), height=16,
            text_color=COLORS["text2"], anchor="w")
        self.lbl_position.pack(anchor="w")
        self.lbl_title = ctk.CTkLabel(
            info, text="No song playing",
            font=ctk.CTkFont(size=20, weight="bold"), height=28,
            text_color=COLORS["text"], anchor="w")
        self.lbl_title.pack(anchor="w", fill="x")
        self.lbl_artist = ctk.CTkLabel(
            info, text="", font=ctk.CTkFont(size=11), height=18,
            text_color=COLORS["text2"], anchor="w")
        self.lbl_artist.pack(anchor="w")
        self.lbl_status = ctk.CTkLabel(
            info, text="", font=ctk.CTkFont(size=10), height=16,
            text_color=COLORS["orange"], anchor="w")
        self.lbl_status.pack(anchor="w")

        # time left block
        left_block = ctk.CTkFrame(right, fg_color="transparent")
        left_block.pack(side="left", anchor="e")
        ctk.CTkLabel(left_block, text="Time left",
                     font=ctk.CTkFont(size=10),
                     text_color=COLORS["text2"]).pack(anchor="e")
        self.lbl_remaining = ctk.CTkLabel(
            left_block, text="0:00", height=38,
            font=ctk.CTkFont(size=30, weight="bold"),
            text_color=COLORS["text"])
        self.lbl_remaining.pack(anchor="e")

        # divider
        ctk.CTkFrame(right, width=1, height=46, fg_color=COLORS["border"],
                     corner_radius=0).pack(side="left", padx=16)

        # next up block
        next_block = ctk.CTkFrame(right, fg_color="transparent")
        next_block.pack(side="left", anchor="e")
        self.lbl_next_when = ctk.CTkLabel(
            next_block, text="Next", font=ctk.CTkFont(size=10), height=16,
            text_color=COLORS["text2"], anchor="w")
        self.lbl_next_when.pack(anchor="w")
        self.lbl_next_title = ctk.CTkLabel(
            next_block, text="—", font=ctk.CTkFont(size=12, weight="bold"),
            height=20, text_color=COLORS["text"], anchor="w")
        self.lbl_next_title.pack(anchor="w")
        self.lbl_next_jingle = ctk.CTkLabel(
            next_block, text="", font=ctk.CTkFont(size=10), height=16,
            text_color=COLORS["text2"], anchor="w")
        self.lbl_next_jingle.pack(anchor="w")
        self.lbl_next_then = ctk.CTkLabel(
            next_block, text="", font=ctk.CTkFont(size=10), height=16,
            text_color=COLORS["text2"], anchor="w")
        self.lbl_next_then.pack(anchor="w")

        # ── row 1: elapsed | waveform | total ──
        wave_row = ctk.CTkFrame(inner, fg_color="transparent")
        wave_row.pack(fill="x", pady=(4, 6))
        self.lbl_cur = ctk.CTkLabel(
            wave_row, text="0:00", width=46, height=16,
            font=ctk.CTkFont(size=10),
            text_color=COLORS["text2"], anchor="w")
        self.lbl_cur.pack(side="left")
        self.waveform = _WaveBars(wave_row, height=28,
                                  bg=COLORS["bg_card"],
                                  on_seek=self._seek)
        self.waveform.pack(side="left", fill="x", expand=True, padx=10)
        self.lbl_total = ctk.CTkLabel(
            wave_row, text="0:00", width=46, height=16,
            font=ctk.CTkFont(size=10),
            text_color=COLORS["text2"], anchor="e")
        self.lbl_total.pack(side="right")

        # ── row 2: transport left / output + mode pills right ──
        bottom = ctk.CTkFrame(inner, fg_color="transparent")
        bottom.pack(fill="x")

        transport = ctk.CTkFrame(bottom, fg_color="transparent")
        transport.pack(side="left")

        self.btn_prev = ctk.CTkButton(
            transport, text="", image=_icon("prev", 16, COLORS["text"]),
            width=40, height=40, corner_radius=10,
            fg_color=COLORS["bg_hover"], hover_color=COLORS["border"],
            border_width=1, border_color=COLORS["border"],
            command=lambda: self._fire("prev"))
        self.btn_prev.pack(side="left", padx=(0, 8))

        self.btn_play = ctk.CTkButton(
            transport, text="Play", image=_icon("play", 16, "#ffffff"),
            compound="left", width=150, height=42, corner_radius=12,
            fg_color=COLORS["accent"], hover_color=COLORS["accent_hover"],
            text_color="#ffffff", font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: self._fire("play"))
        self.btn_play.pack(side="left", padx=(0, 8))

        self.btn_next = ctk.CTkButton(
            transport, text="", image=_icon("next", 16, COLORS["text"]),
            width=40, height=40, corner_radius=10,
            fg_color=COLORS["bg_hover"], hover_color=COLORS["border"],
            border_width=1, border_color=COLORS["border"],
            command=lambda: self._fire("next"))
        self.btn_next.pack(side="left")

        actions = ctk.CTkFrame(bottom, fg_color="transparent")
        actions.pack(side="right")
        out_btn = ctk.CTkButton(
            actions, text="Output", image=_icon("headphones", 13, COLORS["text2"]),
            compound="left", width=88, height=34, corner_radius=9,
            fg_color=COLORS["bg_hover"], hover_color=COLORS["border"],
            border_width=1, border_color=COLORS["border"],
            text_color=COLORS["text2"], font=ctk.CTkFont(size=11),
            command=lambda: self._fire("output"))
        out_btn.pack(side="left", padx=(8, 0))
        for key, label, width in self.MODE_LABELS:
            btn = ctk.CTkButton(
                actions, text=label, width=width, height=34,
                corner_radius=9, fg_color="transparent",
                hover_color=COLORS["bg_hover"], border_width=1,
                border_color=COLORS["border"], text_color=COLORS["text2"],
                font=ctk.CTkFont(size=11),
                command=lambda k=key: self._action(k))
            btn.pack(side="left", padx=(8, 0))
            self._mode_btns[key] = btn

        # On-air shortcut pills from the design, beside the mode pills.
        self.btn_ad_break = ctk.CTkButton(
            actions, text="Ad break", width=86, height=34, corner_radius=9,
            fg_color="transparent", hover_color=COLORS["bg_hover"],
            border_width=1, border_color=COLORS["border"],
            text_color=COLORS["text2"], font=ctk.CTkFont(size=11),
            command=lambda: self._fire("ad_break"))
        self.btn_ad_break.pack(side="left", padx=(8, 0))
        self.btn_schedule = ctk.CTkButton(
            actions, text="Schedule", width=86, height=34, corner_radius=9,
            fg_color="transparent", hover_color=COLORS["bg_hover"],
            border_width=1, border_color=COLORS["border"],
            text_color=COLORS["text2"], font=ctk.CTkFont(size=11),
            command=lambda: self._fire("schedule"))
        self.btn_schedule.pack(side="left", padx=(8, 0))

    # ── public API ───────────────────────────────────────────────────
    def set_track(self, position: int, total: int, title: str,
                  artist: str) -> None:
        pos = f"{position} / {total}" if position > 0 and total > 0 else "-- / --"
        self.lbl_position.configure(text=pos)
        self.lbl_title.configure(text=title or "No song playing")
        self.lbl_artist.configure(text=artist or "")

    def set_times(self, current: float, total: float) -> None:
        self._cur = max(0.0, float(current or 0))
        self._total = max(0.0, float(total or 0))
        self.lbl_cur.configure(text=_fmt(self._cur))
        self.lbl_total.configure(text=_fmt(self._total))
        self.lbl_remaining.configure(text=_fmt(max(0.0, self._total - self._cur)))
        pct = (self._cur / self._total) if self._total > 0 else 0.0
        self.waveform.set_position(pct)

    def set_waveform(self, samples: list[float]) -> None:
        self.waveform.set_waveform(samples)

    def set_playing(self, playing: bool) -> None:
        self._playing = bool(playing)
        name = "pause" if self._playing else "play"
        text = "Pause" if self._playing else "Play"
        img = _icon(name, 16, "#ffffff")
        if img is not None:
            self.btn_play.configure(image=img, text=text)
        else:
            self.btn_play.configure(text=("|| " if self._playing else "> ") + text)

    def set_next(self, when: str = "", title: str = "",
                 then_title: str = "", jingle: str = "") -> None:
        when_txt = f"Next · {when}" if when else "Next"
        self.lbl_next_when.configure(text=when_txt)
        self.lbl_next_title.configure(text=title or "—")
        self.lbl_next_jingle.configure(
            text=f"Jingle · {jingle}" if jingle else "")
        self.lbl_next_then.configure(
            text=f"then {then_title}" if then_title else "")

    def set_mode(self, name: str, active: bool) -> None:
        btn = self._mode_btns.get(name)
        if btn is None:
            return
        self._mode_on[name] = bool(active)
        if active:
            btn.configure(fg_color=COLORS["bg_selected"],
                          border_color=COLORS["accent"],
                          text_color=COLORS["accent"])
        else:
            btn.configure(fg_color="transparent",
                          border_color=COLORS["border"],
                          text_color=COLORS["text2"])

    def get_mode(self, name: str) -> bool:
        return bool(self._mode_on.get(name, False))

    # ── internals ────────────────────────────────────────────────────
    def _fire(self, key: str) -> None:
        cb = self._cb.get(key)
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def _action(self, key: str) -> None:
        if key in self._mode_on:
            self.set_mode(key, not self._mode_on[key])
        self._fire(key)

    def _seek(self, frac: float) -> None:
        if self._on_seek is not None:
            try:
                self._on_seek(frac)
            except Exception:
                pass
        else:
            self.set_times(frac * self._total, self._total)
